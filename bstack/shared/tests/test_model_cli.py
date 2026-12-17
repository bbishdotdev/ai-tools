import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "shared"))
import model_cli
sys.path.insert(0, str(ROOT / "engineering/review-pr/scripts"))
from security import worker_environment
from host import command_failure


FAKE = '''import json
from pathlib import Path
import sys

log, client, separator, *args = sys.argv[1:]
assert separator == "--"
Path(log).write_text(json.dumps({"client": client, "arguments": args}))
if "--version" in args:
    if client == "claude-no-version":
        raise SystemExit(1)
    print(client + " fixture")
elif "--model" in args and args[args.index("--model") + 1] == "bad-model":
    print("model unavailable", file=sys.stderr)
    raise SystemExit(1)
elif client == "claude-auth-error":
    print("Warning: Ignoring extra certificates from missing-ca.pem", file=sys.stderr)
    print(json.dumps({"is_error": True, "result": "Not logged in. BSTACK_MODEL_READY credential=fake-auth-secret"}))
elif client == "claude-provider-error":
    print("Warning: authentication helper advisory", file=sys.stderr)
    print(Path(__file__).with_name("failure.json").read_text())
    raise SystemExit(1)
elif client == "claude-output":
    print(Path(__file__).with_name("response.txt").read_text())
elif client == "codex":
    Path(args[args.index("--output-last-message") + 1]).write_text("BSTACK_MODEL_READY")
elif client.startswith("claude"):
    print(json.dumps({"result": "BSTACK_MODEL_READY", "modelUsage": {args[args.index("--model") + 1]: {}}}))
else:
    print("BSTACK_MODEL_READY")
'''


class ModelCommandTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.project = Path(self.temporary.name)
        self.fake = self.project / "fake.py"
        self.fake.write_text(FAKE)
        self.log = self.project / "call.json"

    def tearDown(self):
        self.temporary.cleanup()

    def set_client(self, client, label=None):
        parts = [sys.executable, str(self.fake), str(self.log), label or client, "--", "{args}"]
        model_cli.configure(self.project, client, shlex.join(parts))

    def test_wrapper_passes_native_arguments_without_shell_and_probes_selected_models(self):
        for client in model_cli.CLIENTS:
            self.set_client(client)
            check = model_cli.probe(self.project, client, "model-a", None if client == "cursor" else "medium")
            self.assertEqual(check["status"], "passed", check)
            call = json.loads(self.log.read_text())
            self.assertEqual(call["client"], client)
            self.assertEqual(call["arguments"][call["arguments"].index("--model") + 1], "model-a")
        self.assertEqual(model_cli.probe(self.project, "claude", "bad-model")["status"], "failed")
        self.assertEqual(model_cli.probe(self.project, "cursor", "model-a", "medium")["status"], "failed")

    def test_review_doctor_checks_exact_roles_and_reports_unavailable_model(self):
        for client in ("claude", "codex"):
            self.set_client(client)
        actual_run = subprocess.run
        calls = []

        def review_doctor(command, **kwargs):
            if "doctor" not in command:
                return actual_run(command, **kwargs)
            self.assertEqual(command, [sys.executable, "-B", str(ROOT / "engineering/review-pr/scripts/review.py"),
                                       "doctor", "--project", str(self.project), "--live"])
            calls.append(command)
            roles = model_cli.workflow_roles(self.project, "review-pr")
            if roles["reviewer_b"]["model"] == "bad-model":
                body = {"status": "incomplete", "error": "reviewer_b is not ready: The selected model is unavailable. Choose an exact model this account can run, then retry."}
                return subprocess.CompletedProcess(command, 1, json.dumps(body), "")
            checks = {name: {"status": "passed", "model": binding["model"],
                             "snapshot_read": True} for name, binding in roles.items()}
            return subprocess.CompletedProcess(command, 0, json.dumps({"status": "ready", "model_checks": checks,
                                                                        "isolation": "client_read_only_tools"}), "")

        with mock.patch.object(model_cli.subprocess, "run", side_effect=review_doctor):
            result = model_cli.diagnose(self.project, "review-pr", live=True)
            self.assertEqual(result["status"], "passed", result)
            self.assertEqual(result["workflows"]["review-pr"]["restriction"], "client_read_only_tools")
            self.assertEqual(result["workflows"]["review-pr"]["roles"]["reviewer_b"]["snapshot_read"], True)
            roles = self.project / ".bstack/review.json"
            roles.write_text(json.dumps({"roles": {"reviewer_b": {"model": "bad-model"}}}))
            result = model_cli.diagnose(self.project, "review-pr", live=True)
        self.assertEqual(result["status"], "needs_setup")
        self.assertEqual(result["workflows"]["review-pr"]["roles"]["reviewer_b"]["status"], "failed")
        self.assertEqual(result["workflows"]["review-pr"]["roles"]["reviewer_a"]["status"], "not_checked")
        self.assertIn("Choose an exact model", result["workflows"]["review-pr"]["reason"])
        self.assertEqual(len(calls), 2)

    def test_static_review_inspection_reports_effective_roles_without_model_requests(self):
        for client in ("claude", "codex"):
            self.set_client(client)
        actual_run = subprocess.run
        calls = []

        def record(command, **kwargs):
            calls.append(command)
            return actual_run(command, **kwargs)

        with mock.patch.object(model_cli.subprocess, "run", side_effect=record):
            result = model_cli.diagnose(self.project, "review-pr")
            roles = result["workflows"]["review-pr"]["roles"]
            self.assertFalse(result["live"])
            for role, expected in model_cli.REVIEW_DEFAULTS.items():
                self.assertEqual({key: roles[role][key] for key in ("cli", "model", "effort")}, expected)
                self.assertEqual(roles[role]["source"], "default")

            (self.project / ".bstack/review.json").write_text(json.dumps({"roles": {
                "reviewer_a": {"model": "custom-reviewer", "effort": "low"},
                "reviewer_b": {"effort": "medium"},
            }}))
            result = model_cli.diagnose(self.project, "review-pr")
            roles = result["workflows"]["review-pr"]["roles"]
            self.assertEqual(roles["reviewer_a"]["cli"], "claude")
            self.assertEqual(roles["reviewer_a"]["model"], "custom-reviewer")
            self.assertEqual(roles["reviewer_a"]["effort"], "low")
            self.assertEqual(roles["reviewer_b"]["model"], model_cli.REVIEW_DEFAULTS["reviewer_b"]["model"])
            self.assertEqual(roles["reviewer_b"]["effort"], "medium")
            self.assertEqual(roles["reviewer_b"]["source"], str(self.project / ".bstack/review.json"))
            self.assertEqual(roles["reviewer_b"]["overrides"], ["effort"])
            self.assertEqual(roles["adjudicator"]["source"], "default")
            self.assertEqual(roles["adjudicator"]["effort"], model_cli.REVIEW_DEFAULTS["adjudicator"]["effort"])
        model_calls = [command for command in calls if str(self.fake) in command]
        self.assertTrue(model_calls)
        self.assertTrue(all(command[-1] == "--version" for command in model_calls), model_calls)

    def test_doctor_distinguishes_a_configured_launcher_without_echoing_its_arguments(self):
        model_cli.configure(self.project, "codex", "env PRIVATE=fixture echo private-argument {args}")
        result = model_cli.diagnose(self.project, "to-pr")
        client = result["clients"]["codex"]
        self.assertEqual(client["status"], "available")
        self.assertEqual(client["cli"], "codex")
        self.assertEqual(client["command"], "env")
        self.assertEqual(client["launcher"], "configured")
        self.assertEqual(client["source"], str(self.project / ".bstack/model-clis.json"))
        self.assertNotIn("PRIVATE", json.dumps(result))
        self.assertNotIn("private-argument", json.dumps(result))
        self.assertEqual(result["clients"]["claude"]["status"], "not_checked")
        self.assertEqual(result["clients"]["claude"]["source"], "default")
        self.assertEqual(result["workflows"]["to-pr"]["roles"]["visual"]["source"], "default")

    def test_probe_reports_authentication_errors_without_exposing_response(self):
        self.set_client("claude", "claude-auth-error")
        result = model_cli.probe(self.project, "claude", "model-a")
        self.assertEqual(result["status"], "failed")
        self.assertRegex(result["reason"].lower(), r"authenticat|login")
        self.assertIn("headless command", result["reason"])
        self.assertNotIn("Sign in", result["reason"])
        self.assertNotIn("certificate", result["reason"].lower())
        self.assertNotIn("fake-auth-secret", json.dumps(result))
        self.assertIn("Not logged in", result["reason"])
        self.assertEqual(result["exit_code"], 0)

    def test_probe_requires_a_successful_claude_text_response(self):
        self.set_client("claude", "claude-output")
        reply = {"result": "BSTACK_MODEL_READY", "modelUsage": {"model-a": {}}}
        cases = {
            "banner": "Starting command\n" + json.dumps(reply),
            "multiple_documents": json.dumps(reply) + "\n" + json.dumps(reply),
            "list_envelope": json.dumps([reply]),
            "missing_answer": json.dumps({"message": "BSTACK_MODEL_READY"}),
            "list_answer": json.dumps({**reply, "result": ["BSTACK_MODEL_READY"]}),
            "extra_answer_text": json.dumps({**reply, "result": "Answer: BSTACK_MODEL_READY"}),
            "list_model_usage": json.dumps({**reply, "modelUsage": ["model-a"]}),
            "invalid_error_flag": json.dumps({**reply, "is_error": 0}),
        }
        for name, output in cases.items():
            with self.subTest(response=name):
                (self.project / "response.txt").write_text(output)
                result = model_cli.probe(self.project, "claude", "model-a")
                self.assertEqual(result["status"], "failed", result)
                self.assertRegex(result["reason"].lower(), r"json|response|reply|answer|result|envelope")
        (self.project / "response.txt").write_text(json.dumps(reply))
        self.assertEqual(model_cli.probe(self.project, "claude", "model-a")["status"], "passed")

    def test_probe_preserves_a_bounded_safe_provider_cause(self):
        self.set_client("claude", "claude-provider-error")
        message = ("Request rejected by region policy. "
                   'credential=child-private-value password="private phrase"\n'
                   "Authorization: Basic cHJpdmF0ZTpwYXNzd29yZA==\n"
                   'Proxy-Authorization: Digest username="private-user", response="private-response"\n'
                   'headers={"Authorization": "Basic cHJpdmF0ZTpwYXNzd29yZA=="}\n'
                   "headers={'Proxy-Authorization': 'Basic cHJveHk6c2VjcmV0'}\n"
                   "Bearer bearer-private-value\n"
                   "\x1b[31mrequest-id=trace-123\x1b[0m\n" + "extra detail " * 800)
        response = {"is_error": True, "errors": [{"message": message, "credential": "hidden-field-value"}]}
        (self.project / "failure.json").write_text(json.dumps(response))
        result = model_cli.probe(self.project, "claude", "model-a")
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["exit_code"], 1)
        self.assertIn("Request rejected by region policy", result["reason"])
        self.assertIn("request-id=trace-123", result["reason"])
        self.assertIn("Authorization:", result["reason"])
        self.assertIn("Proxy-Authorization:", result["reason"])
        self.assertLessEqual(len(result["reason"]), 3000)
        self.assertNotIn("login", result["reason"].lower())
        for secret in ("child-private-value", "private phrase", "cHJpdmF0ZTpwYXNzd29yZA==", "private-user",
                       "private-response", "cHJveHk6c2VjcmV0", "bearer-private-value", "hidden-field-value", "\x1b"):
            self.assertNotIn(secret, result["reason"])

    def test_review_environment_preserves_oauth_token_without_other_claude_controls(self):
        token = "fake-oauth-token-for-review"
        with mock.patch.dict(os.environ, {"CLAUDE_CODE_OAUTH_TOKEN": token,
                                          "CLAUDE_CODE_UNRELATED_SETTING": "blocked"}, clear=True):
            result = worker_environment("claude")
        self.assertEqual(set(result), {"CLAUDE_CODE_OAUTH_TOKEN"})
        self.assertTrue(result["CLAUDE_CODE_OAUTH_TOKEN"] == token)

    def test_review_environment_withholds_the_other_clients_credentials(self):
        secrets = {"ANTHROPIC_API_KEY": "a", "CLAUDE_CODE_OAUTH_TOKEN": "b", "OPENAI_API_KEY": "c",
                   "CODEX_API_KEY": "d", "AWS_PROFILE": "e"}
        with mock.patch.dict(os.environ, secrets, clear=True):
            self.assertEqual(set(worker_environment("codex")), {"OPENAI_API_KEY", "CODEX_API_KEY", "AWS_PROFILE"})
            self.assertEqual(set(worker_environment("claude")), {"ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "AWS_PROFILE"})

    def test_probe_reports_provider_failures_without_blaming_launch_configuration(self):
        self.set_client("claude", "claude-provider-error")
        cases = (
            ({"type": "rate_limit_error", "message": "Too many requests"}, r"rate limit"),
            ({"status": 429, "message": "Request rejected"}, r"rate limit.*429|429.*rate limit"),
            ({"type": "overloaded_error", "message": "Overloaded"}, r"provider.*(?:busy|unavailable)"),
            ({"type": "api_error", "status": 503, "message": "Service unavailable"}, r"503"),
            ({"type": "insufficient_quota", "message": "Quota exhausted"}, r"quota|credit|billing"),
            ({"type": "connection_error", "message": "connect ECONNREFUSED"}, r"connect|network"),
            ({"type": "api_error", "message": "getaddrinfo ENOTFOUND"}, r"dns|network|connect"),
            ({"type": "unexpected_error", "message": "Unidentified failure in build1401"}, r"failed|could not finish"),
            (["Quota exhausted. credential=child-only-provider-secret"], r"quota|credit|billing"),
            ([{"code": "insufficient_quota", "status": 429, "message": "Request rejected",
               "metadata": {"message": "child-only-provider-secret"}}, "request-id=trace-list", 7,
              {"details": "child-only-provider-secret"}], r"(?s)quota.*429.*request rejected.*request-id=trace-list"),
            ([{"message": "Request rejected", "status": "²", "private_dump": "child-only-provider-secret"}], r"request rejected"),
        )
        for error, expected in cases:
            with self.subTest(error=error):
                response = {"is_error": True, "errors": error} if isinstance(error, list) else {
                    "is_error": True, "error": {**error, "credential": "child-only-provider-secret"}}
                (self.project / "failure.json").write_text(json.dumps(response))
                result = model_cli.probe(self.project, "claude", "model-a")
                self.assertEqual(result["status"], "failed")
                stderr = b"" if isinstance(error, list) else b"Warning: authentication helper advisory"
                process_error = command_failure(json.dumps(response).encode(), stderr)
                self.assertNotIn("child-only-provider-secret", process_error)
                hints = {"probe": result["reason"], "review_process": model_cli.failure_hint("claude", "", process_error, 1)}
                for source, hint in hints.items():
                    with self.subTest(source=source):
                        self.assertRegex(hint.lower(), expected)
                        self.assertNotIn("login", hint.lower())
                        self.assertNotIn("selected model", hint.lower())
                        self.assertNotIn("saved headless command", hint.lower())
                        self.assertNotIn("child-only-provider-secret", hint)
                self.assertNotIn("child-only-provider-secret", json.dumps(result))
        for message in ("Quota exhausted", "Request rejected. " + "detail " * 600):
            with self.subTest(message_size=len(message)):
                response = {"error": {"code": "insufficient_quota", "message": message}}
                hint = model_cli.failure_hint("codex", json.dumps(response), "Warning: authentication helper advisory", 1)
                self.assertIn(message[:17], hint)
                self.assertIn("quota", hint.lower())
                self.assertNotIn("login", hint.lower())

    def test_review_doctor_does_not_accept_model_access_without_a_snapshot_read(self):
        self.set_client("claude")
        self.set_client("codex")
        actual_run = subprocess.run

        def incomplete_boundary(command, **kwargs):
            if "doctor" not in command:
                return actual_run(command, **kwargs)
            body = {"status": "ready", "model_checks": {name: {"status": "passed"} for name in model_cli.REVIEW_DEFAULTS}}
            return subprocess.CompletedProcess(command, 0, json.dumps(body), "")

        with mock.patch.object(model_cli.subprocess, "run", side_effect=incomplete_boundary):
            result = model_cli.diagnose(self.project, "review-pr", live=True)
        self.assertEqual(result["status"], "needs_setup")
        self.assertIn("read the review files", result["workflows"]["review-pr"]["reason"])

    def test_command_template_requires_a_single_argument_slot(self):
        with self.assertRaises(model_cli.ModelCLIError):
            model_cli.configure(self.project, "claude", "wrapper claude")
        with self.assertRaises(model_cli.ModelCLIError):
            model_cli.configure(self.project, "claude", "wrapper claude {args} {args}")
        with self.assertRaises(model_cli.ModelCLIError):
            model_cli.configure(self.project, "claude", "sh -c 'claude $@' {args}")

    def test_live_probe_can_pass_when_wrapper_has_no_version_command(self):
        self.set_client("claude", "claude-no-version")
        self.assertEqual(model_cli.availability(self.project, "claude")["status"], "version_unavailable")
        self.assertEqual(model_cli.probe(self.project, "claude", "model-a")["status"], "passed")

    def test_linked_worktree_uses_owner_roles_and_wrapper_commands(self):
        def git(*args):
            result = subprocess.run(["git", "-C", str(self.project), *args], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)

        git("init")
        git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.com",
            "commit", "--allow-empty", "-m", "init")
        metadata = {"id": "w_fixture", "root": str(self.project), "schemaVersion": 1}
        workspace = self.project / ".bstack/workspace"
        workspace.mkdir(parents=True)
        (workspace / "metadata.json").write_text(json.dumps(metadata))
        (self.project / ".git/bstack-wayfinder.json").write_text(json.dumps(metadata))
        (workspace / "roles.json").write_text(json.dumps({"version": 1, "grilling": {
            "interviewer": {"adapter": "codex", "model": "model-a"},
            "respondent": {"adapter": "claude", "model": "model-b"},
        }}))
        linked = self.project / "linked"
        git("worktree", "add", "--detach", str(linked))
        for client in ("codex", "claude"):
            parts = [sys.executable, str(self.fake), str(self.log), client, "--", "{args}"]
            model_cli.configure(linked, client, shlex.join(parts))
        self.assertTrue((self.project / ".bstack/model-clis.json").is_file())
        self.assertFalse((linked / ".bstack/model-clis.json").exists())
        result = model_cli.diagnose(linked, "grilling", live=True)
        self.assertEqual(result["status"], "passed", result)
        self.assertEqual(set(result["workflows"]["grilling"]["roles"]), {"interviewer", "respondent"})
        self.assertEqual(result["clients"]["codex"]["source"], str(self.project / ".bstack/model-clis.json"))
        self.assertEqual(result["workflows"]["grilling"]["roles"]["interviewer"]["source"], str(workspace / "roles.json"))
        (linked / ".bstack").mkdir()
        review = linked / ".bstack/review.json"
        review.write_text(json.dumps({"roles": {"reviewer_b": {"model": "linked-reviewer"}}}))
        result = model_cli.diagnose(linked, "review-pr")
        reviewer = result["workflows"]["review-pr"]["roles"]["reviewer_b"]
        self.assertEqual((reviewer["model"], reviewer["source"]), ("linked-reviewer", str(review)))

    def test_project_relative_wrapper_runs_from_isolated_probe_directory(self):
        launcher = self.project / "wrapper"
        launcher.write_text("#!/usr/bin/env python3\n" + FAKE)
        launcher.chmod(0o755)
        parts = ["./wrapper", str(self.log), "claude", "--", "{args}"]
        model_cli.configure(self.project, "claude", shlex.join(parts))
        self.assertEqual(model_cli.probe(self.project, "claude", "model-a")["status"], "passed")
        self.assertEqual(json.loads(self.log.read_text())["client"], "claude")

    def test_run_uses_project_wrapper_in_candidate_directory(self):
        candidate = self.project / "arena" / "candidate A"
        candidate.mkdir(parents=True)
        self.fake.write_text("#!/usr/bin/env python3\nimport json, os, sys\n"
                             "print(json.dumps([os.getcwd(), sys.argv[1:], sys.stdin.read()]))\n")
        self.fake.chmod(0o755)
        model_cli.configure(self.project, "claude", "./fake.py trusted -- {args}")
        model_cli.configure(candidate, "claude", "./decoy {args}")
        arguments = ["--model", "model-a", "--", "two words", "$HOME"]
        result = subprocess.run([sys.executable, model_cli.__file__, "--project", self.project, "run", "--cli",
                                 "claude", "--cwd", candidate.name, "--", *arguments], cwd=candidate.parent,
                                input="prompt\n", capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), [str(candidate.resolve()), ["trusted", "--", *arguments], "prompt\n"])


if __name__ == "__main__":
    unittest.main()
