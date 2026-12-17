import importlib.util
import contextlib
import io
import json
import os
import sys
from urllib.parse import urlparse
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[2] / "engineering/resolve-pr/scripts/feedback.py"
spec = importlib.util.spec_from_file_location("feedback", SCRIPT)
feedback = importlib.util.module_from_spec(spec)
spec.loader.exec_module(feedback)
from bridge import authorize_pending, respond
from host import CommandFailure


def fixture():
    target = {"host": "github.com", "repo": "team/project", "number": 12}
    head = "a" * 40
    snapshot = {"version": 1, "target": target,
            "pr": {"title": "Fix save", "body": "Fixes lost writes", "state": "open", "draft": False,
                   "url": "https://github.com/team/project/pull/12", "author": "author", "base": "b" * 40, "head": head},
            "discussion": {
                "inline": [{"id": 101, "body": "This may lose a write", "html_url": "https://github.com/team/project/pull/12#discussion_r101",
                            "author": "reviewer", "in_reply_to_id": None}],
                "review": [{"id": 201, "body": "Please check the retry path", "html_url": "https://github.com/team/project/pull/12#pullrequestreview-201",
                            "author": "reviewer", "state": "CHANGES_REQUESTED"}],
                "comment": []}, "threads": [{"id": "thread-1", "root_id": 101, "resolved": False, "outdated": False}],
            "checks": [], "statuses": [], "limits": []}
    snapshot["id"] = feedback.fingerprint(snapshot)
    return snapshot


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.project = Path(root.name)
        self.enterContext(contextlib.chdir(self.project))
        self.enterContext(patch.dict(os.environ, {"PATH": "", "GH_TOKEN": "", "GITHUB_TOKEN": ""}))
        self.folder = self.project / ".bstack"
        self.folder.mkdir()
        (self.folder / "config.json").write_text('{"github_writes":"mcp"}')
        self.original = fixture()
        self.pr = self.original["pr"]
        self.items = self.original["discussion"]
        self.login = "author"
        self.resolved = False
        self.writes = []
        self.profile = "github"
        self.lost = False
        self.answer = ["respond", "--snapshot", "snapshot.json", "--responses", "responses.json"]

    def read(self, request):
        args, tool = request["arguments"], request["tool"]
        if tool.endswith(("get_me", "get_user_login")):
            return {"login": self.login}
        thread = {"id": "thread-1", "isOutdated": False, "isResolved": self.resolved,
                  "comments": {"nodes": [{"databaseId": 101}]}}
        if tool.endswith("list_pull_request_review_threads"):
            return {"review_threads": [thread]}
        pr = {**self.pr, "number": 12, "html_url": self.pr["url"], "user": {"login": "author"},
              "head": {"sha": self.pr["head"]}, "base": {"sha": self.pr["base"], "repo": {"full_name": "team/project"}}}
        checks = {"total_count": 0, "check_runs": []}
        statuses = {"total_count": 0, "statuses": [], "sha": self.pr["head"]}
        if tool.endswith("fetch"):
            path = urlparse(args["url"]).path.removeprefix("/repos/team/project/")
            return {"content": json.dumps({"pulls/12": pr, "issues/12/comments": self.items["comment"],
                                           "pulls/12/reviews": self.items["review"], "pulls/12/comments": self.items["inline"],
                                           f"commits/{self.pr['head']}/check-runs": checks, f"commits/{self.pr['head']}/status": statuses}[path])}
        self.assertTrue(tool.endswith("pull_request_read"))
        self.assertEqual(args["pullNumber"], 12)
        inline = {"id": "thread-1", "is_resolved": self.resolved, "is_outdated": False,
                  "comments": self.items["inline"], "total_count": len(self.items["inline"])}
        return {"get": pr, "get_reviews": self.items["review"], "get_comments": self.items["comment"],
                "get_check_runs": checks, "get_status": statuses,
                "get_review_comments": {"review_threads": [inline], "totalCount": 1, "pageInfo": {"hasNextPage": False}}}[args["method"]]

    def frame(self, frame):
        payload = json.loads(Path(frame["file"]).read_text())
        if frame["kind"] == "result":
            self.result = payload
            return
        if not payload["write"]:
            respond(self.project, frame["id"], {"structuredContent": self.read(payload)})
            return
        args, tool = payload["arguments"], payload["tool"]
        call = "native-" + str(len(self.writes))
        self.assertFalse(authorize_pending(self.project, tool, {**args, "extra": "changed"}, call, "codex"))
        self.assertTrue(authorize_pending(self.project, tool, args, call, "codex"))
        self.assertFalse(authorize_pending(self.project, tool, args, call, "codex"))
        codex = self.profile == "codex"
        body = args["comment" if codex else "body"]
        if tool in {"mcp__codex_apps__github_add_comment_to_issue", "mcp__github__add_issue_comment"}:
            kind = "comment"
            self.assertEqual(tool, "mcp__codex_apps__github_add_comment_to_issue" if codex else "mcp__github__add_issue_comment")
            self.assertEqual(args, {"repo_full_name": "team/project", "pr_number": 12, "comment": body} if codex else
                             {"owner": "team", "repo": "project", "issue_number": 12, "body": body})
        else:
            kind = "inline"
            self.assertEqual(tool, "mcp__codex_apps__github_reply_to_review_comment" if codex else "mcp__github__add_reply_to_pull_request_comment")
            self.assertEqual(args, {"repo_full_name": "team/project", "pr_number": 12, "comment_id": 101, "comment": body} if codex else
                             {"owner": "team", "repo": "project", "pullNumber": 12, "commentId": 101, "body": body})
        self.writes.append(kind)
        identity = 400 + len(self.writes)
        fragment = "discussion_r" if kind == "inline" else "issuecomment-"
        self.items[kind].append({"id": identity, "body": body, "html_url": f"{self.pr['url']}#{fragment}{identity}",
                                 "author": self.login, "in_reply_to_id": 101 if kind == "inline" else None})
        if self.lost and kind == "comment":
            respond(self.project, frame["id"], {"isError": True, "content": [{"type": "text", "text": "Connection lost"}]})
        elif codex:
            respond(self.project, frame["id"], {"structuredContent": {"id": identity}})
        else:
            respond(self.project, frame["id"], {"content": [{"type": "text", "text": json.dumps(self.items[kind][-1])}]})

    def invoke(self, *args, error=None):
        self.result = None
        with patch.object(sys, "argv", [str(SCRIPT), *args, "--with-mcp", "--bridge-mode", "file", "--mcp-profile", self.profile]), \
                patch.object(feedback.HostBridge, "frame", self.frame):
            code = feedback.main()
        self.assertEqual(code, 2 if error else 0, self.result)
        if error:
            self.assertIn(error, self.result["message"])
        return self.result

    def capture(self):
        result = self.invoke("snapshot", "--pr", self.pr["url"], "--out", "snapshot.json")
        replies = [{"kind": "inline", "id": 101, "body": "The existing write path already handles this case."},
                   {"kind": "review", "id": 201, "body": "I checked the retry contract. It remains intact."}]
        Path("responses.json").write_text(json.dumps({"version": 1, "head": result["head"], "snapshot_id": result["snapshot_id"], "replies": replies}))
        return result

    def test_private_write_restrictions_stop_before_preview_or_dispatch(self):
        self.capture()
        (self.folder / "review.json").write_text('{"github":{"github_writes":"off"}}')
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), patch.object(sys, "argv", [str(SCRIPT), *self.answer, "--write"]):
            self.assertEqual(feedback.main(), 2)
        self.assertIn(".bstack/config.json", stderr.getvalue())
        self.assertEqual(self.writes, [])

    def test_missing_local_comment_tool_stops_before_the_first_inline_reply(self):
        self.capture()
        with patch("mcp_stdio.StdioClient.supports", side_effect=lambda name: name != "add_issue_comment"), \
                patch("mcp_stdio.StdioClient.call", side_effect=lambda name, args: {"structuredContent": self.read({"arguments":args,"tool":name})}) as calls, \
                patch.dict(os.environ, {"BSTACK_GITHUB_MCP_STDIO": json.dumps([sys.executable])}), \
                patch.object(sys, "argv", [str(SCRIPT), *self.answer, "--write"]), contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(feedback.main(), 2)
        self.assertIn("comment", json.loads(output.getvalue())["message"])
        self.assertFalse(any(call.args[0].startswith("add_") for call in calls.call_args_list))

    def test_local_comment_requires_writer_lookups_before_a_cli_reply(self):
        self.capture()
        (self.folder / "config.json").write_text('{"github_write_methods":{"reply":["cli"],"comment":["mcp"]}}')
        args = [str(SCRIPT), *self.answer, "--write", "--route", "reply=cli", "--route", "comment=mcp"]
        pr = self.read({"arguments": {"method": "get", "pullNumber": 12}, "tool": "pull_request_read"})

        def cli(args, **kwargs):
            if "POST" in args:
                self.writes.append(args)
                raise CommandFailure("gh", 1, "HTTP 403 blocked by policy")
            return json.dumps({"login": self.login} if args[-1] == "user" else pr)

        for missing in ("get_me", "pull_request_read"):
            with self.subTest(missing=missing), patch("mcp_stdio.StdioClient.supports", side_effect=lambda name: name != missing), \
                    patch.dict(os.environ, {"BSTACK_GITHUB_MCP_STDIO": json.dumps([sys.executable])}), \
                    patch.object(feedback.Feedback, "collect", return_value=feedback.read_json("snapshot.json")), \
                    patch("reviews.command", side_effect=cli), patch.object(sys, "argv", args), contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(feedback.main(), 2)
                self.assertEqual(self.writes, [])
                self.assertIn(missing, json.loads(output.getvalue())["message"])

    def test_cli_feedback_stops_before_writing_under_an_mcp_only_policy(self):
        self.capture()
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), patch.object(sys, "argv", [str(SCRIPT), *self.answer, "--write", "--route", "comment=cli"]):
            self.assertEqual(feedback.main(), 2)
        self.assertIn("MCP", stderr.getvalue())
        self.assertEqual(self.writes, [])

    def test_policy_changes_after_capture_preserve_preview_and_prevent_partial_writes(self):
        self.capture()
        for settings in ({"github_writes": "off"}, {"github_write_methods": {"reply": ["mcp"], "comment": []}}):
            (self.folder / "config.json").write_text(json.dumps(settings))
            args = [*self.answer, "--route", "read=mcp", "--route", "comment=mcp"]
            self.assertEqual(self.invoke(*args)["status"], "preview")
            self.invoke(*args, "--write", error="github_writes")
            self.assertEqual(self.writes, [])

    def test_automatic_comment_retry_after_rejection_preserves_the_pinned_inline_writer(self):
        self.capture()
        (self.folder / "config.json").write_text('{"github_write_methods":{"comment":["cli","rest"]}}')
        pr = self.read({"arguments": {"method": "get", "pullNumber": 12}, "tool": "pull_request_read"})
        attempted = []
        rejection = "HTTP 403 blocked by organization policy"

        def cli(args, **kwargs):
            if "--method" in args:
                attempted.append("cli")
                raise CommandFailure("gh", 1, rejection)
            return json.dumps({"login": self.login} if args[-1] == "user" else pr)

        def rest(method, path, data, global_path):
            if method == "GET":
                return 200, json.dumps({"login": self.login} if global_path else pr)
            attempted.append("rest")
            self.assertEqual(path, "issues/12/comments")
            row = {"user": {"login": self.login}, "id": 402, "body": data["body"],
                   "html_url": self.pr["url"] + "#issuecomment-402"}
            self.items["comment"].append(row)
            return 201, json.dumps(row)

        with patch.dict(os.environ, {"GH_TOKEN": "fixture"}), patch("routes.shutil.which", return_value="gh"), \
                patch("reviews.command", side_effect=cli), patch("forge.RESTTransport.request", side_effect=rest):
            args = [*self.answer, "--write", "--route", "read=mcp", "--route", "reply=mcp"]
            self.invoke(*args, error="organization policy")
            self.assertEqual(attempted, ["cli"])
            attempted.clear()
            (self.folder / "config.json").write_text('{"github_write_methods":{"reply":[],"comment":["cli","rest"]}}')
            rejection = "HTTP 403"
            self.invoke(*args, error="HTTP 403")
            self.assertEqual(attempted, ["cli"])
            attempted.clear()
            rejection = "HTTP 403: Resource not accessible by integration"
            result = self.invoke(*args)
        self.assertEqual(result["hostBridge"]["nativeVerifiedWrites"], 0)
        self.assertEqual(self.writes, ["inline"])
        self.assertEqual(attempted, ["cli", "rest"])
        self.assertEqual([item["status"] for item in result["actions"]], ["already_posted", "posted"])
        self.assertEqual(result["actions"][1]["url"], self.pr["url"] + "#issuecomment-402")

    def test_proxy_denial_in_cli_output_prevents_retry_after_diagnostic_redaction(self):
        from reviews import ReviewGitHub, WriteRejected, retryable_write
        github = ReviewGitHub(self.original["target"])
        action = {"kind": "comment", "destination": {}, "body": "Checked the change."}
        with patch("host.subprocess.Popen") as process:
            process.return_value.returncode = 1
            process.return_value.communicate.return_value = (b"<html>Blocked by policy</html>", b"gh: Resource not accessible by integration (HTTP 403)")
            with self.assertRaises(WriteRejected) as error:
                github.submit_action(action, {}, self.project)
        self.assertIn("403", str(error.exception))
        self.assertNotIn("<html>", str(error.exception))
        self.assertFalse(retryable_write(error.exception))

    def test_mcp_writer_policy_keeps_permitted_cli_reads(self):
        def cli(args, **kwargs):
            if "graphql" in args:
                self.assertIn("reviewThreads", json.loads(kwargs["data"])["query"])
                node = {"id": "thread-1", "isResolved": False, "isOutdated": False,
                        "comments": {"nodes": [{"fullDatabaseId": "101"}]}}
                pr = {"number": 12, "url": self.pr["url"], "reviewThreads": {"nodes": [node], "totalCount": 1,
                      "pageInfo": {"hasNextPage": False, "endCursor": None}}}
                repo = {"id": "project", "nameWithOwner": "team/project", "url": "https://github.com/team/project", "pullRequest": pr}
                return json.dumps({"data": {"repository": repo}})
            self.assertIn("--paginate", args)
            return json.dumps([self.items["inline"]])

        with patch("reviews.command", side_effect=cli) as command:
            result = self.invoke("snapshot", "--pr", self.pr["url"], "--out", "snapshot.json",
                                 "--route", "read=mcp", "--route", "inline=cli")
        self.assertEqual(command.call_count, 2)
        self.assertEqual(result["limits"], [])
        self.assertEqual(feedback.read_json("snapshot.json")["threads"], self.original["threads"])

    def test_graphql_thread_failures_allow_another_reader_but_changed_targets_stop(self):
        pins = [flag for operation in ("metadata", "comments", "reviews", "checks") for flag in ("--route", operation + "=mcp")]
        args = ["snapshot", "--pr", self.pr["url"], "--out", "snapshot.json", *pins]
        wrong = {"data": {"repository": {"nameWithOwner": "team/other"}}}
        unavailable = {"errors": [{"type": "undefinedField", "message": "Thread status is unsupported"}]}
        reply = wrong

        def cli(args, **kwargs):
            return json.dumps(reply if "graphql" in args else [self.items["inline"]])

        with patch("routes.shutil.which", return_value="gh"), patch("reviews.command", side_effect=cli):
            self.invoke(*args, error="different repository")
            reply = unavailable
            result = self.invoke(*args)
        self.assertEqual(result["limits"], [])
        self.assertIn({"operation": "inline", "method": "mcp", "status": "verified"}, result["routes"])

        with patch.dict(os.environ, {"GH_TOKEN": "fixture"}), patch("forge.RESTTransport.request") as request:
            request.return_value = 200, json.dumps(wrong)
            self.invoke("snapshot", "--pr", self.pr["url"], "--out", "snapshot.json",
                        "--exclude-method", "rest", "--mcp-server", "fallback", error="different repository")
            self.invoke(*args, "--route", "inline=graphql", error="different repository")
            request.return_value = 200, json.dumps(unavailable)
            result = self.invoke(*args, "--exclude-method", "rest", "--mcp-server", "fallback")
        self.assertEqual(result["limits"], [])
        self.assertIn({"operation": "inline", "method": "graphql", "status": "unavailable"}, result["routes"])
        self.assertEqual(feedback.read_json("snapshot.json")["threads"], self.original["threads"])

    def test_new_snapshot_rejects_old_responses_at_same_commit(self):
        self.capture()
        self.items["comment"].append({"id": 301, "body": "New concern", "author": "another"})
        self.invoke("snapshot", "--pr", self.pr["url"], "--out", "snapshot.json")
        self.invoke(*self.answer, "--write", error="snapshot ID")
        self.assertEqual(self.writes, [])

    def test_changed_feedback_blocks_every_reply(self):
        self.capture()
        self.items["comment"].append({"id": 301, "body": "New concern", "author": "another"})
        self.invoke(*self.answer, "--write", error="changed")
        self.assertEqual(self.writes, [])

    def test_uncertain_post_retries_without_duplicate_replies(self):
        self.capture()
        self.lost = True
        self.invoke(*self.answer, "--write", error="Connection lost")
        self.assertEqual(self.writes, ["inline", "comment"])
        item = self.items["comment"].pop()
        self.invoke(*self.answer, "--write", error="unconfirmed")
        self.items["comment"].append(item)
        result = self.invoke(*self.answer, "--write")
        self.assertEqual(self.writes, ["inline", "comment"])
        self.assertEqual([item["status"] for item in result["actions"]], ["already_posted", "already_posted"])

    def test_github_posts_verified_thread_and_timeline_replies(self):
        self.capture()
        result = self.invoke(*self.answer, "--write")
        self.assertEqual(self.writes, ["inline", "comment"])
        self.assertEqual(result["hostBridge"]["nativeVerifiedWrites"], 2)
        self.assertIn("#issuecomment-402", result["actions"][1]["url"])

    def test_codex_posts_verified_thread_and_timeline_replies(self):
        self.profile = "codex"
        self.assertEqual(self.capture()["limits"], [])
        self.assertEqual(self.invoke(*self.answer)["status"], "preview")
        self.assertFalse(self.writes)
        self.login = "another"
        self.invoke(*self.answer, "--write", error="author")
        self.assertFalse(self.writes)
        self.login = "author"
        result = self.invoke(*self.answer, "--write")
        self.assertEqual([item["status"] for item in result["actions"]], ["posted", "posted"])
        self.assertEqual(result["hostBridge"]["nativeVerifiedWrites"], 2)
        self.assertEqual(self.writes, ["inline", "comment"])
        self.assertIn("#pullrequestreview-201", self.items["comment"][0]["body"])

    def test_unknown_or_resolved_thread_blocks_writes(self):
        self.resolved = None
        self.assertTrue(self.capture()["limits"])
        self.invoke(*self.answer, "--write", error="complete feedback")
        self.resolved = True
        self.capture()
        self.invoke(*self.answer, "--write", error="already resolved")
        self.assertFalse(self.writes)


if __name__ == "__main__":
    unittest.main()
