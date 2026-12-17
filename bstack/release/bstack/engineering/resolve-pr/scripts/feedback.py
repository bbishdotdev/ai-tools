import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import sys
import tempfile


sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "engineering/review-pr/scripts"))
from contracts import ReviewError as FeedbackError, digest
from host import CommandFailure, git, parse_pr, read_json
from security import allowed_target
from bridge import BridgeError, HostBridge
from forge import GraphQLTransport, TransportError
from graphql import GraphQLError, database_id
from reviews import ReadUnavailable, ReviewGitHub, TargetConflict, WriteNotSent, WriteRejected, connection_settings, discussion_item, retryable_write
from routes import Routes, add_arguments, default_project, project_settings


READS = {"metadata", "comments", "reviews", "inline", "checks"}
FAILURES = (FeedbackError, OSError, ValueError, TransportError, GraphQLError, BridgeError)


def metadata(client):
    raw = client.metadata()
    return {"title": raw["title"], "body": raw["body"], "state": raw["state"], "draft": raw["draft"],
            "url": raw["html_url"], "author": raw["author"], "base": raw["base"]["sha"], "head": raw["head"]["sha"]}


def comment_url(target, label, item):
    identity = item.get("id")
    suffix = {"comments": "issuecomment-", "reviews": "pullrequestreview-", "inline": "discussion_r"}[label]
    expected = f"https://{target['host']}/{target['repo']}/pull/{target['number']}#{suffix}{identity}"
    if type(identity) is not int or identity <= 0 or item.get("html_url") and item["html_url"] != expected:
        raise TargetConflict("GitHub returned a comment outside the selected target")
    return expected


def discussion(client, label, rows=None):
    items = [discussion_item(row) for row in (client.discussion(label) if rows is None else rows)]
    if len(items) > 2000 or len({item["id"] for item in items}) != len(items):
        raise FeedbackError("PR discussion exceeds 2000 entries or contains duplicates")
    for item in items:
        item["html_url"] = comment_url(client.target, label, item)
        del item["node_id"]
    return sorted(items, key=lambda item: item["id"])


def thread_states(client, inline):
    target = client.target
    if client.connection["transport"] == "mcp":
        result = client._mcp("list_pull_request_review_threads", {"repo_full_name": target["repo"], "pr_number": target["number"]})
        nodes = result.get("review_threads")
        if not isinstance(nodes, list):
            raise FeedbackError("GitHub omitted review threads")
    elif client.connection["transport"] == "cli":
        api = GraphQLTransport(target["repo"], target["host"], client._raw_cli).api
        fields = "id isResolved isOutdated comments(first:1){nodes{fullDatabaseId}}"
        nodes = [item for page in api._pr_pages(target["number"], "reviewThreads", fields) for item in page]
    else:
        raise ReadUnavailable("REST does not report thread resolution")
    threads = []
    for thread in nodes:
        rows = thread["comments"]["nodes"]
        if not rows:
            raise FeedbackError("GitHub omitted a review thread root")
        root = rows[0]
        identity = root.get("fullDatabaseId") or root.get("databaseId")
        if not identity:
            identity = next((item["id"] for item in inline if item["html_url"] == root.get("url")), None)
        if root.get("url") and root["url"] != comment_url(target, "inline", {"id": database_id(identity)}):
            raise TargetConflict("GitHub returned a different review thread root")
        threads.append({"id": thread["id"], "resolved": thread["isResolved"], "outdated": thread["isOutdated"],
                        "root_id": database_id(identity)})
    return threads


def validate_threads(inline, threads):
    indexed = {item["id"]: item for item in inline}
    roots = {root_comment(item, indexed) for item in inline}
    if (len(threads) != len(roots) or {thread["root_id"] for thread in threads} != roots
            or len({thread["id"] for thread in threads}) != len(threads)
            or any(not isinstance(thread["id"], str) or not thread["id"] or type(thread["resolved"]) is not bool
                   or type(thread["outdated"]) is not bool for thread in threads)):
        raise FeedbackError("Review thread status is incomplete or ambiguous")
    return sorted(threads, key=lambda thread: thread["root_id"])


