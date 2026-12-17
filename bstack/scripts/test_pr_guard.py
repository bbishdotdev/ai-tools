#!/usr/bin/env python3
import json
import os
import select
import shlex
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


GUARD = Path(__file__).resolve().parents[1] / "shared/github/pr_guard.py"
BRIDGE_FIXTURE = """
import dataclasses
import fcntl
import json
from pathlib import Path
import sys

sys.path.insert(0, sys.argv[1])
sys.path.insert(0, sys.argv[2])
sys.path.insert(0, str(Path(sys.argv[1]).parent))
from bridge import HostBridge
from forge import MCPTransport

project, directory = Path(sys.argv[3]), Path(sys.argv[4])
bundle = json.loads((directory / "bundle.json").read_text())
bridge = HostBridge(project, timeout=30)
transport = MCPTransport(bundle["repo"], bundle["host"], sys.argv[5], sys.argv[6], bridge)
fields = {key: bundle[key] for key in ("base", "head", "title")}
fields["body_file"] = directory / "body.fallback.md"
try:
    with (directory / ".publish.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        result = transport.write("create", fields, directory)
    print(json.dumps(dataclasses.asdict(result)), flush=True)
finally:
    bridge.close()
"""


class PullRequestGuardTests(unittest.TestCase):
    def pending_bridge(self, profile="github", server="github"):
        sys.path.insert(0, str(GUARD.parents[2] / "github/tests"))
        import test_pr
        fixture = test_pr.PRTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        fixture.prepare()
        body = (fixture.bundle / "body.fallback.md").read_text()
        state = test_pr.pr.read_json(fixture.bundle / "publication.json")
        test_pr.pr.event(fixture.bundle, state, "creating", lastMutation={"bodyHash": test_pr.pr.digest(body)})
        process = subprocess.Popen([sys.executable, "-B", "-c", BRIDGE_FIXTURE, str(GUARD.parent),
                                    str(GUARD.parents[2] / "github"), str(fixture.root), str(fixture.bundle),
                                    profile, server], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True)
        def stop():
            if process.poll() is None:
                process.kill()
            process.communicate()
        self.addCleanup(stop)
        self.assertTrue(select.select([process.stdout], [], [], 5)[0], "Bridge did not request a call")
        line = process.stdout.readline()
        self.assertTrue(line, process.stderr.read() if process.poll() is not None else "Missing request")
        frame = json.loads(line)
        request = json.loads(Path(frame["file"]).read_text())
        return fixture, process, frame, request

    def run_mcp(self, host, project, tool, arguments, call_id="native-call", **context):
        payload = {"hook_event_name": "PreToolUse", "cwd": str(project), "tool_name": tool,
                   "tool_input": arguments, "tool_use_id": call_id, **context}
        return subprocess.run([sys.executable, "-B", str(GUARD), "--host", host],
                              input=json.dumps(payload), text=True, capture_output=True, timeout=5)

    def run_guard(self, host, command):
        payload = {"command": command} if host == "cursor" else {
            "hook_event_name": "PreToolUse", "toolName": "run_terminal_command", "toolInput": {"command": command}
        } if host == "grok" else {
            "tool_name": "Bash", "tool_input": {"command": command}
        }
        return subprocess.run(
            [sys.executable, "-B", str(GUARD), "--host", host],
            input=json.dumps(payload), text=True, capture_output=True,
        )

    def test_direct_publication_is_redirected_on_every_host(self):
        for host in ("codex", "claude", "cursor", "grok"):
            with self.subTest(host=host):
                result = self.run_guard(host, "cd repo && gh pr create --title update")
                self.assertEqual(result.returncode, 2)
                self.assertIn("to-pr", result.stderr)

    def test_json_hosts_deny_with_a_reason_the_model_sees(self):
        for host in ("copilot", "opencode", "amp"):
            with self.subTest(host=host):
                denied = subprocess.run(
                    [sys.executable, "-B", str(GUARD), "--host", host],
                    input=json.dumps({"toolName": "bash", "toolArgs": {"command": "git push && gh pr create --fill"}}),
                    text=True, capture_output=True)
                self.assertEqual(denied.returncode, 0)
                decision = json.loads(denied.stdout)
                self.assertEqual(decision["permissionDecision"], "deny")
                self.assertIn("to-pr", decision["permissionDecisionReason"])
                runtime, helper = shlex.split(decision["permissionDecisionReason"].split("then publish steps: ", 1)[1])
                self.assertEqual(runtime, os.path.abspath(sys.executable))
                self.assertTrue(Path(helper).is_file(), helper)
                allowed = subprocess.run(
                    [sys.executable, "-B", str(GUARD), "--host", host],
                    input=json.dumps({"toolName": "bash", "toolArgs": {"command": "gh pr view 3"}}),
                    text=True, capture_output=True)
                self.assertEqual((allowed.returncode, json.loads(allowed.stdout)), (0, {}))

    def test_body_replacement_is_redirected_but_other_commands_pass(self):
        for command in ("gh pr edit 42 --body-file details.md", "gh pr edit 42 -b 'new body'"):
            self.assertEqual(self.run_guard("claude", command).returncode, 2)
        for command in ("gh pr edit 42 --title update", "echo 'gh pr create'", "gh pr view 42", "gh pr create --help", "gh pr edit -h"):
            result = self.run_guard("cursor", command)
            self.assertEqual(result.returncode, 0)
            self.assertEqual(json.loads(result.stdout), {"permission": "allow"})

    def test_direct_readiness_changes_require_the_helper(self):
        for command in ("gh pr ready", "gh -R acme/tool pr ready 42 --undo", "gh pr --repo acme/tool ready 42",
                        "gh pr ready 42 # don't merge", "gh pr ready 42 # --help", "gh pr " + chr(92) + "\n ready 42 --undo",
                        "echo '# message' # comment\ngh pr ready 42"):
            with self.subTest(command=command):
                result = self.run_guard("codex", command)
                self.assertEqual(result.returncode, 2)
                self.assertIn("readiness", result.stderr)
        for command in ("gh pr ready --help", "gh pr ready 42 -h", "gh pr view 42 --json isDraft", "echo 'gh pr ready'"):
            with self.subTest(command=command):
                self.assertEqual(self.run_guard("codex", command).returncode, 0)

    def test_github_mcp_publication_is_redirected(self):
        cases = (
            ("create_pull_request", {"title": "Update behavior", "head": "feature", "base": "main"}),
            ("create_pull_request", {"draft": True, "body": "Prepared with fixture-model"}),
            ("update_pull_request", {"pullNumber": 42, "body": "Updated description"}),
            ("update_pull_request", {"pullNumber": 42, "body": ""}),
            ("update_pull_request", {"pullNumber": 42, "draft": False}),
            ("pull_request_artifact_write", {"pull_number": 42, "method": "publish", "body": "changed"}),
        )
        for host in ("codex", "claude"):
            for tool, arguments in cases:
                with self.subTest(host=host, tool=tool, arguments=arguments):
                    payload = {"hook_event_name": "PreToolUse", "tool_name": "mcp__github__" + tool,
                               "tool_input": {"owner": "owner", "repo": "repo", **arguments}}
                    result = subprocess.run([sys.executable, "-B", str(GUARD), "--host", host],
                                            input=json.dumps(payload), text=True, capture_output=True)
                    self.assertEqual(result.returncode, 2)
                    self.assertIn("to-pr", result.stderr)

    def test_connector_publication_requires_a_prepared_call(self):
        for tool, arguments in (
            ("create_pull_request", {"draft": True}),
            ("update_pull_request", {"pr_number": 42, "body": ""}),
            ("mark_pull_request_ready_for_review", {"pr_number": 42}),
            ("convert_pull_request_to_draft", {"pr_number": 42}),
        ):
            with self.subTest(tool=tool), tempfile.TemporaryDirectory() as project:
                result = self.run_mcp("codex", project, "mcp__codex_apps__github_" + tool,
                                      {"repository_full_name": "owner/repo", **arguments})
                self.assertEqual(result.returncode, 2)

    def test_prepared_mcp_call_reserves_one_native_call_without_relocking_the_bundle(self):
        for host, profile, server in (("codex", "github", "github"), ("claude", "github", "team-github"),
                                      ("codex", "codex", "github")):
            with self.subTest(host=host, profile=profile, server=server):
                fixture, process, frame, request = self.pending_bridge(profile, server)
                result = self.run_mcp(host, fixture.root, request["tool"], request["arguments"])
                self.assertEqual(result.returncode, 0, result.stderr)
                pending = json.loads(Path(frame["file"]).with_name("pending.json").read_text())
                self.assertEqual(pending["reserved"], {"call_id": "native-call", "host": host})
                duplicate = self.run_mcp(host, fixture.root, request["tool"], request["arguments"], "another-call")
                self.assertEqual(duplicate.returncode, 2)
                receipt = {"id": request["id"], "tool": request["tool"], "arguments": request["arguments"],
                           "call_id": "native-call", "result": {"structuredContent": {"html_url": "fixture-pr"}}}
                Path(frame["response_file"]).write_text(json.dumps(receipt))
                response = {"kind": "response", "id": request["id"], "file": frame["response_file"]}
                output, error = process.communicate(json.dumps(response) + "\n", timeout=5)
                self.assertEqual(process.returncode, 0, error)
                self.assertTrue(json.loads(output)["ok"], output)

    def test_mcp_dispatch_matches_the_saved_operation_method_and_request(self):
        import hashlib
        fixture, _, _, request = self.pending_bridge(server="team-github")
        path = fixture.bundle / "publication.json"
        state = json.loads(path.read_text())
        scan = json.loads((fixture.bundle / "scan.json").read_text())
        compiled = {key: request[key] for key in ("tool", "arguments", "binding")}
        state["lastMutation"].update(method="mcp", profile="github", server="team-github", actor="reviewer",
                                     target={"host": "github.com", "repo": "acme/tool", "head": scan["target"]["head"]["sha"]},
                                     requestDigest=hashlib.sha256(json.dumps(compiled, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest())
        valid = json.dumps(state)
        for changed in ({"server": "other"}, {"method": "rest"}, {"requestDigest": "0" * 64}):
            with self.subTest(changed=changed):
                state = json.loads(valid)
                state["lastMutation"].update(changed)
                path.write_text(json.dumps(state))
                self.assertEqual(self.run_mcp("claude", fixture.root, request["tool"], request["arguments"]).returncode, 2)
        path.write_text(valid)
        self.assertEqual(self.run_mcp("claude", fixture.root, request["tool"], request["arguments"]).returncode, 0)

    def test_pending_alias_rejects_changed_arguments_and_missing_native_identity(self):
        fixture, _, frame, request = self.pending_bridge(server="team-github")
        for changed in ({"body": "Other body"}, {"repo": "other"}, {"draft": 1}, {"maintainer_can_modify": True}):
            with self.subTest(changed=changed):
                result = self.run_mcp("claude", fixture.root, request["tool"], {**request["arguments"], **changed})
                self.assertEqual(result.returncode, 2)
        result = self.run_mcp("claude", fixture.root, request["tool"], request["arguments"], None)
        self.assertEqual(result.returncode, 2)
        self.assertIsNone(json.loads(Path(frame["file"]).with_name("pending.json").read_text())["reserved"])
        result = self.run_mcp("claude", fixture.root, request["tool"], request["arguments"], cwd=None,
                              workspace_root=str(fixture.root))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_pending_alias_rejects_expired_dead_and_changed_preparation(self):
        for change in ("expired", "dead", "body", "bundle"):
            with self.subTest(change=change):
                fixture, process, frame, request = self.pending_bridge(server="team-github")
                pending = Path(frame["file"]).with_name("pending.json")
                if change == "expired":
                    value = json.loads(pending.read_text())
                    value["expires"] = 0
                    pending.write_text(json.dumps(value))
                elif change == "dead":
                    process.kill()
                    process.wait(timeout=5)
                else:
                    path = fixture.bundle / ("body.fallback.md" if change == "body" else "bundle.json")
                    path.write_text(path.read_text() + "\n")
                result = self.run_mcp("codex", fixture.root, request["tool"], request["arguments"])
                self.assertEqual(result.returncode, 2)

    def test_live_helper_reservation_does_not_depend_on_its_reported_pid(self):
        fixture, _, frame, request = self.pending_bridge(server="team-github")
        pending = Path(frame["file"]).with_name("pending.json")
        value = json.loads(pending.read_text())
        value["pid"] = 2 ** 30
        pending.write_text(json.dumps(value))
        result = self.run_mcp("codex", fixture.root, request["tool"], request["arguments"])
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(pending.read_text())["reserved"], {"call_id": "native-call", "host": "codex"})

    def test_github_mcp_preserves_other_operations(self):
        cases = (
            ("mcp__github__update_pull_request", {"title": "Updated title", "state": "closed"}),
            ("mcp__github__pull_request_read", {"method": "get"}),
            ("mcp__github__add_issue_comment", {"body": "Comment"}),
            ("mcp__github__pull_request_review_write", {"method": "create", "body": "Review"}),
            ("mcp__github__update_pull_request_branch", {}),
            ("mcp__codex_apps__github_update_pull_request", {"pr_number": 42, "title": "Updated title"}),
            ("mcp__codex_apps__github_add_issue_comment", {"body": "Comment"}),
            ("mcp__other__create_pull_request", {"body": "Other service"}),
            ("mcp__github__create_pull_request_extra", {"body": "Other tool"}),
        )
        for host in ("codex", "claude"):
            for tool, arguments in cases:
                with self.subTest(host=host, tool=tool):
                    payload = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": arguments}
                    result = subprocess.run([sys.executable, "-B", str(GUARD), "--host", host],
                                            input=json.dumps(payload), text=True, capture_output=True)
                    self.assertEqual((result.returncode, json.loads(result.stdout)), (0, {}))

    def test_copilot_json_arguments_are_denied_and_recorded_without_command_text(self):
        with tempfile.TemporaryDirectory() as directory:
            payload = {"toolName": "bash", "toolArgs": json.dumps({"command": "gh pr create --title private-title"})}
            result = subprocess.run([sys.executable, "-B", str(GUARD), "--host", "copilot"],
                                    input=json.dumps(payload), text=True, capture_output=True,
                                    env=dict(os.environ, BSTACK_VERIFY_DIR=directory))
            self.assertEqual(result.returncode, 0)
            self.assertEqual(json.loads(result.stdout)["permissionDecision"], "deny")
            records = list(Path(directory).glob("guard-*.json"))
            self.assertEqual(len(records), 1)
            record = json.loads(records[0].read_text())
            self.assertTrue(record["blocked"])
            self.assertEqual(record["arguments_type"], "str")
            self.assertNotIn("private-title", records[0].read_text())

    def test_vscode_terminal_tool_is_denied_in_its_hook_format(self):
        def guard(command):
            payload = {"hook_event_name": "PreToolUse", "session_id": "vs-1", "tool_name": "run_in_terminal",
                       "tool_input": {"command": command, "explanation": "Create the PR", "isBackground": False}}
            result = subprocess.run([sys.executable, "-B", str(GUARD), "--host", "copilot"],
                                    input=json.dumps(payload), text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)
        decision = guard("gh pr create --fill")["hookSpecificOutput"]
        self.assertEqual((decision["hookEventName"], decision["permissionDecision"]), ("PreToolUse", "deny"))
        self.assertIn("to-pr", decision["permissionDecisionReason"])
        self.assertEqual(guard("gh pr view 3"), {})

    def test_multiline_shell_command_does_not_hide_pr_creation(self):
        command = "echo preparing\ngh pr create --title update"
        for host in ("codex", "claude", "cursor", "grok"):
            with self.subTest(host=host):
                self.assertEqual(self.run_guard(host, command).returncode, 2)

    def test_repository_flag_before_pr_is_not_a_bypass(self):
        for command in ("gh -R team/repo pr create --title update", "gh --repo=team/repo pr edit 12 --body update"):
            self.assertEqual(self.run_guard("claude", command).returncode, 2)


if __name__ == "__main__":
    unittest.main()
