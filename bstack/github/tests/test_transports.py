import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock
from urllib.parse import urlparse

import test_pr as fixtures

FILE, FakeGitHub, pr, raw_pr = fixtures.FILE, fixtures.FakeGitHub, fixtures.pr, fixtures.raw_pr


class MCPFixture:
    def __init__(self, forge):
        self.forge = forge
        self.calls = []
        self.reject = None

    def exchange(self, tool, arguments, **context):
        self.calls.append((tool, arguments, context))
        if self.reject and context.get("write"):
            return {"isError": True, "content": [{"type": "text", "text": self.reject}]}
        if tool.endswith("github_fetch"):
            path = urlparse(arguments["url"]).path.split("/acme/tool/", 1)[1]
            if path.startswith("git/ref/heads/"):
                ref = path.rsplit("/", 1)[1]
                value = {"ref": "refs/heads/" + ref, "object": {"sha": "base-sha" if ref == "main" else "head-sha"}}
            elif path == "pulls":
                value = [copy.deepcopy(value) for value in self.forge.raw.values() if value["state"] == "open"]
            elif path.startswith("compare/"):
                value = {"total_commits": 1, "commits": [{"sha": "head-sha"}], "files": [FILE]}
            elif path.endswith("/files"):
                value = [FILE]
            else:
                value = copy.deepcopy(self.forge.raw[int(path.split("/")[1])])
            return {"structuredContent": {"content": json.dumps(value)}}
        if tool.endswith("github_create_pull_request"):
            item = raw_pr(99, arguments["head"], arguments["body"])
            item.update(title=arguments["title"], draft=arguments["draft"])
            item["head"]["sha"] = "head-sha"
            self.forge.raw[99] = item
        elif tool.endswith("github_update_pull_request"):
            self.forge.raw[arguments["pr_number"]]["body"] = arguments["body"]
        elif tool.endswith("github_mark_pull_request_ready_for_review"):
            self.forge.raw[arguments["pr_number"]]["draft"] = False
        elif tool.endswith("github_convert_pull_request_to_draft"):
            self.forge.raw[arguments["pr_number"]]["draft"] = True
        else:
            raise AssertionError(tool)
        return {"structuredContent": {"url": "https://github.com/acme/tool/pull/99", "number": 99}}


