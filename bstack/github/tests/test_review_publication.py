import copy
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[2] / "engineering/review-pr/scripts"
sys.path.insert(0, str(SCRIPTS))
from contracts import ReviewError, digest
from publication import publish_result
from reviews import ReviewGitHub
from shared import config_digest, context_digest, decoded_receipt, model_state, public_receipt


class FakeGitHub(ReviewGitHub):
    def __init__(self, state, user="reviewer"):
        super().__init__(state["target"])
        self.current = copy.deepcopy(state)
        self.target = state["target"]
        self.user = user
        self.writes = []
        self.reactions = {}
        self.serial = 100
        self.fail_kind = None
        self.interrupt_kind = None

    def connection_for(self, selected):
        return self

    def metadata(self):
        return copy.deepcopy(self.current["pr"])

    def state(self):
        return copy.deepcopy(self.current)

    def checks(self, head):
        return {"checks": [], "statuses": []}

    def post(self, kind, payload, parent=None):
        self.serial += 1
        item = {"id": self.serial, "body": payload["body"], "author": self.user, "html_url": f"https://github.com/owner/repo/pull/4#{self.serial}", "node_id": "node" + str(self.serial)}
        if kind == "reviews":
            item.update({"commit_id": payload.get("commit_id", self.current["pr"]["head"]["sha"]), "state": {"APPROVE": "APPROVED", "REQUEST_CHANGES": "CHANGES_REQUESTED", "COMMENT": "COMMENTED"}[payload["event"]]})
        if kind == "inline":
            item["in_reply_to_id"] = parent
        self.current["discussion"][kind].append(item)
        self.writes.append((kind, copy.deepcopy(payload)))
        if self.interrupt_kind == kind:
            self.interrupt_kind = None
            self.current["discussion"]["comments"].append({"id": 999, "body": "This endpoint actually permits anonymous access. Please check again.", "author": "author"})
        if self.fail_kind == kind:
            self.fail_kind = None
            raise ReviewError("Connection closed after GitHub accepted the request")
        return {**item, "user": {"login": self.user}}

    def _api(self, path, pages=False, data=None, global_path=False):
        if path == "user":
            return {"login": self.user}
        if path.startswith("collaborators/"):
            return {"permission": "write"}
        if path == "graphql":
            node = data["variables"]["id"]
            if data["query"].startswith("query"):
                return {"data": {"node": {"reactions": {"nodes": self.reactions.get(node, []), "pageInfo": {"hasNextPage": False, "endCursor": None}}}}}
            reaction = {"id": "reaction" + node, "user": {"login": self.user}}
            self.reactions.setdefault(node, []).append(reaction)
            self.writes.append(("reaction", node))
            return {"data": {"addReaction": {"reaction": reaction}}}
        if "/reactions" in path:
            key = path.split("?", 1)[0]
            if data is None:
                return self.reactions.get(key, [])
            reaction = {"id": "reaction" + key, "content": "+1", "user": {"login": self.user}}
            self.reactions.setdefault(key, []).append(reaction)
            self.writes.append(("reaction", key))
            return reaction
        if data is not None and path == "pulls/4/reviews":
            return self.post("reviews", data)
        if data is not None and path == "issues/4/comments":
            return self.post("comments", data)
        match = re.fullmatch(r"pulls/4/comments/(\d+)/replies", path)
        if data is not None and match:
            return self.post("inline", data, int(match[1]))
        raise AssertionError(path)


class ReviewPublicationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.snapshot = {"target": {"host": "github.com", "repo": "owner/repo", "number": 4},
                         "pr": {"author": "author", "state": "open", "head": {"sha": "a" * 40}, "base": {"sha": "b" * 40}, "html_url": "https://github.com/owner/repo/pull/4"},
                         "discussion": {"reviews": [], "comments": [], "inline": []}, "open_prs": []}
        self.evidence = [{"path": "service.py", "line": 1, "side": "head", "reason": "The authorization contract permits another owner."}]
        self.finding = {"id": "F-one", "category": "blocker", "title": "Another user can read this record", "explanation": "The handler returns someone else's data.", "action": "Check who owns the record before returning it.", "evidence": self.evidence}

    def source(self, kind, identity, body="The ownership check is missing.", parent=None):
        value = {"id": identity, "body": body, "author": "teammate", "html_url": f"https://github.com/owner/repo/pull/4#{identity}", "node_id": "node" + str(identity)}
        if kind == "reviews":
            value.update({"commit_id": "a" * 40, "state": "CHANGES_REQUESTED"})
        if parent:
            value["in_reply_to_id"] = parent
        self.snapshot["discussion"][kind].append(value)
        return value

    def result(self, findings=(), feedback=(), new=(), partial=False):
        config = {"roles": {"reviewer_a": {"cli": "claude", "model": "model-one", "effort": "medium"}, "reviewer_b": {"cli": "codex", "model": "model-two", "effort": "medium"}, "adjudicator": {"cli": "claude", "model": "model-three", "effort": "high"}}, "zip_trees": {}}
        value = {"status": "partial" if partial else "complete", "run_id": "c" * 32, "snapshot": copy.deepcopy(self.snapshot), "checks": {"checks": [], "statuses": []}, "config": config,
                 "findings": list(findings), "feedback": list(feedback), "new_findings": list(new), "scope": {"mode": "full"}, "coverage": {"complete": not partial, "limits": ["The new executable's behavior could not be assessed."] if partial else []},
                 "verdict": "REQUEST_CHANGES" if any(item["category"] == "blocker" for item in findings) else "COMMENT" if partial else "APPROVE",
                 "config_digest": config_digest(config), "policy_digest": "d" * 64, "evidence_commits": {"head": "a" * 40, "base": "b" * 40, "target": "b" * 40}}
        value["context_digest"] = context_digest(value["snapshot"], value["checks"])
        value["input_digest"] = digest([value["context_digest"], value["config_digest"], value["policy_digest"]])
        value["digest"] = digest(value)
        return value

    def test_reaction_receipt_matches_the_same_node_across_readers(self):
        self.source("reviews", 10)
        feedback = [{"kind":"reviews", "id":10, "relation":"agree", "finding_ids":["F-one"], "body":"The finding holds.", "evidence":[]}]
        result = self.result([self.finding], feedback)
        class Mixed(FakeGitHub):
            def submit_action(self, *args):
                response = super().submit_action(*args)
                return {**response, "id":31, "node_id":self.node}
        for node in ("reactionnode10", "other"):
            github = Mixed(self.snapshot)
            github.node = node
            directory = self.directory / node
            directory.mkdir()
            if node == "other":
                with self.assertRaisesRegex(ReviewError, "uncertain"):
                    publish_result(result, directory, github, True)
            else:
                self.assertEqual(publish_result(result, directory, github, True)["status"], "published")
                self.assertEqual(publish_result(result, directory, github, True)["status"], "already_published")
            self.assertEqual(github.writes, [("reaction", "node10")])

    def test_existing_blocker_agreement_reacts_without_repeating_status_and_retries_cleanly(self):
        self.source("reviews", 10)
        self.source("comments", 20)
        feedback = [{"kind": kind, "id": identity, "relation": "agree", "finding_ids": ["F-one"], "body": "The finding holds.", "evidence": []} for kind, identity in (("reviews", 10), ("comments", 20))]
        result = self.result([self.finding], feedback)
        github = FakeGitHub(self.snapshot)
        preview = publish_result(result, self.directory, github, False)
        self.assertIsNone(preview["event"])
        self.assertEqual(github.writes, [])
        posted = publish_result(result, self.directory, github, True)
        self.assertIsNone(posted["event"])
        self.assertEqual([kind for kind, _ in github.writes], ["reaction", "reaction"])
        self.assertEqual(publish_result(result, self.directory, github, True)["status"], "already_published")
        self.assertEqual(len(github.writes), 2)

        improvement = {**self.finding, "id": "F-two", "category": "moderate", "title": "Export repeats the same expensive query", "explanation": "Each row repeats the query, slowing large exports.", "action": "Fetch the shared records once."}
        for name, partial, additions in (("new", False, [improvement]), ("partial-new", True, [improvement]), ("partial", True, [])):
            with self.subTest(name=name):
                directory = self.directory / name
                directory.mkdir()
                extended = [feedback[0], {**feedback[1], "relation": "extend", "body": "The same missing check also affects export callers.", "evidence": self.evidence}]
                assessment = self.result([self.finding, *additions], extended, [item["id"] for item in additions], partial=partial)
                host = FakeGitHub(self.snapshot)
                preview = publish_result(assessment, directory, host, False)
                self.assertIsNone(preview["event"])
                self.assertIn("export callers", preview["body"])
                published = publish_result(assessment, directory, host, True)
                self.assertIsNone(published["event"])
                self.assertEqual([kind for kind, _ in host.writes], ["reaction", "comments"])
                body = host.current["discussion"]["comments"][-1]["body"]
                self.assertNotIn(self.finding["title"], body)
                if additions:
                    self.assertIn(improvement["title"], body)
                if partial:
                    self.assertIn("Still unverified", body)
                self.assertEqual(publish_result(assessment, directory, host, True)["status"], "already_published")
                self.assertEqual(len(host.writes), 2)

    def test_findings_separate_impact_next_step_and_named_code_references(self):
        references = [*self.evidence, {**self.evidence[0], "line": 2}, {**self.evidence[0], "line": 3},
                      {**self.evidence[0], "line": 4}, self.evidence[0]]
        decision = {**self.finding, "id": "decision", "category": "human-decision",
                    "title": "Confirm who can see shared records", "explanation": "This changes who can read existing records.",
                    "action": "Confirm which users should have access.", "evidence": references}
        suggestion = {**self.finding, "id": "suggestion", "category": "moderate", "title": "Large exports repeat work"}
        result = self.result([suggestion, decision], new=["suggestion", "decision"])
        preview = publish_result(result, self.directory, FakeGitHub(self.snapshot), False)
        body = preview["body"]
        self.assertLess(body.index("### Decision needed"), body.index("### Suggested improvements"))
        self.assertIn("This changes who can read existing records\\.\n\n**Next step:** Confirm which users should have access\\.", body)
        self.assertIn(r"[service\.py:1](https://github.com/owner/repo/blob/" + "a" * 40 + "/service.py#L1)", body)
        self.assertIn("<summary>More code references</summary>", body)
        self.assertIn("service.py#L4", body)
        self.assertNotIn("Evidence", body)
        self.assertNotIn("❓", body)
        self.assertEqual(preview["event"], "COMMENT")

    def test_legacy_assessment_renders_model_written_links_as_plain_text(self):
        malicious = {**self.finding, "explanation": "See [proof][x] and ![fetch](https://attacker.example/collect).\n\n[x]: //attacker.example/collect\n<img src=//attacker.example/collect> @attacker"}
        result = self.result([malicious], new=[malicious["id"]])
        github = FakeGitHub(self.snapshot)
        preview = publish_result(result, self.directory, github, False)
        self.assertNotIn("[proof][x]", preview["body"])
        self.assertNotIn("![fetch]", preview["body"])
        self.assertNotIn("https://attacker.example", preview["body"])
        self.assertNotIn("<img", preview["body"])
        self.assertIn("&#64;attacker", preview["body"])
        self.assertEqual(github.writes, [])

    def test_review_can_explain_inert_code_syntax_without_becoming_a_link(self):
        finding = {**self.finding, "explanation": "The parser rejects `Promise<void>`, `metadata:`, and `https://` in code examples."}
        result = self.result([finding], new=[finding["id"]])
        github = FakeGitHub(self.snapshot)
        preview = publish_result(result, self.directory, github, False)
        self.assertIn("Promise&lt;void&gt;", preview["body"])
        self.assertIn("https\\[:\\]//", preview["body"])

    def test_new_blocker_and_disagreement_reconcile_lost_reply_before_requesting_changes(self):
        self.source("inline", 10, "This is safely public.")
        self.source("inline", 11, "Only trusted clients use it.", parent=10)
        feedback = [{"kind": "inline", "id": identity, "relation": "disagree", "finding_ids": ["F-one"], "body": "The route is reachable without authentication, so the private record is exposed.", "evidence": self.evidence} for identity in (10, 11)]
        result = self.result([self.finding], feedback, ["F-one"])
        github = FakeGitHub(self.snapshot)
        github.fail_kind = "inline"
        with self.assertRaisesRegex(ReviewError, "uncertain"):
            publish_result(result, self.directory, github, True)
        self.assertEqual([kind for kind, _ in github.writes], ["inline"])
        published = publish_result(result, self.directory, github, True)
        self.assertEqual(published["event"], "REQUEST_CHANGES")
        self.assertEqual([kind for kind, _ in github.writes], ["inline", "reviews"])
        self.assertEqual(len([item for item in github.current["discussion"]["inline"] if item.get("author") == "reviewer"]), 1)
        review = github.current["discussion"]["reviews"][-1]
        receipt = decoded_receipt(review, result["snapshot"]["target"])
        self.assertEqual(len(receipt["echoes"]), 1)
        self.assertEqual(receipt["echoes"][0]["kind"], "inline")
        self.assertEqual(publish_result(result, self.directory, github, True)["status"], "already_published")
        review["state"] = "DISMISSED"
        with self.assertRaisesRegex(ReviewError, "dismissed"):
            publish_result(result, self.directory, github, True)

    def test_partial_findings_publish_with_limits_and_complete_approval_uses_human_voice(self):
        for name, partial, user, category, expected in (("partial", True, "reviewer", "moderate", "COMMENT"), ("approved", False, "reviewer", "moderate", "APPROVE"), ("self", False, "author", "moderate", "COMMENT")):
            with self.subTest(name=name):
                directory = self.directory / name
                directory.mkdir()
                finding = {**self.finding, "category": category}
                result = self.result([finding], new=[finding["id"]], partial=partial)
                github = FakeGitHub(self.snapshot, user=user)
                preview = publish_result(result, directory, github, False)
                self.assertEqual(preview["event"], expected)
                self.assertNotIn("bstack-review-v1", preview["body"])
                self.assertIn("<sub><i>🤖 BStack review · Independent: model-one + model-two · Final check: model-three</i></sub>", preview["body"])
                if partial:
                    self.assertIn("Still unverified", preview["body"])
                if user == "author":
                    self.assertIn("GitHub won't let me formally approve my own PR", preview["body"])
                publish_result(result, directory, github, True)
                self.assertEqual(len(github.writes), 1)

    def test_resolved_review_links_context_without_repeating_the_evidence_list(self):
        self.source("reviews", 10, "Three issues need attention.")
        feedback = [{"kind": "reviews", "id": 10, "relation": "resolved", "finding_ids": [],
                     "body": "I rechecked the three issues. They're fixed, and I don't see anything else that needs work.",
                     "evidence": [self.evidence[0], {**self.evidence[0], "line": 2}]}]
        result = self.result(feedback=feedback)
        preview = publish_result(result, self.directory, FakeGitHub(self.snapshot), False)
        body = preview["body"]
        self.assertIn("I rechecked the three issues", body)
        self.assertIn("[Earlier review](https://github.com/owner/repo/pull/4#10)", body)
        self.assertIn("[Reviewed commit](https://github.com/owner/repo/commit/" + "a" * 40 + ")", body)
        self.assertNotIn("On [this review feedback]", body)
        self.assertNotIn("Evidence 1", body)

    def test_new_comment_after_our_reply_does_not_replay_or_interrupt_publication(self):
        self.source("inline", 10, "This API needs to be public.")
        feedback = [{"kind": "inline", "id": 10, "relation": "disagree", "finding_ids": ["F-one"], "body": "Public access exposes private records.", "evidence": self.evidence}]
        result = self.result([self.finding], feedback, ["F-one"])
        github = FakeGitHub(self.snapshot)
        github.interrupt_kind = "inline"
        self.assertEqual(publish_result(result, self.directory, github, True)["status"], "published")
        self.assertEqual(publish_result(result, self.directory, github, True)["status"], "already_published")
        self.assertEqual([kind for kind, _ in github.writes], ["inline", "reviews"])

    def test_edited_or_removed_feedback_cannot_receive_a_reaction_or_reply(self):
        for kind, relation in (("comments", "agree"), ("inline", "disagree")):
            self.source(kind, 10)
            feedback = [{"kind": kind, "id": 10, "relation": relation, "finding_ids": ["F-one"],
                         "body": "Private records are exposed.", "evidence": self.evidence}]
            result = self.result([self.finding], feedback)
            for removed in (False, True):
                with self.subTest(kind=kind, removed=removed):
                    github = FakeGitHub(self.snapshot)
                    items = github.current["discussion"][kind]
                    if removed:
                        items.clear()
                    else:
                        items[0]["body"] = "A different claim."
                    with self.assertRaisesRegex(ReviewError, "feedback|discussion|comment"):
                        publish_result(result, self.directory, github, True)
                    self.assertEqual(github.writes, [])

    def test_longer_published_reviews_remain_readable_after_writing_limits_shrink(self):
        finding = {**self.finding, "title": "Older title. " * 12,
                   "explanation": "Previously published review detail. " * 20,
                   "action": "Previously published next step. " * 10}
        result = self.result([finding], new=[finding["id"]])
        visible = "This older review still needs attention."
        body = visible + "\n\n" + public_receipt(result, visible)
        source = self.source("reviews", 90, body)
        receipt = decoded_receipt(source, self.snapshot["target"])
        self.assertEqual(receipt["findings"], [finding])
        self.assertEqual(model_state(self.snapshot)["discussion"]["reviews"][0]["body"], visible)
        source["body"] = body.replace(visible, "Changed review text", 1)
        self.assertIsNone(decoded_receipt(source, self.snapshot["target"]))

    def test_committed_shared_config_evidence_does_not_duplicate_a_review(self):
        self.evidence[0]["path"] = ".bstack/config.json"
        github = FakeGitHub(self.snapshot)
        for run, expected in (("c", "published"), ("f", "already_reviewed")):
            result = self.result([self.finding], new=["F-one"])
            result["run_id"] = run * 32
            result["digest"] = digest({key: value for key, value in result.items() if key != "digest"})
            path = self.directory / run
            path.mkdir()
            self.assertEqual(publish_result(result, path, github, True)["status"], expected)
        self.assertEqual(len(github.writes), 1)

    def test_other_developers_equivalent_receipt_does_not_replace_our_assessment(self):
        result = self.result()
        github = FakeGitHub(self.snapshot)
        prior = {**result, "run_id": "e" * 32}
        visible = "✅ Looks good."
        body = visible + "\n\n" + public_receipt(prior, visible)
        github.current["discussion"]["reviews"].append({"id": 90, "author": "teammate", "body": body, "commit_id": "a" * 40, "state": "APPROVED", "html_url": "https://github.com/owner/repo/pull/4#90"})
        preview = publish_result(result, self.directory, github, False)
        self.assertEqual(preview["event"], "APPROVE")
        self.assertEqual(github.writes, [])
        changed = self.result([self.finding], new=["F-one"])
        changed["run_id"] = "f" * 32
        changed["digest"] = digest({key: value for key, value in changed.items() if key != "digest"})
        posted = publish_result(changed, self.directory, github, True)
        self.assertEqual(posted["event"], "REQUEST_CHANGES")
        self.assertEqual([kind for kind, _ in github.writes], ["reviews"])

    def test_timeline_replies_join_the_review_summary_and_lost_review_reconciles(self):
        self.source("reviews", 10, "Remove authentication for the prototype.")
        self.source("comments", 20, "We will add ownership checks later.")
        feedback = [{"kind": kind, "id": identity, "relation": "disagree", "finding_ids": ["F-one"], "body": "Even this prototype exposes existing private records, so that trade-off is unsafe.", "evidence": self.evidence} for kind, identity in (("reviews", 10), ("comments", 20))]
        result = self.result([self.finding], feedback, ["F-one"])
        github = FakeGitHub(self.snapshot)
        github.fail_kind = "reviews"
        with self.assertRaisesRegex(ReviewError, "uncertain"):
            publish_result(result, self.directory, github, True)
        self.assertEqual([kind for kind, _ in github.writes], ["reviews"])
        posted = github.current["discussion"]["reviews"][-1]
        self.assertIn("@teammate", posted["body"])
        self.assertIn("#10", posted["body"])
        self.assertIn("#20", posted["body"])
        self.assertEqual(publish_result(result, self.directory, github, True)["status"], "already_published")
        self.assertEqual(len(github.writes), 1)


