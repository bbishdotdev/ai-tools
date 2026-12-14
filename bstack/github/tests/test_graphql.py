import base64
import copy
import hashlib
import importlib.util
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "shared/github"))
SPEC = importlib.util.spec_from_file_location("bstack_graphql", Path(__file__).resolve().parents[1] / "graphql.py")
graphql = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(graphql)
HEAD = "a" * 40
BASE = "b" * 40
REPO = {"id": "R_repo", "nameWithOwner": "org/project", "url": "https://github.example/org/project"}
PR = {"id": "PR_one", "fullDatabaseId": "9000000001", "number": 1, "title": "Prepared title", "body": "Prepared body",
      "state": "OPEN", "isDraft": True, "url": "https://github.example/org/project/pull/1", "updatedAt": "2026-12-11T00:00:00Z",
      "merged": False, "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN", "changedFiles": 2, "additions": 10, "deletions": 2,
      "author": {"login": "author"}, "baseRefName": "main", "baseRefOid": BASE, "headRefName": "feature", "headRefOid": HEAD,
      "baseRepository": REPO, "headRepository": REPO}


def connection(nodes, total=None, cursor=None):
    return {"nodes": nodes, "totalCount": len(nodes) if total is None else total,
            "pageInfo": {"hasNextPage": cursor is not None, "endCursor": cursor}}


def discussion(kind, identity=21, body="Prepared response", parent=None):
    fragment = {"reviews": "pullrequestreview-", "comments": "issuecomment-", "inline": "discussion_r"}[kind]
    return {"id": "D_" + str(identity), "fullDatabaseId": str(identity), "body": body,
            "createdAt": "2026-12-11T00:00:00Z", "updatedAt": "2026-12-11T00:00:00Z", "author": {"login": "reviewer"},
            "url": PR["url"] + "#" + fragment + str(identity), "commit": {"oid": HEAD}, "state": "COMMENTED",
            "submittedAt": "2026-12-11T00:00:00Z", "path": "app.py", "line": 3,
            "replyTo": None if parent is None else {"fullDatabaseId": str(parent)}}


class Script:
    def __init__(self, *steps):
        self.steps = list(steps)
        self.calls = []

    def __call__(self, query, variables, mutation=False):
        self.calls.append((query, copy.deepcopy(variables), mutation))
        if not self.steps:
            raise AssertionError("Unexpected GraphQL call: " + query)
        expected, result = self.steps.pop(0)
        if expected not in query:
            raise AssertionError(f"Expected {expected!r} in {query!r}")
        return {"data": copy.deepcopy(result)}


def repository(**values):
    return {"repository": {**copy.deepcopy(REPO), **values}}


