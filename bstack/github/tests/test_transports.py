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
        if tool.endswith("get_user_login"):
            return {"structuredContent": {"login": "fixture-writer"}}
        if tool.endswith("github_fetch"):
            path = urlparse(arguments["url"]).path.split("/acme/tool/", 1)[1]
            if path.startswith("git/ref/heads/"):
                ref = path.rsplit("/", 1)[1]
                value = {"ref": "refs/heads/" + ref, "object": {"sha": "base-sha" if ref == "main" else "head-sha"}}
            elif path.startswith("commits/"):
                value = {"sha": path.split("/", 1)[1], "html_url": "https://github.com/acme/tool/commit/" + path.split("/", 1)[1]}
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


class OfficialConnection:
    def __init__(self, fake):
        self.fake = fake
        self.calls = []
        self.identity = {"sha": "head-sha", "html_url": f"https://{fake.host}/{fake.repo}/commit/head-sha"}
        self.failure = None

    def read(self, suffix, pages=False):
        path = urlparse(suffix).path
        if path.startswith("git/ref/heads/"):
            branch = path.rsplit("/", 1)[1]
            return {"ref": "refs/heads/" + branch, "object": {"sha": "base-sha" if branch == "main" else "head-sha"}}
        if path == "pulls":
            values = list(self.fake.raw.values())
            return [values] if pages else values
        return copy.deepcopy(self.fake.raw[int(path.split("/")[1])])

    def exchange(self, tool, arguments, **context):
        self.calls.append((tool, arguments, context))
        if tool.endswith("get_me"):
            value = {"login": "fixture-writer"}
        elif tool.endswith("get_commit"):
            if self.failure:
                return {"isError": True, "content": [{"type": "text", "text": self.failure}]}
            value = self.identity
        elif tool.endswith("list_branches"):
            value = [{"name": "main", "sha": "base-sha", "protected": True},
                     {"name": "feature", "sha": "head-sha", "protected": False}]
        elif tool.endswith("list_pull_requests"):
            value = list(self.fake.raw.values())
        elif tool.endswith("pull_request_read"):
            value = self.fake.raw[arguments["pullNumber"]]
        elif tool.endswith("create_pull_request"):
            value = raw_pr(99, arguments["head"], arguments["body"])
            value.update(title=arguments["title"], draft=True, html_url=f"https://{self.fake.host}/{self.fake.repo}/pull/99")
            value["head"]["sha"] = "head-sha"
            self.fake.raw[99] = value
        elif tool.endswith("update_pull_request"):
            value = self.fake.raw[arguments["pullNumber"]]
            value.update({key: arguments[key] for key in ("body", "draft") if key in arguments})
        else:
            raise AssertionError(tool)
        return {"content": [{"type": "text", "text": json.dumps(value)}]}


