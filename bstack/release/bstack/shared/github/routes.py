from dataclasses import dataclass
import json
from pathlib import Path
from types import MappingProxyType


METHODS = ("cli", "gh-rest", "gh-graphql", "rest", "graphql", "mcp")
GH_METHODS = frozenset({"cli", "gh-rest", "gh-graphql"})
READS = frozenset({"refs", "inventory", "metadata", "compare", "files", "comments", "reviews", "inline", "checks", "policy", "actor"})
WRITES = frozenset({"create", "body", "attach", "ready", "draft", "review", "reply", "comment", "reaction"})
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
    import re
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
    parser.add_argument("--transport", choices=METHODS, **({"default": "cli"} if defaults else {}))
    parser.add_argument("--read-transport", choices=METHODS)
    parser.add_argument("--route", action="append", default=[])
    parser.add_argument("--exclude-method", choices=METHODS, action="append")
    parser.add_argument("--allow-method", choices=METHODS, action="append")
    parser.add_argument("--no-gh", action="store_true")
