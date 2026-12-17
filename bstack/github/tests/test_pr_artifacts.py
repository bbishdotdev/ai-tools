import base64
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from subprocess import CompletedProcess

from test_pr import pr
from pr_artifacts import ArtifactClient, report

HEAD = "d" * 40
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")


def remote(doc, **changes):
    return {**doc, "creator": {"login": "author"}, "number": 8, **changes}


class Artifacts(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "assets").mkdir()
        self.image = self.root / "assets/screen.png"
        self.image.write_bytes(PNG)
        media = [{"file": "assets/screen.png", "alt": 'After"><script>alert()'}]
        (self.root / "media.json").write_text(json.dumps(media))
        self.bundle = {"marker": "<!-- bstack-pr:abc -->", "title": "</title><script>",
                       "files": {p.relative_to(self.root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                                 for p in self.root.rglob("*") if p.is_file()}}
        self.visual = report(self.root, self.bundle, HEAD)
        self.markdown = report(self.root, self.bundle, HEAD, markdown="## Steps\n\nRun the test.\n")

    def test_visual_report_embeds_verified_raster_bytes_and_escapes_labels(self):
        self.assertEqual(self.visual, report(self.root, self.bundle, HEAD))
        self.assertNotIn("<script>", self.visual["body"])
        self.assertIn("data:image/png;base64," + base64.b64encode(PNG).decode(), self.visual["body"])
        self.assertNotEqual(self.visual["name"], self.markdown["name"])
        self.image.write_bytes(b"<svg/>")
        with self.assertRaisesRegex(pr.TransportError, "changed"):
            report(self.root, self.bundle, HEAD)
        self.bundle["files"]["assets/screen.png"] = hashlib.sha256(self.image.read_bytes()).hexdigest()
        with self.assertRaisesRegex(pr.TransportError, "PNG"):
            report(self.root, self.bundle, HEAD)

    def test_rest_lost_response_reconciles_without_a_second_put(self):
        calls = []
        authorized = []
        def runner(args, data):
            calls.append(args)
            if data is not None:
                self.assertEqual(authorized[0]["data"], json.loads(data))
                self.assertEqual(authorized[0]["path"], "repos/o/r/pulls/9/artifacts/" + self.visual["name"])
                self.assertEqual(authorized[0]["method"], "PUT")
                return CompletedProcess(args, 1, "", "connection reset")
            self.assertIn("commit_oid=all", args[3])
            return CompletedProcess(args, 0, json.dumps([remote(self.visual)]) if len(calls) > 1 else "[]", "")
        client = ArtifactClient(pr.RESTTransport("o/r", "github.com", runner), 9)
        self.assertIsNone(client.find(self.visual, "author"))
        self.assertFalse(client.publish(self.visual, self.root, authorized.append).ok)
        receipt = client.find(self.visual, "author")
        self.assertEqual(receipt["url"], "https://github.com/o/r/pull/9/artifacts/8")
        self.assertEqual(receipt["sha256"], hashlib.sha256(self.visual["body"].encode()).hexdigest())
        self.assertEqual(len(authorized), 1)

    def test_collisions_and_partial_receipts_stop_publication(self):
        client = ArtifactClient(pr.RESTTransport("o/r", "github.com"), 9)
        for changes in ({"creator": {"login": "other"}}, {"updated_by_actor": {"login": "other"}},
                        {"commit_oid": "a" * 40}, {"type": "generic"}, {"body": "truncated"}, {"number": 0}):
            with self.subTest(changes=changes), patch.object(client.client, "read", return_value=[[remote(self.visual, **changes)]]):
                with self.assertRaises(pr.TransportError):
                    client.find(self.visual, "author")

    def test_official_mcp_text_and_html_use_different_capabilities(self):
        bridge = Mock()
        transport = pr.MCPTransport("o/r", "github.com", "github", "service", bridge)
        for mode, doc in (("upsert", self.markdown), ("publish", self.visual)):
            client = ArtifactClient(transport, 9, mcp_mode=mode)
            self.assertEqual(client.supports("embedded_html"), mode == "publish")
            record = remote(doc)
            if mode == "upsert":
                record.pop("type")
                with self.assertRaises(pr.TransportError):
                    client.publish(self.visual, self.root, self.fail)
            bridge.exchange.side_effect = [
                {"structuredContent": {"artifact": record}},
                {"structuredContent": {"list": {"page": 1, "artifacts": [], "next_page": 2}}},
                {"structuredContent": {"list": {"page": 2, "artifacts": [record]}}},
            ]
            authorized = []
            self.assertTrue(client.publish(doc, self.root, authorized.append).ok)
            args, context = bridge.exchange.call_args
            self.assertEqual(args, ("mcp__service__pull_request_artifact_write", authorized[0]["arguments"]))
            self.assertEqual(args[1]["method"], mode)
            self.assertEqual(args[1].get("type"), record.get("type"))
            self.assertEqual(context["body_file"], self.root / "artifact.json")
            self.assertEqual(context["operation"], "artifact")
            self.assertTrue(context["write"])
            self.assertEqual(client.find(doc, "author")["number"], 8)
            self.assertEqual(bridge.exchange.call_args.args[1]["page"], 2)

    def test_extension_stdin_and_commit_bound_review_data(self):
        owner = Mock(host="git.example.com", repo="o/r")
        client = ArtifactClient(pr.CLITransport(owner), 9)
        owner.run.return_value = CompletedProcess([], 1, "", "")
        self.assertFalse(client.supports("generic"))
        values = [remote(self.visual), remote(self.markdown, number=9, body="a" * 2500),
                  remote(self.markdown, commit_oid=None), remote(self.markdown, commit_oid="e" * 40)]
        for item in values:
            item["commitOid"] = item.pop("commit_oid")
        owner.run.side_effect = [
            CompletedProcess([], 0, "--commit --type --name --body-file", ""),
            CompletedProcess([], 0, "created", ""),
            CompletedProcess([], 0, json.dumps(values), ""),
        ]
        requests = []
        client.publish(self.visual, self.root, requests.append)
        command = owner.run.call_args.args[0]
        self.assertEqual(command[:3], ["pr-artifact", "publish", "https://git.example.com/o/r/pull/9"])
        self.assertEqual(requests[0]["body"], owner.run.call_args.kwargs["data"])
        html, markdown = client.evidence(HEAD)
        self.assertNotIn("text", html)
        self.assertNotIn("data:image/", json.dumps(html))
        self.assertEqual(len(markdown["text"]), 2000)
        self.assertIn(HEAD, owner.run.call_args.args[0])