class Feedback(ReviewGitHub):
    def __init__(self, project, target, connection, bridge=None):
        super().__init__(target, connection, bridge, project=project)
        self.project = project

    def collect(self):
        pr = metadata(self)
        items = {"comment": discussion(self, "comments"),
                 "review": discussion(self, "reviews")}
        limits = []
        partial = None

        def collect_inline(client):
            nonlocal partial
            threads = []
            if client.official:
                rows = client._threads(threads)
            elif client.graph:
                rows = client.graph.api._threads(self.target["number"], threads)
            else:
                rows = None
            partial = discussion(client, "inline", rows)
            if partial and rows is None:
                threads = thread_states(client, partial)
            return partial, validate_threads(partial, threads)

        try:
            items["inline"], threads = self.read_using("inline", collect_inline)
        except TargetConflict:
            raise
        except (FeedbackError, KeyError, IndexError, AttributeError, TypeError) as exc:
            if partial is None:
                raise
            items["inline"], threads = partial, []
            limits.append(f"Review threads unavailable: {exc}")
        try:
            checks = self.checks(pr["head"])
        except TargetConflict:
            raise
        except FeedbackError as exc:
            checks = {"checks": [], "statuses": []}
            limits.append(f"Checks unavailable: {exc}")
        if metadata(self) != pr:
            raise FeedbackError("PR moved during capture. Retry the snapshot.")
        return {"version": 1, "target": self.target, "pr": pr, "discussion": items, "threads": threads,
                "limits": limits, **checks}


def fingerprint(snapshot, own_markers=()):
    filtered = {kind: [item for item in items if not any(marker in (item.get("body") or "") for marker in own_markers)]
                for kind, items in snapshot["discussion"].items()}
    return digest({"target": snapshot["target"], "pr": snapshot["pr"], "discussion": filtered,
                   "threads": snapshot["threads"], "checks": snapshot["checks"],
                   "statuses": snapshot["statuses"], "limits": snapshot["limits"]})


def save_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as temporary:
        json.dump(value, temporary, indent=2, ensure_ascii=False)
        temporary.write("\n")
        name = temporary.name
    os.chmod(name, 0o600)
    os.replace(name, path)


def root_comment(item, inline):
    current = item
    seen = set()
    while current.get("in_reply_to_id"):
        if current["id"] in seen:
            raise FeedbackError("Review thread contains a reply cycle")
        seen.add(current["id"])
        current = inline.get(current["in_reply_to_id"])
        if current is None:
            raise FeedbackError("Review thread is missing its root comment")
    return current["id"]


def make_action(snapshot, kind, destination, body):
    marker = "<!-- bstack-resolve:" + digest([snapshot["target"], snapshot["pr"]["head"], kind, destination, body])[:24] + " -->"
    return {"kind": kind, "destination": destination, "body": body.rstrip() + "\n\n" + marker, "marker": marker}


def plan_actions(snapshot, responses):
    if (not isinstance(responses, dict) or responses.get("version") != 1 or responses.get("head") != snapshot["pr"]["head"]
            or responses.get("snapshot_id") != fingerprint(snapshot) or not isinstance(responses.get("replies"), list)):
        raise FeedbackError("Responses need version 1, this snapshot ID and head, and a replies array")
    sources = {(kind, item["id"]): item for kind, items in snapshot["discussion"].items() for item in items}
    inline = {item["id"]: item for item in snapshot["discussion"]["inline"]}
    seen = set()
    actions = []
    timeline = []
    for reply in responses["replies"]:
        if not isinstance(reply, dict):
            raise FeedbackError("Each reply must be an object")
        kind, identity, body = reply.get("kind"), reply.get("id"), reply.get("body")
        if kind not in {"inline", "review", "comment"} or type(identity) is not int or identity <= 0 or not isinstance(body, str) or not body.strip() or len(body) > 10000:
            raise FeedbackError("Each reply needs a source kind, numeric ID, and concise body")
        if "<!-- bstack-resolve:" in body or (kind, identity) in seen or (kind, identity) not in sources:
            raise FeedbackError("Reply target is repeated, unknown, or contains a reserved marker")
        seen.add((kind, identity))
        source = sources[(kind, identity)]
        if kind == "inline":
            root = root_comment(source, inline)
            if any(thread["root_id"] == root and thread["resolved"] for thread in snapshot["threads"]):
                raise FeedbackError("Review thread is already resolved; reassess before replying")
            actions.append(make_action(snapshot, "inline", root, body.strip()))
        else:
            link = source.get("html_url") or snapshot["pr"]["url"] + (f"#pullrequestreview-{identity}" if kind == "review" else f"#issuecomment-{identity}")
            label = "review" if kind == "review" else "comment"
            timeline.append(f"On [this {label}]({link}): {body.strip()}")
    if timeline:
        actions.append(make_action(snapshot, "comment", snapshot["target"]["number"], "\n\n".join(timeline)))
    return actions


