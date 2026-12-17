from collections.abc import Mapping
from dataclasses import dataclass
import hashlib
import json
import os
import re
import shutil
import tempfile
import time
from pathlib import Path
from types import MappingProxyType


METHODS = ("cli", "gh-rest", "gh-graphql", "rest", "graphql", "mcp")
GH_METHODS = frozenset({"cli", "gh-rest", "gh-graphql"})
READS = frozenset({"refs", "inventory", "metadata", "compare", "files", "comments", "reviews", "inline", "checks", "policy", "actor", "artifact_read"})
WRITES = frozenset({"create", "body", "attach", "ready", "draft", "review", "reply", "comment", "reaction", "artifact"})
OPERATIONS = READS | WRITES | {"read"}


@dataclass(frozen=True)
class Method:
    name: str
    profile: str = "github"
    server: str = "github"

    def record(self):
        return {"method": self.name, **({"profile": self.profile, "server": self.server} if self.name == "mcp" else {})}


def method(value, profile="github", server="github"):
    if isinstance(value, str):
        value = {"method": value}
    if not isinstance(value, dict) or set(value) - {"method", "profile", "server"}:
        raise ValueError("A GitHub route must be a method name or a method/profile/server object")
    name = value.get("method")
    if name not in METHODS:
        raise ValueError("GitHub methods are " + ", ".join(METHODS))
    profile, server = value.get("profile", profile), value.get("server", server)
    if profile not in {"github", "codex"} or not isinstance(server, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", server):
        raise ValueError("Use the github or codex MCP profile and a literal server name")
    if name != "mcp" and ("profile" in value or "server" in value):
        raise ValueError("Only MCP routes accept profile and server")
    return Method(name, profile, server)


def parse_routes(values=(), read_transport=None):
    result = {}
    for value in values or ():
        operation, separator, name = value.partition("=")
        if not separator or operation not in OPERATIONS or name not in METHODS:
            raise ValueError("Use --route OP=METHOD with a supported operation and method")
        if operation in result and result[operation] != name:
            raise ValueError(f"Conflicting routes for {operation}")
        result[operation] = name
    if read_transport is not None:
        if "read" in result and result["read"] != read_transport:
            raise ValueError("--read-transport conflicts with --route read")
        result["read"] = read_transport
    return result


@dataclass(frozen=True)
class WritePolicy:
    mode: str
    allowed_by_operation: Mapping[str, tuple[str, ...]]

    @classmethod
    def from_settings(cls, settings):
        mode = settings.get("github_writes", "auto")
        allowed = settings.get("github_write_methods", {})
        if mode not in ("auto", "mcp", "off"):
            raise ValueError("Invalid github_writes. Use auto, mcp or off.")
        if not isinstance(allowed, dict) or set(allowed) - WRITES:
            raise ValueError("github_write_methods must map GitHub write operations to method lists")
        if any(not isinstance(names, list) or any(name not in METHODS for name in names) for names in allowed.values()):
            raise ValueError("Use lists of GitHub methods in github_write_methods. Supported methods are " + ", ".join(METHODS))
        return cls(mode, MappingProxyType({key: tuple(dict.fromkeys(names)) for key, names in allowed.items()}))

    def allows(self, operation, name):
        if operation not in WRITES:
            return operation in OPERATIONS
        return (self.mode != "off" and (self.mode != "mcp" or name == "mcp")
                and name in self.allowed_by_operation.get(operation, METHODS))

    def requires_mcp(self, operation):
        return (operation in WRITES and self.allows(operation, "mcp")
                and (self.mode == "mcp" or self.allowed_by_operation.get(operation) == ("mcp",)))

    def record(self):
        result = {} if self.mode == "auto" else {"github_writes": self.mode}
        if self.allowed_by_operation:
            result["github_write_methods"] = {op: list(names) for op, names in self.allowed_by_operation.items()}
        return result


@dataclass(frozen=True)
class Routes:
    default: Method
    overrides: object
    excluded: frozenset
    policy: WritePolicy

    @classmethod
    def from_settings(cls, settings=None):
        settings = settings or {}
        profile, server = settings.get("mcp_profile", "github"), settings.get("mcp_server", "github")
        supplied = settings.get("routes", {})
        excluded = settings.get("exclude_methods", [])
        if not isinstance(supplied, dict) or set(supplied) - OPERATIONS:
            raise ValueError("Unknown GitHub route operation")
        if not isinstance(excluded, (list, tuple, set, frozenset)) or any(value not in METHODS for value in excluded):
            raise ValueError("exclude_methods must contain supported GitHub method names")
        return cls(method(settings.get("transport", "cli"), profile, server),
                   MappingProxyType({operation: method(value, profile, server) for operation, value in supplied.items()}),
                   frozenset(excluded), WritePolicy.from_settings(settings))

    @property
    def host_upload_allowed(self):
        return self.policy.mode == "auto" and "attach" not in self.policy.allowed_by_operation

    def allows(self, operation, name):
        return name not in self.excluded and self.policy.allows(operation, name)

    def requested(self, operation):
        if operation not in OPERATIONS:
            raise ValueError(f"Unknown GitHub operation: {operation}")
        fallback = self.overrides.get("read", self.default) if operation in READS else self.default
        if operation == "attach" and "cli" not in self.excluded:
            fallback = Method("cli")
        if self.policy.requires_mcp(operation):
            fallback = Method("mcp", self.default.profile, self.default.server)
        return self.overrides.get(operation, fallback)

    def for_operation(self, operation):
        selected = self.requested(operation)
        if selected.name in self.excluded:
            raise ValueError(f"GitHub method {selected.name} is excluded for {operation}; select an allowed route")
        if not self.policy.allows(operation, selected.name):
            raise ValueError(f"Project github_writes forbids {selected.name} for {operation}")
        return selected

    def needs(self, names, operations=OPERATIONS):
        for operation in operations:
            try:
                if self.for_operation(operation).name in names:
                    return True
            except ValueError:
                continue
        return False

    def needs_bridge(self, operations=OPERATIONS):
        return self.needs({"mcp"}, operations)


def settings_overrides(settings, values):
    result = dict(settings or {})
    for key in ("transport", "mcp_profile", "mcp_server", "bridge_timeout"):
        if values.get(key) is not None:
            result[key] = values[key]
    overrides = parse_routes(values.get("route"), values.get("read_transport"))
    if overrides:
        result["routes"] = {**result.get("routes", {}), **overrides}
    exclusions = values.get("exclude_method")
    allowed = values.get("allow_method") or []
    if exclusions is not None or allowed or values.get("no_gh"):
        inherited = set(result.get("exclude_methods", [])) - set(allowed)
        result["exclude_methods"] = sorted(inherited | set(exclusions or []) | (GH_METHODS if values.get("no_gh") else set()))
    Routes.from_settings(result)
    return result


def default_project():
    package = Path(__file__).resolve().parents[2]
    if package.name == "package" and package.parent.name == ".bstack":
        return package.parent.parent
    return Path.cwd()


def write_policy(project):
    root = Path(project).resolve()
    for directory in (root, *root.parents):
        path = directory / ".bstack/config.json"
        if path.parent.is_symlink() or path.is_symlink():
            raise ValueError(f"Cannot read github_writes through a symlink: {path}")
        try:
            settings = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            if (directory / ".git").exists():
                break
            continue
        if not isinstance(settings, dict):
            raise ValueError(f"Invalid GitHub settings in {path}")
        return WritePolicy.from_settings(settings)
    return WritePolicy.from_settings({})


def project_settings(project, settings, values):
    result = settings_overrides(settings, values)
    policy = write_policy(project)
    result.pop("github_writes", None)
    result.pop("github_write_methods", None)
    result.update(policy.record())
    if policy.mode == "mcp":
        if "mcp" in result.get("exclude_methods", ()):
            raise ValueError("Project github_writes requires MCP, but MCP is excluded")
        for operation, route in result.get("routes", {}).items():
            if operation in WRITES and method(route).name != "mcp":
                raise ValueError(f"Project github_writes requires MCP for {operation}. Remove the conflicting route.")
    return result


def add_arguments(parser, defaults=False):
    parser.add_argument("--with-mcp", action="store_true", help="Host can dispatch MCP tools alongside the other permitted methods")
    parser.add_argument("--transport", choices=METHODS, **({"default": "cli"} if defaults else {}))
    parser.add_argument("--read-transport", choices=METHODS)
    parser.add_argument("--route", action="append", default=[])
    parser.add_argument("--exclude-method", choices=METHODS, action="append")
    parser.add_argument("--allow-method", choices=METHODS, action="append")
    parser.add_argument("--no-gh", action="store_true")


def supports_operation(operation, selected):
    name = selected.name
    if operation == "attach":
        return name == "cli"
    if operation in {"artifact", "artifact_read"}:
        return name in {"cli", "rest", "gh-rest"} or name == "mcp" and selected.profile == "github"
    if operation in {"ready", "draft"}:
        return name not in {"rest", "gh-rest"}
    if operation == "compare":
        return name not in {"graphql", "gh-graphql"} and not (name == "mcp" and selected.profile == "github")
    return True


def rejected_response(detail):
    return re.match(r"(?i)^(?:(?:gh:|pull request (?:create|update|edit|ready) failed:)\s*)?"
                    r"HTTP(?:/\d(?:\.\d)?)?\s+(?:401|403|422)\b", detail) is not None


def alternate_allowed(attempt):
    if "alternateAllowed" in attempt:
        return attempt["alternateAllowed"] is True
    diagnostic = attempt.get("diagnostic") or ""
    if re.search(r"(?i)rate.limit|abuse|policy|suspended|saml|sso|blocked|access denied|<(!doctype|html|head|body)\b", diagnostic):
        return False
    codes = re.findall(r"(?i)\b(?:HTTP(?:/[12](?:\.\d)?)?|GitHub API error|unexpected status|non-200 OK status code|"
                       r"(?:POST|PUT|PATCH|DELETE) https://\S+)[ :]+([1-5]\d\d)\b", diagnostic)
    statuses = {int(code) for code in codes}
    if attempt.get("httpStatus") is not None:
        statuses.add(attempt["httpStatus"])
    if len(statuses) > 1:
        return False
    status = next(iter(statuses), None)
    if status == 403:
        return bool(re.search(r"(?i)\b(?:integration not permitted|resource not accessible by integration)\b", diagnostic))
    if status == 401:
        return bool(re.search(r"(?i)\b(?:no credentials|bad credentials|requires authentication|not logged in)\b", diagnostic))
    return status is None and attempt.get("errorCode") in {"gh_missing", "credentials_unavailable", "unsupported_capability"}


class Planner:
    def __init__(self, project, host, repo, routes, *, automatic=True, mcp=False, prefer_mcp_writes=False):
        self.root = Path(project).resolve() / ".bstack" / "publication" / "routes"
        self.routes = routes
        self.automatic = automatic
        self.mcp = mcp
        self.prefer_mcp_writes = prefer_mcp_writes
        self.host = host
        self.context = (host.lower(), repo.lower(), routes.default.profile, routes.default.server)
        self.trace = []
        self.preferred = {}
        self.unavailable = set()

    def _path(self, op):
        key = hashlib.sha256(json.dumps([*self.context, op]).encode()).hexdigest()
        if any(p.is_symlink() for p in (self.root, self.root.parent, self.root.parent.parent)):
            raise ValueError("Unsafe route cache")
        return self.root / (key + ".json")

    def _hint(self, op):
        if op in self.preferred:
            return self.preferred[op]
        try:
            path = self._path(op)
            if path.is_symlink() or not path.is_file() or path.stat().st_size > 256:
                return None
            value = json.loads(path.read_text())
            if 0 <= time.time() - value["at"] < 14 * 86400 and value["method"] in METHODS:
                return value["method"]
        except (OSError, KeyError, ValueError, TypeError, OverflowError):
            pass
        return None

    def verified(self, operation):
        hint = self._hint(operation)
        return bool(hint and any(item.name == hint for item in self.candidates(operation)))

    def candidates(self, operation):
        if operation not in OPERATIONS:
            raise ValueError(f"Unknown GitHub operation: {operation}")
        pinned = operation in self.routes.overrides or operation in READS and "read" in self.routes.overrides
        if pinned or not self.automatic or self.routes.policy.requires_mcp(operation):
            if not self.routes.policy.allows(operation, self.routes.requested(operation).name):
                return ()
            selected = self.routes.for_operation(operation)
            return (selected,) if supports_operation(operation, selected) else ()
        default = self.routes.default
        hint = self._hint(operation)
        result = []
        preferred = "mcp" if self.prefer_mcp_writes and operation in WRITES else None
        for name in dict.fromkeys((hint, preferred, default.name, "rest", "graphql", "mcp", "cli", "gh-graphql", "gh-rest")):
            if not name or not self.routes.allows(operation, name):
                continue
            if name in GH_METHODS and not shutil.which("gh"):
                continue
            if name == "mcp" and (not self.mcp or default.profile == "codex" and self.host != "github.com"):
                continue
            if name in {"rest", "graphql"}:
                keys = ("GH_TOKEN", "GITHUB_TOKEN") if self.host == "github.com" else ("GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN")
                if not any(os.environ.get(key) for key in keys):
                    continue
            selected = Method(name, default.profile, default.server)
            if supports_operation(operation, selected):
                result.append(selected)
        return tuple(sorted(result, key=lambda step: (operation, step) in self.unavailable))

    def _record(self, operation, selected, status):
        event = {"operation": operation, "method": selected.name, "status": status}
        if event not in self.trace:
            self.trace.append(event)

    def failed(self, operation, selected):
        self.unavailable.add((operation, selected))
        self._record(operation, selected, "unavailable")

    def remember(self, operation, selected):
        self._record(operation, selected, "verified")
        self.unavailable.discard((operation, selected))
        if selected.name == "mcp" and (selected.profile, selected.server) != self.context[2:]:
            return
        if self.preferred.get(operation) == selected.name:
            return
        self.preferred[operation] = selected.name
        try:
            path = self._path(operation)
            if not self.root.parent.parent.is_dir():
                return
            self.root.parent.mkdir(exist_ok=True, mode=0o700)
            self.root.mkdir(exist_ok=True, mode=0o700)
            with tempfile.NamedTemporaryFile(mode="w", dir=self.root, delete=False) as out:
                json.dump({"method": selected.name, "at": int(time.time())}, out)
            os.replace(out.name, path)
        except (ValueError, OSError):
            pass
