import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import select
import sys
import termios
import time
import uuid

import review_actions


MAX_BYTES = 50 * 1024 * 1024


class BridgeError(ValueError):
    pass


def atomic_json(path, value):
    data = (json.dumps(value, ensure_ascii=False) + "\n").encode()
    if len(data) > MAX_BYTES:
        raise BridgeError("Bridge payload exceeds 50 MiB")
    temporary = path.with_name(path.name + ".tmp")
    with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        stream.write(data)
    os.replace(temporary, path)


def read_payload(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise BridgeError("Invalid bridge payload file")
    return json.loads(path.read_text())


def file_digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def bundle_identity(directory, body_file=None):
    if directory is None:
        return None
    directory = Path(directory).resolve()
    bundle_path = directory / "bundle.json"
    bundle = read_payload(bundle_path)
    files = dict(bundle["files"])
    if body_file is not None:
        body_file = Path(body_file).resolve()
        if not body_file.is_relative_to(directory):
            raise BridgeError("Publication body must belong to its bundle")
        files[str(body_file.relative_to(directory))] = file_digest(body_file)
    for name, expected in files.items():
        path = directory / name
        if path.is_symlink() or not path.resolve().is_relative_to(directory) or file_digest(path) != expected:
            raise BridgeError("Prepared publication files changed")
    return {"directory": str(directory), "digest": file_digest(bundle_path), "files": files}


def intact_identity(identity):
    if isinstance(identity, dict) and identity.get("kind") == "review_action":
        return review_actions.intact(identity)
    if not isinstance(identity, dict):
        return False
    directory = Path(identity["directory"])
    if file_digest(directory / "bundle.json") != identity["digest"]:
        return False
    for name, expected in identity["files"].items():
        path = directory / name
        if path.is_symlink() or not path.resolve().is_relative_to(directory) or file_digest(path) != expected:
            return False
    return True


def valid_publication(request):
    if isinstance(request.get("bundle"), dict) and request["bundle"].get("kind") == "review_action":
        return review_actions.valid(request)
    if not intact_identity(request.get("bundle")):
        return False
    directory = Path(request["bundle"]["directory"])
    bundle = read_payload(directory / "bundle.json")
    state = read_payload(directory / "publication.json")
    binding = request["binding"]
    if (binding["repo"] != bundle["repo"] or binding["host"] != bundle["host"]
            or binding["profile"] not in {"github", "codex"}):
        return False
    codex = binding["profile"] == "codex"
    owner, repo = bundle["repo"].split("/")
    expected = {"repository_full_name": bundle["repo"]} if codex else {"owner": owner, "repo": repo}
    operation = request["operation"]
    if operation == "ready" and bundle["retainDraft"]:
        return False
    if operation in {"create", "body"}:
        body_file = directory / request["body_file"]
        if str(body_file.relative_to(directory)) not in request["bundle"]["files"]:
            return False
        body = body_file.read_text()
        body_hash = hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        if state.get("lastMutation", {}).get("bodyHash") != body_hash:
            return False
        expected["body"] = body
    if operation == "create":
        expected.update({key: bundle[key] for key in ("title", "base", "head")})
        expected["draft"] = True
        suffix = "create_pull_request"
    else:
        number = (state.get("pr") or {}).get("number") or (state.get("previous") or {}).get("number")
        if type(number) is not int:
            return False
        expected["pr_number" if codex else "pullNumber"] = number
        suffix = "update_pull_request"
        if operation in {"ready", "draft"}:
            if codex:
                suffix = "mark_pull_request_ready_for_review" if operation == "ready" else "convert_pull_request_to_draft"
            else:
                expected["draft"] = operation == "draft"
        elif operation != "body":
            return False
    prefix = "mcp__codex_apps__github_" if codex else f"mcp__{binding['server']}__"
    attempt = state.get("lastMutation", {})
    if "method" in attempt:
        if (attempt["method"] != "mcp" or attempt.get("profile") != binding["profile"]
                or attempt.get("server") != binding["server"]
                or attempt.get("target") != {"host": bundle["host"], "repo": bundle["repo"], "head": read_payload(directory / "scan.json")["target"]["head"]["sha"]}):
            return False
        compiled = {"tool": prefix + suffix, "arguments": expected, "binding": binding}
        expected_digest = hashlib.sha256(json.dumps(compiled, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
        if attempt.get("requestDigest") != expected_digest:
            return False
    return request["tool"] == prefix + suffix and request["arguments"] == expected


def pending_tool(project, tool):
    root = Path(project).resolve() / ".bstack/publication/bridges"
    if any(path.is_symlink() for path in (root, root.parent, root.parent.parent)):
        return False
    for pending in root.glob("*/pending.json"):
        try:
            request = read_payload(pending)
            if request.get("write") and request.get("tool") == tool:
                return True
        except (OSError, ValueError, TypeError):
            continue
    return False



def active_bridge(directory):
    path = directory / ".alive.lock"
    if path.is_symlink() or not path.is_file():
        return False
    try:
        with path.open("r") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            return False
    except OSError:
        return False

def authorize_pending(project, tool, arguments, call_id, host):
    if not isinstance(call_id, str) or not call_id or not isinstance(arguments, dict):
        return False
    root = Path(project).resolve() / ".bstack/publication/bridges"
    if any(path.is_symlink() for path in (root, root.parent, root.parent.parent)) or not root.exists():
        return False
    matches = []
    for pending in root.glob("*/pending.json"):
        try:
            request = read_payload(pending)
            if (request.get("write") and request.get("tool") == tool and request.get("arguments") == arguments
                    and request.get("expires", 0) > time.time() and pending.parent.resolve().is_relative_to(root)):
                if active_bridge(pending.parent):
                    matches.append(pending)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    if len(matches) != 1:
        return False
    pending = matches[0]
    try:
        if pending.parent.is_symlink() or (pending.parent / ".dispatch.lock").is_symlink():
            return False
        with (pending.parent / ".dispatch.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            request = read_payload(pending)
            if (request.get("reserved") or request.get("expires", 0) <= time.time()
                    or request["tool"] != tool or request["arguments"] != arguments
                    or not active_bridge(pending.parent) or not valid_publication(request)):
                return False
            request["reserved"] = {"call_id": call_id, "host": host}
            atomic_json(pending, request)
            return True
    except (OSError, ValueError, KeyError, TypeError):
        return False


class HostBridge:
    def __init__(self, project, timeout=180, stdin=None, stdout=None):
        self.stdin, self.stdout = stdin or sys.stdin, stdout or sys.stdout
        self.project = Path(project).resolve()
        self.timeout = timeout
        self.sequence = 0
        self.total_bytes = 0
        self.native_writes = 0
        self.workflow_writes = 0
        self.run_id = uuid.uuid4().hex
        root = Path(project).resolve() / ".bstack/publication/bridges"
        if any(path.is_symlink() for path in (root, root.parent, root.parent.parent)):
            raise BridgeError("Private bridge directories must not be symlinks")
        self.directory = root / self.run_id
        self.directory.mkdir(parents=True, mode=0o700)
        root.chmod(0o700)
        self.lifetime = os.open(self.directory / ".alive.lock", os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
        fcntl.flock(self.lifetime, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.terminal = None
        if self.stdin.isatty():
            self.terminal = termios.tcgetattr(self.stdin.fileno())
            settings = termios.tcgetattr(self.stdin.fileno())
            settings[3] &= ~(termios.ECHO | termios.ICANON)
            termios.tcsetattr(self.stdin.fileno(), termios.TCSANOW, settings)

    def close(self):
        (self.directory / "pending.json").unlink(missing_ok=True)
        if self.lifetime is not None:
            os.close(self.lifetime)
            self.lifetime = None
        if self.terminal is not None:
            termios.tcsetattr(self.stdin.fileno(), termios.TCSANOW, self.terminal)
            self.terminal = None

    def frame(self, value):
        self.stdout.write(json.dumps(value) + "\n")
        self.stdout.flush()

    def exchange(self, tool, arguments, *, operation, write=False, bundle=None, body_file=None, binding=None, review=None):
        self.sequence += 1
        identity = f"{self.run_id}-{self.sequence}"
        request_file = self.directory / f"request-{self.sequence}.json"
        response_file = self.directory / f"response-{self.sequence}.json"
        request = {"version": 1, "id": identity, "pid": os.getpid(), "expires": time.time() + self.timeout,
                   "operation": operation, "tool": tool, "arguments": arguments, "write": write,
                   "bundle": review_actions.identity(review["directory"], review["action_id"], self.project) if review else bundle_identity(bundle, body_file), "reserved": None, "binding": binding,
                   "body_file": str(Path(body_file).resolve().relative_to(Path(bundle).resolve())) if body_file else None}
        if review and not valid_publication(request):
            raise BridgeError("Review action does not match the intact assessment and sending journal")
        atomic_json(request_file, request)
        if write:
            atomic_json(self.directory / "pending.json", request)
        self.frame({"kind": "request", "id": identity, "file": str(request_file), "response_file": str(response_file)})
        try:
            deadline = time.monotonic() + self.timeout
            line = bytearray()
            while not line.endswith(b"\n"):
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not select.select([self.stdin], [], [], remaining)[0]:
                    raise BridgeError("Host bridge timed out; an outstanding write may have succeeded")
                byte = os.read(self.stdin.fileno(), 1)
                if not byte or len(line) >= 4096:
                    raise BridgeError("Host bridge closed or returned an invalid frame")
                line.extend(byte)
            frame = json.loads(line)
            if frame != {"kind": "response", "id": identity, "file": str(response_file)}:
                raise BridgeError("Host bridge response does not match the pending request")
            self.total_bytes += response_file.stat().st_size
            if self.total_bytes > 250 * 1024 * 1024:
                raise BridgeError("Host bridge exceeded 250 MiB of response data")
            response = read_payload(response_file)
            if (set(response) != {"id", "tool", "arguments", "call_id", "result"} or response["id"] != identity
                    or response["tool"] != tool or response["arguments"] != arguments
                    or response["call_id"] is not None and (not isinstance(response["call_id"], str) or not response["call_id"])):
                raise BridgeError("Host receipt does not match the dispatched tool and arguments")
            if write:
                pending = read_payload(self.directory / "pending.json")
                if not intact_identity(pending["bundle"]):
                    raise BridgeError("Prepared publication changed while the host call was pending")
                if pending.get("reserved"):
                    if pending["reserved"]["call_id"] != response["call_id"]:
                        raise BridgeError("Host receipt does not match the reserved native call")
                    self.native_writes += 1
                else:
                    self.workflow_writes += 1
            return response["result"]
        finally:
            (self.directory / "pending.json").unlink(missing_ok=True)
            request_file.unlink(missing_ok=True)
            response_file.unlink(missing_ok=True)

    def finish(self, result):
        result = {**result, "hostBridge": {"nativeVerifiedWrites": self.native_writes,
                                            "workflowVerifiedWrites": self.workflow_writes}}
        path = self.directory / "result.json"
        atomic_json(path, result)
        self.frame({"kind": "result", "file": str(path)})


def main():
    parser = argparse.ArgumentParser(description="Validate one prepared host publication call")
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--tool", required=True)
    parser.add_argument("--arguments", type=Path, required=True)
    parser.add_argument("--call-id", required=True)
    parser.add_argument("--host", required=True)
    args = parser.parse_args()
    allowed = authorize_pending(args.project, args.tool, read_payload(args.arguments), args.call_id, args.host)
    print(json.dumps({"allowed": allowed}))
    return 0 if allowed else 1


if __name__ == "__main__":
    raise SystemExit(main())