class GraphQLTests(unittest.TestCase):
    def api(self, callback):
        return graphql.GraphQLAPI("org/project", "github.example", callback)

    def test_pr_writes_preserve_prepared_text_and_use_the_writers_node_ids(self):
        created = copy.deepcopy(PR)
        body = "Exact prepared text\n\n![Screenshot](https://github.example/user-attachments/assets/image)"
        edited = {**created, "body": body}
        ready = {**edited, "isDraft": False}
        script = Script(
            ("viewer", {"viewer": {"login": "reviewer", "url": "https://github.example/reviewer"}}),
            ("object(oid:", repository(object={"__typename": "Commit", "oid": HEAD, "url": f"https://github.example/org/project/commit/{HEAD}"})),
            ("repository(", repository()),
            ("createPullRequest", {"createPullRequest": {"pullRequest": created}}),
            ("pullRequest(number:", repository(pullRequest=created)),
            ("updatePullRequest", {"updatePullRequest": {"pullRequest": edited}}),
            ("pullRequest(number:", repository(pullRequest=edited)),
            ("markPullRequestReadyForReview", {"markPullRequestReadyForReview": {"pullRequest": ready}}),
            ("pullRequest(number:", repository(pullRequest=ready)),
            ("convertPullRequestToDraft", {"convertPullRequestToDraft": {"pullRequest": edited}}),
        )
        api = self.api(script)
        self.assertEqual(api.actor(), "reviewer")
        self.assertEqual(api.verify_target(HEAD)["sha"], HEAD)
        self.assertEqual(api.write("create", {"base": "main", "head": "feature", "title": "Prepared title", "body": "Prepared body"})["number"], 1)
        self.assertEqual(api.write("body", {"number": 1, "body": body})["body"], body)
        self.assertFalse(api.write("ready", {"number": 1})["draft"])
        self.assertTrue(api.write("draft", {"number": 1})["draft"])
        writes = [(query, variables["input"]) for query, variables, mutation in script.calls if mutation]
        self.assertEqual(len(writes), 4)
        self.assertEqual(writes[0][1], {"repositoryId": "R_repo", "baseRefName": "main", "headRefName": "feature", "title": "Prepared title", "body": "Prepared body", "draft": True})
        self.assertEqual(writes[1][1], {"pullRequestId": "PR_one", "body": body})
        self.assertFalse(script.steps)

    def test_complete_inventory_files_policy_and_checks_use_real_graphql_data(self):
        second = {**PR, "id": "PR_two", "number": 2, "fullDatabaseId": "9000000002", "url": "https://github.example/org/project/pull/2"}
        policy = "review:\n  priority: correctness\n"
        data = policy.encode()
        blob = hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()
        check = {"__typename": "CheckRun", "id": "check1", "name": "tests", "status": "COMPLETED", "conclusion": "SUCCESS", "detailsUrl": "https://ci.example/1"}
        status = {"__typename": "StatusContext", "id": "status1", "context": "lint", "state": "PENDING", "description": "Running", "targetUrl": "https://ci.example/2"}
        def checks(rows, total, cursor=None):
            return repository(object={"__typename": "Commit", "oid": HEAD, "url": f"https://github.example/org/project/commit/{HEAD}", "statusCheckRollup": {"contexts": connection(rows, total, cursor)}})
        script = Script(
            ("ref(qualifiedName:", repository(ref={"name": "feature", "prefix": "refs/heads/", "target": {"__typename": "Commit", "oid": HEAD}})),
            ("pullRequests(", repository(pullRequests=connection([PR], 2, "next"))),
            ("pullRequests(", repository(pullRequests=connection([second], 2))),
            ("files(", repository(pullRequest={"number": 1, "url": PR["url"], "files": connection([{"path": "app.py", "changeType": "MODIFIED", "additions": 2, "deletions": 1}])})),
            ("object(expression:", repository(commit={"__typename": "Commit", "oid": BASE}, object={"__typename": "Blob", "oid": blob, "text": policy, "byteSize": len(data), "isBinary": False, "isTruncated": False})),
            ("statusCheckRollup", checks([check], 2, "next-check")),
            ("statusCheckRollup", checks([status], 2)),
            ("statusCheckRollup", checks([check, status], 2)),
        )
        api = self.api(script)
        self.assertEqual(api.read("git/ref/heads/feature")["object"]["sha"], HEAD)
        pages = api.read("pulls?state=open&per_page=100", pages=True)
        self.assertEqual([[item["number"] for item in page] for page in pages], [[1], [2]])
        self.assertEqual(script.calls[2][1]["cursor"], "next")
        files = api.read("pulls/1/files")
        self.assertEqual(files[0]["changes"], 3)
        self.assertNotIn("patch", files[0])
        self.assertEqual(base64.b64decode(api.read(f"contents/.bstack/pr-policy.yml?ref={BASE}")["content"]).decode(), policy)
        self.assertEqual(api.read(f"commits/{HEAD}/check-runs")["check_runs"], [{"name": "tests", "status": "completed", "conclusion": "success", "details_url": "https://ci.example/1"}])
        self.assertEqual(api.read(f"commits/{HEAD}/status")["statuses"][0]["state"], "pending")
        self.assertFalse(script.steps)

    def test_closing_issue_read_requires_the_selected_repository_and_issue(self):
        issue = {"number": 42, "title": "Record access", "body": "Check access.", "url": "https://github.example/org/project/issues/42"}
        script = Script(("issue(number:$number)", repository(issue=issue)))
        self.assertEqual(self.api(script).read("issues/42"), {"number": 42, "title": "Record access", "body": "Check access.",
                                                            "html_url": "https://github.example/org/project/issues/42"})
        self.assertEqual(script.calls[0][1], {"owner": "org", "name": "project", "number": 42})
        for value in (None, {**issue, "number": 43}, {**issue, "url": PR["url"]}, {**issue, "body": None}):
            with self.subTest(value=value), self.assertRaises(graphql.GraphQLError):
                self.api(Script(("issue(number:", repository(issue=value)))).read("issues/42")

    def test_review_comment_reply_and_reaction_preserve_the_exact_destination(self):
        root = discussion("inline", 10)
        earlier_reply = discussion("inline", 11, parent=10)
        reply = discussion("inline", 12, "Prepared reply", parent=10)
        thread = {"id": "thread1", "diffSide": "RIGHT", "comments": connection([root, earlier_reply])}
        threads = repository(pullRequest={"number": 1, "url": PR["url"], "reviewThreads": connection([thread])})
        review = discussion("reviews")
        comment = discussion("comments")
        reaction = {"id": "reaction1", "databaseId": 31, "content": "THUMBS_UP", "user": {"login": "reviewer"}}
        script = Script(
            ("pullRequest(number:", repository(pullRequest=PR)),
            ("addPullRequestReview", {"addPullRequestReview": {"pullRequestReview": review}}),
            ("pullRequest(number:", repository(pullRequest=PR)),
            ("addComment", {"addComment": {"commentEdge": {"node": comment}}}),
            ("pullRequest(number:", repository(pullRequest=PR)),
            ("reviewThreads", threads),
            ("addPullRequestReviewThreadReply", {"addPullRequestReviewThreadReply": {"comment": reply}}),
            ("pullRequest(number:", repository(pullRequest=PR)),
            ("reviews(", repository(pullRequest={"number": 1, "url": PR["url"], "reviews": connection([review])})),
            ("addReaction", {"addReaction": {"reaction": reaction}}),
            ("reviews(", repository(pullRequest={"number": 1, "url": PR["url"], "reviews": connection([review])})),
            ("reactions(", {"node": {"id": review["id"], "repository": REPO, "reactions": connection([reaction])}}),
        )
        api = self.api(script)
        common = {"number": 1, "marker": "stable-action", "body": "Prepared response"}
        reviewed = api.submit_action({**common, "kind": "review", "event": "COMMENT", "destination": {"kind": "reviews", "pr": 1}}, HEAD)
        self.assertEqual(reviewed["state"], "COMMENTED")
        self.assertEqual(reviewed["commit_id"], HEAD)
        self.assertEqual(api.submit_action({**common, "kind": "comment", "destination": {"kind": "comments"}}, HEAD)["body"], "Prepared response")
        self.assertEqual(api.submit_action({**common, "body": "Prepared reply", "kind": "reply", "destination": {"kind": "inline", "id": 10}}, HEAD)["in_reply_to_id"], 10)
        action = {**common, "kind": "reaction", "destination": {"kind": "reviews", "id": 21}, "source": {"node_id": review["id"]}}
        self.assertEqual(api.submit_action(action, HEAD)["content"], "+1")
        self.assertEqual(api.reaction_present(action, "REVIEWER")["id"], 31)
        writes = [variables["input"] for _, variables, mutation in script.calls if mutation]
        self.assertEqual(writes[0]["commitOID"], HEAD)
        self.assertEqual(writes[2]["pullRequestReviewThreadId"], "thread1")
        self.assertEqual(writes[3]["subjectId"], review["id"])
        self.assertFalse(script.steps)

    def test_nested_thread_pagination_retains_numeric_root_identity(self):
        root, reply = discussion("inline", 10), discussion("inline", 11, parent=10)
        script = Script(
            ("reviewThreads", repository(pullRequest={"number": 1, "url": PR["url"], "reviewThreads": connection([
                {"id": "thread1", "diffSide": "RIGHT", "comments": connection([root], 2, "next-comment")}
            ])})),
            ("node(id:", {"node": {"id": "thread1", "repository": REPO, "pullRequest": {"number": 1, "url": PR["url"]}, "comments": connection([reply], 2)}}),
        )
        values = self.api(script).read("pulls/1/comments", pages=True)
        self.assertEqual([(row["id"], row["in_reply_to_id"], row["side"]) for row in values[0]], [(10, None, "RIGHT"), (11, 10, "RIGHT")])
        self.assertEqual(script.calls[-1][1], {"id": "thread1", "cursor": "next-comment"})

    def test_partial_mutation_data_never_becomes_a_successful_receipt(self):
        for envelope in ({"data": {"createPullRequest": {"pullRequest": PR}}, "errors": [{"message": "Resolver failed"}]},
                         {"errors": [{"message": "Resolver failed"}]}, {"data": {"createPullRequest": None}}, None):
            with self.subTest(envelope=envelope):
                calls = []
                def request(query, variables, mutation=False):
                    calls.append(mutation)
                    return envelope if mutation else {"data": repository()}
                with self.assertRaises(graphql.GraphQLError) as failure:
                    self.api(request).write("create", {"base": "main", "head": "feature", "title": "title", "body": "body"})
                self.assertEqual(failure.exception.code, "github_write_uncertain")
                self.assertEqual(calls, [False, True])

    def test_incomplete_collections_and_unverified_targets_stop_before_write(self):
        bad_collections = [connection([PR], 2), connection([PR, PR], 2), {"nodes": [PR], "totalCount": 1},
                           connection([PR], 1, "unneeded-next")]
        for value in bad_collections:
            with self.subTest(value=value):
                script = Script(("pullRequests", repository(pullRequests=value)))
                with self.assertRaises(graphql.GraphQLError) as failure:
                    self.api(script).read("pulls", pages=True)
                self.assertEqual(failure.exception.code, "github_read_incomplete")
        for changed in ({**PR, "url": "https://other.example/org/project/pull/1"}, {**PR, "headRefOid": BASE},
                        {**PR, "baseRefOid": "c" * 40}, {**PR, "baseRepository": {**REPO, "nameWithOwner": "other/project"}}):
            with self.subTest(changed=changed):
                script = Script(("pullRequest(number:", repository(pullRequest=changed)))
                with self.assertRaises(graphql.GraphQLError) as failure:
                    self.api(script).submit_action({"number": 1, "marker": "marker", "kind": "comment", "body": "body",
                                                    "destination": {}, "policy_base": BASE}, HEAD)
                self.assertEqual(failure.exception.code, "github_target_changed")
                self.assertFalse(any(mutation for _, _, mutation in script.calls))

    def test_policy_integrity_and_unsupported_operations_do_not_invent_data(self):
        script = Script(("object(expression:", repository(commit={"__typename": "Commit", "oid": BASE}, object={
            "__typename": "Blob", "oid": "c" * 40, "text": "changed", "byteSize": 7, "isBinary": False, "isTruncated": False})))
        with self.assertRaises(graphql.GraphQLError) as failure:
            self.api(script).read(f"contents/policy.md?ref={BASE}")
        self.assertEqual(failure.exception.code, "github_read_incomplete")
        script = Script()
        api = self.api(script)
        for operation in (lambda: api.read(f"compare/{BASE}...{HEAD}"),
                          lambda: api.write("body", {"number": 1, "body": "body", "attachments": ["shot.png"]}),
                          lambda: api.read("issues/comments/21/reactions")):
            with self.assertRaises(graphql.GraphQLError) as failure:
                operation()
            self.assertEqual(failure.exception.code, "unsupported_capability")
        self.assertFalse(script.calls)

    def test_thread_reply_requires_the_exact_root_and_reactions_keep_node_identity(self):
        root, reply = discussion("inline", 10), discussion("inline", 11, parent=10)
        threads = repository(pullRequest={"number": 1, "url": PR["url"], "reviewThreads": connection([
            {"id": "thread1", "diffSide": "RIGHT", "comments": connection([root, reply])}
        ])})
        for action, expected in (({"kind": "reply", "destination": {"kind": "inline", "id": 11}}, "unsupported_capability"),
                                 ({"kind": "reaction", "destination": {"kind": "inline", "id": 10}, "source": {"node_id": "other"}}, "github_target_changed")):
            with self.subTest(action=action):
                script = Script(("pullRequest(number:", repository(pullRequest=PR)), ("reviewThreads", threads))
                with self.assertRaises(graphql.GraphQLError) as failure:
                    self.api(script).submit_action({"number": 1, "marker": "marker", "body": "body", **action}, HEAD)
                self.assertEqual(failure.exception.code, expected)
                self.assertFalse(any(mutation for _, _, mutation in script.calls))


if __name__ == "__main__":
    unittest.main()
