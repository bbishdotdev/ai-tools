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


if __name__ == "__main__":
    unittest.main()
