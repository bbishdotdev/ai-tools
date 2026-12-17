import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import select
import stat
import sys
import termios
import time
import uuid

sys.dont_write_bytecode = True
import review_actions
from routes import write_policy


MAX_BYTES = 50 * 1024 * 1024
READINESS_STAGES = {"readiness_ready": "ready", "readiness_draft": "draft", "readiness_rollback": "draft"}


class BridgeError(ValueError):
    pass


def atomic_json(path, value, *, exclusive=False):
    data = (json.dumps(value, ensure_ascii=False) + "\n").encode()
    if len(data) > MAX_BYTES:
        raise BridgeError("Bridge payload exceeds 50 MiB")
    temporary = path.with_name(path.name + ".tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
        if exclusive:
            os.link(temporary, path)
        else:
            os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def read_json(stream):
    data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise BridgeError("Bridge payload exceeds 50 MiB")
    return json.loads(data)


def read_payload(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise BridgeError("Invalid bridge payload file")
        return read_json(stream)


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


def can_promote(bundle, *, explicit=False):
    assessment = bundle["assessment"]
    return (assessment["complete"] is True and not assessment["findings"] and not assessment["missing"]
            and (not bundle["retainDraft"] or explicit and bundle["requestedDraft"] is True))


def same_payload(left, right):
    return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(right, sort_keys=True, allow_nan=False)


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
    attempt = state.get("lastMutation", {})
    stage = state.get("stage", "")
    explicit = stage in READINESS_STAGES
    if operation in {"ready", "draft"}:
        if (attempt.get("stage") != stage or attempt.get("method") != "mcp"
                or attempt.get("disposition") != "unknown" or state.get("supersededBy")):
            return False
        if explicit:
            if (operation != READINESS_STAGES[stage] or state.get("attempted") is not True
                    or not state.get("pr") or state.get("status") not in {"draft", "ready"}):
                return False
        elif stage != ("marking_ready" if operation == "ready" else "returning_to_draft"):
            return False
    elif explicit:
        return False
    if operation == "ready" and not can_promote(bundle, explicit=explicit):
        return False
    if operation in {"create", "body"}:
        body_file = directory / request["body_file"]
        if str(body_file.relative_to(directory)) not in request["bundle"]["files"]:
            return False
        body = body_file.read_bytes().decode("utf-8")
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
        elif operation == "artifact":
            if (codex or stage != "publishing_artifact" or attempt.get("method") != "mcp"
                    or attempt != state.get("artifactPending") or state.get("supersededBy")
                    or attempt.get("disposition") != "unknown" or not state.get("pr")
                    or request.get("body_file") != "artifact.json" or "artifact.json" not in request["bundle"]["files"]):
                return False
            root = Path(__file__).resolve().parents[2]
            sys.path[:0] = [str(root / "github"), str(root / "shared")]
            try:
                from pr_artifacts import mcp_arguments, report, TransportError
            finally:
                del sys.path[:2]
            head = read_payload(directory / "scan.json")["target"]["head"]["sha"]
            doc = read_payload(directory / "artifact.json")
            if doc["type"] == "generic" and "report.md" not in bundle["files"]:
                return False
            markdown = (directory / "report.md").read_text() if doc["type"] == "generic" else None
            try:
                if doc != report(directory, bundle, head, markdown=markdown) or doc["name"] != attempt["name"]:
                    return False
                expected = mcp_arguments(bundle["repo"], number, doc, attempt["mode"])
            except TransportError:
                return False
            suffix = "pull_request_artifact_write"
        elif operation != "body":
            return False
    prefix = "mcp__codex_apps__github_" if codex else f"mcp__{binding['server']}__"
    if "method" in attempt:
        if (attempt["method"] != "mcp" or attempt.get("profile") != binding["profile"]
                or attempt.get("server") != binding["server"]
                or attempt.get("target") != {"host": bundle["host"], "repo": bundle["repo"], "head": read_payload(directory / "scan.json")["target"]["head"]["sha"]}):
            return False
        compiled = {"tool": prefix + suffix, "arguments": expected, "binding": binding}
        if explicit:
            compiled.update(stage=stage, bodyHash=state["lastBodyHash"])
        expected_digest = hashlib.sha256(json.dumps(compiled, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
        if attempt.get("requestDigest") != expected_digest:
            return False
    return request["tool"] == prefix + suffix and same_payload(request["arguments"], expected)


def bridge_root(project):
    root = Path(project).resolve() / ".bstack/publication/bridges"
    if any(path.is_symlink() for path in (root, root.parent, root.parent.parent)):
        raise BridgeError("Private bridge directories must not be symlinks")
    return root


def pending_tool(project, tool):
    try:
        root = bridge_root(project)
    except BridgeError:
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
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)) as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            return False
    except OSError:
        return False


@contextmanager
def dispatch_lock(directory, *, wait=False):
    if directory.is_symlink():
        raise BridgeError("Invalid bridge directory")
    descriptor = os.open(directory / ".dispatch.lock", os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def matching_pending(project, tool, arguments, write=None, reservation=None):
    root = bridge_root(project)
    matches = []
    for pending in root.glob("*/pending.json"):
        try:
            request = read_payload(pending)
            if (isinstance(request, dict) and (write is None or request.get("write") is write)
                    and (write is True or request.get("reserved") == reservation)
                    and request.get("tool") == tool and same_payload(request.get("arguments"), arguments)
                    and request.get("expires", 0) > time.time() and not pending.parent.is_symlink()
                    and active_bridge(pending.parent)):
                matches.append(pending)
        except (OSError, ValueError, TypeError):
            continue
    return matches[0] if len(matches) == 1 else None


def authorize_pending(project, tool, arguments, call_id, host, *, write=True):
    if not isinstance(call_id, str) or not call_id or not isinstance(arguments, dict):
        return False
    try:
        pending = matching_pending(project, tool, arguments, write)
        if not pending:
            return False
        with dispatch_lock(pending.parent):
            request = read_payload(pending)
            if (request.get("reserved") or request.get("expires", 0) <= time.time()
                    or response_path(pending.parent, request["id"]).exists()
                    or request["tool"] != tool or not same_payload(request["arguments"], arguments)
                    or request["write"] is not write or not active_bridge(pending.parent)
                    or not write and request.get("mode") != "file"):
                return False
            if write:
                if not valid_publication(request):
                    return False
                if request["operation"] != "review_action" and not write_policy(project).allows(request["operation"], "mcp"):
                    return False
            request["reserved"] = {"call_id": call_id, "host": host}
            atomic_json(pending, request)
            return True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def relay_result(project, tool, arguments, call_id, host, result):
    if not isinstance(call_id, str) or not call_id or not isinstance(arguments, dict):
        return
    try:
        pending = matching_pending(project, tool, arguments, reservation={"host": host, "call_id": call_id})
        if not pending:
            return
        request = read_payload(pending)
        if request.get("mode") != "file" or request["tool"] != tool or not same_payload(request["arguments"], arguments):
            return
        if isinstance(result, str):
            result = json.loads(result)
        if isinstance(result, list):
            rows = all(isinstance(row, dict) and "type" not in row and "error" not in row for row in result)
            result = {"structuredContent" if rows else "content": result}
        if not isinstance(result, dict) or not result:
            return
        if not {"content", "structuredContent", "isError"}.intersection(result):
            if "error" in result:
                return
            result = {"structuredContent": result}
        respond(project, request["id"], result, call_id, native_host=host)
    except (OSError, ValueError, KeyError, TypeError):
        return


def response_path(directory, identity):
    match = re.fullmatch(r"([0-9a-f]{32})-([1-9][0-9]*)", identity)
    if not match or match[1] != directory.name:
        raise BridgeError("Invalid bridge request ID")
    return directory / f"response-{match[2]}.json"


def respond(project, identity, result, call_id=None, *, native_host=None):
    if not isinstance(result, dict) or call_id == "":
        raise BridgeError("Expected a JSON tool result object and a nonempty call ID if supplied")
    directory = bridge_root(project) / identity.partition("-")[0]
    response = response_path(directory, identity)
    with dispatch_lock(directory):
        request = read_payload(directory / f"request-{identity.partition('-')[2]}.json")
        if request["id"] != identity or request.get("mode") != "file" or not active_bridge(directory):
            raise BridgeError("No live file bridge for this request")
        if request["write"] or native_host:
            pending = read_payload(directory / "pending.json")
            reserved = pending.pop("reserved")
            if native_host and reserved != {"host": native_host, "call_id": call_id}:
                raise BridgeError("Unmatched native tool result")
            if not same_payload({**pending, "reserved": None}, request) or (request["write"] and not intact_identity(request["bundle"])):
                raise BridgeError("Pending publication changed")
            if reserved:
                if call_id is not None and call_id != reserved["call_id"]:
                    raise BridgeError("Host receipt does not match the reserved native call")
                call_id = reserved["call_id"]
        if request["expires"] <= time.time():
            raise BridgeError("Bridge request expired")
        atomic_json(response, {"id": identity, "tool": request["tool"], "arguments": request["arguments"],
                               "call_id": call_id, "result": result}, exclusive=True)


def local_mcp(host, routes, args, operations, connection):
    raw = os.environ.get("BSTACK_GITHUB_MCP_STDIO")
    if (not raw or args.with_mcp or getattr(args, "media_method", None) == "host"
            or "mcp" in routes.excluded or routes.default.profile != "github" or routes.default.server != "github"
            or any(route.name == "mcp" and (route.profile, route.server) != ("github", "github")
                   for route in routes.overrides.values())):
        return None
    required = routes.needs_bridge(operations)
    if "transport" in connection and not required:
        return None
    if host.lower() != os.environ.get("BSTACK_GITHUB_MCP_HOST", "github.com").lower():
        if required:
            raise BridgeError("The local GitHub MCP server is configured for another host")
        return None
    try:
        argv = json.loads(raw)
    except ValueError:
        argv = None
    if (not isinstance(argv, list) or not argv or any(not isinstance(arg, str) or "\0" in arg for arg in argv)
            or not Path(argv[0]).is_absolute()):
        raise BridgeError("BSTACK_GITHUB_MCP_STDIO must be a JSON argument array starting with an absolute executable path")
    return host, argv


class HostBridge:
    def __init__(self, project, timeout=180, stdin=None, stdout=None, mode="stdio", *, local=None):
        if mode not in ("stdio", "file"):
            raise BridgeError("Expected stdio or file bridge mode")
        self.mode = mode
        self.stdin, self.stdout = stdin or sys.stdin, stdout or sys.stdout
        self.project = Path(project).resolve()
        self.timeout = timeout
        self.sequence = 0
        self.total_bytes = 0
        self.native_writes = 0
        self.workflow_writes = 0
        self.run_id = uuid.uuid4().hex
        self.local = None
        if local:
            from mcp_stdio import StdioClient
            self.local_host, argv = local
            self.local = StdioClient(argv, timeout, MAX_BYTES)
            return
        root = bridge_root(project)
        self.directory = root / self.run_id
        self.directory.mkdir(parents=True, mode=0o700)
        root.chmod(0o700)
        (self.directory / ".dispatch.lock").touch(mode=0o600, exist_ok=False)
        self.lifetime = os.open(self.directory / ".alive.lock", os.O_RDWR | os.O_CREAT | os.O_EXCL, 0o600)
        fcntl.flock(self.lifetime, fcntl.LOCK_EX | fcntl.LOCK_NB)
        self.terminal = None
        if self.mode == "stdio" and self.stdin.isatty():
            self.terminal = termios.tcgetattr(self.stdin.fileno())
            settings = termios.tcgetattr(self.stdin.fileno())
            settings[3] &= ~(termios.ECHO | termios.ICANON)
            termios.tcsetattr(self.stdin.fileno(), termios.TCSANOW, settings)

    def close(self):
        if self.local:
            self.local.close()
            return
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

    def wait_for_response(self, identity, response_file):
        deadline = time.monotonic() + self.timeout
        line = bytearray()
        while not line.endswith(b"\n"):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise BridgeError("Host bridge timed out; an outstanding write may have succeeded")
            if self.mode == "file":
                if response_file.exists():
                    return
                time.sleep(min(remaining, 0.05))
                continue
            if not select.select([self.stdin], [], [], remaining)[0]:
                continue
            byte = os.read(self.stdin.fileno(), 1)
            if not byte or len(line) >= 4096:
                raise BridgeError("Host bridge closed or returned an invalid frame")
            line.extend(byte)
        if json.loads(line) != {"kind": "response", "id": identity, "file": str(response_file)}:
            raise BridgeError("Host bridge response does not match the pending request")

    def exchange(self, tool, arguments, *, operation, write=False, bundle=None, body_file=None, binding=None, review=None):
        self.sequence += 1
        identity = f"{self.run_id}-{self.sequence}"
        request = {"version": 1, "id": identity, "pid": os.getpid(), "expires": time.time() + self.timeout,
                   "operation": operation, "tool": tool, "arguments": arguments, "write": write,
                   "bundle": review_actions.identity(review["directory"], review["action_id"], self.project) if review else bundle_identity(bundle, body_file), "reserved": None, "binding": binding,
                   "body_file": str(Path(body_file).resolve().relative_to(Path(bundle).resolve())) if body_file else None}
        if self.local:
            prefix = "mcp__github__"
            if (not binding or binding.get("host") != self.local_host or binding.get("server") != "github"
                    or binding.get("profile") != "github" or not tool.startswith(prefix)):
                raise BridgeError("Unexpected binding for the local GitHub MCP server")
            if write and (not valid_publication(request)
                          or not review and not write_policy(self.project).allows(operation, "mcp")):
                raise BridgeError("Local MCP write does not match the permitted publication")
            result = self.local.call(tool[len(prefix):], arguments)
            if write and not intact_identity(request["bundle"]):
                raise BridgeError("Prepared publication changed during the local MCP call")
            return result
        request_file = self.directory / f"request-{self.sequence}.json"
        response_file = self.directory / f"response-{self.sequence}.json"
        if review and not valid_publication(request):
            raise BridgeError("Review action does not match the intact assessment and sending journal")
        if self.mode == "file":
            request["mode"] = self.mode
        try:
            atomic_json(request_file, request)
            if write or (self.mode == "file" and tool.startswith("mcp__")):
                atomic_json(self.directory / "pending.json", request)
            self.frame({"kind": "request", "id": identity, "file": str(request_file), "response_file": str(response_file)})
            self.wait_for_response(identity, response_file)
            self.total_bytes += response_file.lstat().st_size
            if self.total_bytes > 250 * 1024 * 1024:
                raise BridgeError("Host bridge exceeded 250 MiB of response data")
            response = read_payload(response_file)
            if (not isinstance(response, dict) or set(response) != {"id", "tool", "arguments", "call_id", "result"} or response["id"] != identity
                    or response["tool"] != tool or not same_payload(response["arguments"], arguments)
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
            with dispatch_lock(self.directory, wait=True):
                (self.directory / "pending.json").unlink(missing_ok=True)
                request_file.unlink(missing_ok=True)
                response_file.unlink(missing_ok=True)

    def finish(self, result):
        if self.local:
            self.frame(result)
            return
        result = {**result, "hostBridge": {"nativeVerifiedWrites": self.native_writes,
                                            "workflowVerifiedWrites": self.workflow_writes}}
        path = self.directory / "result.json"
        atomic_json(path, result)
        self.frame({"kind": "result", "file": str(path)})


def main():
    if sys.argv[1:2] == ["respond"]:
        parser = argparse.ArgumentParser(prog="bridge.py respond", description="Return one raw JSON tool result to a running file bridge")
        parser.add_argument("--project", type=Path, required=True)
        parser.add_argument("--id", required=True)
        parser.add_argument("--result", type=Path, help="Read the tool result from this file instead of stdin")
        parser.add_argument("--call-id")
        args = parser.parse_args(sys.argv[2:])
        try:
            result = read_payload(args.result) if args.result else read_json(sys.stdin.buffer)
            respond(args.project, args.id, result, args.call_id)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            parser.exit(1, f"Cannot deliver host response: {exc}\n")
        print(json.dumps({"delivered": args.id}))
        return 0
    parser = argparse.ArgumentParser(description="Validate one prepared host publication call",
                                     epilog="Use bridge.py respond --help to answer a file bridge request.")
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
