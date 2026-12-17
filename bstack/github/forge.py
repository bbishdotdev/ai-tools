from dataclasses import dataclass
import json
import hashlib
import os
from pathlib import Path
import re
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlencode, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from accounts import rejected_value
from bridge import BridgeError
from cli_output import command_failure
from routes import alternate_allowed


MAX_BYTES = 50 * 1024 * 1024


class TransportError(Exception):
    def __init__(self, code, message, *, status=None):
        super().__init__(message)
        self.code = code
        self.status = status


@dataclass(frozen=True)
class WriteResult:
    ok: bool
    output: str = ""
    detail: str = ""
    exit_code: int | None = None
    status_code: int | None = None


def write_failure(output, error, status=None):
    raw = f"{error}\n{output}"
    retryable = alternate_allowed({"httpStatus": status, "diagnostic": raw})
    detail = command_failure(output, error)
    if not retryable and alternate_allowed({"httpStatus": status, "diagnostic": detail}):
        return detail[:1900] + "\nAutomatic retry blocked by the original response."
    return detail


def cli_arguments(repo, operation, fields):
    if operation == "create":
        args = ["pr", "create", "--repo", repo, "--base", fields["base"], "--head", fields["head"],
                "--title", fields["title"], "--draft", "--body-file", str(fields["body_file"])]
        for path in fields.get("attachments", []):
            args.extend(["--attach", path])
        return args
    if operation == "body":
        args = ["pr", "edit", str(fields["number"]), "--repo", repo, "--body-file", str(fields["body_file"])]
        for path in fields.get("attachments", []):
            args.extend(["--attach", path])
        return args
    if operation in {"ready", "draft"}:
        return ["pr", "ready", str(fields["number"]), "--repo", repo, *(["--undo"] if operation == "draft" else [])]
    raise TransportError("unsupported_operation", f"Unknown publication operation: {operation}")


def repository_url(host, url, suffix=""):
    pattern = rf"https://{re.escape(host)}(?::443)?/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+){re.escape(suffix)}/?"
    match = re.fullmatch(pattern, url, re.ASCII | re.I) if isinstance(url, str) else None
    if match and not {".", ".."}.intersection(match[1].split("/")):
        return match[1]
    raise TransportError("github_target_changed", "GitHub returned an invalid html_url for the requested HTTPS host and target")


def repository_identity(client, host, repo, head_sha=None):
    if isinstance(client, MCPTransport) and client.profile == "github":
        name = client.commit_repository(head_sha, "read")
        node = None
    else:
        try:
            if isinstance(client, MCPTransport):
                value = client.call("fetch", {"url": f"https://api.github.com/repos/{repo}"}, operation="read", write=False)
            else:
                value = client.read(f"repos/{repo}", global_path=True)
        except ValueError as error:
            raise TransportError("github_read_failed", "Invalid repository metadata") from error
        if not isinstance(value, dict):
            raise TransportError("github_read_failed", "Expected GitHub repository metadata")
        name = repository_url(host, value.get("html_url"))
        if name != value.get("full_name"):
            raise TransportError("github_target_changed", "Repository URL and full_name disagree. " + rejected_value("repository", name))
        node = value.get("node_id")
        if not isinstance(node, str) or not node.strip() or not node.isprintable():
            raise TransportError("github_read_failed", "GitHub omitted the repository node ID")
    if name.split("/")[0].casefold() != repo.split("/")[0].casefold():
        raise TransportError("github_target_changed", "Repository ownership changed. " + rejected_value("repository", name))
    return {"repo": name, "id": node}


class CLITransport:
    def __init__(self, owner):
        self.owner = owner

    def read(self, suffix, pages=False, global_path=False):
        args = ["api", "--hostname", self.owner.host, suffix if global_path else f"repos/{self.owner.repo}/{suffix}"]
        if pages:
            args.extend(["--paginate", "--slurp"])
        result = self.owner.run(args)
        if result.returncode:
            raise TransportError("github_read_failed", command_failure(result.stdout, result.stderr))
        return json.loads(result.stdout)

    def write(self, operation, fields, directory):
        args = cli_arguments(self.owner.repo, operation, fields)
        if getattr(self, "before_write", None):
            self.before_write({"command": ["gh", *args], "host": self.owner.host,
                               "body": Path(fields["body_file"]).read_bytes().decode("utf-8") if "body_file" in fields else None})
        result = self.owner.run(args, cwd=directory)
        return WriteResult(result.returncode == 0, result.stdout, write_failure(result.stdout, result.stderr)
                           if result.returncode else "", result.returncode)

    def supports(self, operation):
        if operation not in {"attachments", "create_attachments"}:
            return True
        if self.owner.host != "github.com" and not self.owner.host.endswith(".ghe.com"):
            return False
        result = self.owner.run(["pr", "create" if operation == "create_attachments" else "edit", "--help"])
        return result.returncode == 0 and "--attach" in result.stdout


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, stream, code, message, headers, url):
        return None