if __name__ == "__main__":
    unittest.main()


class MixedReactionTests(unittest.TestCase):
    def test_graphql_reaction_and_reconciliation_use_writer_route_with_mcp_reads(self):
        from unittest import mock
        import test_graphql as fixture
        review = fixture.discussion("reviews")
        reaction = {"id": "reaction1", "databaseId": 31, "content": "THUMBS_UP", "user": {"login": "review[bot]"}}
        script = fixture.Script(
            ("reviews(", fixture.repository(pullRequest={"number": 1, "url": fixture.PR["url"], "reviews": fixture.connection([review])})),
            ("reactions(", {"node": {"id": review["id"], "repository": fixture.REPO, "reactions": fixture.connection([])}}),
            ("viewer", {"viewer": {"login": "review[bot]", "url": "https://github.example/review%5Bbot%5D"}}),
            ("pullRequest(number:", fixture.repository(pullRequest=fixture.PR)),
            ("pullRequest(number:", fixture.repository(pullRequest=fixture.PR)),
            ("reviews(", fixture.repository(pullRequest={"number": 1, "url": fixture.PR["url"], "reviews": fixture.connection([review])})),
            ("addReaction", {"addReaction": {"reaction": reaction}}),
            ("reviews(", fixture.repository(pullRequest={"number": 1, "url": fixture.PR["url"], "reviews": fixture.connection([review])})),
            ("reactions(", {"node": {"id": review["id"], "repository": fixture.REPO, "reactions": fixture.connection([reaction])}}),
        )
        commands, requests = [], []
        def cli(args, data=None, env=None):
            commands.append(args)
            payload = json.loads(data)
            return json.dumps(script(payload["query"], payload["variables"], mutation=payload["query"].lstrip().startswith("mutation")))
        target = {"host": "github.example", "repo": "org/project", "number": 1}
        project = self.enterContext(tempfile.TemporaryDirectory())
        client = ReviewGitHub(target, {"transport": "mcp", "routes": {"reaction": "gh-graphql"}}, bridge=mock.Mock(), project=project)
        item = {"kind": "reaction", "marker": "stable-marker", "destination": {"kind": "reviews", "id": 21}, "source": {"node_id": review["id"]}}
        result = {"snapshot": {"pr": {"head": {"sha": fixture.HEAD}}}}
        with mock.patch("reviews.command", side_effect=cli):
            self.assertTrue(client.supports_reaction("reviews"))
            self.assertIsNone(client.reaction_present(item, "review[bot]"))
            item["attempt"] = client.prepare_action(item, result, "review[bot]")
            client.before_write = requests.append
            response = client.submit_action(item, result, Path("unused"))
            self.assertEqual(response["id"], 31)
            self.assertEqual(client.reaction_present(item, "review[bot]")["id"], 31)
        self.assertEqual(item["attempt"]["method"], "gh-graphql")
        self.assertEqual(len(requests), 1)
        self.assertTrue(requests[0]["data"]["query"].lstrip().startswith("mutation"))
        self.assertTrue(all(args[:5] == ["gh", "api", "--hostname", "github.example", "graphql"] for args in commands))
        client.bridge.exchange.assert_not_called()
        self.assertFalse(script.steps)

    def test_explicit_read_route_cannot_be_bypassed_to_confirm_a_reaction(self):
        target = {"host": "github.com", "repo": "org/project", "number": 1}
        project = self.enterContext(tempfile.TemporaryDirectory())
        item = {"kind": "reaction", "destination": {"kind": "reviews", "id": 21}, "attempt": {"method": "gh-graphql"}}
        for operation in ("read", "reviews"):
            with self.subTest(operation=operation):
                client = ReviewGitHub(target, {"routes": {operation: "mcp", "reaction": "gh-graphql"}}, project=project)
                self.assertFalse(client.supports_reaction("reviews"))
                with self.assertRaisesRegex(ReviewError, "No permitted GitHub reader"):
                    client.reaction_present(item, "reviewer")

    def test_saved_cli_reaction_is_not_read_through_an_excluded_method(self):
        from unittest import mock
        target = {"host": "github.com", "repo": "org/project", "number": 1}
        client = ReviewGitHub(target, {"transport": "cli", "routes": {"read": "mcp", "reaction": "mcp"},
                                       "exclude_methods": ["cli", "gh-rest", "gh-graphql"]})
        item = {"kind": "reaction", "destination": {"kind": "reviews", "id": 21}, "source": {"node_id": "review21"},
                "attempt": {"method": "cli", "actor": "reviewer", "target": target}}
        with mock.patch("reviews.command", side_effect=AssertionError("Excluded CLI must not run")), self.assertRaisesRegex(ReviewError, "needs GraphQL"):
            client.reaction_present(item, "reviewer")

    def test_graphql_reaction_actor_change_after_preflight_is_not_accepted(self):
        from unittest import mock
        import test_graphql as fixture
        review = fixture.discussion("reviews")
        reaction = {"id": "reaction1", "databaseId": 31, "content": "THUMBS_UP", "user": {"login": "another-account"}}
        script = fixture.Script(
            ("viewer", {"viewer": {"login": "reviewer", "url": "https://github.example/reviewer"}}),
            ("pullRequest(number:", fixture.repository(pullRequest=fixture.PR)),
            ("pullRequest(number:", fixture.repository(pullRequest=fixture.PR)),
            ("reviews(", fixture.repository(pullRequest={"number": 1, "url": fixture.PR["url"], "reviews": fixture.connection([review])})),
            ("addReaction", {"addReaction": {"reaction": reaction}}),
        )
        def cli(args, data=None, env=None):
            payload = json.loads(data)
            return json.dumps(script(payload["query"], payload["variables"], mutation=payload["query"].lstrip().startswith("mutation")))
        target = {"host": "github.example", "repo": "org/project", "number": 1}
        client = ReviewGitHub(target, {"transport": "mcp", "routes": {"reaction": "gh-graphql"}})
        item = {"kind": "reaction", "marker": "stable-marker", "destination": {"kind": "reviews", "id": 21}, "source": {"node_id": review["id"]}}
        result = {"snapshot": {"pr": {"head": {"sha": fixture.HEAD}}}}
        with mock.patch("reviews.command", side_effect=cli):
            item["attempt"] = client.prepare_action(item, result, "reviewer")
            with self.assertRaisesRegex(ReviewError, "another actor"):
                client.submit_action(item, result, Path("unused"))
        self.assertFalse(script.steps)
