import hashlib
import json
from pathlib import Path

from accounts import valid_login
from routes import write_policy


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def action_request(binding, target, action, head, stale=False):
    if binding["repo"] != target["repo"] or binding["host"] != target["host"]:
        raise ValueError("Review writer target does not match the reviewed target")
    codex = binding["profile"] == "codex"
    owner, repo = target["repo"].split("/")
    args = {"repo_full_name": target["repo"]} if codex else {"owner": owner, "repo": repo}
    kind, destination = action["kind"], action["destination"]
    if kind == "review":
        tool = "add_review_to_pr" if codex else "pull_request_review_write"
        args.update({"pr_number" if codex else "pullNumber": target["number"],
                     "review" if codex else "body": action["body"], "action" if codex else "event": action["event"]})
        if not codex:
            args["method"] = "create"
        if not stale:
            args["commit_id" if codex else "commitID"] = head
    elif kind == "reply":
        tool = "reply_to_review_comment" if codex else "add_reply_to_pull_request_comment"
        args.update({"pr_number" if codex else "pullNumber": target["number"],
                     "comment_id" if codex else "commentId": destination["id"], "comment" if codex else "body": action["body"]})
    elif kind == "comment":
        tool = "add_comment_to_issue" if codex else "add_issue_comment"
        args.update({"pr_number" if codex else "issue_number": target["number"], "comment" if codex else "body": action["body"]})
    elif kind == "reaction" and codex and destination["kind"] in {"comments", "inline"}:
        tool = "add_reaction_to_issue_comment" if destination["kind"] == "comments" else "add_reaction_to_pr_review_comment"
        args.update(comment_id=destination["id"], reaction="+1")
    else:
        raise ValueError("Selected MCP connection cannot publish this review action")
    prefix = "mcp__codex_apps__github_" if codex else f"mcp__{binding['server']}__"
    return prefix + tool, args


def identity(directory, action_id, project):
    directory, project = Path(directory).resolve(), Path(project).resolve()
    if directory.parent.parent != project / ".bstack/reviews":
        raise ValueError("Review action must belong to the current project's review store")
    for path in (directory, directory.parent, directory.parent.parent, directory.parent.parent.parent):
        if path.is_symlink():
            raise ValueError("Review action paths must not be symlinks")
    files = {}
    for name in ("result.json", "publication.json"):
        path = directory / name
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 50 * 1024 * 1024:
            raise ValueError("Invalid review action identity file")
        files[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return {"kind": "review_action", "directory": str(directory), "project": str(project), "action_id": action_id, "files": files}


def intact(value):
    try:
        return identity(value["directory"], value["action_id"], value["project"]) == value
    except (OSError, ValueError, KeyError, TypeError):
        return False


def valid(request):
    saved = request.get("bundle")
    if not intact(saved):
        return False
    directory = Path(saved["directory"])
    result = json.loads((directory / "result.json").read_text())
    journal = json.loads((directory / "publication.json").read_text())
    actor = journal.get("actor")
    binding = request["binding"]
    connection = result["config"].get("github", {})
    if (result.get("digest") != digest({key: value for key, value in result.items() if key != "digest"})
            or journal.get("result_digest") != result["digest"] or journal.get("run_id") != result["run_id"]
            or not valid_login(actor)):
        return False
    actions = [item for item in journal["actions"] if item["id"] == saved["action_id"]]
    if len(actions) != 1 or actions[0]["status"] != "sending" or journal["status"] != "sending":
        return False
    if not write_policy(saved["project"]).allows(actions[0]["kind"], "mcp"):
        return False
    attempt = actions[0].get("attempt")
    if attempt is None:
        saved_connection = journal.get("connection", connection)
        attempt = {"method": saved_connection.get("transport"), "profile": saved_connection.get("mcp_profile"), "server": saved_connection.get("mcp_server")}
    elif attempt.get("actor", "").casefold() != actor.casefold() or attempt.get("target") != result["snapshot"]["target"]:
        return False
    if attempt.get("method") != "mcp" or attempt.get("profile") != binding["profile"] or attempt.get("server") != binding["server"]:
        return False
    tool, args = action_request(binding, result["snapshot"]["target"], actions[0], result["snapshot"]["pr"]["head"]["sha"], result.get("stale_exhausted", False))
    compiled = {"tool": tool, "arguments": args, "binding": binding}
    return (request["operation"] == "review_action" and request["tool"] == tool and digest(request["arguments"]) == digest(args)
            and ("request_digest" not in attempt or attempt["request_digest"] == digest(compiled)))