def existing_action(snapshot, action, author):
    matches = [(kind, item) for kind, items in snapshot["discussion"].items()
               for item in items if action["marker"] in item["body"]]
    if not matches:
        return None
    kind, item = matches[0]
    if (len(matches) != 1 or kind != action["kind"] or item["body"] != action["body"]
            or item["author"].casefold() != author.casefold()
            or kind == "inline" and item.get("in_reply_to_id") != action["destination"]):
        raise FeedbackError("A published reply marker is ambiguous or edited. Inspect the PR before retrying.")
    return item


def check_fresh(snapshot, current, actions):
    author = snapshot["pr"]["author"]
    prior = {item["marker"]: existing_action(current, item, author) for item in actions}
    new = [item["marker"] for item in actions if not existing_action(snapshot, item, author)]
    if current["pr"]["state"] != "open" or fingerprint(snapshot) != fingerprint(current, new):
        raise FeedbackError("PR, feedback, or checks changed. Capture a new snapshot and reassess affected concerns.")
    return prior


@contextmanager
def publication(project, action):
    directory = project / ".bstack" / "reviews" / "author-feedback" / digest(action["marker"])
    for path in (*reversed(directory.parents[:3]), directory):
        if path.is_symlink():
            raise FeedbackError("Private feedback directories must not be symlinks")
        path.mkdir(exist_ok=True, mode=0o700)
    handle = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield directory
    finally:
        os.close(handle)


def send(feedback, snapshot, action, directory, actions):
    actor = snapshot["pr"]["author"]
    inline = action["kind"] == "inline"
    operation = "reply" if inline else "comment"
    item = {**action, "kind": operation, "id": action["marker"],
            "destination": {"kind": "inline" if inline else "comments", "id": action["destination"]}}
    result = {"run_id": directory.name, "config": {}, "policy_base": snapshot["pr"]["base"],
              "snapshot": {"target": snapshot["target"], "id": snapshot["id"],
                           "pr": {"author": actor, "head": {"sha": snapshot["pr"]["head"]}}}, "action": dict(item)}
    result["digest"] = digest(result)
    save_json(directory / "result.json", result)
    saved = directory / "publication.json"
    journal = {"actor": actor, "run_id": directory.name, "result_digest": result["digest"], "actions": [item]}
    failure = "No available GitHub writer"
    for index, selected in enumerate(feedback.planner.candidates(operation)):
        if index and check_fresh(snapshot, feedback.collect(), actions)[action["marker"]]:
            raise FeedbackError("The reply appeared during fallback. Reconcile the unchanged responses.")
        try:
            writer = feedback.connection_for(selected)
            login = writer.actor()
            observed = metadata(writer)
        except (ReadUnavailable, CommandFailure, TransportError) as exc:
            failure = str(exc)
            feedback.planner.failed(operation, selected)
            continue
        if login.casefold() != actor.casefold() or observed != snapshot["pr"]:
            raise FeedbackError("Selected writer does not match the PR author or captured revision")

        def record(request):
            item.update(status="sending", attempt={**selected.record(), "target": snapshot["target"],
                                                   "actor": actor, "request_digest": digest(request)})
            journal["status"] = "sending"
            save_json(saved, journal)

        item["status"] = journal["status"] = "planned"
        save_json(saved, journal)
        writer.before_write = record
        try:
            receipt = writer.submit_action(item, result, directory)
        except (WriteNotSent, WriteRejected) as exc:
            item["status"] = journal["status"] = "rejected"
            save_json(saved, journal)
            if not retryable_write(exc):
                raise
            failure = str(exc)
            feedback.planner.failed(operation, selected)
            continue
        except FAILURES as exc:
            raise FeedbackError(f"Uncertain reply. Retry the unchanged responses to reconcile. {exc}") from exc
        finally:
            writer.before_write = None
        if (not isinstance(receipt, dict) or not receipt.get("id") or receipt.get("body") != action["body"]
                or (receipt.get("user") or {}).get("login", "").casefold() != actor.casefold()
                or inline and receipt.get("in_reply_to_id") != action["destination"]):
            raise FeedbackError("GitHub did not confirm the intended reply. Retry the unchanged responses to reconcile.")
        receipt["html_url"] = comment_url(snapshot["target"], item["destination"]["kind"], receipt)
        item["status"] = journal["status"] = "posted"
        item["receipt_id"] = receipt["id"]
        save_json(saved, journal)
        feedback.planner.remember(operation, selected)
        return receipt
    raise FeedbackError(f"Could not post {operation}: {failure}")