class RESTTransport:
    def __init__(self, repo, host, runner=None):
        self.repo, self.host, self.runner = repo, host, runner
        self.base = "https://api.github.com" if host == "github.com" else f"https://api.{host}" if host.endswith(".ghe.com") else f"https://{host}/api/v3"
        self.last_request = None

    def request(self, method, suffix, data=None, global_path=False):
        path = suffix if global_path else f"repos/{self.repo}/{suffix}"
        self.last_request = {"protocol": "graphql" if suffix == "graphql" and global_path else "rest", "method": method, "path": path, "data": data}
        if method != "GET" and (suffix != "graphql" or data.get("query", "").lstrip().startswith("mutation")) and getattr(self, "before_write", None):
            self.before_write(self.last_request)
        if self.runner is not None:
            args = ["api", "--hostname", self.host, path, "--method", method]
            if data is not None:
                args.extend(["--input", "-"])
            result = self.runner(args, data=json.dumps(data) if data is not None else None)
            status = 200 if result.returncode == 0 else int(match[1]) if (match := re.search(r"\bHTTP[ :]+([1-5][0-9]{2})\b", result.stderr)) else 599
            return status, result.stdout if result.returncode == 0 else write_failure(result.stdout, result.stderr, status)
        token = ((os.environ.get("GH_ENTERPRISE_TOKEN") or os.environ.get("GITHUB_ENTERPRISE_TOKEN")) if self.host != "github.com" else None) or os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
        if not token:
            raise TransportError("credentials_unavailable", "Direct GitHub API execution needs an environment token for the selected host; it does not read gh credentials")
        base = self.base.removesuffix("/v3") if suffix == "graphql" and global_path else self.base
        request = Request(f"{base}/{path}",
                          data=json.dumps(data).encode() if data is not None else None,
                          headers={"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json",
                                   "Content-Type": "application/json", "User-Agent": "bstack"}, method=method)
        try:
            with build_opener(NoRedirect()).open(request, timeout=120) as response:
                content = response.read(MAX_BYTES + 1)
                if len(content) > MAX_BYTES:
                    raise TransportError("response_too_large", "REST response exceeds 50 MiB")
                return response.status, content.decode()
        except HTTPError as error:
            if method == "GET" and global_path and suffix == f"repos/{self.repo}" and error.code in {301, 308}:
                location = (error.headers or {}).get("Location", "")
                error.close()
                matched = re.fullmatch(re.escape(base) + r"/repositories/([1-9][0-9]*)", location)
                if not matched:
                    raise TransportError("github_target_changed", "Unexpected repository redirect destination")
                status, raw = self.request("GET", "repositories/" + matched[1], global_path=True)
                if status != 200:
                    raise TransportError("github_read_failed", f"Repository lookup after redirect returned HTTP {status}")
                value = json.loads(raw)
                if not isinstance(value, dict) or str(value.get("id")) != matched[1]:
                    raise TransportError("github_target_changed", "Repository ID differs from the redirect destination")
                return status, raw
            raw = error.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                return error.code, "Automatic retry blocked by an oversized GitHub error response"
            return error.code, raw.decode(errors="replace")
        except (URLError, OSError) as error:
            raise TransportError("transport_uncertain", command_failure("", str(error))) from error

    def read(self, suffix, pages=False, global_path=False):
        return paginated(lambda path: self.read(path, global_path=global_path), suffix) if pages else self.read_one(suffix, global_path)

    def read_one(self, suffix, global_path=False):
        status, raw = self.request("GET", suffix, global_path=global_path) if global_path else self.request("GET", suffix)
        if status >= 300:
            raise TransportError("github_read_failed", f"HTTP {status}: {command_failure(raw, '')}")
        return json.loads(raw)

    def write(self, operation, fields, directory):
        if operation == "create":
            suffix, method = "pulls", "POST"
            data = {key: fields[key] for key in ("base", "head", "title")}
            data.update(body=Path(fields["body_file"]).read_bytes().decode("utf-8"), draft=True)
        elif operation == "body" and not fields.get("attachments"):
            suffix, method = f"pulls/{fields['number']}", "PATCH"
            data = {"body": Path(fields["body_file"]).read_bytes().decode("utf-8")}
        else:
            raise TransportError("unsupported_capability", f"REST does not support {operation}; select an allowed capable route before publication")
        status, raw = self.request(method, suffix, data)
        if status >= 300:
            return WriteResult(False, detail=f"HTTP {status}: {write_failure(raw, '', status)}", status_code=status)
        try:
            value = json.loads(raw)
            if not isinstance(value, dict):
                raise ValueError("Expected an object")
        except ValueError as error:
            raise TransportError("transport_uncertain", "REST write returned no valid JSON receipt; reconcile its effect before retrying") from error
        return WriteResult(True, output=value.get("html_url", ""), status_code=status)

    def supports(self, operation):
        return operation in {"create", "body"}


