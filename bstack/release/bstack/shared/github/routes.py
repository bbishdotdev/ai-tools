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
class Routes:
    default: Method
    overrides: object
    excluded: frozenset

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
                   MappingProxyType({operation: method(value, profile, server) for operation, value in supplied.items()}), frozenset(excluded))

    def for_operation(self, operation):
        if operation not in OPERATIONS:
            raise ValueError(f"Unknown GitHub operation: {operation}")
        fallback = self.overrides.get("read", self.default) if operation in READS else self.default
        if operation == "attach" and "cli" not in self.excluded:
            fallback = Method("cli")
        selected = self.overrides.get(operation, fallback)
        if selected.name in self.excluded:
            raise ValueError(f"GitHub method {selected.name} is excluded for {operation}; select an allowed route")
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


def mcp_writes_required(project):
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
        if not isinstance(settings, dict) or settings.get("github_writes", "auto") not in ("auto", "mcp"):
            raise ValueError(f"Invalid github_writes in {path}. Use auto or mcp.")
        return settings.get("github_writes") == "mcp"
    return False


def project_settings(project, settings, values):
    return apply_write_policy(settings_overrides(settings, values), mcp_writes_required(project))


def apply_write_policy(result, require_mcp):
    if not require_mcp:
        return result
    routes = dict(result.get("routes", {}))
    if "mcp" in result.get("exclude_methods", ()):
        raise ValueError("Project github_writes requires MCP, but MCP is excluded")
    for operation in sorted(WRITES):
        if method(routes.setdefault(operation, "mcp")).name != "mcp":
            raise ValueError(f"Project github_writes requires MCP for {operation}. Remove the conflicting route.")
    result["routes"] = routes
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
    if attempt.get("errorCode") in {"gh_missing", "credentials_unavailable", "unsupported_capability"}:
        return True
    diagnostic = attempt.get("diagnostic", "")
    if re.search(r"(?i)rate.limit|abuse|policy|suspended|saml|sso|blocked by (?:your )?organization", diagnostic):
        return False
    status = attempt.get("httpStatus")
    if status is None:
        match = re.search(r"(?i)\b(?:HTTP(?:/[12](?:\.\d)?)?|GitHub API error|unexpected status|non-200 OK status code|(?:POST|PUT|PATCH|DELETE) https://\S+)[ :]+([1-5]\d\d)\b", diagnostic)
        status = int(match[1]) if match else None
    return status in {401, 403}


class Planner:
    def __init__(self, project, host, repo, routes, *, automatic=True, mcp=False):
        self.root = Path(project).resolve() / ".bstack" / "publication" / "routes"
        self.routes = routes
        self.automatic = automatic
        self.mcp = mcp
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
        if pinned or not self.automatic:
            selected = self.routes.for_operation(operation)
            return (selected,) if supports_operation(operation, selected) else ()
        default = self.routes.default
        hint = self._hint(operation)
        result = []
        for name in dict.fromkeys((hint, default.name, "rest", "graphql", "mcp", "cli", "gh-graphql", "gh-rest")):
            if not name or name in self.routes.excluded:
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
