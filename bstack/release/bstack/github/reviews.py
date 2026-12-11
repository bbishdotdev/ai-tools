import base64
import hashlib
import json
import os
from pathlib import Path
import re
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlencode, urlparse
from urllib.request import Request, build_opener

from bridge import BridgeError
from cli_output import command_failure
from contracts import ReviewError, canonical
from forge import MAX_BYTES, NoRedirect, TransportError, mcp_value
from host import CommandFailure, command
from review_actions import action_request


class WriteRejected(ReviewError):
    pass


class WriteNotSent(ReviewError):
    pass


def connection_settings(value=None):
    value = {} if value is None else value
    if not isinstance(value, dict) or set(value) - {"transport", "mcp_profile", "mcp_server", "bridge_timeout"}:
        raise ReviewError("github accepts transport, mcp_profile, mcp_server and bridge_timeout")
    result = {"transport": "cli", "mcp_profile": "github", "mcp_server": "github", "bridge_timeout": 180, **value}
    if result["transport"] not in {"cli", "rest", "mcp"} or result["mcp_profile"] not in {"github", "codex"}:
        raise ReviewError("Use cli, rest or mcp and the github or codex MCP profile")
    if not isinstance(result["mcp_server"], str) or not re.fullmatch(r"[A-Za-z0-9_-]+", result["mcp_server"]):
        raise ReviewError("mcp_server must be a literal server name")
    if type(result["bridge_timeout"]) is not int or not 1 <= result["bridge_timeout"] <= 1800:
        raise ReviewError("bridge_timeout must be an integer between 1 and 1800")
    return result


def source_settings(value, connection, project):
    value = {} if value is None else value
    if not isinstance(value, dict) or set(value) - {"kind", "repository"}:
        raise ReviewError("source accepts kind and repository")
    kind = value.get("kind", "cli" if connection["transport"] == "cli" else "local")
    repository = value.get("repository")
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


def discussion_item(item):
    if not isinstance(item, dict) or type(item.get("id")) is not int or not isinstance(item.get("body", ""), str):
        raise ReviewError("GitHub returned an incomplete discussion entry")
    author = item.get("author") or (item.get("user") or {}).get("login")
    if not isinstance(author, str) or not author:
        raise ReviewError("GitHub omitted a discussion author")
    return {**{key: item.get(key) for key in ("id", "body", "created_at", "updated_at", "submitted_at", "state", "commit_id", "path", "line", "side", "in_reply_to_id", "html_url", "node_id")}, "body": item.get("body") or "", "author": author}


