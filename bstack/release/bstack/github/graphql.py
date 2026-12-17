import base64
import hashlib
import json
import re
from urllib.parse import parse_qs, quote, unquote, urlparse

from accounts import rejected_value, valid_login


MAX_BYTES = 50 * 1024 * 1024
MAX_PAGES = 1000
REPOSITORY = "id nameWithOwner url"
PAGE_INFO = "totalCount pageInfo{hasNextPage endCursor}"
PULL_REQUEST = """
id fullDatabaseId number title body state isDraft url updatedAt
merged mergeable mergeStateStatus changedFiles additions deletions author{login}
baseRefName baseRefOid headRefName headRefOid
baseRepository{id nameWithOwner url} headRepository{id nameWithOwner url}
"""
DISCUSSION = "id fullDatabaseId body createdAt updatedAt url author{login}"
REVIEW = DISCUSSION + " submittedAt state commit{oid}"
COMMENT = DISCUSSION + " path line commit{oid} replyTo{fullDatabaseId}"
REACTION = "id databaseId content user{login}"


class GraphQLError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def incomplete(message):
    raise GraphQLError("github_read_incomplete", message)


def object_value(value, label):
    if not isinstance(value, dict):
        incomplete(f"GraphQL omitted {label}")
    return value


def text_value(value, label):
    if not isinstance(value, str) or not value:
        incomplete(f"GraphQL omitted {label}")
    return value


def database_id(value):
    if isinstance(value, str) and re.fullmatch(r"[1-9][0-9]*", value):
        value = int(value)
    if type(value) is not int or value <= 0:
        incomplete("GraphQL omitted a numeric object identity")
    return value


def commit_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{40,64}", value):
        incomplete("GraphQL omitted the exact commit identity")
    return value