class TransportTests(unittest.TestCase):
    def required_image(self, size=0):
        fixture = fixtures.PRTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        fake = FakeGitHub()
        connection = MCPFixture(fake)
        forge = pr.GitHub(fake.repo, transport="mcp", profile="codex", bridge=connection)
        fixture.prepare(gh=forge, draft=True)
        source = fixture.root / "screen shot.svg"
        source.write_text('<svg xmlns="http://www.w3.org/2000/svg"/>' + " " * size)
        media = fixture.root / "required-media.json"
        pr.write_json(media, [{"id": "screen", "file": str(source), "alt": "A saved screen"}])
        fixture.body_path.write_text("A visible behavior change.\n\n<!-- bstack-visual:screen -->\n")
        fixture.bundle = fixture.root / ".bstack" / "required-image"
        pr.prepare_bundle(fixture.scan_path, fixture.review_path, "Visible behavior", fixture.body_path,
                          fixture.bundle, media, draft=True)
        return fixture, fake, connection, forge

    def test_required_image_stops_before_publication_without_an_uploader(self):
        fixture, fake, connection, forge = self.required_image()
        forge = pr.GitHub(fake.repo, transport="mcp", profile="codex", bridge=connection, exclude_methods=["cli", "gh-rest", "gh-graphql"])
        fake.supports_attach = False
        with mock.patch("subprocess.run", side_effect=AssertionError("MCP must not run gh")):
            for method in ("auto", "fallback", "cli"):
                with self.subTest(method=method), self.assertRaises(pr.Error) as error:
                    pr.publish_bundle(fixture.bundle, True, forge, media_method=method)
                self.assertEqual(error.exception.code, "attachment_capability_unavailable")
        for method in ("auto", "cli"):
            with self.subTest(route="cli", method=method), self.assertRaises(pr.Error) as error:
                pr.publish_bundle(fixture.bundle, True, fake, media_method=method)
            self.assertEqual(error.exception.code, "attachment_capability_unavailable")
            self.assertEqual(fake.calls, [])
        self.assertFalse(any(context.get("write") for _, _, context in connection.calls))
        self.assertNotIn("mermaid", (fixture.bundle / "body.media.md").read_text())

    def test_unembeddable_required_image_reports_the_local_file_before_create(self):
        fixture, fake, connection, forge = self.required_image()
        forge = pr.GitHub(fake.repo, transport="mcp", bridge=OfficialConnection(fake), exclude_methods=["cli"])
        forge.mcp_artifacts = "publish"
        for method in ("artifact", "auto"):
            with self.subTest(method=method), self.assertRaises(pr.Error) as error:
                pr.publish_bundle(fixture.bundle, True, forge, media_method=method)
            self.assertEqual(error.exception.details["localEvidence"], [str(fixture.bundle / "assets/screen.svg")])
            self.assertIn("PNG", str(error.exception))
        self.assertFalse(fake.raw)

    def test_pinned_writes_offer_local_evidence_without_an_upload(self):
        from routes import Routes, project_settings
        fixture, fake, connection, forge = self.required_image()
        (fixture.root / ".bstack/config.json").write_text('{"github_writes":"mcp"}')
        forge.routes = Routes.from_settings(project_settings(fixture.root, {}, {"transport":"mcp", "mcp_profile":"codex"}))
        with mock.patch("subprocess.run", side_effect=AssertionError("Forbidden CLI")):
            for method in ("auto", "host"):
                with self.subTest(method=method), self.assertRaises(pr.Error) as error:
                    pr.publish_bundle(fixture.bundle, True, forge, media_method=method, bridge=connection)
                self.assertEqual(error.exception.code, "attachment_capability_unavailable")
                self.assertEqual(error.exception.details["localEvidence"], [str(fixture.bundle / "assets/screen.svg")])
        self.assertFalse(any(ctx["write"] for _, _, ctx in connection.calls))
        self.assertFalse(fake.raw)

    def test_host_upload_obeys_attachment_policy_independently_of_reaction_limits(self):
        from routes import Routes
        fixture, fake, _, forge = self.required_image()
        host = mock.Mock()
        bundle, _, _ = pr.load_bundle(fixture.bundle)
        host.exchange.return_value = {
            "id": "screen", "sha256": bundle["files"]["assets/screen.svg"],
            "url": "https://github.com/user-attachments/assets/screen",
            "verification": "readback", "readback_file": str(fixture.root / "screen shot.svg")}
        settings = {"transport": "mcp", "mcp_profile": "codex", "github_write_methods": {"attach": []}}
        forge.routes = Routes.from_settings(settings)
        with self.assertRaises(pr.Error) as error:
            pr.publish_bundle(fixture.bundle, True, forge, media_method="host", bridge=host)
        self.assertEqual(error.exception.code, "attachment_capability_unavailable")
        host.exchange.assert_not_called()
        self.assertFalse(fake.raw)
        forge.routes = Routes.from_settings({**settings, "github_write_methods": {"reaction": ["mcp"]}})
        pr.publish_bundle(fixture.bundle, True, forge, media_method="host", bridge=host)
        host.exchange.assert_called_once()
        self.assertIn(host.exchange.return_value["url"], fake.raw[99]["body"])

    def test_resuming_verified_media_preserves_the_original_binding_across_policy_changes(self):
        from routes import Planner, Routes
        fixture, fake, connection, forge = self.required_image()
        bundle, _, _ = pr.load_bundle(fixture.bundle)
        bindings = fixture.root / "bindings.json"
        record = {"id": "screen", "sha256": bundle["files"]["assets/screen.svg"],
                  "url": "https://github.com/user-attachments/assets/verified",
                  "verification": "readback", "readback_file": str(fixture.root / "screen shot.svg")}
        pr.write_json(bindings, [record])
        pr.publish_bundle(fixture.bundle, True, forge, media_method="existing", media_bindings=bindings)
        saved = pr.read_json(fixture.bundle / "publication.json")
        host = mock.Mock()
        host.exchange.return_value = record
        for mode in ("off", "mcp", "auto"):
            with self.subTest(mode=mode):
                forge.routes = Routes.from_settings({"github_writes": mode, "transport": "mcp", "mcp_profile": "codex"})
                forge.planner = Planner(fixture.root, forge.host, forge.repo, forge.routes, mcp=True)
                result = pr.publish_bundle(fixture.bundle, True, forge, media_method="host", bridge=host)
                self.assertTrue(result["reused"])
                host.exchange.assert_not_called()
                self.assertEqual(pr.read_json(fixture.bundle / "publication.json"), saved)
        self.assertEqual(sum(ctx["write"] for _, _, ctx in connection.calls), 1)
        self.assertIn(record["url"], fake.raw[99]["body"])

    def test_required_image_delivery_accepts_verified_large_host_assets(self):
        for method in ("host", "existing"):
            with self.subTest(method=method):
                fixture, fake, _, forge = self.required_image(10 * 1024 * 1024)
                bundle, _, _ = pr.load_bundle(fixture.bundle)
                record = {"id": "screen", "sha256": bundle["files"]["assets/screen.svg"],
                          "url": "https://github.com/user-attachments/assets/verified",
                          "verification": "readback", "readback_file": str(fixture.root / "screen shot.svg")}
                bindings = fixture.root / "bindings.json"
                pr.write_json(bindings, [record])
                calls = []
                class Host:
                    def exchange(self, tool, arguments, **context):
                        if fake.raw:
                            raise AssertionError("No PR write before required image upload")
                        calls.append((tool, arguments))
                        return record
                with mock.patch("subprocess.run", side_effect=AssertionError("Host and MCP must not run gh")):
                    result = pr.publish_bundle(fixture.bundle, True, forge, media_method=method,
                                               bridge=Host(), media_bindings=bindings if method == "existing" else None)
                    self.assertEqual(result["status"], "draft")
                    self.assertTrue(pr.publish_bundle(fixture.bundle, True, forge, media_method=method)["reused"])
                self.assertEqual(len(calls), 1 if method == "host" else 0)
                self.assertIn("![A saved screen](https://github.com/user-attachments/assets/verified)", fake.raw[99]["body"])
                self.assertNotIn("pending", fake.raw[99]["body"])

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

    def test_readiness_cli_reserves_only_the_pending_change_for_each_mcp_profile(self):
        from bridge import authorize_pending, respond
        fixture = fixtures.PRTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        fake, _ = fixture.prepare(draft=True)
        pr.publish_bundle(fixture.bundle, True, fake)
        project = fixture.root
        journal = fixture.bundle / "publication.json"
        results = []

        def answer(frame):
            request = pr.read_json(frame["file"])
            if frame["kind"] == "result":
                results.append(request)
                return
            tool, arguments = request["tool"], request["arguments"]
            if request["write"]:
                state = pr.read_json(journal)
                for changed in ({"stage": "complete"}, {"lastBodyHash": "0" * 64}):
                    pr.write_json(journal, {**state, **changed})
                    self.assertFalse(authorize_pending(project, tool, arguments, "wrong", "codex"))
                pr.write_json(journal, state)
                policy = project / ".bstack/config.json"
                policy.write_text('{"github_writes":"off"}')
                self.assertFalse(authorize_pending(project, tool, arguments, "blocked", "codex"))
                policy.unlink()
                self.assertTrue(authorize_pending(project, tool, arguments, "native-call", "codex"))
            respond(project, frame["id"], connection.exchange(tool, arguments, write=request["write"]))

        with mock.patch.object(pr.HostBridge, "frame", side_effect=answer), mock.patch("subprocess.run", side_effect=AssertionError("Unexpected gh")):
            for profile, connection in (("codex", MCPFixture(fake)), ("github", OfficialConnection(fake))):
                for desired in ("ready", "draft"):
                    with self.subTest(profile=profile, desired=desired):
                        code = pr.main(["readiness", desired, "--bundle", str(fixture.bundle), "--write",
                                        "--project", str(project), "--transport", "mcp", "--mcp-profile", profile,
                                        "--bridge-mode", "file", "--no-gh"])
                        self.assertEqual(code, 0, results)
                        self.assertEqual(results[-1]["hostBridge"]["nativeVerifiedWrites"], 1)
                        self.assertEqual(results[-1]["value"]["status"], desired)
                        self.assertEqual(fake.raw[99]["draft"], desired == "draft")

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

    def test_official_mcp_normalizes_documented_shapes_and_publishes_a_partial_draft(self):
        fixture = fixtures.PRTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        blank = raw_pr()
        blank.pop("body")
        blank["html_url"] = "https://forge.example/acme/tool/pull/7"
        fake = FakeGitHub()
        fake.raw[blank["number"]] = blank
        calls = []
        class Official:
            def exchange(self, tool, arguments, **context):
                calls.append((tool, arguments))
                if tool.endswith("get_me"):
                    value = {"login": "fixture-writer"}
                elif tool.endswith("get_commit"):
                    value = {"sha": arguments["sha"], "html_url": "https://forge.example/acme/tool/commit/" + arguments["sha"]}
                elif tool.endswith("list_branches"):
                    value = [{"name": "main", "sha": "base-sha", "protected": True},
                             {"name": "feature", "sha": "head-sha", "protected": False}]
                elif tool.endswith("list_pull_requests"):
                    value = [{k: v for k, v in item.items() if k != "body"} for item in fake.raw.values()]
                elif tool.endswith("pull_request_read"):
                    value = [FILE] if arguments["method"] == "get_files" else fake.raw[arguments["pullNumber"]]
                elif tool.endswith("create_pull_request"):
                    fake.raw[99] = raw_pr(99, arguments["head"], arguments["body"])
                    fake.raw[99].update(title=arguments["title"], draft=True, html_url="https://forge.example/acme/tool/pull/99")
                    fake.raw[99]["head"]["sha"] = "head-sha"
                    value = {"id": "99", "url": fake.raw[99]["html_url"]}
                elif tool.endswith("update_pull_request"):
                    fake.raw[arguments["pullNumber"]]["body"] = arguments["body"]
                    value = {"id": "99", "url": fake.raw[99]["html_url"]}
                else:
                    raise AssertionError(tool)
                return {"content": [{"type": "text", "text": json.dumps(value)}]}
        forge = pr.GitHub("acme/tool", "forge.example", transport="mcp", bridge=Official())
        fixture.body_path.write_text(fixture.body_path.read_text() + "\n```mermaid\nflowchart LR\n A --> B\n```\n")
        with mock.patch("subprocess.run", side_effect=AssertionError("Unexpected gh")):
            with self.assertRaises(pr.Error) as error:
                forge.pulls()
            self.assertEqual(error.exception.code, "github_read_failed")
            blank["body"] = None
            fixture.prepare(gh=forge)
            scan = pr.read_json(fixture.scan_path)
            self.assertEqual(scan["openPrs"][0]["body"], "")
            self.assertFalse(scan["coverage"]["complete"])
            self.assertIn("compare", " ".join(scan["coverage"]["issues"]).lower())
            self.assertEqual(pr.publish_bundle(fixture.bundle, True, forge)["status"], "draft")
            previous = fixture.bundle
            fixture.bundle, fixture.scan_path = fixture.root / "official-second", fixture.root / "official-scan.json"
            fixture.prepare(gh=forge)
            self.assertEqual(pr.refresh_bundle(fixture.bundle, previous, True, forge)["status"], "draft")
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
                if request.full_url == "https://api.github.com/user":
                    return Response({"login": "fixture-writer"})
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

    def test_completed_host_assets_resume_without_duplicate_uploads(self):
        fixture = fixtures.PRTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        fake, _ = fixture.prepare(media=True, draft=True)
        manifest = pr.read_json(fixture.root / "media.json")
        manifest.append({**manifest[0], "id": "second"})
        pr.write_json(fixture.root / "media.json", manifest)
        fixture.body_path.write_text(fixture.body_path.read_text() + "\n<!-- bstack-visual:second -->\n")
        fixture.bundle = fixture.root / "two-assets"
        pr.prepare_bundle(fixture.scan_path, fixture.review_path, "Two visuals", fixture.body_path,
                          fixture.bundle, fixture.root / "media.json", draft=True)
        calls = []
        class Host:
            def exchange(self, tool, arguments, **context):
                calls.append(arguments["id"])
                return {"id": arguments["id"], "sha256": arguments["sha256"],
                        "url": "https://github.com/user-attachments/assets/" + arguments["id"],
                        "verification": "host-receipt", "receipt": "Observed selected upload"}
        save = pr.save_state
        def interrupted(directory, state):
            save(directory, state)
            if len(state.get("assetReceipts", [])) == 1 and state.get("assetPending") is None:
                raise KeyboardInterrupt("Process stopped after saving first asset")
        with mock.patch.object(pr, "save_state", side_effect=interrupted), self.assertRaises(KeyboardInterrupt):
            pr.publish_bundle(fixture.bundle, True, fake, media_method="host", bridge=Host())
        self.assertEqual(pr.publish_bundle(fixture.bundle, True, fake, media_method="host", bridge=Host())["media"], "resolved")
        self.assertEqual(calls, ["flow", "second"])
        self.assertEqual(fake.raw[99]["body"].count("https://github.com/user-attachments/assets/"), 2)

    def test_long_host_upload_rechecks_create_freshness_and_refresh_ownership(self):
        for refresh in (False, True):
            with self.subTest(refresh=refresh):
                fixture = fixtures.PRTests()
                fixture.setUp()
                try:
                    fake, _ = fixture.prepare(draft=True)
                    previous = fixture.bundle
                    if refresh:
                        pr.publish_bundle(previous, True, fake)
                        fixture.body_path.write_text("Revised behavior.\n")
                    fixture.bundle, fixture.scan_path = fixture.root / "media-new", fixture.root / "media-new-scan.json"
                    fixture.prepare(gh=fake, draft=True, media=True)
                    before = len([args for args, _ in fake.calls if args[0] == "pr"])
                    class Host:
                        def exchange(self, tool, arguments, **context):
                            if refresh:
                                fake.raw[99]["body"] = fake.raw[99]["body"].replace("Fix target behavior.", "Human edit during upload")
                            else:
                                fake.refs["base"]["sha"] = "changed-during-upload"
                            return {"id": arguments["id"], "sha256": arguments["sha256"],
                                    "url": "https://github.com/user-attachments/assets/observed",
                                    "verification": "host-receipt", "receipt": "Upload observed"}
                    if refresh:
                        with self.assertRaises(pr.Error) as caught:
                            pr.refresh_bundle(fixture.bundle, previous, True, fake, media_method="host", bridge=Host())
                        self.assertEqual(caught.exception.code, "body_changed")
                        self.assertIn("Human edit", fake.raw[99]["body"])
                    else:
                        self.assertEqual(pr.publish_bundle(fixture.bundle, True, fake, media_method="host", bridge=Host())["status"], "review_stale")
                    self.assertEqual(before, len([args for args, _ in fake.calls if args[0] == "pr"]))
                finally:
                    fixture.tearDown()

    def test_codex_branch_lookup_preserves_slashes(self):
        calls = []
        class Host:
            def exchange(self, tool, arguments, **context):
                calls.append(arguments["url"])
                name = "main" if arguments["url"].endswith("/main") else "feature/nested"
                return {"structuredContent": {"content": json.dumps({"ref": "refs/heads/" + name, "object": {"sha": "sha"}})}}
        forge = pr.GitHub("acme/tool", transport="mcp", profile="codex", bridge=Host())
        self.assertEqual(forge.target("main", "feature/nested")["head"]["ref"], "feature/nested")
        self.assertTrue(calls[-1].endswith("git/ref/heads/feature/nested"))

    def test_rejected_cli_attachment_can_use_explicit_existing_url_bindings(self):
        fixture = fixtures.PRTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        fake, _ = fixture.prepare(media=True, draft=True)
        fixture.reject_next(fake, "edit")
        with self.assertRaises(pr.Error) as caught:
            pr.publish_bundle(fixture.bundle, True, fake)
        self.assertEqual(caught.exception.code, "upload_uncertain")
        bundle, _, _ = pr.load_bundle(fixture.bundle)
        bindings = fixture.root / "resolved-existing.json"
        pr.write_json(bindings, [{"id": "flow", "sha256": bundle["files"]["assets/flow.svg"],
                                  "url": "https://github.com/user-attachments/assets/approved-existing",
                                  "verification": "host-receipt", "receipt": "Existing upload selected explicitly"}])
        result = pr.publish_bundle(fixture.bundle, True, fake, media_method="existing", media_bindings=bindings)
        self.assertEqual(result["media"], "resolved")
        self.assertIn("approved-existing", fake.raw[99]["body"])
        self.assertIn("not independently read back", result["limitations"][0])
        self.assertEqual(sum("--attach" in args for args, _ in fake.calls), 1)
        self.assertEqual(pr.publish_bundle(fixture.bundle, True, fake, media_method="existing", media_bindings=bindings)["media"], "resolved")

    def test_mcp_writer_identity_is_checked_before_upload_or_create_for_every_reader(self):
        for reader in (None, "cli", "rest"):
            with self.subTest(reader=reader):
                fixture = fixtures.PRTests()
                fixture.setUp()
                try:
                    fake = FakeGitHub()
                    fake.host = "enterprise.example"
                    fixture.prepare(gh=fake, media=True, draft=True)
                    connection = OfficialConnection(fake)
                    connection.identity["html_url"] = "https://github.com/acme/tool/commit/head-sha"
                    forge = pr.GitHub(fake.repo, fake.host, transport="mcp", read_transport=reader, bridge=connection)
                    if reader:
                        forge.reader.read = connection.read
                    before = pr.read_json(fixture.bundle / "publication.json")
                    with self.assertRaises(pr.Error) as caught:
                        pr.publish_bundle(fixture.bundle, True, forge, media_method="host", bridge=connection)
                    self.assertEqual(caught.exception.code, "writer_target_mismatch")
                    self.assertEqual(pr.read_json(fixture.bundle / "publication.json"), before)
                    self.assertFalse(any(call[2].get("write") for call in connection.calls))
                    check = next(call for call in connection.calls if call[0].endswith("get_commit"))
                    self.assertEqual(check[1], {"owner": "acme", "repo": "tool", "sha": "head-sha", "detail": "none"})
                    connection.identity["html_url"] = "https://enterprise.example/acme/tool/commit/head-sha"
                    self.assertEqual(pr.publish_bundle(fixture.bundle, True, forge, media_method="fallback")["status"], "draft")
                    self.assertEqual(sum(call[0].endswith("create_pull_request") for call in connection.calls), 1)
                finally:
                    fixture.tearDown()

    def test_mcp_writer_identity_rejects_wrong_revision_repository_and_missing_capability(self):
        fixture = fixtures.PRTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        fake, _ = fixture.prepare(gh=FakeGitHub(), draft=True)
        connection = OfficialConnection(fake)
        forge = pr.GitHub(fake.repo, transport="mcp", bridge=connection)
        for identity in (
            {"sha": "other-sha", "html_url": "https://github.com/acme/tool/commit/head-sha"},
            {"sha": "head-sha", "html_url": "https://github.com/acme/other/commit/head-sha"},
            {"sha": "head-sha", "html_url": "http://github.com/acme/tool/commit/head-sha"},
            {"sha": "head-sha", "html_url": "https://github.com/acme/tool/commit/other-sha"},
        ):
            connection.identity = identity
            with self.assertRaises(pr.Error) as caught:
                pr.publish_bundle(fixture.bundle, True, forge)
            self.assertEqual(caught.exception.code, "writer_target_mismatch")
        connection.failure = "get_commit is not available in this connection"
        with self.assertRaises(pr.Error) as caught:
            pr.publish_bundle(fixture.bundle, True, forge)
        self.assertIn("get_commit", str(caught.exception))
        self.assertFalse(pr.read_json(fixture.bundle / "publication.json")["attempted"])
        self.assertFalse(any(call[2].get("write") for call in connection.calls))

    def test_refresh_checks_selected_writer_before_upload_or_body_change(self):
        fixture = fixtures.PRTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        fake, _ = fixture.prepare(draft=True)
        pr.publish_bundle(fixture.bundle, True, fake)
        previous = fixture.bundle
        fixture.bundle, fixture.scan_path = fixture.root / "writer-refresh", fixture.root / "writer-refresh-scan.json"
        fixture.prepare(gh=fake, media=True, draft=True)
        connection = OfficialConnection(fake)
        connection.identity["html_url"] = "https://different.example/acme/tool/commit/head-sha"
        forge = pr.GitHub(fake.repo, transport="mcp", read_transport="rest", bridge=connection)
        forge.reader.read = connection.read
        before = fake.raw[99]["body"]
        with self.assertRaises(pr.Error) as caught:
            pr.refresh_bundle(fixture.bundle, previous, True, forge, media_method="host", bridge=connection)
        self.assertEqual(caught.exception.code, "writer_target_mismatch")
        self.assertEqual(fake.raw[99]["body"], before)
        self.assertFalse(any(call[2].get("write") for call in connection.calls))
        self.assertFalse(pr.read_json(fixture.bundle / "publication.json")["attempted"])

    def test_writer_change_during_upload_does_not_consume_creation_attempt(self):
        fixture = fixtures.PRTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        fake, _ = fixture.prepare(gh=FakeGitHub(), media=True, draft=True)
        connection = OfficialConnection(fake)
        forge = pr.GitHub(fake.repo, transport="mcp", bridge=connection)
        class Host:
            def exchange(self, tool, arguments, **context):
                connection.identity["html_url"] = "https://different.example/acme/tool/commit/head-sha"
                return {"id": arguments["id"], "sha256": arguments["sha256"],
                        "url": "https://github.com/user-attachments/assets/observed",
                        "verification": "host-receipt", "receipt": "Selected upload completed"}
        with self.assertRaises(pr.Error) as caught:
            pr.publish_bundle(fixture.bundle, True, forge, media_method="host", bridge=Host())
        self.assertEqual(caught.exception.code, "writer_target_mismatch")
        state = pr.read_json(fixture.bundle / "publication.json")
        self.assertFalse(state["attempted"])
        self.assertNotIn("lastMutation", state)
        self.assertTrue(state["mediaDone"])
        self.assertFalse(any(call[2].get("write") for call in connection.calls))
        connection.identity["html_url"] = "https://github.com/acme/tool/commit/head-sha"
        self.assertEqual(pr.publish_bundle(fixture.bundle, True, forge, media_method="host")["status"], "draft")
        self.assertEqual(sum(call[0].endswith("create_pull_request") for call in connection.calls), 1)

    def test_refresh_recovery_applies_selected_existing_image_body(self):
        fixture = fixtures.PRTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        fake, _ = fixture.prepare(draft=True)
        pr.publish_bundle(fixture.bundle, True, fake)
        previous = fixture.bundle
        fixture.bundle, fixture.scan_path = fixture.root / "media-refresh", fixture.root / "media-refresh-scan.json"
        fixture.prepare(gh=fake, media=True, draft=True)
        original = fake.execute
        uploads = []
        def rejected_upload(operation, fields, directory, before_write=None):
            if fields.get("attachments"):
                uploads.append(fields)
                return pr.WriteResult(False, detail="HTTP 403: attachment rejected", exit_code=1, status_code=403)
            return original(operation, fields, directory, before_write)
        fake.execute = rejected_upload
        with self.assertRaises(pr.Error) as caught:
            pr.refresh_bundle(fixture.bundle, previous, True, fake)
        self.assertEqual(caught.exception.code, "upload_uncertain")
        self.assertEqual(fake.raw[99]["body"], (fixture.bundle / "body.fallback.md").read_text())
        bundle, _, _ = pr.load_bundle(fixture.bundle)
        bindings = fixture.root / "refresh-bindings.json"
        pr.write_json(bindings, [{"id": "flow", "sha256": bundle["files"]["assets/flow.svg"],
                                  "url": "https://github.com/user-attachments/assets/selected-refresh",
                                  "verification": "host-receipt", "receipt": "Verified existing upload"}])
        result = pr.refresh_bundle(fixture.bundle, previous, True, fake, media_method="existing", media_bindings=bindings)
        self.assertEqual(result["media"], "resolved")
        self.assertEqual(fake.raw[99]["body"], (fixture.bundle / "body.resolved.md").read_text())
        self.assertIn("user-attachments/assets/selected-refresh", fake.raw[99]["body"])
        writes = len(fake.calls)
        self.assertTrue(pr.refresh_bundle(fixture.bundle, previous, True, fake, media_method="existing", media_bindings=bindings)["reused"])
        self.assertEqual(len(fake.calls), writes)
        self.assertEqual(len(uploads), 1)

    def test_interrupted_refresh_can_resolve_images_after_exact_body_recovery(self):
        fixture = fixtures.PRTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        fake, _ = fixture.prepare(draft=True)
        pr.publish_bundle(fixture.bundle, True, fake)
        previous = fixture.bundle
        fixture.bundle, fixture.scan_path = fixture.root / "interrupted-media", fixture.root / "interrupted-media-scan.json"
        fixture.prepare(gh=fake, media=True, draft=True)
        read = fake.pr
        def interrupted_read(number):
            if getattr(fake, "interrupt_read", False):
                fake.interrupt_read = False
                pr.fail("github_read_failed", "Read interrupted after applying refresh body")
            return read(number)
        fake.pr = interrupted_read
        fake.after_edit = lambda value: setattr(value, "interrupt_read", True)
        with self.assertRaises(pr.Error) as caught:
            pr.refresh_bundle(fixture.bundle, previous, True, fake)
        self.assertEqual(caught.exception.code, "github_read_failed")
        self.assertIsNone(pr.read_json(fixture.bundle / "publication.json")["pr"])
        fake.after_edit = None
        bundle, _, _ = pr.load_bundle(fixture.bundle)
        bindings = fixture.root / "interrupted-bindings.json"
        pr.write_json(bindings, [{"id": "flow", "sha256": bundle["files"]["assets/flow.svg"],
                                  "url": "https://github.com/user-attachments/assets/interrupted-refresh",
                                  "verification": "host-receipt", "receipt": "Confirmed existing image"}])
        result = pr.refresh_bundle(fixture.bundle, previous, True, fake, media_method="existing", media_bindings=bindings)
        self.assertEqual(result["media"], "resolved")
        self.assertEqual(fake.raw[99]["body"], (fixture.bundle / "body.resolved.md").read_text())
        self.assertEqual(sum(args[:2] == ["pr", "edit"] for args, _ in fake.calls), 2)
        self.assertFalse(any("--attach" in args for args, _ in fake.calls))