class ReviewGitHub:
    def __init__(self, target, connection=None, bridge=None):
        self.target = target
        self.connection = connection_settings(connection)
        self.bridge = bridge
        self.prefix = f"repos/{target['repo']}/"
        self.owner, self.repo = target["repo"].split("/")
        self.binding = {"profile": self.connection["mcp_profile"], "server": self.connection["mcp_server"], **{key: target[key] for key in ("host", "repo")}}
        if self.connection["transport"] == "mcp" and self.connection["mcp_profile"] == "codex" and target["host"] != "github.com":
            raise ReviewError("The Codex GitHub MCP binding supports github.com only")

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
            raise ReviewError(command_failure("", str(exc))) from exc
        if isinstance(result, dict) and result.get("isError"):
            detail = command_failure("", "\n".join(item.get("text", "") for item in result.get("content", []) if item.get("type") == "text") or json.dumps(result.get("structuredContent", {})))
            structured = result.get("structuredContent") or {}
            status = structured.get("status_code", structured.get("status", (structured.get("error_data") or {}).get("status"))) if isinstance(structured, dict) else None
            status = int(status) if isinstance(status, str) and re.fullmatch(r"[1-5][0-9]{2}", status) else status
            rejected = {400, 401, 403, 404, 405, 409, 410, 413, 415, 422}
            codes = r"(?:400|401|403|404|405|409|410|413|415|422)"
            explicit_status = re.search(r"\b(?:HTTP(?:/[12](?:\.\d)?)?|GitHub API error|unexpected status|non-200 OK status code)[ :]+" + codes + r"\b", detail)
            api_host = "api.github.com" if self.target["host"] == "github.com" else self.target["host"]
            provider_status = re.search(r"\b(?:POST|PUT|PATCH|DELETE) https://" + re.escape(api_host) + r"/\S+: " + codes + r"\b", detail)
            if context.get("write") and (type(status) is int and status in rejected or explicit_status or provider_status):
                raise WriteRejected(detail)
            raise ReviewError(detail)
        if raw or context.get("write"):
            if not isinstance(result, dict):
                raise ReviewError("Expected an MCP tool result object")
            return result
        try:
            return mcp_value(result)
        except (TransportError, ValueError, OSError) as exc:
            raise ReviewError(command_failure("", str(exc))) from exc

    def _api(self, path, pages=False, data=None, global_path=False):
        if pages:
            if self.connection["transport"] == "cli":
                result = self._cli(path, True)
                if not isinstance(result, list) or not all(isinstance(page, list) for page in result):
                    raise ReviewError("Unexpected paginated GitHub response")
                return [item for page in result for item in page]
            parsed = urlparse(path)
            query = parse_qs(parsed.query)
            return self._pages(lambda page: self._api(parsed.path + "?" + urlencode({**query, "page": [page], "per_page": [100]}, doseq=True)))
        if self.connection["transport"] == "cli":
            return self._cli(path, False, data, global_path)
        if self.connection["transport"] == "mcp":
            if self.official or data is not None or global_path:
                raise ReviewError("This operation requires a supported semantic MCP binding")
            return self._mcp("fetch", {"url": f"https://api.github.com/{self.prefix}{path}"})
        token = ((os.environ.get("GH_ENTERPRISE_TOKEN") or os.environ.get("GITHUB_ENTERPRISE_TOKEN")) if self.target["host"] != "github.com" else None) or os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
        if not token:
            raise ReviewError("Direct REST review requires an environment token for the selected host")
        base = "https://api.github.com" if self.target["host"] == "github.com" else f"https://{self.target['host']}/api/v3"
        request = Request(f"{base}/{path if global_path else self.prefix + path}", data=canonical(data).encode() if data is not None else None,
                          headers={"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json", "Content-Type": "application/json", "User-Agent": "bstack"},
                          method="POST" if data is not None else "GET")
        try:
            with build_opener(NoRedirect()).open(request, timeout=120) as response:
                body = response.read(MAX_BYTES + 1)
                if len(body) > MAX_BYTES:
                    raise ReviewError("GitHub response exceeds 50 MiB")
                return json.loads(body)
        except HTTPError as exc:
            detail = f"HTTP {exc.code}: {command_failure(exc.read(2000), '')}"
            if data is not None and 400 <= exc.code < 500 and exc.code not in {408, 429}:
                raise WriteRejected(detail) from exc
            raise ReviewError(detail) from exc
        except (URLError, OSError, ValueError) as exc:
            raise ReviewError(command_failure("", str(exc))) from exc

    def _cli(self, path, pages=False, data=None, global_path=False):
        args = ["gh", "api", "--hostname", self.target["host"], path if global_path else self.prefix + path]
        if pages:
            args += ["--paginate", "--slurp"]
        if data is not None:
            args += ["--method", "POST", "--input", "-"]
        try:
            output = command(args, data=canonical(data) if data is not None else None, env={"GH_HOST": self.target["host"], "GH_PROMPT_DISABLED": "1"})
            return json.loads(output)
        except CommandFailure as exc:
            if data is not None and re.search(r"\bHTTP[ :]+(?:400|401|403|404|405|409|410|413|415|422)\b", exc.detail):
                raise WriteRejected(exc.detail) from exc
            raise
        except ValueError as exc:
            raise ReviewError("GitHub returned invalid JSON") from exc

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
        raw = self._read_pr("get") if self.official else self._api(f"pulls/{self.target['number']}")
        return pr_metadata(raw, self.target)

    def actor(self):
        value = (self._mcp("get_me", {}) if self.official else self._mcp("get_user_login", {})) if self.connection["transport"] == "mcp" else self._api("user", global_path=True)
        login = value.get("login") if isinstance(value, dict) else None
        if not isinstance(login, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*", login):
            raise ReviewError("GitHub did not identify the authenticated account")
        return login

    def file_at(self, commit, path):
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
            if re.search(r"\b(?:HTTP[ :]+|GitHub API error )404\b", str(error)):
                return None
            raise
        if isinstance(value, dict) and value.get("message") == "Not Found":
            return None
        if not isinstance(value, dict) or value.get("type") != "file" or value.get("encoding") != "base64" or not isinstance(value.get("content"), str):
            raise ReviewError(f"Cannot read {path} from the pinned target revision")
        try:
            return base64.b64decode("".join(value["content"].split()), validate=True).decode("utf-8")
        except (ValueError, UnicodeError) as error:
            raise ReviewError(f"Invalid text in {path} at the pinned target revision") from error

    def _threads(self):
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

    def state(self, pr=None):
        pr = self.metadata() if pr is None else pr
        empty = {"comments": [], "reviews": [], "inline": []}
        if pr["state"] != "open" or pr.get("merged") or pr.get("mergeable") is False or pr.get("mergeable_state") == "dirty":
            return {"target": self.target, "pr": pr, "open_prs": [], "discussion": empty}
        number = self.target["number"]
        if self.official:
            pulls = self._pages(lambda page: self._mcp("list_pull_requests", {"owner": self.owner, "repo": self.repo, "state": "open", "page": page, "perPage": 100}), limit=10000)
            collections = {"comments": self._pages(lambda page: self._read_pr("get_comments", page=page, perPage=100)),
                           "reviews": self._pages(lambda page: self._read_pr("get_reviews", page=page, perPage=100)), "inline": self._threads()}
        else:
            pulls = self._api("pulls?state=open&per_page=100", pages=True)
            collections = {label: self._api(endpoint, pages=True) for label, endpoint in
                           (("comments", f"issues/{number}/comments?per_page=100"), ("reviews", f"pulls/{number}/reviews?per_page=100"), ("inline", f"pulls/{number}/comments?per_page=100"))}
        inventory = sorted([pr_metadata(item) for item in pulls if item["number"] != number], key=lambda item: item["number"])
        if len({item["number"] for item in inventory}) != len(inventory):
            raise ReviewError("Open PR pagination changed during collection; retry")
        discussion = {}
        for label, items in collections.items():
            if len(items) > 2000:
                raise ReviewError("PR discussion exceeds 2000 entries; narrow the review context before running")
            discussion[label] = [discussion_item(item) for item in items]
            if len({item["id"] for item in discussion[label]}) != len(items):
                raise ReviewError("GitHub repeated a discussion entry")
        return {"target": self.target, "pr": pr, "open_prs": inventory, "discussion": discussion}

    def checks(self, head):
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

    def supports_reaction(self, kind):
        return self.connection["transport"] != "mcp" or self.connection["mcp_profile"] == "codex" and kind != "reviews"

    def require_actions(self, actions):
        if self.connection["transport"] == "mcp":
            for item in actions:
                try:
                    action_request(self.binding, self.target, item, "a" * 40)
                except (KeyError, ValueError) as exc:
                    raise ReviewError(str(exc)) from exc

    def _graph(self, query, **variables):
        value = self._api("graphql", data={"query": query, "variables": variables}, global_path=True)
        if not isinstance(value, dict) or value.get("errors") or not isinstance(value.get("data"), dict):
            raise ReviewError("GitHub could not confirm the review reaction")
        return value["data"]

    def reaction_present(self, item, user):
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
                return match
            cursor = connection["pageInfo"]["endCursor"]
            if not cursor:
                raise ReviewError("GitHub returned incomplete reaction pagination")

    def submit_action(self, item, result, directory):
        destination, number = item["destination"], self.target["number"]
        if self.connection["transport"] == "mcp":
            try:
                journal = json.loads((Path(directory) / "publication.json").read_text())
                if self.actor().casefold() != journal["actor"].casefold():
                    raise ReviewError("The selected writer's GitHub account changed")
                current = self.metadata()
                head = result["snapshot"]["pr"]["head"]["sha"]
                if current["state"] != "open" or current.get("merged") or current.get("mergeable") is False or current.get("mergeable_state") == "dirty":
                    raise ReviewError("The PR is closed or has merge conflicts; reassess before publishing")
                if current["head"]["sha"] != head and not result.get("stale_exhausted"):
                    raise ReviewError("Review is stale: selected writer observed another PR head")
                tool, args = action_request(self.binding, self.target, item, head, result.get("stale_exhausted", False))
            except (ReviewError, OSError, ValueError, KeyError) as exc:
                raise WriteNotSent(str(exc)) from exc
            prefix = "mcp__codex_apps__github_" if self.connection["mcp_profile"] == "codex" else f"mcp__{self.connection['mcp_server']}__"
            self._mcp(tool[len(prefix):], args, operation="review_action", write=True,
                              review={"directory": directory, "action_id": item["id"]})
            if item["kind"] == "reaction":
                receipt = self.reaction_present(item, journal["actor"])
                if receipt is None:
                    raise ReviewError("GitHub did not return the written reaction")
                return receipt
            kind = "reviews" if item["kind"] == "review" else "inline" if item["kind"] == "reply" else "comments"
            actor = self.actor()
            candidates = [entry for entry in self.state()["discussion"][kind] if entry["body"] == item["body"] and entry["author"].casefold() == actor.casefold()]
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