class GraphQLAPI:
    def __init__(self, repo, host, request):
        if not isinstance(repo, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
            raise GraphQLError("invalid_target", "GraphQL requires an owner/repository target")
        if not isinstance(host, str) or not re.fullmatch(r"[A-Za-z0-9.-]+", host):
            raise GraphQLError("invalid_target", "GraphQL requires a literal GitHub hostname")
        self.repo, self.host, self.request = repo, host.lower(), request
        self.owner, self.name = repo.split("/")

    def _call(self, query, variables, mutation=False):
        value = self.request(query, variables, mutation=mutation)
        code = "github_write_uncertain" if mutation else "github_read_incomplete"
        if not isinstance(value, dict):
            raise GraphQLError(code, "GraphQL returned no response envelope")
        if "errors" in value and not isinstance(value["errors"], list):
            raise GraphQLError(code, "GraphQL returned an invalid error envelope")
        if value.get("errors"):
            errors = value["errors"]
            messages = [item.get("message", "GraphQL error") for item in errors if isinstance(item, dict)] if isinstance(errors, list) else []
            validation = {"GRAPHQL_VALIDATION_FAILED", "undefinedField", "undefinedInputField", "variableMismatch", "argumentNotAccepted"}
            if isinstance(errors, list) and errors and all(isinstance(item, dict) and
                    (item.get("type") in validation or isinstance(item.get("extensions"), dict) and item["extensions"].get("code") in validation) for item in errors):
                code = "unsupported_capability"
            raise GraphQLError(code, "; ".join(str(item) for item in messages)[:1000] or "GraphQL reported an incomplete operation")
        if not isinstance(value.get("data"), dict):
            raise GraphQLError(code, "GraphQL omitted operation data")
        return value["data"]

    def _canonical_url(self, value, path, fragment=None):
        parsed = urlparse(text_value(value, "canonical URL"))
        if (parsed.scheme != "https" or parsed.netloc.lower() != self.host or parsed.path.casefold() != path.casefold()
                or parsed.query or (fragment is None and parsed.fragment) or (fragment is not None and parsed.fragment != fragment)):
            raise GraphQLError("github_target_changed", "GraphQL returned an object outside the selected GitHub target")
        return value

    def _repository(self, value):
        value = object_value(value, "repository")
        if text_value(value.get("nameWithOwner"), "repository name").casefold() != self.repo.casefold():
            raise GraphQLError("github_target_changed", "GraphQL returned a different repository")
        self._canonical_url(value.get("url"), f"/{self.repo}")
        text_value(value.get("id"), "repository node ID")
        return value

    def _repo_query(self, fields, variables=None, declarations=""):
        query = "query($owner:String!,$name:String!" + declarations + "){repository(owner:$owner,name:$name){" + REPOSITORY + " " + fields + "}}"
        data = self._call(query, {"owner": self.owner, "name": self.name, **(variables or {})})
        return self._repository(data.get("repository"))

    def _pr(self, value, number=None):
        value = object_value(value, "pull request")
        actual = database_id(value.get("number"))
        if number is not None and actual != number:
            raise GraphQLError("github_target_changed", "GraphQL returned a different pull request")
        self._canonical_url(value.get("url"), f"/{self.repo}/pull/{actual}")
        self._repository(value.get("baseRepository"))
        text_value(value.get("id"), "pull request node ID")
        for key in ("body", "title", "updatedAt"):
            if not isinstance(value.get(key), str):
                incomplete(f"GraphQL omitted pull request {key}")
        if (value.get("state") not in {"OPEN", "CLOSED", "MERGED"} or type(value.get("isDraft")) is not bool
                or type(value.get("merged")) is not bool or value.get("mergeable") not in {"MERGEABLE", "CONFLICTING", "UNKNOWN"}):
            incomplete("GraphQL omitted the pull request state")
        result = {"id": database_id(value.get("fullDatabaseId")), "node_id": value["id"], "number": actual,
                  "title": value["title"], "body": value["body"], "state": "open" if value["state"] == "OPEN" else "closed",
                  "draft": value["isDraft"], "html_url": value["url"], "updated_at": value["updatedAt"],
                  "merged": value.get("merged"), "mergeable": {"MERGEABLE": True, "CONFLICTING": False, "UNKNOWN": None}.get(value.get("mergeable")),
                  "mergeable_state": text_value(value.get("mergeStateStatus"), "merge status").lower(),
                  "user": {"login": text_value((value.get("author") or {}).get("login"), "pull request author")}}
        for key, field in (("changed_files", "changedFiles"), ("additions", "additions"), ("deletions", "deletions")):
            if type(value.get(field)) is not int or value[field] < 0:
                incomplete(f"GraphQL omitted pull request {field}")
            result[key] = value[field]
        for side in ("base", "head"):
            repository = value.get(side + "Repository")
            result[side] = {"ref": text_value(value.get(side + "RefName"), side + " ref"),
                            "sha": commit_id(value.get(side + "RefOid")),
                            "repo": {"full_name": repository.get("nameWithOwner")} if isinstance(repository, dict) else None}
        return result

    def _metadata(self, number):
        return self._pr(self._repo_query("pullRequest(number:$number){" + PULL_REQUEST + "}", {"number": number}, ",$number:Int!").get("pullRequest"), number)

    def _pages(self, fetch, normalize=lambda value: value, identity=lambda value: value.get("id")):
        pages, cursor, seen_cursors, seen_items, count, size, total = [], None, set(), set(), 0, 0, None
        for _ in range(MAX_PAGES):
            connection = object_value(fetch(cursor), "paginated connection")
            rows, info, current_total = connection.get("nodes"), connection.get("pageInfo"), connection.get("totalCount")
            if not isinstance(rows, list) or not isinstance(info, dict) or type(info.get("hasNextPage")) is not bool or type(current_total) is not int or current_total < 0:
                incomplete("GraphQL omitted complete pagination information")
            if total is not None and current_total != total:
                incomplete("GraphQL collection changed during pagination; collect it again")
            total = current_total
            size += len(json.dumps(rows, ensure_ascii=False).encode())
            if size > MAX_BYTES:
                incomplete("GraphQL collection exceeds 50 MiB")
            normalized = []
            for row in rows:
                row = object_value(row, "collection entry")
                key = identity(row)
                if type(key) not in {str, int} or not key or key in seen_items:
                    incomplete("GraphQL returned a missing or repeated collection identity")
                seen_items.add(key)
                normalized.append(normalize(row))
            count += len(rows)
            pages.append(normalized)
            if not info["hasNextPage"]:
                if count != total:
                    incomplete("GraphQL returned an incomplete collection")
                return pages
            cursor = info.get("endCursor")
            if not isinstance(cursor, str) or not cursor or cursor in seen_cursors or not rows or count >= total:
                incomplete("GraphQL returned incomplete or repeated pagination")
            seen_cursors.add(cursor)
        incomplete("GraphQL pagination exceeded its bounded page limit")

    def _pr_pages(self, number, field, fields, normalize=lambda value: value, identity=lambda value: value.get("id")):
        def fetch(cursor):
            repository = self._repo_query("pullRequest(number:$number){number url " + field + "(first:100,after:$cursor){nodes{" + fields + "} " + PAGE_INFO + "}}",
                                          {"number": number, "cursor": cursor}, ",$number:Int!,$cursor:String")
            pr = object_value(repository.get("pullRequest"), "pull request")
            if pr.get("number") != number:
                raise GraphQLError("github_target_changed", "GraphQL returned a different pull request")
            self._canonical_url(pr.get("url"), f"/{self.repo}/pull/{number}")
            return pr.get(field)
        return self._pages(fetch, normalize, identity)

    def _discussion(self, value, number, kind):
        identity = database_id(value.get("fullDatabaseId"))
        fragment = {"comments": "issuecomment-", "reviews": "pullrequestreview-", "inline": "discussion_r"}[kind] + str(identity)
        self._canonical_url(value.get("url"), f"/{self.repo}/pull/{number}", fragment)
        if not isinstance(value.get("body"), str):
            incomplete("GraphQL omitted a discussion body")
        result = {"id": identity, "node_id": text_value(value.get("id"), "discussion node ID"), "body": value["body"],
                  "user": {"login": text_value((value.get("author") or {}).get("login"), "discussion author")},
                  "created_at": value.get("createdAt"), "updated_at": value.get("updatedAt"), "html_url": value["url"]}
        if kind == "reviews":
            result.update(state=text_value(value.get("state"), "review state"), submitted_at=value.get("submittedAt"))
        if kind in {"reviews", "inline"}:
            result["commit_id"] = commit_id((value.get("commit") or {}).get("oid"))
        if kind == "inline":
            parent = value.get("replyTo")
            result.update(path=value.get("path"), line=value.get("line"), in_reply_to_id=database_id(parent.get("fullDatabaseId")) if isinstance(parent, dict) else None)
        return result

    def _threads(self, number, thread_states=None):
        fields = "id diffSide comments(first:100){nodes{" + COMMENT + "} " + PAGE_INFO + "}"
        if thread_states is not None:
            fields += " isResolved isOutdated"
        thread_pages = self._pr_pages(number, "reviewThreads", fields)
        result, identities, size = [], set(), 0
        for page in thread_pages:
            for thread in page:
                node_id = text_value(thread.get("id"), "review thread identity")
                if thread.get("diffSide") not in {"LEFT", "RIGHT"}:
                    incomplete("GraphQL omitted the review thread's diff side")
                def fetch(cursor):
                    if cursor is None:
                        return thread.get("comments")
                    data = self._call("query($id:ID!,$cursor:String){node(id:$id){... on PullRequestReviewThread{id repository{" + REPOSITORY + "} pullRequest{number url} comments(first:100,after:$cursor){nodes{" + COMMENT + "} " + PAGE_INFO + "}}}}", {"id": node_id, "cursor": cursor})
                    node = object_value(data.get("node"), "review thread")
                    self._repository(node.get("repository"))
                    pr = object_value(node.get("pullRequest"), "thread pull request")
                    if node.get("id") != node_id or pr.get("number") != number:
                        raise GraphQLError("github_target_changed", "GraphQL returned a different review thread")
                    self._canonical_url(pr.get("url"), f"/{self.repo}/pull/{number}")
                    return node.get("comments")
                rows = [row for page in self._pages(fetch, lambda row: self._discussion(row, number, "inline")) for row in page]
                if not rows or rows[0].get("in_reply_to_id") is not None:
                    incomplete("GraphQL omitted the root of a review thread")
                root = rows[0]["id"]
                if thread_states is not None:
                    thread_states.append({"id": node_id, "root_id": root, "resolved": thread.get("isResolved"),
                                          "outdated": thread.get("isOutdated")})
                for row in rows:
                    if row["id"] in identities or row.get("in_reply_to_id") not in {None, root} or row is not rows[0] and row.get("in_reply_to_id") is None:
                        incomplete("GraphQL returned an inconsistent review thread")
                    identities.add(row["id"])
                    result.append({**row, "side": thread.get("diffSide"), "thread_id": node_id})
                size += len(json.dumps(rows).encode())
                if len(result) > 100000 or size > MAX_BYTES:
                    incomplete("GraphQL review threads exceed the bounded collection limit")
        return result

    def _commit(self, sha, fields=""):
        commit_id(sha)
        value = self._repo_query("object(oid:$sha){__typename oid ... on Commit{url " + fields + "}}", {"sha": sha}, ",$sha:GitObjectID!").get("object")
        value = object_value(value, "commit")
        if value.get("__typename") != "Commit" or value.get("oid") != sha:
            raise GraphQLError("github_target_changed", "GraphQL returned a different commit")
        self._canonical_url(value.get("url"), f"/{self.repo}/commit/{sha}")
        return value

    def verify_target(self, sha):
        value = self._commit(sha)
        return {"sha": value["oid"], "html_url": value["url"]}

    def actor(self):
        value = self._call("query{viewer{login url}}", {}).get("viewer")
        value = object_value(value, "authenticated account")
        login = value.get("login")
        if not valid_login(login):
            incomplete("GraphQL returned an invalid authenticated account. " + rejected_value("login", login))
        self._canonical_url(value.get("url"), "/" + quote(login, safe=""))
        return login

    def _checks(self, sha):
        fields = "__typename ... on CheckRun{id name status conclusion detailsUrl} ... on StatusContext{id context state description targetUrl}"
        def fetch(cursor):
            value = self._repo_query("object(oid:$sha){__typename oid ... on Commit{url statusCheckRollup{contexts(first:100,after:$cursor){nodes{" + fields + "} " + PAGE_INFO + "}}}}",
                                     {"sha": sha, "cursor": cursor}, ",$sha:GitObjectID!,$cursor:String").get("object")
            value = object_value(value, "commit checks")
            if value.get("__typename") != "Commit" or value.get("oid") != sha:
                raise GraphQLError("github_target_changed", "GraphQL returned checks for another commit")
            self._canonical_url(value.get("url"), f"/{self.repo}/commit/{sha}")
            if value.get("statusCheckRollup") is None:
                return {"nodes": [], "totalCount": 0, "pageInfo": {"hasNextPage": False, "endCursor": None}}
            return object_value(value["statusCheckRollup"], "status rollup").get("contexts")
        checks, statuses = [], []
        for page in self._pages(fetch):
            for row in page:
                if row.get("__typename") == "CheckRun":
                    checks.append({"name": text_value(row.get("name"), "check name"), "status": text_value(row.get("status"), "check status").lower(),
                                   "conclusion": row.get("conclusion").lower() if isinstance(row.get("conclusion"), str) else None, "details_url": row.get("detailsUrl")})
                elif row.get("__typename") == "StatusContext":
                    statuses.append({"context": text_value(row.get("context"), "status context"), "state": text_value(row.get("state"), "status state").lower(),
                                     "description": row.get("description"), "target_url": row.get("targetUrl")})
                else:
                    incomplete("GraphQL returned an unsupported status context")
        return checks, statuses

    def _contents(self, path, sha):
        commit_id(sha)
        value = self._repo_query("commit:object(oid:$sha){__typename oid} object(expression:$expression){__typename ... on Blob{oid byteSize text isBinary isTruncated}}",
                                 {"sha": sha, "expression": sha + ":" + path}, ",$sha:GitObjectID!,$expression:String!")
        pinned = object_value(value.get("commit"), "pinned policy commit")
        if pinned.get("__typename") != "Commit" or pinned.get("oid") != sha:
            raise GraphQLError("github_target_changed", "GraphQL did not verify the pinned policy commit")
        blob = value.get("object")
        if blob is None:
            return {"message": "Not Found"}
        if (not isinstance(blob, dict) or blob.get("__typename") != "Blob" or blob.get("isBinary") is not False
                or blob.get("isTruncated") is not False or not isinstance(blob.get("text"), str)):
            incomplete("GraphQL did not return complete UTF-8 policy content")
        data = blob["text"].encode()
        oid = commit_id(blob.get("oid"))
        actual = hashlib.new("sha256" if len(oid) == 64 else "sha1", b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()
        if len(data) != blob.get("byteSize") or len(data) > MAX_BYTES or actual != oid:
            incomplete("GraphQL policy content does not match its Git blob identity")
        return {"type": "file", "path": path, "sha": oid, "encoding": "base64", "content": base64.b64encode(data).decode()}

    def _branch_tip(self, ref, branch):
        ref = object_value(ref, "branch ref")
        target = object_value(ref.get("target"), "branch target")
        if ref.get("prefix") != "refs/heads/" or ref.get("name") != branch or target.get("__typename") != "Commit":
            raise GraphQLError("github_target_changed", "GraphQL returned a different branch. " + rejected_value("branch", ref.get("name")))
        return commit_id(target.get("oid"))

    def target_refs(self, base, head):
        fields = "base:ref(qualifiedName:$base){name prefix target{__typename oid}} head:ref(qualifiedName:$head){name prefix target{__typename oid}}"
        refs = self._repo_query(fields, {"base": "refs/heads/" + base, "head": "refs/heads/" + head}, ",$base:String!,$head:String!")
        return {"base": self._branch_tip(refs.get("base"), base), "head": self._branch_tip(refs.get("head"), head)}

    def read(self, suffix, pages=False, global_path=False):
        parsed = urlparse(suffix)
        path, params = parsed.path, parse_qs(parsed.query)
        if global_path:
            if path == f"repos/{self.repo}":
                query = "query($owner:String!,$name:String!){repository(owner:$owner,name:$name){" + REPOSITORY + "}}"
                data = self._call(query, {"owner": self.owner, "name": self.name})
                value = object_value(data.get("repository"), "repository")
                return {"node_id": value.get("id"), "full_name": value.get("nameWithOwner"), "html_url": value.get("url")}
            if path == "user":
                return {"login": self.actor()}
            raise GraphQLError("unsupported_capability", f"GraphQL has no binding for global {path}")
        if path.startswith("git/ref/heads/"):
            branch = unquote(path[len("git/ref/heads/"):])
            value = self._repo_query("ref(qualifiedName:$ref){name prefix target{__typename oid}}", {"ref": "refs/heads/" + branch}, ",$ref:String!").get("ref")
            return {"ref": "refs/heads/" + branch, "object": {"sha": self._branch_tip(value, branch)}}
        if path == "pulls":
            state = params.get("state", ["open"])[0]
            states = {"open": ["OPEN"], "closed": ["CLOSED", "MERGED"], "all": ["OPEN", "CLOSED", "MERGED"]}.get(state)
            if states is None:
                raise GraphQLError("unsupported_capability", "GraphQL inventory requires open, closed or all state")
            base, head = params.get("base", [None])[0], params.get("head", [None])[0]
            head_owner, separator, head_branch = head.partition(":") if head else (None, None, None)
            def fetch(cursor):
                return self._repo_query("pullRequests(first:100,after:$cursor,states:$states,baseRefName:$base,headRefName:$head){nodes{" + PULL_REQUEST + "} " + PAGE_INFO + "}",
                                        {"cursor": cursor, "states": states, "base": base, "head": head_branch if separator else head},
                                        ",$cursor:String,$states:[PullRequestState!],$base:String,$head:String").get("pullRequests")
            collected = self._pages(fetch, self._pr)
            if separator:
                collected = [[row for row in page if ((row.get("head") or {}).get("repo") or {}).get("full_name", "").split("/")[0].casefold() == head_owner.casefold()] for page in collected]
            return collected if pages else [row for page in collected for row in page]
        match = re.fullmatch(r"pulls/([1-9][0-9]*)(?:/(files|reviews|comments))?", path)
        if match:
            number, kind = int(match[1]), match[2]
            if kind is None:
                return self._metadata(number)
            if kind == "comments":
                rows = self._threads(number)
                return [rows] if pages else rows
            if kind == "reviews":
                collected = self._pr_pages(number, "reviews", REVIEW, lambda row: self._discussion(row, number, "reviews"))
            else:
                def file_value(row):
                    status = {"ADDED": "added", "DELETED": "removed", "CHANGED": "changed", "MODIFIED": "modified", "RENAMED": "renamed", "COPIED": "copied"}.get(row.get("changeType"))
                    if not status or any(type(row.get(key)) is not int or row[key] < 0 for key in ("additions", "deletions")):
                        incomplete("GraphQL omitted complete changed-file metadata")
                    return {"filename": text_value(row.get("path"), "changed file path"), "status": status,
                            "additions": row["additions"], "deletions": row["deletions"], "changes": row["additions"] + row["deletions"]}
                collected = self._pr_pages(number, "files", "path changeType additions deletions", file_value, lambda row: row.get("path"))
            return collected if pages else [row for page in collected for row in page]
        match = re.fullmatch(r"issues/([1-9][0-9]*)", path)
        if match:
            number = int(match[1])
            value = self._repo_query("issue(number:$number){number title body url}", {"number": number}, ",$number:Int!")
            issue = object_value(value.get("issue"), "issue")
            if type(issue.get("number")) is not int or issue["number"] != number:
                raise GraphQLError("github_target_changed", "GraphQL returned a different issue")
            if not isinstance(issue.get("body"), str):
                incomplete("GraphQL omitted issue body")
            return {"number": number, "title": text_value(issue.get("title"), "issue title"), "body": issue["body"],
                    "html_url": self._canonical_url(issue.get("url"), f"/{self.repo}/issues/{number}")}
        match = re.fullmatch(r"issues/([1-9][0-9]*)/comments", path)
        if match:
            number = int(match[1])
            collected = self._pr_pages(number, "comments", DISCUSSION, lambda row: self._discussion(row, number, "comments"))
            return collected if pages else [row for page in collected for row in page]
        match = re.fullmatch(r"commits/([a-f0-9]{40,64})/(check-runs|status)", path)
        if match:
            checks, statuses = self._checks(match[1])
            return {"check_runs": checks, "total_count": len(checks)} if match[2] == "check-runs" else {"sha": match[1], "statuses": statuses, "total_count": len(statuses)}
        if path.startswith("contents/"):
            return self._contents(unquote(path[len("contents/"):]), params.get("ref", [None])[0])
        raise GraphQLError("unsupported_capability", f"GraphQL has no complete binding for {path}; select another permitted method for this operation")

    def _mutate(self, name, input_type, values, fields, path):
        data = self._call("mutation($input:" + input_type + "!){" + name + "(input:$input){" + fields + "}}", {"input": values}, mutation=True)
        for part in (name, *path):
            if not isinstance(data, dict) or not isinstance(data.get(part), dict):
                raise GraphQLError("github_write_uncertain", "GraphQL omitted a mutation receipt; reconcile its effect before retrying")
            data = data[part]
        return data

    def write(self, operation, fields):
        if operation not in {"create", "body", "ready", "draft"} or fields.get("attachments"):
            raise GraphQLError("unsupported_capability", f"GraphQL cannot perform {operation} with the selected fields")
        if operation == "create":
            repository = self._repo_query("")
            values = {"repositoryId": repository["id"], "baseRefName": fields["base"], "headRefName": fields["head"],
                      "title": fields["title"], "body": fields["body"], "draft": True}
            name, input_type, number = "createPullRequest", "CreatePullRequestInput", None
        else:
            number = database_id(fields.get("number"))
            current = self._metadata(number)
            if fields.get("head_sha") and current["head"]["sha"] != fields["head_sha"]:
                raise GraphQLError("github_target_changed", "The selected writer observed another pull request head")
            values = {"pullRequestId": current["node_id"]}
            name, input_type = {"body": ("updatePullRequest", "UpdatePullRequestInput"), "ready": ("markPullRequestReadyForReview", "MarkPullRequestReadyForReviewInput"),
                                "draft": ("convertPullRequestToDraft", "ConvertPullRequestToDraftInput")}[operation]
            if operation == "body":
                values["body"] = fields["body"]
        value = self._mutate(name, input_type, values, "pullRequest{" + PULL_REQUEST + "}", ("pullRequest",))
        try:
            result = self._pr(value, number)
            if operation in {"create", "body"} and result["body"] != fields["body"]:
                raise GraphQLError("github_write_uncertain", "GraphQL returned a different pull request body")
            if operation == "create" and (result["title"] != fields["title"] or result["base"]["ref"] != fields["base"] or result["head"]["ref"] != fields["head"].split(":", 1)[-1]):
                raise GraphQLError("github_write_uncertain", "GraphQL returned a different pull request target")
            if operation == "create":
                head_repository = (result["head"].get("repo") or {}).get("full_name", "")
                expected_owner, separator, _ = fields["head"].partition(":")
                if (separator and head_repository.split("/")[0].casefold() != expected_owner.casefold()
                        or not separator and head_repository.casefold() != self.repo.casefold()):
                    raise GraphQLError("github_write_uncertain", "GraphQL returned a different pull request head repository")
            if operation in {"create", "ready", "draft"} and result["draft"] != (operation != "ready"):
                raise GraphQLError("github_write_uncertain", "GraphQL did not confirm the requested draft state")
            return result
        except GraphQLError as exc:
            raise GraphQLError("github_write_uncertain", str(exc)) from exc

    def _action_number(self, action, number=None):
        return database_id(number or action.get("number") or action.get("destination", {}).get("pr"))

    def _subject(self, action, number):
        destination = action["destination"]
        kind, identity = destination["kind"], database_id(destination.get("id"))
        path = {"comments": f"issues/{number}/comments", "reviews": f"pulls/{number}/reviews", "inline": f"pulls/{number}/comments"}.get(kind)
        if path is None:
            raise GraphQLError("unsupported_capability", "GraphQL cannot resolve this review destination")
        matches = [row for row in self.read(path) if row["id"] == identity]
        if len(matches) != 1:
            raise GraphQLError("github_target_changed", "The selected review destination is absent or ambiguous")
        source = action.get("source") or {}
        if source.get("node_id") and source["node_id"] != matches[0]["node_id"]:
            raise GraphQLError("github_target_changed", "The selected review destination changed its node identity")
        return matches[0]

    def reaction_present(self, action, user, number=None):
        number = self._action_number(action, number)
        subject = self._subject(action, number)
        kind = {"comments": "IssueComment", "reviews": "PullRequestReview", "inline": "PullRequestReviewComment"}[action["destination"]["kind"]]
        def fetch(cursor):
            value = self._call("query($id:ID!,$cursor:String){node(id:$id){... on " + kind + "{id repository{" + REPOSITORY + "} reactions(first:100,after:$cursor,content:THUMBS_UP){nodes{" + REACTION + "} " + PAGE_INFO + "}}}}",
                               {"id": subject["node_id"], "cursor": cursor}).get("node")
            value = object_value(value, "reaction destination")
            self._repository(value.get("repository"))
            if value.get("id") != subject["node_id"]:
                raise GraphQLError("github_target_changed", "GraphQL returned another reaction destination")
            return value.get("reactions")
        rows = [row for page in self._pages(fetch, self._reaction) for row in page]
        return next((row for row in rows if row["content"] == "+1" and row["user"]["login"].casefold() == user.casefold()), None)

    def _reaction(self, value):
        return {"id": value.get("databaseId") or text_value(value.get("id"), "reaction identity"), "node_id": text_value(value.get("id"), "reaction node ID"),
                "content": "+1" if value.get("content") == "THUMBS_UP" else value.get("content"),
                "user": {"login": text_value((value.get("user") or {}).get("login"), "reaction author")}}

    def submit_action(self, action, head, stale=False):
        number = self._action_number(action)
        current = self._metadata(number)
        if current["state"] != "open" or current["merged"] or current["mergeable"] is False or current["mergeable_state"] == "dirty":
            raise GraphQLError("github_target_changed", "The selected writer observed a closed or conflicting pull request")
        if action.get("policy_base") is not None and current["base"]["sha"] != action["policy_base"]:
            raise GraphQLError("github_target_changed", "The target changed during publication. Retry publication to recheck the project policy.")
        if not stale and current["head"]["sha"] != head:
            raise GraphQLError("github_target_changed", "The selected writer observed another pull request head")
        values = {"clientMutationId": action["marker"]}
        kind = action["kind"]
        if kind == "review":
            if action["event"] not in {"APPROVE", "COMMENT", "REQUEST_CHANGES"}:
                raise GraphQLError("unsupported_capability", "GraphQL cannot publish this review event")
            values.update(pullRequestId=current["node_id"], body=action["body"], event=action["event"])
            if not stale:
                values["commitOID"] = commit_id(head)
            name, input_type, fields, path = "addPullRequestReview", "AddPullRequestReviewInput", "pullRequestReview{" + REVIEW + "}", ("pullRequestReview",)
        elif kind == "comment":
            values.update(subjectId=current["node_id"], body=action["body"])
            name, input_type, fields, path = "addComment", "AddCommentInput", "commentEdge{node{" + DISCUSSION + "}}", ("commentEdge", "node")
        elif kind in {"reply", "reaction"}:
            subject = self._subject(action, number)
            if kind == "reply":
                if not subject.get("thread_id") or subject.get("in_reply_to_id") is not None:
                    raise GraphQLError("unsupported_capability", "GraphQL thread replies require the exact root review comment; select another method for this destination")
                values.update(pullRequestReviewThreadId=subject["thread_id"], body=action["body"])
                name, input_type, fields, path = "addPullRequestReviewThreadReply", "AddPullRequestReviewThreadReplyInput", "comment{" + COMMENT + "}", ("comment",)
            else:
                values.update(subjectId=subject["node_id"], content="THUMBS_UP")
                name, input_type, fields, path = "addReaction", "AddReactionInput", "reaction{" + REACTION + "}", ("reaction",)
        else:
            raise GraphQLError("unsupported_capability", f"GraphQL cannot publish review action {kind}")
        response = self._mutate(name, input_type, values, fields, path)
        try:
            if kind == "reaction":
                response = self._reaction(response)
                if response["content"] != "+1":
                    raise GraphQLError("github_write_uncertain", "GraphQL returned a different reaction")
                return response
            response = self._discussion(response, number, {"review": "reviews", "comment": "comments", "reply": "inline"}[kind])
            if response["body"] != action["body"] or kind == "reply" and response.get("in_reply_to_id") != action["destination"]["id"]:
                raise GraphQLError("github_write_uncertain", "GraphQL returned a different review action receipt")
            if kind == "review" and not stale and response.get("commit_id") != head:
                raise GraphQLError("github_write_uncertain", "GraphQL returned a review for another commit")
            return response
        except GraphQLError as exc:
            raise GraphQLError("github_write_uncertain", str(exc)) from exc
