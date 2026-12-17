import argparse
import json
import os
from pathlib import Path
import re
import shlex
import sys
import uuid

sys.dont_write_bytecode = True
from attribution import ExistingContext, attach, helper_positions
from attribution_hosts import arguments, capture, identity
from bridge import authorize_pending, pending_tool, relay_result


HELPER = Path(__file__).resolve().parents[2] / "github/pr.py"
MESSAGE = ("Use bstack's to-pr skill. For a later draft or ready change, use readiness draft|ready --bundle DIR. "
           "For a new PR, run the helper's scan, prepare, "
           f"then publish steps: {shlex.join([os.path.abspath(sys.executable), str(HELPER)])}")
MCP_MUTATIONS = {
    "mcp__github__create_pull_request": "create",
    "mcp__github__update_pull_request": "update",
    "mcp__codex_apps__github_create_pull_request": "create",
    "mcp__codex_apps__github_update_pull_request": "update",
    "mcp__codex_apps__github_mark_pull_request_ready_for_review": "ready",
    "mcp__codex_apps__github_convert_pull_request_to_draft": "draft",
}


SHELL_TEXT = re.compile(r"""'[^']*'|"(?:[^"\\]|\\[\s\S])*"|\\[\s\S]|(?<![^\s;&|()])#[^\n]*""")


def commands(source):
    source = SHELL_TEXT.sub(lambda match: "" if match[0].startswith("#") else match[0], source)
    lexer = shlex.shlex(source.replace("\\\n", ""), posix=True, punctuation_chars=";&|()\n")
    lexer.whitespace_split = True
    lexer.whitespace = " \t\r"
    lexer.commenters = ""
    try:
        tokens = list(lexer)
    except ValueError:
        return []
    groups = [[]]
    for token in tokens:
        if token and all(character in ";&|()\n" for character in token):
            groups.append([])
        else:
            groups[-1].append(token)
    return groups


def command_start(tokens):
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in ("if", "then", "do", "command", "exec", "time") or "=" in token and token.split("=", 1)[0].isidentifier():
            index += 1
            continue
        if token == "env":
            index += 1
            while index < len(tokens) and "=" in tokens[index] and tokens[index].split("=", 1)[0].isidentifier():
                index += 1
            continue
        return index
    return index


def skip_gh_options(tokens, position):
    while position < len(tokens) and tokens[position].startswith("-"):
        position += 2 if tokens[position] in ("-R", "--repo", "--hostname") else 1
    return position


def bypasses_to_pr(source):
    for tokens in commands(source):
        start = command_start(tokens)
        if len(tokens) < start + 3 or Path(tokens[start]).name != "gh":
            continue
        position = skip_gh_options(tokens, start + 1)
        if len(tokens) < position + 2 or tokens[position] != "pr":
            continue
        position = skip_gh_options(tokens, position + 1)
        if position >= len(tokens):
            continue
        action, args = tokens[position], tokens[position + 1:]
        if args in (["--help"], ["-h"]):
            continue
        if action == "ready":
            options = args[:args.index("--")] if "--" in args else args
            if "--help" in options or "-h" in options:
                continue
            return True
        if action == "create":
            return True
        if action == "edit" and any(
            argument in ("-b", "--body", "-F", "--body-file") or
            argument.startswith(("--body=", "--body-file="))
            for argument in args
        ):
            return True
    return False


SHELL_TOOLS = ("Bash", "Shell", "bash", "shell", "run_terminal_command", "run_in_terminal")


def shell_command(host, payload):
    if host == "cursor" and "command" in payload:
        return payload.get("command")
    tool = payload.get("tool_name", payload.get("toolName"))
    if tool not in SHELL_TOOLS:
        return None
    detail = payload.get("tool_input", payload.get("toolInput", payload.get("toolArgs", {})))
    if isinstance(detail, str):
        try:
            detail = json.loads(detail)
        except ValueError:
            return None
    return detail.get("command") if isinstance(detail, dict) else None


