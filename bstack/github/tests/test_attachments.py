import base64
import hashlib
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import subprocess
import threading
import unittest
from unittest import mock
from urllib.parse import parse_qs, urlsplit
from urllib.request import HTTPSHandler, build_opener

import test_pr as fixtures
from test_transports import MCPFixture
import attachments


pr = fixtures.pr
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aHnEAAAAASUVORK5CYII=")


class AttachmentTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.PRTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.fake = fixtures.FakeGitHub()
        self.connection = MCPFixture(self.fake)
        self.forge = pr.GitHub(self.fake.repo, transport="mcp", profile="codex", bridge=self.connection)
        self.fixture.prepare(gh=self.forge, draft=True)
        self.fixture.bundle = self.fixture.root / ".bstack" / "required-image"
        source = self.fixture.root / "screen shot.png"
        source.write_bytes(PNG)
        self.media_path = self.fixture.root / "media.json"
        pr.write_json(self.media_path, [{"id": "screen", "file": str(source), "alt": "A saved screen"}])
        self.fixture.body_path.write_text("A visible behavior change.\n\n<!-- bstack-visual:screen -->\n")
        self.prepare()

    def prepare(self):
        pr.prepare_bundle(self.fixture.scan_path, self.fixture.review_path, "Visible behavior", self.fixture.body_path,
                          self.fixture.bundle, self.media_path, draft=True)

    def native(self):
        records = []
        replies = []
        repository = {"id": 17, "full_name": "acme/tool", "html_url": "https://github.com/acme/tool",
                      "permissions": {"push": True}}

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.respond()

            def do_POST(self):
                self.respond()

            def respond(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                records.append({"method": self.command, "path": self.path, "headers": dict(self.headers), "body": body})
                if self.command == "GET":
                    status, value, headers = 200, repository, {}
                elif replies:
                    status, value, headers = replies.pop(0)
                else:
                    status, value, headers = 201, {"url": "https://github.com/user-attachments/assets/observed-" + str(len(records))}, {}
                data = json.dumps(value).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                for name, value in headers.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(data)

        try:
            server = HTTPServer(("127.0.0.1", 0), Handler)
        except PermissionError:
            self.skipTest("Local HTTP fixture needs permission to bind a loopback socket")
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()

        def close():
            server.shutdown()
            server.server_close()
            worker.join(timeout=5)

        self.addCleanup(close)

        class LocalHTTPS(HTTPSHandler):
            def https_open(self, request):
                return self.do_open(lambda host, **options: HTTPConnection("127.0.0.1", server.server_port, **options), request)

        self.enterContext(mock.patch.object(attachments, "build_opener", side_effect=lambda *handlers: build_opener(*handlers, LocalHTTPS())))
        self.enterContext(mock.patch.dict(os.environ, {"GH_TOKEN": "fixture-native-upload-token"}))
        return records, replies, repository

    def publish(self, method="native", **kwargs):
        with mock.patch("subprocess.run", side_effect=AssertionError("MCP and native upload must not run gh")):
            return pr.publish_bundle(self.fixture.bundle, True, self.forge, media_method=method, **kwargs)

    def assert_no_pr_writes(self):
        self.assertFalse(any(context.get("write") for _, _, context in self.connection.calls))

    def test_required_image_stops_before_publication_without_an_uploader(self):
        for method in ("auto", "fallback", "cli"):
            with self.subTest(method=method), self.assertRaises(pr.Error) as error:
                self.publish(method)
            self.assertEqual(error.exception.code, "attachment_capability_unavailable")
        for method in ("auto", "cli"):
            with self.subTest(route="cli", method=method), self.assertRaises(pr.Error) as error:
                pr.publish_bundle(self.fixture.bundle, True, self.fake, media_method=method)
            self.assertEqual(error.exception.code, "attachment_capability_unavailable")
            self.assertEqual(self.fake.calls, [])
        self.assert_no_pr_writes()
        self.assertNotIn("mermaid", (self.fixture.bundle / "body.media.md").read_text())

    def test_existing_required_image_uses_verified_binding_without_native_limits(self):
        source = self.fixture.root / "screen shot.png"
        source.write_bytes(PNG + b"x" * (10 * 1024 * 1024))
        self.fixture.bundle = self.fixture.root / ".bstack" / "large-image"
        self.prepare()
        bindings = self.fixture.root / "bindings.json"
        pr.write_json(bindings, [{"id": "screen", "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                                  "url": "https://github.com/user-attachments/assets/existing",
                                  "verification": "readback", "readback_file": str(source)}])
        self.assertEqual(self.publish("existing", media_bindings=bindings)["status"], "draft")
        self.assertIn("assets/existing", self.fake.raw[99]["body"])

    def test_native_upload_publishes_exact_image_via_mcp_and_reuses_receipt(self):
        records, _, _ = self.native()
        subprocess.run(["git", "init", "--quiet", str(self.fixture.root)], check=True)
        (self.fixture.root / ".gitignore").write_text(".bstack/\n")
        subprocess.run(["git", "-C", str(self.fixture.root), "add", ".gitignore"], check=True)
        before = subprocess.check_output(["git", "-C", str(self.fixture.root), "ls-files", "-z"])
        result = self.publish()
        self.assertEqual(result["status"], "draft")
        self.assertEqual(result["media"], "resolved")
        self.assertIn("not independently read back", result["limitations"][0])
        self.assertTrue(self.publish()["reused"])
        self.assertEqual([item["method"] for item in records], ["GET", "POST"])
        self.assertEqual(records[0]["path"], "/repos/acme/tool")
        upload = records[1]
        self.assertEqual(upload["body"], PNG)
        self.assertEqual(upload["headers"]["Host"], "uploads.github.com")
        self.assertEqual(upload["headers"]["Content-Type"], "application/octet-stream")
        self.assertEqual(upload["headers"]["Authorization"], "Bearer fixture-native-upload-token")
        self.assertEqual(parse_qs(urlsplit(upload["path"]).query),
                         {"name": ["screen.png"], "content_type": ["image/png"], "repository_id": ["17"]})
        body = self.fake.raw[99]["body"]
        self.assertIn("![A saved screen](https://github.com/user-attachments/assets/observed-2)", body)
        self.assertNotIn("pending", body)
        self.assertNotIn("assets/screen.png", body)
        self.assertEqual(before, subprocess.check_output(["git", "-C", str(self.fixture.root), "ls-files", "-z"]))
        self.assertNotIn(b".png", before)

    def test_rejected_second_upload_preserves_first_receipt_and_retries_only_rejected_asset(self):
        records, replies, _ = self.native()
        manifest = pr.read_json(self.media_path)
        manifest.append({**manifest[0], "id": "after"})
        pr.write_json(self.media_path, manifest)
        self.fixture.body_path.write_text(self.fixture.body_path.read_text() + "\n<!-- bstack-visual:after -->\n")
        self.fixture.bundle = self.fixture.root / ".bstack" / "two-images"
        self.prepare()
        replies.extend([(201, {"url": "https://github.com/user-attachments/assets/first"}, {}),
                        (403, {"message": "Upload rejected"}, {})])
        with self.assertRaises(pr.Error) as error:
            self.publish()
        self.assertEqual(error.exception.code, "upload_rejected")
        self.assert_no_pr_writes()
        state = pr.read_json(self.fixture.bundle / "publication.json")
        self.assertIsNone(state["assetPending"])
        self.assertEqual(state["assetError"]["disposition"], "rejected")
        self.assertEqual([item["id"] for item in state["assetReceipts"]], ["screen"])
        self.assertEqual(self.publish()["status"], "draft")
        uploads = [item for item in records if item["method"] == "POST"]
        self.assertEqual([parse_qs(urlsplit(item["path"]).query)["name"][0] for item in uploads],
                         ["screen.png", "after.png", "after.png"])
        self.assertIn("https://github.com/user-attachments/assets/first", self.fake.raw[99]["body"])

    def test_uncertain_upload_requires_binding_reconciliation_without_replay(self):
        records, replies, _ = self.native()
        replies.append((201, {"url": "https://unexpected.example/image.png"}, {}))
        for _ in range(2):
            with self.assertRaises(pr.Error) as error:
                self.publish()
            self.assertEqual(error.exception.code, "upload_uncertain")
        self.assertEqual(len([item for item in records if item["method"] == "POST"]), 1)
        self.assert_no_pr_writes()
        downloaded = self.fixture.root / "downloaded.png"
        downloaded.write_bytes(records[1]["body"])
        bindings = self.fixture.root / "bindings.json"
        pr.write_json(bindings, [{"id": "screen", "sha256": hashlib.sha256(PNG).hexdigest(),
                                  "url": "https://github.com/user-attachments/assets/reconciled",
                                  "verification": "readback", "readback_file": str(downloaded)}])
        self.assertEqual(self.publish(media_bindings=bindings)["status"], "draft")
        self.assertEqual(len([item for item in records if item["method"] == "POST"]), 1)

    def test_native_upload_rejects_redirects_without_following_or_replaying(self):
        records, replies, _ = self.native()
        replies.append((307, {"message": "Redirect"}, {"Location": "https://other.example/upload"}))
        with self.assertRaises(pr.Error) as error:
            self.publish()
        self.assertEqual(error.exception.code, "upload_uncertain")
        self.assertEqual([item["headers"]["Host"] for item in records], ["api.github.com", "uploads.github.com"])
        self.assert_no_pr_writes()

    def test_all_files_and_upload_repository_are_checked_before_post(self):
        records, _, repository = self.native()
        repository["full_name"] = "acme/other"
        with self.assertRaises(pr.Error) as error:
            self.publish()
        self.assertEqual(error.exception.code, "upload_target_mismatch")
        self.assertEqual([item["method"] for item in records], ["GET"])
        repository["full_name"] = "acme/tool"
        bundle, _, _ = pr.load_bundle(self.fixture.bundle)
        asset = pr.read_json(self.fixture.bundle / "media.json")[0]
        (self.fixture.bundle / asset["file"]).write_bytes(PNG + b"changed")
        with self.assertRaises(attachments.AttachmentError) as error:
            attachments.NativeUploader(self.fixture.bundle, bundle, [asset])
        self.assertEqual(error.exception.code, "invalid_media")
        self.assertEqual(len(records), 1)
        self.assert_no_pr_writes()

    def test_native_prerequisites_fail_without_network_or_pr_writes(self):
        with mock.patch.dict(os.environ, {}, clear=True), self.assertRaises(pr.Error) as error:
            self.publish()
        self.assertEqual(error.exception.code, "credentials_unavailable")
        bundle, _, _ = pr.load_bundle(self.fixture.bundle)
        with self.assertRaises(attachments.AttachmentError) as error:
            attachments.NativeUploader(self.fixture.bundle, {**bundle, "host": "git.example"}, [])
        self.assertEqual(error.exception.code, "unsupported_capability")
        self.assert_no_pr_writes()

    def test_invalid_image_size_type_or_hash_stops_before_network(self):
        bundle, _, _ = pr.load_bundle(self.fixture.bundle)
        path = self.fixture.bundle / "assets" / "invalid.png"
        for content, filename, expected in ((b"", "invalid.png", "invalid_media"),
                                             (b"x" * (10 * 1024 * 1024 + 1), "invalid.png", "invalid_media"),
                                             (b"source", "invalid.py", "invalid_media")):
            with self.subTest(filename=filename, size=len(content)):
                path = path.with_name(filename)
                path.write_bytes(content)
                asset = {"id": "invalid", "file": "assets/" + filename}
                prepared = {**bundle, "files": {**bundle["files"], asset["file"]: hashlib.sha256(content).hexdigest()}}
                with mock.patch.dict(os.environ, {"GH_TOKEN": "fixture-native-upload-token"}), mock.patch.object(
                        attachments, "build_opener", side_effect=AssertionError("Invalid images must fail before network")):
                    with self.assertRaises(attachments.AttachmentError) as error:
                        attachments.NativeUploader(self.fixture.bundle, prepared, [asset])
                self.assertEqual(error.exception.code, expected)


if __name__ == "__main__":
    unittest.main()
