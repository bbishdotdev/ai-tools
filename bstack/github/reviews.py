import base64
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
import re
from urllib.parse import parse_qs, quote, urlencode, urlparse

from accounts import rejected_value, valid_login
from bridge import BridgeError
from cli_output import command_failure
from contracts import ReviewError, canonical
from forge import MAX_BYTES, CLITransport, GraphQLTransport, MCPTransport, RESTTransport, TransportError, mcp_failure, mcp_value, write_failure
from pr_artifacts import ArtifactClient
from routes import METHODS, Planner, Routes, alternate_allowed, method, project_settings, settings_overrides
from graphql import GraphQLError
from host import CommandFailure, command
from review_actions import action_request


class ReadUnavailable(ReviewError):
    pass


class TargetConflict(ReviewError):
    pass


def check_read_failure(error):
    if getattr(error, "code", None) in {"github_target_changed", "invalid_target", "writer_target_mismatch"}:
        raise TargetConflict(str(error)) from error
    if isinstance(error, GraphQLError) and error.code not in {"unsupported_capability", "github_read_incomplete", "github_read_failed"}:
        raise ReviewError(str(error)) from error


class WriteRejected(ReviewError):
    pass


class WriteNotSent(ReviewError):
    pass


def retryable_write(error):
    cause = error.__cause__
    if isinstance(error, WriteRejected):
        return alternate_allowed({"diagnostic": str(error)})
    return isinstance(error, WriteNotSent) and (isinstance(cause, (ReadUnavailable, CommandFailure)) or
                                                getattr(cause, "code", None) in {"credentials_unavailable", "unsupported_capability", "github_read_failed"})


def private_github_settings(config):
    if not isinstance(config, dict):
        raise ReviewError("Private review settings must be a JSON object")
    settings = config.get("github", {})
    forbidden = {"github_writes", "github_write_methods"}
    if not isinstance(settings, dict):
        raise ReviewError("Private github settings must be a JSON object")
    if forbidden.intersection(config) or forbidden.intersection(settings):
        raise ReviewError("Put GitHub write restrictions in .bstack/config.json. Private review settings cannot set project policy.")
    return settings


def connection_settings(value=None):
    value = {} if value is None else value
    if not isinstance(value, dict) or set(value) - {"transport", "mcp_profile", "mcp_server", "bridge_timeout", "routes", "exclude_methods", "github_writes", "github_write_methods"}:
        raise ReviewError("github accepts transport, routes, exclude_methods, mcp_profile, mcp_server and bridge_timeout")
    result = {"transport": "cli", "mcp_profile": "github", "mcp_server": "github", "bridge_timeout": 180, **value}
    if result["transport"] not in METHODS or result["mcp_profile"] not in {"github", "codex"}:
        raise ReviewError("Use a supported GitHub method and the github or codex MCP profile")
    if not isinstance(result["mcp_server"], str) or not re.fullmatch(r"[A-Za-z0-9_-]+", result["mcp_server"]):
        raise ReviewError("mcp_server must be a literal server name")
    if type(result["bridge_timeout"]) is not int or not 1 <= result["bridge_timeout"] <= 1800:
        raise ReviewError("bridge_timeout must be an integer between 1 and 1800")
    try:
        Routes.from_settings(result)
    except ValueError as exc:
        raise ReviewError(str(exc)) from exc
    return result


REVIEW_READS = {"metadata", "inventory", "comments", "reviews", "inline", "checks", "policy", "actor", "artifact_read"}
REVIEW_OPERATIONS = REVIEW_READS | {"review", "reply", "comment", "reaction"}


def source_settings(value, connection, project):
    value = {} if value is None else value
    if not isinstance(value, dict) or set(value) - {"kind", "repository"}:
        raise ReviewError("source accepts kind and repository")
    kind = value.get("kind", "cli" if connection["transport"] == "cli" and "cli" not in connection.get("exclude_methods", []) else "local")
    repository = value.get("repository")
    if kind == "cli" and "cli" in connection.get("exclude_methods", []):
        raise ReviewError("The selected source uses excluded gh execution; choose --source local or --source git")
    if kind not in {"local", "git", "cli"} or repository is not None and (not isinstance(repository, str) or not repository or any(ord(c) < 32 for c in repository)):
        raise ReviewError("Use local, git or cli source with an optional repository")
    if kind == "local":
        path = Path(repository or project)
        repository = str((Path(project) / path).resolve()) if not path.is_absolute() else str(path.resolve())
    elif repository is not None:
        parsed = urlparse(repository)
        if not ((parsed.scheme in {"https", "ssh"} and parsed.hostname and not parsed.password and (parsed.scheme != "https" or not parsed.username))
                or re.fullmatch(r"[A-Za-z0-9_.-]+@[A-Za-z0-9.-]+:[A-Za-z0-9_./-]+", repository)):
            raise ReviewError("Git source repository must be a credential-free HTTPS or SSH URL")
    return {"kind": kind, "repository": repository}


