import io
import json
import os
import subprocess
import unittest
from unittest import mock
from urllib.error import HTTPError

import test_pr
from test_pr import pr
from forge import repository_identity, TransportError


HOST = "git.example"
OLD = "team/before"
NEW = "Team/after"
HEAD = "a" * 40
BASE = "b" * 40
METADATA = {"id": 17, "node_id": "R_17", "full_name": NEW, "html_url": f"https://{HOST}/{NEW}"}


class RepositoryTests(unittest.TestCase):
    def test_scan_resolves_name_before_branch_reads_and_blocks_reused_names_at_publish(self):
        fixture = test_pr.PRTests()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        gh = pr.GitHub(OLD, HOST)
        responses = {
            "repos/" + OLD: METADATA,
            f"repos/{NEW}/git/ref/heads/main": {"ref": "refs/heads/main", "object": {"sha": BASE}},
            f"repos/{NEW}/git/ref/heads/feature": {"ref": "refs/heads/feature", "object": {"sha": HEAD}},
            f"repos/{NEW}/pulls?state=open&per_page=100": [[]],
            f"repos/{NEW}/compare/{BASE}...{HEAD}?per_page=100": [{"files": [test_pr.FILE]}],
            "repos/" + NEW: {**METADATA, "node_id": "R_replacement"},
        }
        def run(args):
            self.assertEqual(args[:3], ["api", "--hostname", HOST])
            return subprocess.CompletedProcess(args, 0, json.dumps(responses[args[3]]), "")
        gh.run = run
        result = pr.scan_repository(gh, "main", "feature", fixture.scan_path, project=fixture.root, source="api")
        self.assertTrue(result["coverage"]["complete"])
        self.assertEqual(result["target"]["head"]["repo"], NEW)
        pr.write_json(fixture.review_path, {"version": 1, "scanId": result["scanId"], "reviews": []})
        pr.prepare_bundle(fixture.scan_path, fixture.review_path, "Update project", fixture.body_path, fixture.bundle)
        with self.assertRaises(pr.Error) as caught:
            pr.publish_bundle(fixture.bundle, True, gh)
        self.assertEqual(caught.exception.code, "target_changed")
        self.assertFalse(pr.read_json(fixture.bundle / "publication.json")["attempted"])

    @mock.patch.dict(os.environ, GH_ENTERPRISE_TOKEN="test-token")
    @mock.patch("forge.build_opener")
    def test_rest_follows_only_one_same_origin_numeric_repository_lookup(self, opener):
        api = "https://git.example/api/v3"
        start = f"{api}/repos/{OLD}"
        end = f"{api}/repositories/17"
        client = pr.RESTTransport(OLD, HOST)
        for location in (end, end + "?query", end + "/pulls", "https://other.example/repositories/17",
                         f"{api}/repositories/18", f"{api}/repos/{NEW}"):
            with self.subTest(location=location):
                get = opener.return_value.open
                get.reset_mock()
                response = io.BytesIO(json.dumps(METADATA).encode())
                response.status = 200
                get.side_effect = [HTTPError(start, 301, "Moved", {"Location": location}, io.BytesIO()), response]
                if location == end:
                    self.assertEqual(repository_identity(client, HOST, OLD), {"repo": NEW, "id": "R_17"})
                else:
                    with self.assertRaises(TransportError):
                        repository_identity(client, HOST, OLD)
                self.assertEqual([call.args[0].full_url for call in get.call_args_list],
                                 [start, location] if location in (end, f"{api}/repositories/18") else [start])

    def test_metadata_requires_an_exact_host_owner_and_repository_url(self):
        client = pr.GitHub(OLD, HOST).reader
        for name, url in [("other/after", f"https://{HOST}/other/after"), (NEW, f"https://{HOST}/{OLD}"),
                          (NEW, f"https://secret@{HOST}/{NEW}?token=secret"), (NEW, f"https://other.example/{NEW}")]:
            with self.subTest(url=url), mock.patch.object(client, "read", return_value={**METADATA, "full_name": name, "html_url": url}):
                with self.assertRaises(TransportError) as caught:
                    repository_identity(client, HOST, OLD)
                self.assertNotIn("secret", str(caught.exception))

    def test_mcp_checks_both_branch_tips_in_one_pass_and_requires_exact_write_target(self):
        bridge = mock.Mock()
        client = pr.MCPTransport(OLD, HOST, "github", "github", bridge)
        branches = [{"name": "main", "sha": BASE}] + [{"name": f"other/{i}", "sha": HEAD} for i in range(99)]
        commit = {"sha": HEAD, "html_url": f"https://{HOST}/{NEW}/commit/{HEAD}"}
        bridge.exchange.side_effect = [{"structuredContent": row} for row in (
            {"branches": branches}, [{"name": "feature/new", "sha": HEAD}], commit, commit, {**commit, "sha": BASE})]
        self.assertEqual(client.target_refs("main", "feature/new"), {"base": BASE, "head": HEAD})
        self.assertEqual([call.args[1]["page"] for call in bridge.exchange.call_args_list], [1, 2])
        self.assertEqual(repository_identity(client, HOST, OLD, HEAD), {"repo": NEW, "id": None})
        with self.assertRaises(TransportError) as caught:
            client.verify_target(HEAD)
        self.assertEqual(caught.exception.code, "writer_target_mismatch")
        self.assertIn(NEW, str(caught.exception))
        with self.assertRaises(TransportError):
            repository_identity(client, HOST, OLD, HEAD)

    def test_graphql_resolves_alias_then_requires_exact_repository_and_both_matching_refs(self):
        value = {"nameWithOwner": NEW, "id": "R_17", "url": f"https://{HOST}/{NEW}"}
        def ref(name, sha):
            return {"prefix": "refs/heads/", "name": name, "target": {"__typename": "Commit", "oid": sha}}
        old = pr.GraphQLTransport(OLD, HOST)
        current = pr.GraphQLTransport(NEW, HOST)
        with mock.patch.object(old.api, "request", return_value={"data": {"repository": value}}):
            self.assertEqual(repository_identity(old, HOST, OLD), {"repo": NEW, "id": "R_17"})
            with self.assertRaises(TransportError):
                old.target_refs("main", "feature")
        data = {"data": {"repository": {**value, "base": ref("main", BASE), "head": ref("feature", HEAD)}}}
        with mock.patch.object(current.api, "request", return_value=data) as query:
            self.assertEqual(current.target_refs("main", "feature"), {"base": BASE, "head": HEAD})
            self.assertEqual(query.call_count, 1)
            with self.assertRaises(TransportError):
                current.target_refs("main", "other")


if __name__ == "__main__":
    unittest.main()