def respond(snapshot, responses, feedback, write=False, check_head=False):
    if (not isinstance(snapshot, dict) or snapshot.get("version") != 1 or not isinstance(snapshot.get("target"), dict)
            or not isinstance(snapshot.get("pr"), dict) or not isinstance(snapshot["pr"].get("url"), str)
            or not all(key in snapshot for key in ("discussion", "threads", "checks", "statuses", "limits"))):
        raise FeedbackError("Invalid feedback snapshot")
    if parse_pr(snapshot["pr"]["url"]) != snapshot["target"] or feedback.target != snapshot["target"]:
        raise FeedbackError("Snapshot target does not match its PR URL")
    if snapshot.get("id") != fingerprint(snapshot):
        raise FeedbackError("Snapshot identity is missing or changed. Capture feedback again.")
    actions = plan_actions(snapshot, responses)
    if len({item["marker"] for item in actions}) != len(actions):
        raise FeedbackError("Duplicate response to the same thread")
    if write and snapshot["limits"]:
        raise FeedbackError("Capture complete feedback before replying. " + " ".join(snapshot["limits"]))
    if write:
        if actions and feedback.routes.policy.mode == "off":
            raise FeedbackError("Project github_writes is off. Preview responses without --write.")
        if "actor" in feedback.routes.overrides:
            actor = feedback.actor()
            if actor.casefold() != snapshot["pr"]["author"].casefold():
                raise FeedbackError("The selected account does not match the PR author")
        validate_threads(snapshot["discussion"]["inline"], snapshot["threads"])
    results = []
    if not write or not actions:
        prior = check_fresh(snapshot, feedback.collect(), actions)
    for action in actions:
        kind = action["kind"]
        if not write:
            existing = prior[action["marker"]]
            if existing:
                results.append({"kind": kind, "status": "already_posted", "url": existing["html_url"]})
            else:
                results.append({"kind": kind, "status": "preview", "destination": action["destination"], "body": action["body"]})
            continue
        with publication(feedback.project, action) as directory:
            if check_head and git(feedback.project, "rev-parse", "HEAD").strip() != snapshot["pr"]["head"]:
                raise FeedbackError("Local checkout is not at the reviewed PR head. Push fixes before replying.")
            prior = check_fresh(snapshot, feedback.collect(), actions)
            existing = prior[action["marker"]]
            journal = directory / "publication.json"
            if existing:
                if journal.exists():
                    record = read_json(journal)
                    if record["actor"].casefold() != existing["author"].casefold():
                        raise FeedbackError("Reply actor changed while reconciling")
                    entry = record["actions"][0]
                    if (entry["marker"] != action["marker"] or entry["body"] != action["body"]
                            or entry.get("receipt_id", existing["id"]) != existing["id"]):
                        raise FeedbackError("Published reply identity changed. Inspect the PR before retrying.")
                    entry["status"] = record["status"] = "posted"
                    entry["receipt_id"] = existing["id"]
                    save_json(journal, record)
                results.append({"kind": kind, "status": "already_posted", "url": existing["html_url"]})
                continue
            if journal.exists() and read_json(journal)["status"] not in {"planned", "rejected"}:
                raise FeedbackError("An earlier reply is unconfirmed. Inspect the PR before making any further attempt.")
            pending = {item["kind"] for item in actions if not prior[item["marker"]]}
            for pending_kind in pending:
                operation = "reply" if pending_kind == "inline" else "comment"
                if not feedback.planner.candidates(operation):
                    raise FeedbackError(f"No permitted method for {operation}. Check github_writes and the available connections.")
            receipt = send(feedback, snapshot, action, directory, actions)
            results.append({"kind": kind, "status": "posted", "url": receipt.get("html_url")})
    return {"status": "written" if write else "preview", "head": snapshot["pr"]["head"], "actions": results,
            "limits": snapshot.get("limits", [])}


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    capture = sub.add_parser("snapshot")
    capture.add_argument("--pr", required=True)
    capture.add_argument("--out", required=True)
    answer = sub.add_parser("respond")
    answer.add_argument("--snapshot", required=True)
    answer.add_argument("--responses", required=True)
    answer.add_argument("--write", action="store_true")
    for cmd in (capture, answer):
        add_arguments(cmd)
        cmd.add_argument("--project", type=Path)
        cmd.add_argument("--mcp-profile", choices=("github", "codex"))
        cmd.add_argument("--mcp-server")
        cmd.add_argument("--bridge-timeout", type=int)
        cmd.add_argument("--bridge-mode", choices=("stdio", "file"), default="stdio")
    args = parser.parse_args()
    project = (args.project or default_project()).resolve()
    bridge = None
    try:
        if args.command == "snapshot":
            target = parse_pr(args.pr)
        else:
            snapshot = read_json(args.snapshot)
            target = parse_pr(snapshot["pr"]["url"])
        path = project / ".bstack/review.json"
        config = read_json(path) if path.exists() else {}
        if target["host"] != "github.com" or config.get("targets"):
            allowed_target(project, target, config)
        settings = config.get("github", {})
        connection = project_settings(project, settings, vars(args))
        timeout = connection_settings(connection)["bridge_timeout"]
        operations = READS | ({"reply", "comment", "actor"} if getattr(args, "write", False) else set())
        if args.with_mcp or Routes.from_settings(connection).needs_bridge(operations):
            bridge = HostBridge(project, timeout, mode=args.bridge_mode)
        feedback = Feedback(project, target, connection, bridge)
        if args.command == "snapshot":
            snapshot = feedback.collect()
            snapshot["id"] = fingerprint(snapshot)
            save_json(args.out, snapshot)
            result = {"status": "captured", "path": str(Path(args.out).resolve()), "snapshot_id": snapshot["id"],
                      "head": snapshot["pr"]["head"],
                      "comments": {kind: len(items) for kind, items in snapshot["discussion"].items()},
                      "limits": snapshot["limits"]}
        else:
            result = respond(snapshot, read_json(args.responses), feedback, args.write, args.project is not None)
        result["routes"] = feedback.planner.trace
        if bridge:
            bridge.finish(result)
        else:
            print(json.dumps(result, indent=2, ensure_ascii=False))
    except FAILURES + (KeyError, IndexError, TypeError, AttributeError) as exc:
        result = {"status": "error", "message": str(exc)}
        if bridge:
            bridge.finish(result)
        else:
            print(json.dumps(result), file=sys.stderr)
        return 2
    finally:
        if bridge:
            bridge.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
