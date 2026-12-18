import contextlib
import io
import json
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from test_pr import pr
from routes import Method, Planner, Routes


class FlexibleRoutes(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / ".bstack").mkdir()

    def plan(self, settings=None, repo="org/project", mcp=True):
        return Planner(self.root, "github.com", repo, Routes.from_settings(settings), mcp=mcp)

    @patch("shutil.which", return_value="/usr/bin/gh")
    def test_success_is_private_per_operation_and_never_overrides_policy(self, _):
        self.plan().remember("create", Method("mcp"))
        self.assertEqual(self.plan().candidates("create")[0].name, "mcp")
        self.assertEqual(self.plan().candidates("body")[0].name, "cli")
        self.assertEqual(self.plan(repo="org/other").candidates("create")[0].name, "cli")
        self.assertEqual(self.plan(mcp=False).candidates("create")[0].name, "cli")
        self.assertEqual(self.plan({"routes":{"create":"cli"}}).candidates("create"), (Method("cli"),))
        self.assertEqual(self.plan({"github_writes":"mcp"}).candidates("ready"), (Method("mcp"),))
        self.assertFalse(self.plan({"github_writes":"mcp"}).candidates("attach"))
        selected = self.plan({"exclude_methods":["gh-rest","cli","gh-graphql","mcp"]})
        self.assertFalse(any(x.name in ("cli","mcp","gh-rest","gh-graphql") for x in selected.candidates("metadata")))
        for path in self.root.rglob("*.json"):
            self.assertEqual(set(json.loads(path.read_text())), {"method", "at"})
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            path.write_text('{"at":1,"method":"mcp"}')
        self.assertEqual(self.plan().candidates("create")[0].name, "cli")


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        import test_pr
        from test_transports import OfficialConnection
        fixture = self.fixture = test_pr.PRTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        self.fake = test_pr.FakeGitHub()
        fixture.prepare(self.fake)
        self.connection = OfficialConnection(self.fake)
        (fixture.root / ".bstack").mkdir()

    def controller(self, **options):
        gh = pr.GitHub(self.fake.repo, bridge=self.connection, **options)
        gh.planner = Planner(self.fixture.root, gh.host, gh.repo, gh.routes, mcp=True)
        return gh

    @patch.dict("os.environ", {}, clear=True)
    @patch("shutil.which", return_value="/bin/gh")
    def test_reply_only_policy_keeps_publication_on_the_normal_channel(self, _):
        (self.fixture.root / ".bstack/config.json").write_text('{"github_write_methods":{"reply":["mcp"]}}')
        out = io.StringIO()
        with contextlib.redirect_stdout(out), patch.object(pr, "publish_bundle", return_value={"status":"draft"}):
            self.assertEqual(pr.main(["publish", "--bundle", str(self.fixture.bundle), "--project", str(self.fixture.root), "--write"]), 0)
        self.assertEqual(json.loads(out.getvalue())["value"]["status"], "draft")
        self.assertFalse((self.fixture.root / ".bstack/publication/bridges").exists())

    @patch.dict("os.environ", {}, clear=True)
    @patch("shutil.which", return_value="/bin/gh")
    def test_advertised_mcp_can_write_first_while_cli_handles_reads(self, _):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), patch.object(pr.GitHub, "supports", return_value=False):
            self.assertEqual(pr.main(["capabilities", "--repo", self.fake.repo, "--with-mcp", "--project", str(self.fixture.root)]), 0)
        choices = {row["operation"]:row["selected"]["method"] for row in json.loads(out.getvalue())["value"]["operations"]}
        self.assertEqual([choices[key] for key in ("metadata", "create", "body", "ready")], ["cli", "mcp", "mcp", "mcp"])

    def test_hosted_inventory_stays_complete_with_small_tool_results(self):
        from test_pr import raw_pr
        gh = self.controller(routes={"read":"mcp"})
        rows = [raw_pr(n, f"work-{n}", body="detail" * 400) for n in range(1,24)]
        def exchange(tool, args, **context):
            self.assertTrue(tool.endswith("list_pull_requests"))
            size = args["perPage"]
            if size > 10:
                return {"isError": True, "content":[{"type":"text","text":"result too large"}]}
            start = (args["page"] - 1) * size
            return {"structuredContent": rows[start:start+size]}
        self.connection.exchange = exchange
        self.assertEqual([item["number"] for item in gh.pulls()], list(range(1,24)))

    @patch("shutil.which", return_value="/bin/gh")
    def test_offline_local_server_does_not_hide_permitted_readiness(self, _):
        from bridge import HostBridge
        from contextlib import closing
        with closing(HostBridge(self.fixture.root, local=("github.com", [sys.executable, "-c", "pass"]))) as bridge:
            gh = pr.GitHub(self.fake.repo, bridge=bridge)
            gh.planner = Planner(self.fixture.root, gh.host, gh.repo, gh.routes, mcp=True, prefer_mcp_writes=True)
            self.assertTrue(gh.supports("ready"))
            self.assertTrue(gh.supports("draft"))

    def test_local_mcp_publishes_the_prepared_body_once_without_host_frames(self):
        from test_pr_artifacts import PNG
        f = self.fixture
        root = f.root
        (root / "proof.png").write_bytes(PNG)
        f.body_path.write_text("Updated view.\n\n<!-- bstack-visual:after -->\n")
        pr.write_json(root / "media.json", [{"id": "after", "alt": "New view", "file": "proof.png"}])
        bundle = root / "with-image"
        pr.prepare_bundle(f.scan_path, f.review_path, "Updated view", f.body_path, bundle, root / "media.json")
        (root / ".bstack/config.json").write_text('{"github_writes":"mcp"}')
        server = root / "server.py"
        server.write_text("""
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from test_transports import OfficialConnection, FakeGitHub
import os
state = Path(__file__).with_name("remote.json")
forge = FakeGitHub(json.loads(state.read_text()) if state.exists() else [])
connection = OfficialConnection(forge)
tools = ["get_commit", "get_me", "list_branches", "list_pull_requests", "create_pull_request", "pull_request_read", "update_pull_request"]
artifacts = state.with_suffix(".artifacts")
if os.environ.get("LIMITED"):
    tools.remove("create_pull_request")
for line in sys.stdin:
    message = json.loads(line)
    method = message["method"]
    if method == "initialize":
        result = {"protocolVersion":message["params"]["protocolVersion"],"capabilities":{"tools":{}}, "serverInfo":{"name":"fixture","version":"1"}}
    elif method == "notifications/initialized":
        continue
    elif method == "tools/list":
        if "cursor" not in message["params"]:
            result = {"tools":[], "nextCursor":"next"}
        else:
            result = {"tools":[{"name":tool, "inputSchema":{"type":"object"}} for tool in tools]}
            for op, method in (("read", "list"), ("write", "publish")):
                if op == "write" and os.environ.get("LIST_ONLY"):
                    continue
                schema = {"method":{"enum":[method]}, "type":{"enum":["generic","embedded_html"]}}
                result["tools"].append({"name":"pull_request_artifact_" + op,"inputSchema":{"type":"object","properties":schema}})
    elif method == "tools/call":
        call = message["params"]
        if call["name"] == "pull_request_artifact_read":
            result = {"structuredContent":{"list":{"artifacts":json.loads(artifacts.read_text()) if artifacts.exists() else []}}}
        elif call["name"] == "pull_request_artifact_write":
            with artifacts.open("x") as stream:
                json.dump([{**call["arguments"], "number":1, "creator":{"login":"fixture-writer"}}],stream)
            result = {"structuredContent":{}}
        else:
            result = connection.exchange(call["name"],call["arguments"])
        if call["name"] in ("create_pull_request", "update_pull_request"):
            with state.with_suffix(".writes").open("a") as stream:
                print(call["name"],file=stream)
            state.write_text(json.dumps(list(forge.raw.values())))
            if os.environ.get("INTERRUPT"):
                sys.exit(0)
        if call["name"] == "list_pull_requests":
            result["padding"] = "x" * 100000
    print(json.dumps({"jsonrpc":"2.0", "id":message["id"],"result":result}), flush=True)
""")
        command = [sys.executable, "-B", str(server), str(Path(__file__).resolve().parent)]
        env = {"BSTACK_GITHUB_MCP_STDIO":json.dumps(command), "PATH":""}
        args = [sys.executable, "-B", pr.__file__, "publish", "--bundle", str(bundle),
                "--write", "--project", str(root), "--bridge-timeout", "4"]
        def publish(**extra):
            return subprocess.run(args, env={**env, **extra}, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=12)
        for list_only in ("", "1"):
            with self.subTest(list_only=list_only):
                probe = subprocess.run([*args[:3], "capabilities", "--repo", self.fake.repo, "--project", str(root), "--probe"],
                                       env={**env, "LIST_ONLY": list_only}, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=12)
                self.assertEqual(probe.returncode, 0, (probe.stdout, probe.stderr))
                entries = {row["operation"]: row for row in json.loads(probe.stdout)["value"]["operations"]}
                for operation in ("artifact", "artifact_read"):
                    expected = [] if operation == "artifact" and list_only else ["mcp"]
                    self.assertEqual([item["method"] for item in entries[operation]["candidates"]], expected)
                    if expected:
                        self.assertEqual(entries[operation]["probe"]["actor"], "fixture-writer")
        limited = publish(LIMITED="1")
        self.assertNotEqual(limited.returncode, 0)
        self.assertEqual(json.loads(limited.stdout)["error"]["code"], "unsupported_capability")
        self.assertFalse((root / "remote.writes").exists())
        interrupted = publish(INTERRUPT="1")
        self.assertNotEqual(interrupted.returncode, 0)
        self.assertEqual((root / "remote.writes").read_text().splitlines(), ["create_pull_request"])
        for _ in range(2):
            run = publish()
            self.assertEqual(run.returncode, 0, (run.stdout, run.stderr))
            self.assertEqual(json.loads(run.stdout)["value"]["status"], "ready")
        saved, = json.loads((root / "remote.json").read_text())
        artifact, = json.loads((root / "remote.artifacts").read_text())
        self.assertIn("data:image/png;base64,", artifact["body"])
        self.assertIn("/artifacts/1", saved["body"])
        self.assertIn((bundle / "body.fallback.md").read_text().splitlines()[0], saved["body"])
        self.assertFalse(saved["draft"])
        self.assertEqual((root / "remote.writes").read_text().splitlines(), ["create_pull_request", "update_pull_request", "update_pull_request"])

        (root / ".bstack/config.json").write_text("{}")
        self.fake.raw[99] = {**saved, "draft": True}
        def read(suffix, pages=False, global_path=False):
            if suffix == "user":
                return {"login": "fixture-writer"}
            if suffix.startswith("commits/"):
                return self.connection.identity
            return self.connection.read(suffix, pages)
        out = io.StringIO()
        with patch.dict("os.environ", {**env, "LIST_ONLY": "1"}, clear=True), contextlib.redirect_stdout(out), \
                patch.object(pr.CLITransport, "read", side_effect=read), patch.object(pr.GitHub, "run", self.fake.run):
            result = pr.main(["readiness", "ready", *args[4:], "--transport", "cli", "--route", "artifact_read=mcp"])
        self.assertEqual(result, 0, out.getvalue())
        self.assertFalse(self.fake.raw[99]["draft"])

    def test_automatic_promotion_requires_a_permitted_return_to_draft(self):
        gh = self.controller(transport="mcp")
        gh.routes = Routes.from_settings({"transport": "mcp", "github_write_methods": {"draft": []}})
        gh.planner = Planner(self.fixture.root, gh.host, gh.repo, gh.routes, automatic=False, mcp=True)
        result = pr.publish_bundle(self.fixture.bundle, True, gh)
        self.assertEqual(result["status"], "draft")
        self.assertIn("return to draft", " ".join(result["limitations"]))
        self.assertTrue(self.fake.raw[99]["draft"])
        self.assertEqual([ctx["operation"] for _, _, ctx in self.connection.calls if ctx["write"]], ["create"])

    @patch.dict("os.environ", {}, clear=True)
    @patch("shutil.which", return_value="/bin/gh")
    def test_automatic_inventory_recovers_missing_bodies_when_other_readers_are_blocked(self, _):
        from subprocess import CompletedProcess
        from test_pr import raw_pr
        gh = self.controller()
        self.fake.raw[7] = raw_pr(body="Details.")
        exchange = self.connection.exchange
        def intercept(tool, args, **context):
            if tool.endswith("list_pull_requests"):
                return {"structuredContent": [{k: v for k, v in self.fake.raw[7].items() if k != "body"}]}
            return exchange(tool, args, **context)
        self.connection.exchange = intercept
        with patch.object(gh, "run", return_value=CompletedProcess([], 1, "", "HTTP 403")):
            self.assertEqual([(pr["number"], pr["body"]) for pr in gh.pulls()], [(7, "Details.")])
        self.assertEqual([tool for tool, _, _ in self.connection.calls], ["mcp__github__pull_request_read"])

    @patch.dict("os.environ", {}, clear=True)
    @patch("shutil.which", return_value="/bin/gh")
    def test_incomplete_readbacks_switch_only_the_reader_after_create(self, _):
        from subprocess import CompletedProcess
        gh = self.controller(routes={"refs": "mcp", "create": "mcp", "ready": "mcp"})
        gh.planner.preferred.update(metadata="mcp", inventory="mcp")
        exchange = self.connection.exchange
        def intercept(tool, args, **context):
            if 99 in self.fake.raw:
                if tool.endswith("pull_request_read"):
                    return {"content": [None]}
                if tool.endswith("list_pull_requests"):
                    return {"structuredContent": [{k:v for k,v in self.fake.raw[99].items() if k != "body"}]}
            return exchange(tool, args, **context)
        self.connection.exchange = intercept
        def run(args, cwd=None, data=None):
            self.assertEqual(args[0], "api")
            value = self.connection.read(args[3].split("acme/tool/")[1], "--paginate" in args)
            return CompletedProcess(args, 0, json.dumps(value), "")
        gh.run = run
        self.assertEqual(pr.publish_bundle(self.fixture.bundle, True, gh)["status"], "ready")
        self.assertEqual([ctx["operation"] for _, _, ctx in self.connection.calls if ctx["write"]], ["create", "ready"])
        self.assertEqual(self.controller().choices("inventory")[0].name, "cli")
        self.assertEqual(self.controller().choices("metadata")[0].name, "cli")

    @patch.dict("os.environ", {}, clear=True)
    @patch("shutil.which", return_value="/bin/gh")
    def test_html_policy_denial_and_ambiguous_forbidden_stop_automatic_writes(self, _):
        from subprocess import CompletedProcess
        gh = self.controller(routes={"read": "mcp"})
        for detail in ("HTTP 403: Forbidden", "HTTP 403: integration not permitted\n<html><body>Blocked by policy</body></html>"):
            with self.subTest(detail=detail):
                def run(args, cwd=None, data=None):
                    if args[0] == "api":
                        value = {"login": "fixture-writer"} if args[3] == "user" else self.connection.identity
                        return CompletedProcess(args, 0, json.dumps(value), "")
                    return CompletedProcess(args, 1, "", detail)
                gh.run = run
                with self.assertRaises(pr.Error) as error:
                    pr.publish_bundle(self.fixture.bundle, True, gh)
                self.assertEqual(error.exception.code, "mutation_rejected")
                self.assertNotIn("Blocked by policy", json.dumps(error.exception.details))
                self.assertFalse(any(ctx["write"] for _, _, ctx in self.connection.calls))

    @patch.dict("os.environ", {"GH_TOKEN": "fixture"}, clear=True)
    @patch("shutil.which", return_value=None)
    def test_structured_denial_in_any_response_field_stops_writes(self, _):
        from forge import RESTTransport
        gh = self.controller(routes={"read": "mcp"})
        denial = {"message": "Resource not accessible by integration", "reason": "organization policy"}
        def request(client, method, path, data=None, global_path=False):
            if method == "GET":
                return 200, json.dumps({"login": "fixture-writer"} if path == "user" else self.connection.identity)
            self.assertEqual((method, path), ("POST", "pulls"))
            return 403, json.dumps(denial)
        with patch.object(RESTTransport, "request", request), self.assertRaises(pr.Error) as error:
            pr.publish_bundle(self.fixture.bundle, True, gh)
        self.assertEqual(error.exception.code, "mutation_rejected")
        self.assertFalse(any(ctx["write"] for _, _, ctx in self.connection.calls))

    @patch.dict("os.environ", {}, clear=True)
    @patch("shutil.which", return_value="/bin/gh")
    def test_reject_create_recovers_via_mcp_and_remembers_each_verified_operation(self, _):
        from subprocess import CompletedProcess
        gh = self.controller(routes={"read": "mcp"})
        calls = []
        def run(args, cwd=None, data=None):
            calls.append(args)
            if args[0] == "api":
                value = {"login": "fixture-writer"} if args[3] == "user" else self.connection.identity
                return CompletedProcess(args, 0, json.dumps(value), "")
            if args[1] == "create":
                return CompletedProcess(args, 1, "", "HTTP 403: integration not permitted")
            return self.fake.run(args, cwd)
        gh.run = run
        result = pr.publish_bundle(self.fixture.bundle, True, gh)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(len([a for a in calls if a[:2] == ["pr", "create"]]), 1)
        self.assertEqual(len([t for t, _, _ in self.connection.calls if t.endswith("create_pull_request")]), 1)
        self.assertEqual(self.controller().choices("create")[0].name, "mcp")
        self.assertEqual(self.controller().choices("ready")[0].name, "cli")
        self.assertEqual(self.controller().choices("metadata")[0].name, "mcp")

    @patch.dict("os.environ", {}, clear=True)
    @patch("shutil.which", return_value="/bin/gh")
    def test_unavailable_read_and_ambiguous_create_have_different_retry_rules(self, _):
        from subprocess import CompletedProcess
        gh = self.controller()
        def run(args, cwd=None, data=None):
            if args[:2] == ["pr", "create"]:
                return CompletedProcess(args, 1, "", "connection reset")
            if args[3] == "user" or "/commits/" in args[3]:
                return CompletedProcess(args, 0, json.dumps({"login": "fixture-writer", **self.connection.identity}), "")
            return CompletedProcess(args, 1, "", "HTTP 403")
        gh.run = run
        for _ in range(2):
            with self.assertRaises(pr.Error) as error:
                pr.publish_bundle(self.fixture.bundle, True, gh)
            self.assertEqual(error.exception.code, "uncertain_creation")
        self.assertEqual(self.controller().choices("inventory")[0].name, "mcp")
        self.assertFalse(any(ctx["write"] for _, _, ctx in self.connection.calls))

    @patch("shutil.which", return_value="/bin/gh")
    def test_artifacts_are_bound_to_bundle_and_recovered_by_readback(self, _):
        import bridge
        from test_pr_artifacts import PNG
        f = self.fixture
        (f.root / "proof.png").write_bytes(PNG)
        (f.root / "report.md").write_text("Checked the updated screen.")
        f.body_path.write_text("Updated view for the dashboard.\n\n<!-- bstack-visual:after -->\n")
        pr.write_json(f.root / "media.json", [{"id": "after", "alt": "New view", "file": "proof.png"}])
        folder = f.root / "with-images"
        pr.prepare_bundle(f.scan_path, f.review_path, "Updated view", f.body_path, folder,
                          f.root / "media.json", artifact_path=f.root / "report.md")
        records, calls = [], []
        exchange = self.connection.exchange
        def intercept(tool, args, **context):
            if tool.endswith("_artifact_read"):
                return {"structuredContent": {"list": {"artifacts": records}}}
            if not tool.endswith("_artifact_write"):
                return exchange(tool, args, **context)
            request = {**context, "bundle": bridge.bundle_identity(folder, context["body_file"]),
                       "tool": tool, "arguments": args, "body_file": "artifact.json"}
            self.assertTrue(bridge.valid_publication(request))
            for change in ({"pull_number": 100}, {"method": "delete"}, {"commit_oid": "other"}, {"body": "other"}):
                self.assertFalse(bridge.valid_publication({**request, "arguments": {**args, **change}}))
            calls.append(args["name"])
            records.append({**args, "number": len(calls), "creator": {"login": "fixture-writer"}})
            if len(records) == 1:
                raise KeyboardInterrupt
            return {"structuredContent": {}}
        self.connection.exchange = intercept
        from subprocess import CompletedProcess
        gh = self.controller(routes={"read": "mcp", "create": "mcp", "ready": "mcp", "body": "mcp"},
                             exclude_methods=["gh-rest", "gh-graphql", "rest", "graphql"])
        def run(args, cwd=None, data=None):
            if args[-1] == "--help":
                return CompletedProcess(args, 0, "--attach", "")
            self.assertEqual(args[0], "api")
            return CompletedProcess(args, 1, "", "HTTP 401: no credentials")
        gh.run = run
        gh.mcp_artifacts = "publish"
        with self.assertRaises(KeyboardInterrupt):
            pr.publish_bundle(folder, True, gh)
        self.assertTrue(self.fake.raw[99]["draft"])
        self.assertTrue(pr.read_json(folder / "publication.json")["artifactPending"])
        suffix = "\r\n[results]: https://example.org/results?source=build\r\n"
        inline = "[dashboard](https://example.org/dashboard)"
        linked = self.fake.raw[99]["body"].replace("dashboard", inline) + suffix
        def change_evidence(tool, args, **context):
            if tool.endswith("_artifact_read") and len(records) == 1:
                self.fake.raw[99]["body"] = linked
            response = intercept(tool, args, **context)
            if tool.endswith("_update_pull_request") and "body" in args:
                records[0]["commit_oid"] = "different"
            return response
        self.connection.exchange = change_evidence
        with self.assertRaises(pr.TransportError):
            pr.publish_bundle(folder, True, gh)
        self.assertTrue(self.fake.raw[99]["draft"])
        records[0]["commit_oid"] = "head-sha"
        self.connection.exchange = intercept
        result = pr.publish_bundle(folder, True, gh)
        self.assertEqual((result["status"], result["media"]), ("ready", "artifact"))
        body = self.fake.raw[99]["body"]
        self.assertTrue(body.endswith(suffix))
        self.assertIn(inline, body)
        self.assertNotIn("pending", body)
        self.assertIn("data:image/png;base64,", records[0]["body"])
        self.assertEqual(records[1]["body"], "Checked the updated screen.")
        for i in (1, 2):
            self.assertEqual(body.count(f"/pull/99/artifacts/{i}"), 1)
        self.assertTrue(pr.publish_bundle(folder, True, gh)["reused"])
        records[0]["commit_oid"] = "stale"
        with self.assertRaises(pr.TransportError):
            pr.publish_bundle(folder, True, gh)
        self.assertEqual(len(calls), 2)

    def test_resuming_a_draft_cannot_change_writer(self):
        folder = self.fixture.bundle
        def controller():
            return self.controller(transport="mcp", exclude_methods=["cli", "gh-rest", "gh-graphql", "rest", "graphql"])
        exchange = self.connection.exchange
        def interrupt(tool, args, **context):
            if context.get("operation") == "ready":
                raise KeyboardInterrupt
            return exchange(tool, args, **context)
        self.connection.exchange = interrupt
        with self.assertRaises(KeyboardInterrupt):
            pr.publish_bundle(folder, True, controller())
        def alternate(tool, args, **context):
            if tool.endswith("get_me"):
                return {"structuredContent": {"login": "other"}}
            return exchange(tool, args, **context)
        self.connection.exchange = alternate
        with self.assertRaises(pr.Error) as error:
            pr.publish_bundle(folder, True, controller())
        self.assertEqual(error.exception.code, "writer_identity_changed")
        self.assertTrue(self.fake.raw[99]["draft"])

    @patch.dict("os.environ", {}, clear=True)
    @patch("shutil.which", return_value="/bin/gh")
    def test_incomplete_inventory_uses_another_reader_before_learning(self, _):
        gh = self.controller()
        with patch.object(gh.reader, "read", return_value=[[{}]]):
            self.assertEqual(gh.pulls(), [])
        self.assertEqual(self.controller().choices("inventory")[0].name, "mcp")
        self.assertEqual([event["status"] for event in gh.planner.trace], ["unavailable", "verified"])

    @patch.dict("os.environ", {}, clear=True)
    @patch("shutil.which", return_value=None)
    def test_unavailable_preview_keeps_the_prepared_diagram(self, _):
        from test_pr_artifacts import PNG
        f = self.fixture
        (f.root / "figure.png").write_bytes(PNG)
        f.body_path.write_text("Updated view.\n\n<!-- bstack-visual:flow -->\n")
        diagram = "```mermaid\nflowchart LR\n A --> B\n```"
        pr.write_json(f.root / "media.json", [{"id": "flow", "alt": "Flow", "file": "figure.png", "fallback": diagram}])
        folder = f.root / "diagram"
        pr.prepare_bundle(f.scan_path, f.review_path, "Updated view", f.body_path, folder, f.root / "media.json")
        exchange = self.connection.exchange
        def unavailable(tool, args, **context):
            if tool.endswith("_artifact_read"):
                return {"isError": True, "content": [{"type": "text", "text": "HTTP 404"}]}
            return exchange(tool, args, **context)
        self.connection.exchange = unavailable
        gh = self.controller()
        gh.mcp_artifacts = "publish"
        result = pr.publish_bundle(folder, True, gh)
        self.assertEqual(result["status"], "ready")
        self.assertIn(diagram, self.fake.raw[99]["body"])
        self.assertEqual(result["media"], "fallback_attach_unavailable")

    @patch.dict("os.environ", {"GH_TOKEN": "fixture"}, clear=True)
    @patch("shutil.which", return_value=None)
    def test_rejected_artifact_switches_writer_only_after_empty_readback(self, _):
        from unittest.mock import MagicMock
        f = self.fixture
        (f.root / "notes.md").write_text("Verified the new flow.")
        folder = f.root / "report"
        pr.prepare_bundle(f.scan_path, f.review_path, "New flow", f.body_path, folder, artifact_path=f.root / "notes.md")
        gh = self.controller(routes={"read": "mcp", "create": "mcp", "ready": "mcp", "body": "mcp"})
        gh.planner.remember("artifact", Method("mcp"))
        gh.mcp_artifacts = "publish"
        exchange = self.connection.exchange
        records, calls = [], []
        def intercept(tool, args, **context):
            if tool.endswith("_artifact_read"):
                calls.append("check")
                return {"structuredContent": {"list": {"artifacts": records}}}
            if tool.endswith("_artifact_write"):
                calls.append("rejected")
                return {"isError": True, "structuredContent": {"status": 403, "message": "Resource not accessible by integration"}}
            return exchange(tool, args, **context)
        self.connection.exchange = intercept
        def request(req, timeout):
            response = MagicMock()
            response.__enter__.return_value = response
            response.status = 200
            if req.method == "PUT":
                calls.append("rest")
                records.append({**json.loads(req.data), "name": req.full_url.split("/")[-1],
                                "number": 2, "creator": {"login": "fixture-writer"}})
                data = records[0]
            else:
                data = {"login": "fixture-writer"} if req.full_url.endswith("/user") else self.connection.identity
            response.read.return_value = json.dumps(data).encode()
            return response
        with patch("forge.build_opener") as opener:
            opener.return_value.open.side_effect = request
            result = pr.publish_bundle(folder, True, gh)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(calls.count("rest"), 1)
        self.assertIn("check", calls[calls.index("rejected") + 1:calls.index("rest")])
        self.assertEqual(self.controller().choices("artifact")[0].name, "rest")

    @patch.dict("os.environ", {}, clear=True)
    @patch("shutil.which", return_value="/bin/gh")
    def test_capability_probe_moves_past_unauthenticated_cli_without_writing(self, _):
        from subprocess import CompletedProcess
        gh = self.controller(exclude_methods=["gh-rest", "gh-graphql"])
        with patch.object(gh, "run", return_value=CompletedProcess([], 1, "", "HTTP 401")):
            plan = gh.capabilities(probe=True)
        entry = next(item for item in plan["operations"] if item["operation"] == "create")
        self.assertEqual(entry["selected"]["method"], "mcp")
        self.assertEqual(entry["probe"]["actor"], "fixture-writer")
        self.assertEqual([tool for tool, _, _ in self.connection.calls], ["mcp__github__get_me"])
        self.assertFalse(gh.planner.trace)
        limited = self.controller(exclude_methods=["cli", "gh-rest", "gh-graphql"])
        limited.mcp_artifacts = "publish"
        methods = {entry["operation"]: entry["candidates"] for entry in limited.capabilities()["operations"]}
        self.assertFalse(methods["attach"])
        self.assertEqual(methods["artifact"][0]["method"], "mcp")