def pr_metadata(raw, target=None):
    if not isinstance(raw, dict):
        raise ReviewError("GitHub did not return pull request metadata")
    value = {key: raw.get(key) for key in ("number", "title", "body", "state", "draft", "html_url", "merged", "mergeable", "mergeable_state", "changed_files", "additions", "deletions")}
    value["body"] = value["body"] or ""
    value["author"] = (raw.get("user") or {}).get("login")
    if (type(value["number"]) is not int or value["number"] <= 0 or value["state"] not in {"open", "closed"}
            or not isinstance(value["author"], str) or not value["author"] or not isinstance(value["body"], str)):
        raise ReviewError("GitHub returned incomplete pull request metadata")
    for side in ("base", "head"):
        item = raw.get(side) or {}
        if not isinstance(item.get("sha"), str) or not re.fullmatch(r"[a-f0-9]{40,64}", item["sha"]):
            raise ReviewError("GitHub returned an invalid commit identity")
        value[side] = {"sha": item["sha"], "ref": item.get("ref"), "repo": (item.get("repo") or {}).get("full_name")}
    if target and (value["number"] != target["number"] or value["html_url"] != f"https://{target['host']}/{target['repo']}/pull/{target['number']}"
                   or (value["base"]["repo"] or "").casefold() != target["repo"].casefold()):
        raise ReviewError("GitHub returned a pull request outside the selected target")
    return value


def closing_prose(body):
    fence = None
    comment = False
    for line in body.splitlines():
        if fence:
            marker = line.strip()
            if marker.startswith(fence) and not marker.strip(fence[0]):
                fence = None
            continue
        if comment:
            _, end, line = line.partition("-->")
            if not end:
                continue
            comment = False
        if line.startswith(("    ", "\t")) or line.lstrip().startswith(">"):
            continue
        opening = re.match(r"^ {0,3}(?:(?:[-*+]|\d+[.)])[ \t]+)?(`{3,}|~{3,})", line)
        if opening:
            fence = opening[1]
            continue
        prose = re.sub(r"""<!--.*?-->|`+[^`]*`+|"[^"]*"|(?<!\w)'[^']*'|“[^“”]*”|‘[^‘’]*’|\[[^\[\]]*\](?:\([^()]*\))?""", "...", line)
        prose, start, _ = prose.partition("<!--")
        comment = bool(start)
        yield prose


def closing_numbers(body, target, only=None):
    repo = re.escape(target["repo"])
    prefix = re.escape(f"https://{target['host']}/{target['repo']}/issues/")
    closing = re.compile(r"(?:^|[\s(])(?:close[sd]?|fix(?:es|ed)?|resolve[sd]?):?[ \t]+"
                         rf"(?:(?:{repo})?#|{prefix})([1-9][0-9]*)(?=\s|$|[.,:;!?)](?:\s|$))", re.I | re.ASCII)
    numbers = []
    allowed = None if only is None else {str(number) for number in only}
    for prose in closing_prose(body):
        for match in closing.finditer(prose):
            if allowed is not None and match[1] not in allowed:
                continue
            if len(match[1]) > 10 or int(match[1]) > 2147483647:
                raise ReviewError("Closing issue number exceeds the GitHub integer range")
            number = int(match[1])
            if number not in numbers:
                numbers.append(number)
                if len(numbers) > 10:
                    raise ReviewError("Review supports at most 10 distinct closing issues")
    return numbers


def discussion_item(item):
    if not isinstance(item, dict) or type(item.get("id")) is not int or not isinstance(item.get("body", ""), str):
        raise ReviewError("GitHub returned an incomplete discussion entry")
    author = item.get("author") or (item.get("user") or {}).get("login")
    if not isinstance(author, str) or not author:
        raise ReviewError("GitHub omitted a discussion author")
    return {**{key: item.get(key) for key in ("id", "body", "created_at", "updated_at", "submitted_at", "state", "commit_id", "path", "line", "side", "in_reply_to_id", "html_url", "node_id")}, "body": item.get("body") or "", "author": author}


def action_head(item, result):
    if item["kind"] == "comment" and "comment_head" in result:
        return result["comment_head"]
    return result["snapshot"]["pr"]["head"]["sha"]


def check_writer_revision(current, item, result):
    if current["state"] != "open" or current.get("merged") or current.get("mergeable") is False or current.get("mergeable_state") == "dirty":
        raise ReviewError("The selected writer observed a closed or conflicting PR")
    if "policy_base" in result and current["base"]["sha"] != result["policy_base"]:
        raise ReviewError("The target changed during publication. Retry publication to recheck the project policy.")
    if current["head"]["sha"] != action_head(item, result) and not result.get("stale_exhausted"):
        raise ReviewError("Review is stale: selected writer observed another PR head")