def paginated(read, suffix, *, page_limit=100):
    parts = urlparse(suffix)
    query = parse_qs(parts.query)
    size = min(page_limit, int(query.get("per_page", [100])[0]))
    values, count = [], 0
    for page in range(1, 1001):
        query.update(page=[str(page)], per_page=[str(size)])
        value = read(parts.path + "?" + urlencode(query, doseq=True))
        count += len(json.dumps(value).encode())
        if count > MAX_BYTES:
            raise TransportError("response_too_large", "Paginated response exceeds 50 MiB")
        values.append(value)
        items = value.get("commits", []) if isinstance(value, dict) else value
        if not isinstance(items, list):
            raise TransportError("github_read_failed", "Unexpected pagination response")
        if len(items) < size:
            return values
    raise TransportError("response_too_large", "Pagination did not finish within 1000 pages")


def mcp_texts(result):
    content = result.get("content", [])
    if not isinstance(content, list) or any(not isinstance(item, dict) or
            item.get("type") == "text" and not isinstance(item.get("text"), str) for item in content):
        raise TransportError("invalid_receipt", "Invalid MCP content")
    return [item["text"] for item in content if item.get("type") == "text"]


def mcp_failure(result, host):
    texts = mcp_texts(result)
    info = result.get("structuredContent")
    detail = "\n".join([*texts, json.dumps(info or {})])
    info = info if isinstance(info, dict) else {}
    nested = info.get("error_data")
    codes = {int(code) for code in [info.get("status_code"), info.get("status"),
                                    nested.get("status") if isinstance(nested, dict) else None]
             if re.fullmatch(r"[1-5]\d\d", str(code))}
    api_host = "api.github.com" if host == "github.com" else host
    status_pattern = (r"\b(?:HTTP(?:/[12](?:\.\d)?)?|GitHub API error|unexpected status|non-200 OK status code|"
                      r"(?:POST|PUT|PATCH|DELETE) https://" + re.escape(api_host) + r"/\S+)[ :]+([1-5]\d\d)\b")
    codes.update(int(code) for code in re.findall(status_pattern, detail))
    if len(codes) > 1 or re.search(r"(?i)read[ -]?back|receipt|after (?:posting|writing|creating)|\bGET https://", detail):
        return TransportError("transport_uncertain", "MCP did not confirm the result of the operation")
    status = next(iter(codes), None)
    return TransportError("mcp_failed", write_failure("", detail, status), status=status)


def mcp_value(result, host="github.com"):
    if not isinstance(result, dict):
        raise TransportError("invalid_receipt", "Expected an MCP tool result object")
    if result.get("isError"):
        raise mcp_failure(result, host)
    value = result.get("structuredContent")
    if value is None:
        texts = mcp_texts(result)
        if len(texts) != 1:
            raise TransportError("invalid_receipt", "MCP response has no unambiguous JSON result")
        value = json.loads(texts[0])
    if isinstance(value, dict) and isinstance(value.get("content"), str):
        value = json.loads(value["content"])
    return value