class TransportTests(unittest.TestCase):
    def test_mcp_only_scan_publish_and_refresh_without_gh(self):
        fixture = fixtures.PRTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        fake = FakeGitHub([raw_pr()])
        bridge = MCPFixture(fake)
        forge = pr.GitHub(fake.repo, transport="mcp", profile="codex", bridge=bridge)
        with mock.patch("subprocess.run", side_effect=AssertionError("MCP must not call gh")):
            fixture.prepare(gh=forge, draft=True)
            result = pr.publish_bundle(fixture.bundle, True, forge)
            self.assertEqual(result["status"], "draft")
            old = fixture.bundle
            fixture.bundle = fixture.root / "second"
            fixture.scan_path = fixture.root / "second-scan.json"
            fixture.body_path.write_text("Replace the prepared description.\n")
            fixture.prepare(gh=forge, draft=True)
            result = pr.refresh_bundle(fixture.bundle, old, True, forge)
        self.assertEqual(result["status"], "draft")
        self.assertEqual(fake.raw[99]["body"], (fixture.bundle / "body.fallback.md").read_text())
        writes = [call for call in bridge.calls if call[2].get("write")]
        self.assertEqual(len(writes), 2)
        self.assertTrue(writes[0][1]["draft"])
        self.assertEqual(set(writes[1][1]), {"repository_full_name", "pr_number", "body"})

    def test_mcp_denial_stops_and_survives_a_selected_transport_change(self):
        fixture = fixtures.PRTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        fake, _ = fixture.prepare(draft=True)
        bridge = MCPFixture(fake)
        bridge.reject = "HTTP 403: Write rejected"
        forge = pr.GitHub(fake.repo, transport="mcp", profile="codex", bridge=bridge)
        with self.assertRaises(pr.Error) as caught:
            pr.publish_bundle(fixture.bundle, True, forge)
        self.assertEqual(caught.exception.code, "mutation_rejected")
        self.assertEqual(len([call for call in bridge.calls if call[2].get("write")]), 1)
        self.assertIsNone(pr.read_json(fixture.bundle / "publication.json")["lastMutation"]["exitCode"])
        self.assertEqual(pr.publish_bundle(fixture.bundle, True, fake)["status"], "draft")

    def test_official_mcp_reports_missing_compare_without_falling_back(self):
        calls = []
        class Official:
            def exchange(self, tool, arguments, **context):
                calls.append((tool, arguments))
                if tool.endswith("list_branches"):
                    value = [{"name": "main", "commit": {"sha": "base-sha"}},
                             {"name": "feature", "commit": {"sha": "head-sha"}}]
                elif tool.endswith("list_pull_requests"):
                    value = []
                else:
                    raise AssertionError(tool)
                return {"content": [{"type": "text", "text": json.dumps(value)}]}
        with tempfile.TemporaryDirectory() as directory, mock.patch("subprocess.run", side_effect=AssertionError("Unexpected gh")):
            result = pr.scan_repository(pr.GitHub("acme/tool", "forge.example", transport="mcp", bridge=Official()),
                                        "main", "feature", Path(directory) / "scan.json")
        self.assertFalse(result["coverage"]["complete"])
        self.assertIn("compare", " ".join(result["coverage"]["issues"]).lower())
        self.assertTrue(all(tool.startswith("mcp__github__") for tool, _ in calls))

    def test_existing_asset_binding_preserves_exact_body_and_needs_no_cli_upload(self):
        fixture = fixtures.PRTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        fake, _ = fixture.prepare(draft=True, media=True)
        bundle, _, _ = pr.load_bundle(fixture.bundle)
        media = pr.read_json(fixture.bundle / "media.json")[0]
        bindings = fixture.root / "bindings.json"
        pr.write_json(bindings, [{"id": media["id"], "sha256": bundle["files"][media["file"]],
                                  "url": "https://github.com/user-attachments/assets/prepared-image",
                                  "verification": "host-receipt", "receipt": "observed-upload"}])
        result = pr.publish_bundle(fixture.bundle, True, fake, media_method="existing", media_bindings=bindings)
        self.assertEqual(result["media"], "resolved")
        self.assertFalse(any("--attach" in args for args, _ in fake.calls))
        expected = (fixture.bundle / "body.media.md").read_text().replace("](" + media["file"] + ")", "](https://github.com/user-attachments/assets/prepared-image)")
        self.assertEqual(fake.raw[99]["body"], expected)
        fake.raw[99]["body"] = expected.replace("prepared-image", "different-image")
        with self.assertRaises(pr.Error):
            pr.publish_bundle(fixture.bundle, True, fake, media_method="existing", media_bindings=bindings)

    def test_rest_scan_create_and_refresh_without_cli_credentials_or_readiness(self):
        fixture = fixtures.PRTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        fake = FakeGitHub([raw_pr()])
        calls = []
        class Response:
            def __init__(self, value, status=200):
                self.value, self.status = json.dumps(value).encode(), status
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return None
            def read(self, size):
                return self.value[:size]
        class HTTP:
            def open(self, request, timeout):
                calls.append(request)
                suffix = urlparse(request.full_url).path.split("/acme/tool/", 1)[1]
                if request.method == "GET":
                    envelope = MCPFixture(fake).exchange("github_fetch", {"url": request.full_url})
                    return Response(json.loads(envelope["structuredContent"]["content"]))
                data = json.loads(request.data)
                if request.method == "POST":
                    fake.raw[99] = raw_pr(99, data["head"], data["body"])
                    fake.raw[99].update(title=data["title"], draft=data["draft"])
                    fake.raw[99]["head"]["sha"] = "head-sha"
                else:
                    fake.raw[int(suffix.split("/")[1])]["body"] = data["body"]
                return Response(fake.raw[99], 201 if request.method == "POST" else 200)
        forge = pr.GitHub(fake.repo, transport="rest")
        with mock.patch.dict("os.environ", {"GH_TOKEN": "fixture-token"}), mock.patch("forge.build_opener", return_value=HTTP()), mock.patch("subprocess.run", side_effect=AssertionError("REST must not invoke gh")):
            fixture.prepare(gh=forge)
            result = pr.publish_bundle(fixture.bundle, True, forge)
            self.assertEqual(result["status"], "draft")
            self.assertIn("readiness", result["limitations"][0])
            previous = fixture.bundle
            fixture.bundle = fixture.root / "rest-second"
            fixture.scan_path = fixture.root / "rest-second-scan.json"
            fixture.prepare(gh=forge, draft=True)
            self.assertEqual(pr.refresh_bundle(fixture.bundle, previous, True, forge)["status"], "draft")
        writes = [call for call in calls if call.method != "GET"]
        self.assertEqual([call.method for call in writes], ["POST", "PATCH"])
        self.assertEqual(writes[0].get_header("Authorization"), "Bearer fixture-token")
        self.assertEqual(json.loads(writes[1].data), {"body": (fixture.bundle / "body.fallback.md").read_text()})

    def test_unknown_create_is_never_repeated_through_another_route(self):
        fixture = fixtures.PRTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        fake, _ = fixture.prepare(draft=True)
        bridge = MCPFixture(fake)
        bridge.reject = "Connection closed without a response"
        forge = pr.GitHub(fake.repo, transport="mcp", profile="codex", bridge=bridge)
        for selected in (forge, fake):
            with self.assertRaises(pr.Error) as caught:
                pr.publish_bundle(fixture.bundle, True, selected)
            self.assertEqual(caught.exception.code, "uncertain_creation")
        self.assertEqual(len([call for call in bridge.calls if call[2].get("write")]), 1)
        self.assertFalse(any(args[:2] == ["pr", "create"] for args, _ in fake.calls))

    def test_host_upload_resolves_before_create_and_never_repeats_uncertain_upload(self):
        fixture = fixtures.PRTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        fake, _ = fixture.prepare(media=True, draft=True)
        calls = []
        class Host:
            def exchange(self, tool, arguments, **context):
                calls.append(arguments)
                self.assertion = "No publication write before asset upload"
                if len(calls) == 1:
                    raise pr.BridgeError("Host disconnected")
                raise AssertionError("Uncertain asset must not upload again")
        for _ in range(2):
            with self.assertRaises(pr.Error) as caught:
                pr.publish_bundle(fixture.bundle, True, fake, media_method="host", bridge=Host())
            self.assertEqual(caught.exception.code, "upload_uncertain")
        self.assertFalse(any(args[0] == "pr" for args, _ in fake.calls))
        bundle, _, state = pr.load_bundle(fixture.bundle)
        self.assertEqual(state["assetPending"], "flow")
        bindings = fixture.root / "host-receipts.json"
        pr.write_json(bindings, [{"id": "flow", "sha256": bundle["files"]["assets/flow.svg"],
                                  "url": "https://github.com/user-attachments/assets/confirmed",
                                  "verification": "readback", "readback_file": str(fixture.bundle / "assets/flow.svg")}])
        result = pr.publish_bundle(fixture.bundle, True, fake, media_method="host", media_bindings=bindings)
        self.assertEqual(result["media"], "resolved")
        self.assertEqual(len(calls), 1)
        self.assertFalse(any("--attach" in args for args, _ in fake.calls))

    def test_asset_hash_and_destination_are_checked_before_any_write(self):
        fixture = fixtures.PRTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        fake, _ = fixture.prepare(media=True, draft=True)
        bundle, _, _ = pr.load_bundle(fixture.bundle)
        bindings = fixture.root / "invalid-bindings.json"
        item = {"id": "flow", "sha256": "wrong", "url": "https://assets.example/image.svg",
                "verification": "host-receipt", "receipt": "host upload"}
        for value in (item, {**item, "sha256": bundle["files"]["assets/flow.svg"]}):
            pr.write_json(bindings, [value])
            with self.assertRaises(pr.Error) as caught:
                pr.publish_bundle(fixture.bundle, True, fake, media_method="existing", media_bindings=bindings)
            self.assertEqual(caught.exception.code, "invalid_media")
        self.assertFalse(any(args[0] == "pr" for args, _ in fake.calls))
        result = pr.publish_bundle(fixture.bundle, True, fake, media_method="existing", media_bindings=bindings, media_hosts=["assets.example"])
        self.assertEqual(result["status"], "draft")
        self.assertIn("https://assets.example/image.svg", fake.raw[99]["body"])


if __name__ == "__main__":
    unittest.main()