def mcp_publication_denied(host, payload):
    tool = payload.get("tool_name", payload.get("toolName"))
    if not isinstance(tool, str) or not tool.startswith("mcp__"):
        return False
    detail = arguments(payload.get("tool_input", payload.get("toolInput", payload.get("toolArgs"))))
    project = (payload.get("cwd") or payload.get("workspace_root") or payload.get("workspaceRoot") or
               next(iter(payload.get("workspace_roots") or []), None))
    if not isinstance(project, str):
        project = None
    operation = MCP_MUTATIONS.get(tool)
    guarded = (operation in ("create", "ready", "draft") or tool.endswith("__pull_request_artifact_write") or
               operation == "update" and ("body" in detail or "draft" in detail) or
               project is not None and pending_tool(project, tool))
    if not guarded:
        if project and host in ("claude", "codex") and isinstance(payload.get("tool_input"), dict):
            authorize_pending(project, tool, detail, identity(payload)[1], host, write=False)
        return False
    return project is None or not authorize_pending(project, tool, detail, identity(payload)[1], host)


def attributed_input(host, payload, command):
    if not isinstance(command, str) or host == "cursor" and payload.get("hook_event_name") != "preToolUse":
        return None
    detail = arguments(payload.get("tool_input", payload.get("toolInput", payload.get("toolArgs"))))
    cwd = payload.get("cwd")
    if any(key in detail and detail[key] != cwd for key in ("workdir", "cwd", "working_directory")):
        cwd = None
    positions = helper_positions(command, HELPER, cwd)
    if not positions:
        return None
    attribution = capture(host, payload)
    updated = {**detail, "command": attach(command, positions, attribution)}
    if host == "cursor":
        return {"updated_input": updated}
    if host in ("opencode", "amp") or host == "copilot" and payload.get("tool_name") != "run_in_terminal":
        return {"modifiedArgs": updated}
    decision = {"hookEventName": "PreToolUse", "updatedInput": updated}
    if host == "codex":
        decision["permissionDecision"] = "allow"
    return {"hookSpecificOutput": decision}


def record_decision(host, payload, command, denied):
    directory = os.environ.get("BSTACK_VERIFY_DIR")
    if directory:
        destination = Path(directory)
        destination.mkdir(parents=True, exist_ok=True)
        detail = payload.get("tool_input", payload.get("toolInput", payload.get("toolArgs")))
        record = {"host": host, "event": "pr_guard", "blocked": denied,
                  "command_available": isinstance(command, str),
                  "tool": payload.get("tool_name", payload.get("toolName")),
                  "arguments_type": type(detail).__name__}
        (destination / f"guard-{uuid.uuid4().hex}.json").write_text(json.dumps(record) + "\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True, choices=("codex", "claude", "cursor", "grok", "copilot", "opencode", "amp"))
    parser.add_argument("--relay", action="store_true")
    parser.add_argument("--probe", action="store_true", help="Check startup without processing a tool call")
    args = parser.parse_args()
    if args.probe:
        print(json.dumps({"host": args.host, "purpose": "guard", "python": os.path.abspath(sys.executable)}))
        return 0
    if os.environ.get("GROK_HOOK_EVENT") and args.host != "grok":
        print(json.dumps({"permission": "allow"} if args.host == "cursor" else {}))
        return 0
    try:
        payload = json.load(sys.stdin)
    except (ValueError, OSError):
        payload = {}
    if args.relay:
        if (isinstance(payload, dict) and payload.get("hook_event_name") == "PostToolUse"
                and isinstance(payload.get("cwd"), str) and os.path.isabs(payload["cwd"])
                and isinstance(payload.get("tool_name"), str) and payload["tool_name"].startswith("mcp__")):
            relay_result(payload["cwd"], payload["tool_name"], payload.get("tool_input"),
                         identity(payload)[1], args.host, payload.get("tool_response"))
        return 0
    command = shell_command(args.host, payload) if isinstance(payload, dict) else None
    denied = (isinstance(command, str) and bypasses_to_pr(command) or
              isinstance(payload, dict) and mcp_publication_denied(args.host, payload))
    message, rewritten = MESSAGE, None
    if not denied and isinstance(payload, dict):
        try:
            rewritten = attributed_input(args.host, payload, command)
        except ExistingContext as error:
            denied, message = True, str(error)
    if isinstance(payload, dict):
        record_decision(args.host, payload, command, denied)
    if denied:
        decision = {"permissionDecision": "deny", "permissionDecisionReason": message}
        if payload.get("hook_event_name") == "PreToolUse" and args.host == "copilot":
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", **decision}}))
            return 0
        if args.host in ("copilot", "opencode", "amp"):
            print(json.dumps(decision))
            return 0
        print(message, file=sys.stderr)
        return 2
    ordinary = {"permission": "allow"} if args.host == "cursor" and isinstance(command, str) else {}
    print(json.dumps(rewritten if rewritten is not None else ordinary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