if __name__ == "__main__":
    unittest.main()


class OperationRouteTests(unittest.TestCase):
    required_image = TransportTests.required_image

    def cli(self, forge, fake, attach_create=True, partial=False):
        from types import SimpleNamespace
        calls = []
        def run(args, cwd=None, data=None):
            calls.append((list(args), data))
            if args[-1] == "--help":
                return SimpleNamespace(returncode=0, stdout="--attach" if attach_create or args[1] == "edit" else "", stderr="")
            if args[0] == "api":
                endpoint = args[3]
                value = {"login": "builder[bot]"} if endpoint == "user" else {"sha": "head-sha", "html_url": "https://github.com/acme/tool/commit/head-sha"}
                return SimpleNamespace(returncode=0, stdout=json.dumps(value), stderr="")
            result = fake.run(args, cwd)
            if args[1] == "create" and "--attach" in args:
                if not partial:
                    for index, value in enumerate(args):
                        if value == "--attach":
                            fake.raw[99]["body"] = fake.raw[99]["body"].replace("](" + args[index + 1] + ")", "](https://github.com/user-attachments/assets/native)")
                else:
                    result.returncode, result.stderr = 1, "HTTP 403: attachment unavailable"
            return result
        forge.run = run
        return calls

    def test_cli_attachments_cannot_bypass_allowed_body_or_create_methods(self):
        from routes import Routes
        fixture, fake, connection, forge = self.required_image()
        forge.routes = Routes.from_settings({"transport": "mcp", "mcp_profile": "codex",
                                            "github_write_methods": {"body": ["mcp"], "create": ["mcp"]}})
        calls = self.cli(forge, fake)
        with self.assertRaises(pr.Error) as error:
            pr.publish_bundle(fixture.bundle, True, forge)
        self.assertEqual(error.exception.code, "attachment_capability_unavailable")
        self.assertFalse(any(context["write"] for _, _, context in connection.calls))
        self.assertFalse(calls)

    def test_mixed_mcp_create_and_cli_attachment_keep_independent_writer_identity(self):
        fixture, fake, bridge, _ = self.required_image()
        forge = pr.GitHub(fake.repo, transport="mcp", profile="codex", bridge=bridge)
        calls = self.cli(forge, fake)
        result = pr.publish_bundle(fixture.bundle, True, forge)
        self.assertEqual(result["status"], "draft")
        create = next(arguments for tool, arguments, context in bridge.calls if context.get("write") and tool.endswith("create_pull_request"))
        self.assertIn("Required image attachment pending", create["body"])
        self.assertIn("user-attachments/assets/fixture", fake.raw[99]["body"])
        state = pr.read_json(fixture.bundle / "publication.json")
        attempts = [event["mutation"] for event in state["events"] if "mutation" in event]
        self.assertEqual([(item["method"], item["actor"]) for item in attempts], [("mcp", "fixture-writer"), ("cli", "builder[bot]")])
        self.assertTrue(all(len(item["requestDigest"]) == 64 for item in attempts))
        self.assertTrue(pr.publish_bundle(fixture.bundle, True, forge)["reused"])
        self.assertEqual(sum(args[:2] == ["pr", "edit"] and "--attach" in args for args, _ in calls), 1)

    def test_native_create_attachment_partial_effect_is_reconciled_without_duplicate_create(self):
        for partial in (False, True):
            with self.subTest(partial=partial):
                fixture, fake, bridge, _ = self.required_image()
                forge = pr.GitHub(fake.repo, transport="mcp", profile="codex", bridge=bridge, routes={"create": "cli"})
                calls = self.cli(forge, fake, partial=partial)
                if not partial:
                    self.assertEqual(pr.publish_bundle(fixture.bundle, True, forge)["media"], "attached")
                else:
                    with self.assertRaises(pr.Error) as failure:
                        pr.publish_bundle(fixture.bundle, True, forge)
                    self.assertEqual(failure.exception.code, "upload_incomplete")
                    state = pr.read_json(fixture.bundle / "publication.json")
                    self.assertEqual(state["pr"]["number"], 99)
                    self.assertEqual(state["lastMutation"]["disposition"], "unknown")
                    with self.assertRaises(pr.Error) as retry:
                        pr.publish_bundle(fixture.bundle, True, forge)
                    self.assertEqual(retry.exception.code, "upload_uncertain")
                    bundle, _, _ = pr.load_bundle(fixture.bundle)
                    binding = fixture.root / "asset.json"
                    pr.write_json(binding, [{"id": "screen", "sha256": bundle["files"]["assets/screen.svg"],
                                            "url": "https://github.com/user-attachments/assets/reconciled",
                                            "verification": "host-receipt", "receipt": "Previously uploaded image"}])
                    self.assertEqual(pr.publish_bundle(fixture.bundle, True, forge, media_method="existing", media_bindings=binding)["status"], "draft")
                self.assertEqual(sum(args[:2] == ["pr", "create"] and "--attach" in args for args, _ in calls), 1)
                self.assertFalse(any(args[:2] == ["pr", "edit"] and "--attach" in args for args, _ in calls))

    def test_refresh_requires_intact_partial_native_image_target(self):
        fixture, fake, bridge, _ = self.required_image()
        forge = pr.GitHub(fake.repo, transport="mcp", profile="codex", bridge=bridge, routes={"create": "cli"})
        self.cli(forge, fake, partial=True)
        previous = fixture.bundle
        with self.assertRaises(pr.Error) as failure:
            pr.publish_bundle(previous, True, forge)
        self.assertEqual(failure.exception.code, "upload_incomplete")
        partial = fake.raw[99]["body"]
        edited = partial.replace("assets/screen.svg", "assets/edited.svg")
        fake.raw[99]["body"] = edited
        fixture.bundle, fixture.scan_path = fixture.root / "refresh", fixture.root / "refresh-scan.json"
        fixture.body_path.write_text("Revised draft.\n")
        fixture.prepare(gh=forge, draft=True)
        with self.assertRaises(pr.Error) as failure:
            pr.refresh_bundle(fixture.bundle, previous, True, forge)
        self.assertEqual(failure.exception.code, "body_changed")
        self.assertEqual(fake.raw[99]["body"], edited)
        fake.raw[99]["body"] = partial
        self.assertEqual(pr.refresh_bundle(fixture.bundle, previous, True, forge)["status"], "draft")
        self.assertIn("Revised draft.", fake.raw[99]["body"])

    def test_native_attachment_create_recovers_interruption_before_created_record(self):
        fixture, fake, bridge, _ = self.required_image()
        forge = pr.GitHub(fake.repo, transport="mcp", profile="codex", bridge=bridge, routes={"create": "cli"})
        calls = self.cli(forge, fake)
        original = pr.mutation
        def interrupt(*args, **kwargs):
            result = original(*args, **kwargs)
            if args[1] == "create":
                raise KeyboardInterrupt()
            return result
        with mock.patch.object(pr, "mutation", side_effect=interrupt), self.assertRaises(KeyboardInterrupt):
            pr.publish_bundle(fixture.bundle, True, forge)
        state = pr.read_json(fixture.bundle / "publication.json")
        self.assertNotIn("lastBodyHash", state)
        result = pr.publish_bundle(fixture.bundle, True, forge)
        self.assertEqual(result["status"], "draft")
        self.assertEqual(result["media"], "attached_recovered")
        self.assertEqual(sum(args[:2] == ["pr", "create"] and "--attach" in args for args, _ in calls), 1)

    def test_completed_publication_does_not_probe_unused_body_writer(self):
        fixture, fake, bridge, forge = self.required_image()
        calls = self.cli(forge, fake)
        self.assertEqual(pr.publish_bundle(fixture.bundle, True, forge)["status"], "draft")
        resumed = pr.GitHub(fake.repo, transport="mcp", profile="codex", bridge=bridge, routes={"body": "rest"})
        with mock.patch("forge.RESTTransport.request", side_effect=AssertionError("Completed publication needs no body writer")):
            self.assertTrue(pr.publish_bundle(fixture.bundle, True, resumed)["reused"])

    def test_explicit_attachment_route_is_not_overridden_by_native_create(self):
        fixture, fake, bridge, _ = self.required_image()
        forge = pr.GitHub(fake.repo, transport="mcp", profile="codex", bridge=bridge,
                          routes={"create": "cli", "attach": "rest"})
        calls = self.cli(forge, fake)
        with self.assertRaises(pr.Error) as failure:
            pr.publish_bundle(fixture.bundle, True, forge)
        self.assertEqual(failure.exception.code, "attachment_capability_unavailable")
        self.assertFalse(any(args[:2] == ["pr", "create"] for args, _ in calls))
        self.assertFalse(fake.raw)

    def test_project_requires_mcp_writes_even_when_reads_use_the_cli(self):
        with tempfile.TemporaryDirectory() as root:
            config = Path(root) / ".bstack/config.json"
            config.parent.mkdir()
            config.write_text('{"github_writes":"mcp"}')
            args = ["capabilities", "--project", root, "--repo", "team/project", "--mcp-profile", "codex"]
            with mock.patch("builtins.print") as output, mock.patch("subprocess.run", side_effect=AssertionError("No CLI probes")):
                self.assertEqual(pr.main(args), 0)
                operations = json.loads(output.call_args.args[0])["value"]["operations"]
                selected = {item["operation"]: item["selected"] for item in operations}
                self.assertEqual(selected["compare"]["method"], "cli")
                for name in ("create", "body", "attach", "ready", "draft"):
                    self.assertEqual(selected[name]["method"], "mcp")
                    self.assertEqual(selected[name]["profile"], "codex")
                for flags in (["--route", "body=gh-rest"], ["--route", "attach=cli"], ["--exclude-method", "mcp"]):
                    self.assertEqual(pr.main(args + flags), 1)
                    self.assertIn("github_writes", json.loads(output.call_args.args[0])["error"]["message"])

    def test_routes_and_capabilities_honor_explicit_exclusion_without_gh_probe(self):
        from routes import Routes, settings_overrides
        with self.assertRaisesRegex(ValueError, "conflicts"):
            settings_overrides({}, {"route": ["read=rest"], "read_transport": "mcp"})
        config = settings_overrides({"transport": "mcp", "mcp_profile": "codex"}, {"no_gh": True, "route": ["body=rest"]})
        reopened = settings_overrides(config, {"allow_method": ["gh-rest"], "route": ["body=gh-rest"]})
        self.assertEqual(Routes.from_settings(reopened).for_operation("body").name, "gh-rest")
        with self.assertRaisesRegex(ValueError, "excluded"):
            Routes.from_settings(settings_overrides(reopened, {"allow_method": ["gh-rest"], "no_gh": True})).for_operation("body")
        routes = Routes.from_settings(config)
        self.assertEqual(routes.for_operation("metadata").name, "mcp")
        self.assertEqual(routes.for_operation("body").name, "rest")
        self.assertEqual(routes.for_operation("attach").name, "mcp")
        forge = pr.GitHub("acme/tool", transport="mcp", profile="codex", exclude_methods=config["exclude_methods"])
        with mock.patch("subprocess.run", side_effect=AssertionError("Excluded CLI must not run")):
            report = forge.capabilities()
        compare = next(item for item in report["operations"] if item["operation"] == "compare")
        self.assertEqual(next(item for item in compare["methods"] if item["method"] == "mcp")["status"], "unverified")
        self.assertEqual(next(item for item in compare["methods"] if item["method"] == "gh-graphql")["status"], "unavailable")