class MCPTransport:
    def __init__(self, repo, host, profile, server, bridge):
        if profile not in {"github", "codex"} or not re.fullmatch(r"[A-Za-z0-9_-]+", server):
            raise TransportError("invalid_binding", "Use the github or codex MCP profile and a literal server name")
        if profile == "codex" and host != "github.com":
            raise TransportError("unsupported_host", "The Codex GitHub connector binding supports github.com only")
        self.repo, self.host, self.profile, self.bridge = repo, host, profile, bridge
        self.owner, self.name = repo.split("/")
        self.prefix = "mcp__codex_apps__github_" if profile == "codex" else f"mcp__{server}__"
        self.binding = {"profile": profile, "server": server, "host": host, "repo": repo}

    def call(self, tool, arguments, **context):
        try:
            return mcp_value(self.bridge.exchange(self.prefix + tool, arguments, binding=self.binding, **context), self.host)
        except (BridgeError, OSError, ValueError) as error:
            raise TransportError("transport_uncertain", str(error)) from error

    def target_refs(self, base, head):
        refs = {}
        for page in range(1, 1001):
            arguments = {"owner": self.owner, "repo": self.name, "page": page, "perPage": 100}
            value = self.call("list_branches", arguments, operation="read", write=False)
            branches = value.get("branches") if isinstance(value, dict) else value
            if not isinstance(branches, list):
                raise TransportError("github_read_failed", "Expected complete branch metadata from MCP")
            for branch in branches:
                if not isinstance(branch, dict) or not isinstance(branch.get("name"), str):
                    raise TransportError("github_read_failed", "Invalid MCP branch metadata")
                name = branch["name"]
                if name in (base, head):
                    if name in refs or not isinstance(branch.get("sha"), str) or not branch["sha"]:
                        raise TransportError("github_read_failed", "Missing or ambiguous MCP branch tip. " + rejected_value("branch", name))
                    refs[name] = branch["sha"]
            if base in refs and head in refs:
                return {"base": refs[base], "head": refs[head]}
            if len(branches) < 100:
                break
        missing = base if base not in refs else head
        raise TransportError("unsupported_target", "MCP did not return the pushed branch. " + rejected_value("branch", missing))

    def read(self, suffix, pages=False):
        if pages:
            hosted_inventory = not getattr(self.bridge, "local", None) and urlparse(suffix).path == "pulls"
            return paginated(self.read, suffix, page_limit=10 if hosted_inventory else 100)
        context = {"operation": "read", "write": False}
        if self.profile == "codex":
            if suffix.startswith("git/ref/heads/"):
                suffix = suffix.replace("%2F", "/")
            return self.call("fetch", {"url": f"https://api.github.com/repos/{self.repo}/{suffix}"}, **context)
        parts = urlparse(suffix)
        query = parse_qs(parts.query)
        arguments = {"owner": self.owner, "repo": self.name}
        if parts.path.startswith("git/ref/heads/"):
            from urllib.parse import unquote
            ref = unquote(parts.path[len("git/ref/heads/"):])
            return {"ref": "refs/heads/" + ref, "object": {"sha": self.target_refs(ref, ref)["head"]}}
        if parts.path.startswith("compare/"):
            raise TransportError("unsupported_capability", "This MCP binding has no complete compare operation; use an explicitly selected read route for complete comparison coverage")
        arguments.update(page=int(query.get("page", [1])[0]), perPage=int(query.get("per_page", [100])[0]))
        if parts.path == "pulls":
            value = self.call("list_pull_requests", {**arguments, "state": "open"}, **context)
            values = value.get("pull_requests") if isinstance(value, dict) else value
            if not isinstance(values, list):
                raise TransportError("github_read_failed", "Expected the official MCP pull request list")
            return values
        match = re.fullmatch(r"pulls/(\d+)(/files)?", parts.path)
        if not match:
            raise TransportError("unsupported_capability", "MCP binding does not support this read operation")
        arguments.update(pullNumber=int(match[1]), method="get_files" if match[2] else "get")
        value = self.call("pull_request_read", arguments, **context)
        if match[2]:
            return value.get("files") if isinstance(value, dict) else value
        return value

    def commit_repository(self, sha, operation):
        if not isinstance(sha, str) or not sha or sha in {".", ".."} or quote(sha, safe="") != sha:
            raise TransportError("github_target_changed", "Missing or invalid pinned head SHA")
        context = {"operation": operation, "write": False}
        if self.profile == "github":
            value = self.call("get_commit", {"owner": self.owner, "repo": self.name, "sha": sha, "detail": "none"}, **context)
        else:
            value = self.call("fetch", {"url": f"https://api.github.com/repos/{self.repo}/commits/{quote(sha, safe='')}?per_page=1"}, **context)
        actual = value.get("sha") if isinstance(value, dict) else None
        if actual != sha:
            raise TransportError("github_target_changed", "MCP returned a different commit. " + rejected_value("sha", actual))
        return repository_url(self.host, value.get("html_url"), f"/commit/{sha}")

    def verify_target(self, sha):
        try:
            actual = self.commit_repository(sha, "verify_writer")
        except TransportError as error:
            if error.code != "github_target_changed":
                raise
            raise TransportError("writer_target_mismatch", str(error)) from error
        if actual.casefold() != self.repo.casefold():
            raise TransportError("writer_target_mismatch", "MCP returned a different repository. " + rejected_value("repository", actual))

    def write(self, operation, fields, directory):
        if fields.get("attachments"):
            raise TransportError("unsupported_capability", "This MCP binding has no attachment upload tool")
        arguments = {"repository_full_name": self.repo} if self.profile == "codex" else {"owner": self.owner, "repo": self.name}
        if operation == "create":
            tool = "create_pull_request"
            arguments.update({key: fields[key] for key in ("base", "head", "title")})
            arguments.update(body=Path(fields["body_file"]).read_bytes().decode("utf-8"), draft=True)
        else:
            arguments["pr_number" if self.profile == "codex" else "pullNumber"] = fields["number"]
            tool = "update_pull_request"
            if operation == "body":
                arguments["body"] = Path(fields["body_file"]).read_bytes().decode("utf-8")
            elif operation in {"ready", "draft"}:
                if self.profile == "codex":
                    tool = "mark_pull_request_ready_for_review" if operation == "ready" else "convert_pull_request_to_draft"
                else:
                    arguments["draft"] = operation == "draft"
            else:
                raise TransportError("unsupported_operation", f"Unknown publication operation: {operation}")
        try:
            if getattr(self, "before_write", None):
                self.before_write({"tool": self.prefix + tool, "arguments": arguments, "binding": self.binding})
            value = self.call(tool, arguments, operation=operation, write=True, bundle=directory,
                              body_file=fields.get("body_file"))
            return WriteResult(True, output=(value.get("html_url") or value.get("url") or "") if isinstance(value, dict) else "")
        except TransportError as error:
            return WriteResult(False, detail=command_failure("", str(error)), status_code=error.status)

    def actor(self):
        value = self.call("get_me" if self.profile == "github" else "get_user_login", {}, operation="actor", write=False)
        return value.get("login") if isinstance(value, dict) else None

    def supports(self, operation):
        if operation in {"attachments", "create_attachments"}:
            return False
        tool = {"create": "create_pull_request", "body": "update_pull_request", "ready": "update_pull_request",
                "draft": "update_pull_request", "artifact": "pull_request_artifact_write"}.get(operation)
        local = getattr(self.bridge, "local", None)
        try:
            return not tool or not local or local.supports(tool)
        except ValueError:
            return False