class ReviewGitHub:
    def __init__(self, target, connection=None, bridge=None, *, project=None):
        self.target = target
        if project is not None:
            connection = project_settings(project, connection, {})
        self.connection = connection_settings(connection)
        self.bridge = bridge
        self.routes = Routes.from_settings(self.connection)
        self.planner = None
        if project is not None:
            self.planner = Planner(project, target["host"], target["repo"], self.routes,
                                   automatic="transport" not in (connection or {}), mcp=bridge is not None,
                                   prefer_mcp_writes=getattr(bridge, "with_mcp", False) is True or bool(getattr(bridge, "local", None)))
        self.clients = {}
        self.graph = GraphQLTransport(target["repo"], target["host"], self._raw_cli if self.connection["transport"] == "gh-graphql" else None) if self.connection["transport"] in {"graphql", "gh-graphql"} else None
        self.prefix = f"repos/{target['repo']}/"
        self.owner, self.repo = target["repo"].split("/")
        self.binding = {"profile": self.connection["mcp_profile"], "server": self.connection["mcp_server"], **{key: target[key] for key in ("host", "repo")}}
        if self.connection["transport"] == "mcp" and self.connection["mcp_profile"] == "codex" and target["host"] != "github.com":
            raise ReviewError("The Codex GitHub MCP binding supports github.com only")

    def for_operation(self, operation, bound=False):
        selected = self.routes.for_operation(operation)
        if not bound and selected == self.routes.default:
            return self
        return self.connection_for(selected)

    def connection_for(self, selected):
        if selected.name in self.routes.excluded:
            raise ReviewError(f"GitHub method {selected.name} is excluded; select an allowed route for reconciliation")
        if selected not in self.clients:
            self.clients[selected] = ReviewGitHub(self.target, {"transport": selected.name, "mcp_profile": selected.profile,
                                                              "mcp_server": selected.server, "exclude_methods": sorted(self.routes.excluded),
                                                              **self.routes.policy.record()}, self.bridge)
        return self.clients[selected]

    def choices(self, operation):
        if self.planner:
            return self.planner.candidates(operation)
        return (self.routes.for_operation(operation),)

    def read_using(self, operation, read):
        if not self.planner:
            return read(self.for_operation(operation))
        last = None
        for selected in self.choices(operation):
            try:
                value = read(self.connection_for(selected))
            except (ReadUnavailable, CommandFailure, TransportError, GraphQLError) as exc:
                check_read_failure(exc)
                self.planner.failed(operation, selected)
                last = exc
                continue
            self.planner.remember(operation, selected)
            return value
        raise ReviewError(str(last) if last else f"No permitted GitHub method available for {operation}")

    def evidence(self, head):
        def collect(bound):
            mode = getattr(self.bridge, "mcp_artifacts", None)
            repo, host = self.target["repo"], self.target["host"]
            route = bound.routes.default
            if route.name == "mcp":
                local = getattr(self.bridge, "local", None)
                if local and not mode:
                    try:
                        if local.supports("pull_request_artifact_read"):
                            mode = "publish"
                    except ValueError as exc:
                        raise ReadUnavailable(str(exc)) from exc
                if not mode or not self.bridge:
                    raise ReadUnavailable("No MCP artifact reader was advertised")
                client = MCPTransport(repo, host, route.profile, route.server, self.bridge)
            elif route.name == "cli":
                client = CLITransport(SimpleNamespace(repo=repo, host=host, run=bound._raw_cli))
            elif route.name in {"rest", "gh-rest"}:
                client = RESTTransport(repo, host, bound._raw_cli if route.name == "gh-rest" else None)
            else:
                raise ReadUnavailable("Unsupported artifact reader")
            return ArtifactClient(client, self.target["number"], mcp_mode=mode).evidence(head)

        try:
            return self.read_using("artifact_read", collect)
        except (ReviewError, TransportError, ValueError, OSError):
            return []

    def _raw_cli(self, args, data=None):
        try:
            output = command(["gh", *args], data=data, env={"GH_HOST": self.target["host"], "GH_PROMPT_DISABLED": "1"})
            return SimpleNamespace(returncode=0, stdout=output, stderr="")
        except CommandFailure as exc:
            return SimpleNamespace(returncode=1, stdout="", stderr=exc.detail)

    def with_routes(self, overrides):
        return ReviewGitHub(self.target, settings_overrides(self.connection, overrides), self.bridge)

    @property
    def official(self):
        return self.connection["transport"] == "mcp" and self.connection["mcp_profile"] == "github"

    def _mcp(self, tool, arguments, raw=False, **context):
        if self.bridge is None:
            raise ReviewError("MCP review needs a live host bridge")
        prefix = "mcp__codex_apps__github_" if self.connection["mcp_profile"] == "codex" else f"mcp__{self.connection['mcp_server']}__"
        try:
            result = self.bridge.exchange(prefix + tool, arguments, operation=context.pop("operation", "review_read"), binding=self.binding, **context)
        except (BridgeError, ValueError, OSError) as exc:
            raise ReadUnavailable(command_failure("", str(exc))) from exc
        if isinstance(result, dict) and result.get("isError"):
            error = mcp_failure(result, self.target["host"])
            if context.get("write"):
                if error.status in {400, 401, 403, 404, 405, 409, 410, 413, 415, 422}:
                    raise WriteRejected(f"HTTP {error.status}: {error}")
                raise ReviewError(str(error))
            raise ReadUnavailable(str(error))
        if raw or context.get("write"):
            if not isinstance(result, dict):
                raise ReviewError("Expected an MCP tool result object")
            return result
        try:
            return mcp_value(result)
        except (TransportError, ValueError, OSError) as exc:
            raise ReadUnavailable(command_failure("", str(exc))) from exc

    def _api(self, path, pages=False, data=None, global_path=False):
        if self.connection["transport"] in {"graphql", "gh-graphql"}:
            try:
                if data is not None:
                    raise ReviewError("Select a supported semantic GraphQL operation")
                value = self.graph.read(path, pages=pages, global_path=global_path)
                return [item for page in value for item in page] if pages else value
            except (TransportError, GraphQLError) as exc:
                check_read_failure(exc)
                raise ReadUnavailable(str(exc)) from exc
        if pages:
            if self.connection["transport"] in {"cli", "gh-rest"}:
                result = self._cli(path, True)
                if not isinstance(result, list) or not all(isinstance(page, list) for page in result):
                    raise ReviewError("Unexpected paginated GitHub response")
                return [item for page in result for item in page]
            parsed = urlparse(path)
            query = parse_qs(parsed.query)
            return self._pages(lambda page: self._api(parsed.path + "?" + urlencode({**query, "page": [page], "per_page": [100]}, doseq=True)))
        if self.connection["transport"] in {"cli", "gh-rest"}:
            return self._cli(path, False, data, global_path)
        if self.connection["transport"] == "mcp":
            if self.official or data is not None or global_path:
                raise ReviewError("This operation requires a supported semantic MCP binding")
            return self._mcp("fetch", {"url": f"https://api.github.com/{self.prefix}{path}"})
        executor = RESTTransport(self.target["repo"], self.target["host"])
        executor.before_write = getattr(self, "before_write", None)
        try:
            status, body = executor.request("POST" if data is not None else "GET", path, data, global_path)
            if status >= 300:
                if data is not None and 400 <= status < 500 and status not in {408, 429}:
                    raise WriteRejected(f"HTTP {status}: {write_failure(body, '', status)}")
                raise ReadUnavailable(f"HTTP {status}: {command_failure(body, '')}")
            return json.loads(body)
        except (TransportError, ValueError) as exc:
            check_read_failure(exc)
            raise ReadUnavailable(str(exc)) from exc

    def _cli(self, path, pages=False, data=None, global_path=False):
        args = ["gh", "api", "--hostname", self.target["host"], path if global_path else self.prefix + path]
        if pages:
            args += ["--paginate", "--slurp"]
        if data is not None:
            args += ["--method", "POST", "--input", "-"]
        writing = data is not None and (path != "graphql" or data.get("query", "").lstrip().startswith("mutation"))
        if writing and getattr(self, "before_write", None):
            self.before_write({"protocol": "graphql" if path == "graphql" else "rest", "method": "POST", "path": path if global_path else self.prefix + path, "data": data})
        try:
            output = command(args, data=canonical(data) if data is not None else None, env={"GH_HOST": self.target["host"], "GH_PROMPT_DISABLED": "1"})
            return json.loads(output)
        except CommandFailure as exc:
            if writing and re.search(r"\bHTTP[ :]+(?:400|401|403|404|405|409|410|413|415|422)\b", exc.detail):
                raise WriteRejected(exc.detail) from exc
            raise
        except (ReviewError, OSError) as exc:
            raise ReadUnavailable(str(exc)) from exc
        except ValueError as exc:
            raise ReadUnavailable("GitHub returned invalid JSON") from exc

    def _pages(self, fetch, key=None, limit=2000):
        items, seen, size = [], set(), 0
        for page in range(1, 1001):
            value = fetch(page)
            rows = value.get(key) if key and isinstance(value, dict) else value.get("pull_requests", value) if isinstance(value, dict) else value
            if not isinstance(rows, list):
                raise ReviewError("GitHub omitted a required paginated collection")
            size += len(canonical(rows).encode())
            if size > MAX_BYTES or len(items) + len(rows) > limit:
                raise ReviewError("GitHub collection exceeds the review context limit")
            for row in rows:
                identity = row.get("id", row.get("number")) if isinstance(row, dict) else None
                if identity is not None and identity in seen:
                    raise ReviewError("GitHub pagination repeated an entry; retry collection")
                if identity is not None:
                    seen.add(identity)
            items.extend(rows)
            if len(rows) < 100:
                total = value.get("total_count", len(items)) if isinstance(value, dict) else len(items)
                if total > len(items):
                    raise ReviewError("GitHub returned an incomplete paginated collection")
                return items
        raise ReviewError("GitHub pagination did not finish")

    def _read_pr(self, method, **arguments):
        return self._mcp("pull_request_read", {"owner": self.owner, "repo": self.repo, "pullNumber": self.target["number"], "method": method, **arguments})

    def metadata(self):
        return self.read_using("metadata", lambda bound: bound._metadata())

    def _metadata(self):
        raw = self._read_pr("get") if self.official else self._api(f"pulls/{self.target['number']}")
        return pr_metadata(raw, self.target)

    def requirements(self, pr, only=None):
        numbers = closing_numbers(pr["body"], self.target, only)
        if not numbers:
            return []
        return self.read_using("metadata", lambda bound: [bound._issue(number) for number in numbers])

    def _issue(self, number):
        if self.official:
            value = self._mcp("issue_read", {"method": "get", "owner": self.owner, "repo": self.repo, "issue_number": number})
            if isinstance(value, dict) and value.get("method") == "get":
                value = value.get("issue")
        else:
            value = self._api(f"issues/{number}")
        expected = f"https://{self.target['host']}/{self.target['repo']}/issues/{number}"
        if (not isinstance(value, dict) or "pull_request" in value or type(value.get("number")) is not int or value["number"] != number
                or not isinstance(value.get("html_url"), str) or value["html_url"].lower() != expected.lower()):
            raise ReviewError(f"GitHub did not return closing issue #{number} from the selected repository")
        title, body = value.get("title"), value.get("body")
        if (not isinstance(title, str) or not title.strip() or ("body" not in value and not self.official)
                or body is not None and not isinstance(body, str)):
            raise ReviewError(f"GitHub returned incomplete content for closing issue #{number}")
        return {"number": number, "title": title, "body": body or ""}

    def actor(self):
        return self.read_using("actor", lambda bound: bound._actor())

    def _actor(self):
        value = (self._mcp("get_me", {}) if self.official else self._mcp("get_user_login", {})) if self.connection["transport"] == "mcp" else self._api("user", global_path=True)
        login = value.get("login") if isinstance(value, dict) else None
        if not valid_login(login):
            raise ReviewError("GitHub did not identify the authenticated account. " + rejected_value("login", login))
        return login

    def file_at(self, commit, path):
        return self.read_using("policy", lambda bound: bound._file_at(commit, path))

    def _file_at(self, commit, path):
        try:
            if self.connection["transport"] == "mcp" and not self.official:
                response = self._mcp("fetch_file", {"repository_full_name": self.target["repo"], "path": path, "ref": commit, "encoding": "utf-8"}, raw=True)
                value = response.get("structuredContent")
                expected = f"https://{self.target['host']}/{self.target['repo']}/blob/{commit}/{quote(path, safe='/')}"
                if (not isinstance(value, dict) or value.get("display_url") != expected or value.get("encoding") != "utf-8"
                        or not isinstance(value.get("content"), str) or not isinstance(value.get("sha"), str)):
                    raise ReviewError("MCP did not return the exact pinned policy file")
                content = value["content"].encode("utf-8")
                algorithm = "sha256" if len(value["sha"]) == 64 else "sha1"
                if hashlib.new(algorithm, b"blob " + str(len(content)).encode() + b"\0" + content).hexdigest() != value["sha"]:
                    raise ReviewError("MCP policy content does not match its Git blob identity")
                return value["content"]
            if self.official:
                parent = str(Path(path).parent)
                entries = self._mcp("get_file_contents", {"owner": self.owner, "repo": self.repo, "path": "" if parent == "." else parent, "sha": commit})
                if not isinstance(entries, list) or len(entries) >= 1000:
                    raise ReviewError("MCP did not return a complete policy directory")
                entry = next((item for item in entries if item.get("path") == path), None)
                if entry is None:
                    return None
                if entry.get("type") != "file":
                    raise ReviewError("The pinned PR policy must be a regular file")
                result = self._mcp("get_file_contents", {"owner": self.owner, "repo": self.repo, "path": path, "sha": commit}, raw=True)
                content = result.get("structuredContent") or result
                resources = [item["resource"] for item in content.get("content", []) if item.get("type") == "resource"]
                expected = f"repo://{self.owner}/{self.repo}/sha/{commit}/contents/{path}"
                if len(resources) != 1 or resources[0].get("uri") != expected:
                    raise ReviewError("MCP did not return the exact pinned policy file; use local source policy access or a capable connection")
                return resources[0]["text"] if "text" in resources[0] else base64.b64decode(resources[0]["blob"], validate=True).decode()
            value = self._api(f"contents/{quote(path, safe='/')}?ref={commit}")
        except ReviewError as error:
            if self.official or self.graph or not re.search(r"\b(?:HTTP[ :]+|GitHub API error )404\b", str(error)):
                raise
            value = {"message": "Not Found"}
        if isinstance(value, dict) and value.get("message") == "Not Found":
            if not self.graph:
                revision = self._api(f"commits/{commit}?per_page=1")
                expected = f"https://{self.target['host']}/{self.target['repo']}/commit/{commit}"
                if not isinstance(revision, dict) or not revision.get("sha") or not revision.get("html_url"):
                    raise ReadUnavailable("Cannot verify access to the pinned PR policy revision")
                if revision["sha"] != commit or revision["html_url"] != expected:
                    raise ReviewError("GitHub returned the wrong PR policy revision or repository")
            return None
        if not isinstance(value, dict) or value.get("type") != "file" or value.get("encoding") != "base64" or not isinstance(value.get("content"), str):
            raise ReviewError(f"Cannot read {path} from the pinned target revision")
        try:
            return base64.b64decode("".join(value["content"].split()), validate=True).decode("utf-8")
        except (ValueError, UnicodeError) as error:
            raise ReviewError(f"Invalid text in {path} at the pinned target revision") from error

    def _threads(self, thread_states=None):
        comments, cursor, seen, threads = [], None, set(), set()
        for _ in range(1001):
            value = self._read_pr("get_review_comments", perPage=100, **({"after": cursor} if cursor else {}))
            if not isinstance(value, dict) or not isinstance(value.get("review_threads"), list) or not isinstance(value.get("pageInfo"), dict):
                raise ReviewError("MCP omitted review thread pagination")
            for thread in value["review_threads"]:
                identity = thread.get("id")
                if not isinstance(identity, str) or not identity or identity in threads:
                    raise ReviewError("MCP returned an invalid or repeated review thread")
                threads.add(identity)
                rows = thread.get("comments")
                if not isinstance(rows, list) or thread.get("total_count") != len(rows):
                    raise ReviewError("MCP cannot return every comment in this review thread; use a connection with complete thread access")
                root = None
                for row in rows:
                    url = urlparse(row.get("html_url", ""))
                    match = re.fullmatch(r"discussion_r([1-9][0-9]*)", url.fragment)
                    if (not match or url.scheme != "https" or url.netloc != self.target["host"]
                            or url.path != f"/{self.target['repo']}/pull/{self.target['number']}"):
                        raise ReviewError("MCP did not return a canonical review comment identity")
                    identity = int(match[1])
                    if identity in seen:
                        raise ReviewError("MCP repeated a review comment")
                    seen.add(identity)
                    comments.append({**row, "id": identity, "in_reply_to_id": root})
                    root = root or identity
                if thread_states is not None:
                    thread_states.append({"id": thread["id"], "root_id": root, "resolved": thread.get("is_resolved"),
                                          "outdated": thread.get("is_outdated")})
            if len(comments) > 2000:
                raise ReviewError("PR discussion exceeds 2000 entries")
            info = value["pageInfo"]
            if type(info.get("hasNextPage")) is not bool or type(value.get("totalCount")) is not int:
                raise ReviewError("MCP omitted review thread pagination")
            if not info["hasNextPage"]:
                if value["totalCount"] != len(threads):
                    raise ReviewError("MCP returned an incomplete review thread collection")
                return comments
            next_cursor = info.get("endCursor")
            if not isinstance(next_cursor, str) or not next_cursor or next_cursor == cursor:
                raise ReviewError("MCP returned incomplete thread pagination")
            cursor = next_cursor
        raise ReviewError("MCP thread pagination did not finish")

    def inventory(self):
        return self.read_using("inventory", lambda bound: bound._inventory())

    def _inventory(self):
        if self.official:
            pulls = self._pages(lambda page: self._mcp("list_pull_requests", {"owner": self.owner, "repo": self.repo, "state": "open", "page": page, "perPage": 100}), limit=10000)
        else:
            pulls = self._api("pulls?state=open&per_page=100", pages=True)
        inventory = [pr_metadata(item) for item in pulls]
        if len({item["number"] for item in inventory}) != len(inventory):
            raise ReviewError("Open PR pagination changed during collection; retry")
        return sorted((item for item in inventory if item["number"] != self.target["number"]), key=lambda item: item["number"])

    def discussion(self, label):
        return self.read_using(label, lambda bound: bound._discussion(label))

    def _discussion(self, label):
        if self.official:
            if label == "inline":
                return self._threads()
            return self._pages(lambda page: self._read_pr("get_comments" if label == "comments" else "get_reviews", page=page, perPage=100))
        number = self.target["number"]
        endpoint = {"comments": f"issues/{number}/comments", "reviews": f"pulls/{number}/reviews", "inline": f"pulls/{number}/comments"}[label]
        return self._api(endpoint + "?per_page=100", pages=True)

    def state(self, pr=None):
        pr = self.metadata() if pr is None else pr
        empty = {"comments": [], "reviews": [], "inline": []}
        if pr["state"] != "open" or pr.get("merged") or pr.get("mergeable") is False or pr.get("mergeable_state") == "dirty":
            return {"target": self.target, "pr": pr, "open_prs": [], "discussion": empty}
        def collect(bound, label):
            items = bound._discussion(label)
            if len(items) > 2000:
                raise ReviewError("PR discussion exceeds 2000 entries; narrow the review context before running")
            entries = [discussion_item(item) for item in items]
            if len({item["id"] for item in entries}) != len(entries):
                raise ReviewError("GitHub repeated a discussion entry")
            return entries

        inventory = self.inventory()
        discussion = {label: self.read_using(label, lambda bound: collect(bound, label)) for label in empty}
        return {"target": self.target, "pr": pr, "open_prs": inventory, "discussion": discussion}

    def checks(self, head):
        return self.read_using("checks", lambda bound: bound._checks(head))

    def _checks(self, head):
        if self.official:
            if self.metadata()["head"]["sha"] != head:
                raise ReviewError("PR head changed while collecting checks")
            checks = self._pages(lambda page: self._read_pr("get_check_runs", page=page, perPage=100), key="check_runs")
            status = self._read_pr("get_status")
            if status.get("sha") != head or self.metadata()["head"]["sha"] != head:
                raise ReviewError("PR head changed while collecting checks")
        else:
            value = self._api(f"commits/{head}/check-runs?per_page=100")
            checks = value.get("check_runs")
            if not isinstance(checks, list) or value.get("total_count", 0) > len(checks):
                raise ReviewError("More than 100 check runs require expanded check collection")
            status = self._api(f"commits/{head}/status?per_page=100")
        statuses = status.get("statuses")
        if not isinstance(statuses, list) or status.get("total_count", 0) > len(statuses):
            raise ReviewError("GitHub did not return all commit statuses")
        return {"checks": [{key: item.get(key) for key in ("name", "status", "conclusion", "details_url")} for item in checks],
                "statuses": [{key: item.get(key) for key in ("context", "state", "description", "target_url")} for item in statuses]}

    @staticmethod
    def reaction_supported(route, kind):
        return ((route.name not in {"rest", "gh-rest"} or kind != "reviews")
                and (route.name != "mcp" or route.profile == "codex" and kind != "reviews"))

    def reaction_readers(self, kind):
        readers = [route for route in self.choices(kind) if self.reaction_supported(route, kind)]
        if readers or kind in self.routes.overrides or "read" in self.routes.overrides:
            return readers
        return [route for route in self.choices("reaction") if self.reaction_supported(route, kind)]

    def supports_reaction(self, kind):
        return (any(self.reaction_supported(route, kind) for route in self.choices("reaction"))
                and (not self.planner or bool(self.reaction_readers(kind))))

    def writers(self, item):
        routes = []
        error = f"No permitted GitHub method supports {item['kind']}. Check github_writes and the available connections."
        for route in self.choices(item["kind"]):
            selected = self.connection_for(route)
            if route.name == "mcp":
                try:
                    tool, _ = action_request(selected.binding, self.target, item, "a" * 40)
                    local = getattr(self.bridge, "local", None)
                    if local:
                        required = ("get_me", "pull_request_read", tool.removeprefix("mcp__github__"))
                        missing = next((name for name in required if not local.supports(name)), None)
                        if missing:
                            error = f"The selected GitHub MCP server cannot perform {item['kind']}: missing {missing}"
                            continue
                except (KeyError, ValueError) as exc:
                    error = str(exc)
                    continue
            if item["kind"] == "reaction" and not self.reaction_supported(route, item["destination"]["kind"]):
                continue
            routes.append(route)
        if not routes:
            raise ReviewError(error)
        return routes

    def require_actions(self, actions):
        for item in actions:
            self.writers(item)

    def prepare_action(self, item, result, actor, route=None):
        route = route or self.routes.for_operation(item["kind"])
        selected = self.connection_for(route)
        try:
            if selected.actor().casefold() != actor.casefold():
                raise ReviewError("The selected writer differs from the original review actor")
            check_writer_revision(selected.metadata(), item, result)
            return {**route.record(), "actor": actor, "target": dict(self.target)}
        except (ReviewError, ValueError, TransportError, GraphQLError) as exc:
            raise WriteNotSent(str(exc)) from exc

    def _graph(self, query, **variables):
        if self.connection["transport"] not in {"cli", "graphql", "gh-graphql"}:
            raise ReviewError("This operation needs GraphQL; select an allowed graphql, gh-graphql or cli route")
        value = self._api("graphql", data={"query": query, "variables": variables}, global_path=True)
        if not isinstance(value, dict) or value.get("errors") or not isinstance(value.get("data"), dict):
            raise ReviewError("GitHub could not confirm the review reaction")
        return value["data"]

    def reaction_present(self, item, user):
        if self.planner:
            candidates = self.reaction_readers(item["destination"]["kind"])
            if not candidates:
                raise ReviewError("No permitted GitHub reader can confirm this reaction")
            attempt = item.get("attempt", {})
            candidates.sort(key=lambda route: route.name != attempt.get("method"))
            for route in candidates:
                try:
                    return self.connection_for(route)._reaction_present(item, user)
                except (ReadUnavailable, CommandFailure) as exc:
                    if route == candidates[-1]:
                        raise
        attempt = item.get("attempt")
        if attempt:
            chosen = method({key: attempt[key] for key in ("method", "profile", "server") if key in attempt})
            if chosen.name in self.routes.excluded:
                selected = self.for_operation("reaction")
            else:
                selected = self if chosen == self.routes.default and not self.routes.overrides else self.connection_for(chosen)
        else:
            selected = self.for_operation("reaction")
        return selected._reaction_present(item, user)

    def _reaction_present(self, item, user):
        if self.connection["transport"] in {"graphql", "gh-graphql"}:
            try:
                return self.graph.api.reaction_present(item, user, self.target["number"])
            except (GraphQLError, TransportError) as exc:
                raise ReviewError(str(exc)) from exc
        destination = item["destination"]
        if destination["kind"] != "reviews":
            prefix = "issues" if destination["kind"] == "comments" else "pulls"
            reactions = self._api(f"{prefix}/comments/{destination['id']}/reactions?per_page=100", pages=True)
            return next((entry for entry in reactions if entry.get("content") == "+1" and (entry.get("user") or {}).get("login", "").casefold() == user.casefold()), None)
        node = item["source"].get("node_id")
        if not node:
            raise ReviewError("GitHub did not provide a node ID for the review reaction")
        cursor = None
        while True:
            data = self._graph("query($id:ID!,$cursor:String){node(id:$id){... on PullRequestReview{reactions(first:100,after:$cursor,content:THUMBS_UP){nodes{id user{login}} pageInfo{hasNextPage endCursor}}}}}", id=node, cursor=cursor)
            connection = (data.get("node") or {}).get("reactions")
            if not isinstance(connection, dict):
                raise ReviewError("GitHub did not return the review's reactions")
            match = next((entry for entry in connection["nodes"] if (entry.get("user") or {}).get("login", "").casefold() == user.casefold()), None)
            if match or not connection["pageInfo"]["hasNextPage"]:
                return {**match, "content": "+1"} if match else None
            cursor = connection["pageInfo"]["endCursor"]
            if not cursor:
                raise ReviewError("GitHub returned incomplete reaction pagination")

    def submit_action(self, item, result, directory, route=None):
        route = route or self.routes.for_operation(item["kind"])
        if not self.routes.allows(item["kind"], route.name):
            raise ReviewError(f"Project github_writes forbids {route.name} for {item['kind']}")
        selected = self.connection_for(route)
        if selected is not self:
            selected.before_write = getattr(self, "before_write", None)
        response = selected._submit_action(item, result, directory)
        if item["kind"] == "reaction" and response.get("user"):
            actor = item.get("attempt", {}).get("actor")
            if actor and ((response.get("user") or {}).get("login", "").casefold() != actor.casefold() or response.get("content") not in {None, "+1"}):
                raise ReviewError("GitHub returned a reaction from another actor or with different content")
        return response

    def _submit_action(self, item, result, directory):
        destination, number = item["destination"], self.target["number"]
        if self.connection["transport"] in {"graphql", "gh-graphql"}:
            dispatched = False
            def dispatch(request):
                nonlocal dispatched
                if getattr(self, "before_write", None):
                    self.before_write(request)
                dispatched = True
            self.graph.executor.before_write = dispatch
            try:
                action = {**item, "number": number, "policy_base": result.get("policy_base")}
                return self.graph.api.submit_action(action, action_head(item, result), result.get("stale_exhausted", False))
            except (GraphQLError, TransportError) as exc:
                if exc.code == "github_write_rejected":
                    raise WriteRejected(str(exc)) from exc
                if not dispatched or exc.code == "unsupported_capability":
                    raise WriteNotSent(str(exc)) from exc
                raise ReviewError(str(exc)) from exc
        if self.connection["transport"] == "mcp":
            try:
                journal = json.loads((Path(directory) / "publication.json").read_text())
                if self.actor().casefold() != journal["actor"].casefold():
                    raise ReviewError("The selected writer's GitHub account changed")
                check_writer_revision(self.metadata(), item, result)
                tool, args = action_request(self.binding, self.target, item, action_head(item, result), result.get("stale_exhausted", False))
            except (ReviewError, OSError, ValueError, KeyError) as exc:
                raise WriteNotSent(str(exc)) from exc
            prefix = "mcp__codex_apps__github_" if self.connection["mcp_profile"] == "codex" else f"mcp__{self.connection['mcp_server']}__"
            if getattr(self, "before_write", None):
                self.before_write({"tool": tool, "arguments": args, "binding": self.binding})
            self._mcp(tool[len(prefix):], args, operation="review_action", write=True,
                              review={"directory": directory, "action_id": item["id"]})
            if item["kind"] == "reaction":
                receipt = self.reaction_present(item, journal["actor"])
                if receipt is None:
                    raise ReviewError("GitHub did not return the written reaction")
                return receipt
            kind = "reviews" if item["kind"] == "review" else "inline" if item["kind"] == "reply" else "comments"
            actor = self.actor()
            entries = (discussion_item(row) for row in self.discussion(kind))
            candidates = [entry for entry in entries if entry["body"] == item["body"] and entry["author"].casefold() == actor.casefold()]
            if len(candidates) != 1:
                raise ReviewError("GitHub did not return one exact written review action")
            response = candidates[0]
            if item["kind"] == "reply" and response.get("in_reply_to_id") != destination["id"]:
                raise ReviewError("GitHub returned a reply in a different thread")
            return {**response, "user": {"login": response["author"]}}
        if item["kind"] == "reaction":
            if destination["kind"] == "reviews":
                return self._graph("mutation($id:ID!,$client:String!){addReaction(input:{subjectId:$id,content:THUMBS_UP,clientMutationId:$client}){reaction{id}}}", id=item["source"]["node_id"], client=item["marker"])["addReaction"]["reaction"]
            prefix = "issues" if destination["kind"] == "comments" else "pulls"
            return self._api(f"{prefix}/comments/{destination['id']}/reactions", data={"content": "+1"})
        if item["kind"] == "review":
            data = {"body": item["body"], "event": item["event"]}
            if not result.get("stale_exhausted"):
                data["commit_id"] = result["snapshot"]["pr"]["head"]["sha"]
            return self._api(f"pulls/{number}/reviews", data=data)
        path = f"pulls/{number}/comments/{destination['id']}/replies" if item["kind"] == "reply" else f"issues/{number}/comments"
        return self._api(path, data={"body": item["body"]})