class GraphQLTransport:
    def __init__(self, repo, host, runner=None):
        from graphql import GraphQLAPI
        self.executor = RESTTransport(repo, host, runner)
        self.api = GraphQLAPI(repo, host, self.request)

    def request(self, query, variables, mutation=False):
        status, raw = self.executor.request("POST", "graphql", {"query": query, "variables": variables}, global_path=True)
        if status >= 300:
            code = "github_write_rejected" if mutation and 400 <= status < 500 and status not in {408, 429} else "transport_uncertain" if mutation else "github_read_failed"
            raise TransportError(code, f"HTTP {status}: {write_failure(raw, '', status)}", status=status)
        try:
            return json.loads(raw)
        except ValueError as error:
            raise TransportError("transport_uncertain" if mutation else "github_read_failed", "GraphQL returned invalid JSON") from error

    def target_refs(self, base, head):
        from graphql import GraphQLError
        try:
            return self.api.target_refs(base, head)
        except GraphQLError as error:
            raise TransportError(error.code, str(error)) from error

    def read(self, suffix, pages=False, global_path=False):
        from graphql import GraphQLError
        try:
            return self.api.read(suffix, pages=pages, global_path=global_path)
        except GraphQLError as error:
            raise TransportError(error.code, str(error)) from error

    def write(self, operation, fields, directory):
        from graphql import GraphQLError
        if fields.get("attachments"):
            raise TransportError("unsupported_capability", "GraphQL has no supported screenshot upload operation")
        try:
            value = self.api.write(operation, {**fields, **({"body": Path(fields["body_file"]).read_bytes().decode("utf-8")} if "body_file" in fields else {})})
            return WriteResult(True, value.get("html_url", ""))
        except GraphQLError as error:
            raise TransportError(error.code, str(error)) from error

    def verify_target(self, sha):
        from graphql import GraphQLError
        try:
            return self.api.verify_target(sha)
        except GraphQLError as error:
            raise TransportError(error.code, str(error)) from error

    def actor(self):
        from graphql import GraphQLError
        try:
            return self.api.actor()
        except GraphQLError as error:
            raise TransportError(error.code, str(error)) from error

    def supports(self, operation):
        return operation in {"create", "body", "ready", "draft"}


def request_digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
