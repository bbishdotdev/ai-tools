#!/usr/bin/env python3
"""Scan overlapping PRs, prepare a reviewable bundle, and explicitly publish it.

No command pushes a branch. Only publish, refresh and readiness can write to GitHub with --write.
Semantic review is agent-authored data; shared paths never imply a conflict.
"""

import argparse
from contextlib import ExitStack, contextmanager, nullcontext
import datetime
from difflib import SequenceMatcher
import fcntl
import hashlib
from html import unescape
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from time import perf_counter
import uuid
from urllib.parse import quote

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared/github"))
import git_evidence
from accounts import rejected_value, valid_login
from attribution import resolve as resolve_attribution
from cli_output import command_failure
from bridge import READINESS_STAGES, BridgeError, HostBridge, can_promote, local_mcp
from pr_artifacts import ArtifactClient, local_artifact_mode, report
from media import MediaError, resolve as resolve_media, validate_binding
from forge import CLITransport, GraphQLTransport, MCPTransport, RESTTransport, TransportError, WriteResult, request_digest
from routes import (METHODS, READS, WRITES, Planner, Routes, add_arguments, alternate_allowed, rejected_response, default_project,
                    project_settings, settings_overrides)

VERSION = 1
MAX_PRS = 500
MAX_BYTES = 50 * 1024 * 1024
MAX_BRIEF_WORDS = 650
VISUAL = re.compile(r"<!--\s*bstack-visual:([A-Za-z0-9_-]+)\s*-->")
IMAGE = re.compile(r"!\[[^\]\n]+\]\(https://[^\)\n]+\)")
MERMAID = re.compile(r"(?im)^[ \t]*(?:`{3,}|~{3,})[ \t]*mermaid\b")
DISPOSITIONS = {"clear", "related", "duplicate", "contradiction", "hard-conflict"}
WARNINGS = {"duplicate", "contradiction", "hard-conflict"}
STALE_WARNING = "> Overlap review needs refresh. Branches or open PRs changed during publication. Keep this PR in draft."


class Error(Exception):
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code, self.details = code, details


def fail(code, message, **details):
    raise Error(code, message, **details)


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def read_json(path):
    try:
        data = Path(path).read_bytes()
        if len(data) > MAX_BYTES:
            raise ValueError("too large")
        return json.loads(data)
    except (OSError, ValueError) as exc:
        fail("invalid_file", f"Cannot read JSON file: {path}", detail=str(exc))


def write_file(path, data, exclusive=False):
    path = Path(path)
    flags = os.O_WRONLY | os.O_CREAT | (os.O_EXCL if exclusive else os.O_TRUNC)
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def write_json(path, value, exclusive=False):
    write_file(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n", exclusive)


def save_state(directory, state):
    temporary = directory / (".publication-" + uuid.uuid4().hex + ".tmp")
    write_json(temporary, state, exclusive=True)
    os.replace(temporary, directory / "publication.json")
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def text_value(value, label):
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        fail("validation", f"{label} must be nonempty text")
    return value


def identity(value):
    return {"ref": value.get("ref"), "sha": value.get("sha"),
            "repo": (value.get("repo") or {}).get("full_name")}


def metadata(pr):
    return {"number": pr["number"], "url": pr["html_url"], "title": pr["title"],
            "body": pr.get("body") or "", "state": pr["state"], "draft": pr.get("draft", False),
            "updatedAt": pr.get("updated_at"), "head": identity(pr["head"]), "base": identity(pr["base"])}


def fingerprint(prs, excluded=(), *, compare_text=True):
    ignored = {"updatedAt"} if compare_text else {"updatedAt", "title", "body"}
    inventory = [{key: value for key, value in item.items() if key not in ignored}
                 for item in prs if item["number"] not in excluded]
    return digest(sorted(inventory, key=lambda item: item["number"]))


def authenticated_login(client):
    if isinstance(client, (MCPTransport, GraphQLTransport)):
        login = client.actor()
    else:
        account = client.read("user", global_path=True)
        login = account.get("login") if isinstance(account, dict) else None
    if not valid_login(login):
        fail("writer_identity_unavailable", "The selected writer did not identify its authenticated GitHub account. " + rejected_value("login", login))
    return login


RECOVERABLE = {"github_read_failed", "credentials_unavailable", "unsupported_capability", "transport_uncertain",
               "gh_missing", "gh_timeout", "mcp_failed", "invalid_receipt", "unsupported_operation"}


class GitHub:
    def __init__(self, repo, host="github.com", transport="cli", read_transport=None, profile="github", server="github", bridge=None, routes=None, exclude_methods=()):
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo) or set(repo.split("/")) & {".", ".."}:
            fail("validation", "--repo must be owner/repo. " + rejected_value("--repo", repo))
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*", host):
            fail("validation", "Invalid GitHub host. " + rejected_value("--host", host))
        self.repo, self.host, self.bridge = repo, host, bridge
        settings = settings_overrides({"transport": transport, "mcp_profile": profile, "mcp_server": server,
                                       "routes": routes or {}, "exclude_methods": exclude_methods}, {"read_transport": read_transport})
        self.routes = Routes.from_settings(settings)
        self.planner = None
        self.mcp_artifacts = None
        self.current = {}
        self.actor = None
        self.clients = {}
        self.transport, self.read_transport = transport, read_transport or transport
        self.writer = self.client(self.routes.default)
        self.reader = self.client(self.routes.overrides.get("read", self.routes.default))

    def client(self, selected):
        if selected not in self.clients:
            if selected.name == "cli":
                value = CLITransport(self)
            elif selected.name in {"rest", "gh-rest"}:
                value = RESTTransport(self.repo, self.host, self.run if selected.name == "gh-rest" else None)
            elif selected.name in {"graphql", "gh-graphql"}:
                value = GraphQLTransport(self.repo, self.host, self.run if selected.name == "gh-graphql" else None)
            else:
                value = MCPTransport(self.repo, self.host, selected.profile, selected.server, self.bridge)
            self.clients[selected] = value
        return self.clients[selected]

    def choices(self, operation):
        if self.planner:
            return self.planner.candidates(operation)
        return (self.routes.for_operation(operation),)

    def read_using(self, operation, read):
        if not self.planner:
            return read(self.selected_client(operation))
        error = None
        for selected in self.choices(operation):
            try:
                value = read(self.client(selected))
            except (Error, TransportError, json.JSONDecodeError) as exc:
                if getattr(exc, "code", "github_read_failed") not in RECOVERABLE:
                    raise
                self.planner.failed(operation, selected)
                error = exc
                continue
            self.planner.remember(operation, selected)
            return value
        if error:
            raise error
        fail("unsupported_capability", f"No permitted GitHub method available for {operation}")

    def selected_client(self, operation):
        selected = self.current.get(operation) or self.routes.for_operation(operation)
        if operation in READS and selected == self.routes.overrides.get("read", self.routes.default):
            return self.reader
        if operation in WRITES and selected == self.routes.default:
            return self.writer
        return self.client(selected)

    def run(self, args, cwd=None, data=None):
        try:
            result = subprocess.run(["gh", *args], cwd=cwd, text=True, capture_output=True, input=data,
                                    timeout=120, env={**os.environ, "GH_HOST": self.host, "GH_PROMPT_DISABLED": "1"})
        except (FileNotFoundError, PermissionError):
            fail("gh_missing", "The selected GitHub method needs gh; select an available permitted method or install gh")
        except subprocess.TimeoutExpired as exc:
            fail("gh_timeout", "gh timed out; a publication attempt may have succeeded",
                 detail=github_diagnostic(exc.stdout or "", exc.stderr or ""))
        if len(result.stdout.encode()) > MAX_BYTES:
            fail("response_too_large", "GitHub response exceeds the 50 MiB read limit")
        return result

    def api(self, suffix, pages=False, operation=None, validate=None):
        operation = operation or ("refs" if suffix.startswith("git/ref/") else "compare" if suffix.startswith("compare/") else
                                  "files" if "/files" in suffix else "inventory" if suffix.split("?", 1)[0] == "pulls" else "metadata")
        def fetch(client):
            data = client.read(suffix, pages)
            if not validate and re.fullmatch(r"pulls/[0-9]+", suffix):
                self.checked_metadata(data)
            return validate(data) if validate else data
        try:
            return self.read_using(operation, fetch)
        except (TransportError, ValueError) as error:
            fail(getattr(error, "code", "github_read_failed"), str(error))

    def verify_writer(self, target, operation=None):
        if operation is None:
            return None
        error = None
        for selected in self.choices(operation):
            try:
                return self.bind(target, operation, selected)
            except Error as exc:
                if not self.planner or exc.code not in RECOVERABLE:
                    raise
                self.planner.failed(operation, selected)
                error = exc
        if error:
            raise error
        fail("unsupported_capability", f"No permitted writer available for {operation}")

    def bind(self, target, operation, selected):
        if not self.routes.allows(operation, selected.name):
            fail("unsupported_capability", f"Project policy excludes this writer for {operation}")
        self.current[operation] = selected
        writer = self.selected_client(operation)
        if isinstance(writer, MCPTransport) and not writer.supports(operation):
            fail("unsupported_capability", f"The selected GitHub MCP server cannot perform {operation}")
        try:
            if isinstance(writer, (MCPTransport, GraphQLTransport)):
                writer.verify_target(target["head"]["sha"])
            else:
                value = writer.read("commits/" + target["head"]["sha"])
                expected = f"https://{self.host}/{self.repo}/commit/{target['head']['sha']}"
                if value.get("sha") != target["head"]["sha"] or value.get("html_url", "").casefold() != expected.casefold():
                    fail("writer_target_mismatch", "The selected writer did not verify the pinned commit in the requested repository")
            actor = authenticated_login(writer)
            if self.planner and self.actor and self.actor.casefold() != actor.casefold():
                fail("writer_identity_changed", "The next writer authenticated as a different GitHub account")
            self.actor = actor
            return {**selected.record(), "actor": actor, "target": {"host": self.host, "repo": self.repo, "head": target["head"]["sha"]}}
        except (TransportError, ValueError) as error:
            fail(getattr(error, "code", "writer_verification_failed"), str(error))

    def can_attach(self, operation):
        return self.routes.allows("attach", "cli") and self.routes.allows(operation, "cli")

    def execute(self, operation, fields, directory, before_write=None):
        try:
            route = "attach" if fields.get("attachments") and operation == "body" else operation
            if fields.get("attachments") and not self.can_attach(operation):
                fail("unsupported_capability", "Project policy excludes CLI attachments")
            writer = self.selected_client(route)
            writer.before_write = before_write
            if isinstance(writer, GraphQLTransport):
                writer.executor.before_write = before_write
            return writer.write(operation, fields, directory)
        except TransportError as error:
            fail(error.code, str(error))

    def supports(self, operation):
        route = "attach" if operation == "attachments" else "create" if operation == "create_attachments" else operation
        if operation in {"attachments", "create_attachments"} and not self.can_attach("body" if route == "attach" else "create"):
            return False
        try:
            if self.planner:
                if operation == "create_attachments":
                    if not any(c.name == "cli" for c in self.choices("attach")):
                        return False
                    create = self.current.get("create") or next(iter(self.choices("create")), None)
                    return bool(create and create.name == "cli" and self.client(create).supports(operation))
                return any(self.client(item).supports(operation) for item in self.choices(route))
            if operation == "create_attachments" and self.routes.for_operation("attach").name != "cli":
                return False
            return self.selected_client(route).supports(operation)
        except (Error, TransportError, ValueError):
            return False

    def capabilities(self, probe=False):
        entries, actors = [], {}
        for operation in sorted(READS | WRITES):
            try:
                candidates = self.choices(operation)
                mode = self.mcp_artifacts
                if operation in {"artifact", "artifact_read"} and not mode:
                    mcp = next((item for item in candidates if item.name == "mcp"), None)
                    if mcp and probe:
                        mode = artifact_mode(self, self.client(mcp), operation)
                    if mcp and not mode:
                        candidates = tuple(item for item in candidates if item != mcp)
                selected = candidates[0] if candidates else self.routes.for_operation(operation)
            except ValueError as error:
                entries.append({"operation": operation, "selected": None, "candidates": [], "status": "unavailable", "reason": str(error)})
                continue
            methods = []
            for name in METHODS:
                status, reason = "unverified", "Authentication and server capability have not been probed"
                if name in self.routes.excluded:
                    status, reason = "unavailable", "Excluded by the selected execution preferences"
                elif not self.routes.allows(operation, name):
                    status, reason = "unavailable", "Excluded by the project github_writes policy"
                elif operation in {"artifact", "artifact_read"} and (name in {"graphql", "gh-graphql"} or name == "mcp" and self.routes.default.profile != "github"):
                    status, reason = "unsupported", "No PR artifact binding for this method"
                elif operation in {"artifact", "artifact_read"} and name == "mcp" and not mode:
                    status, reason = "unavailable", "No PR artifact schema was advertised in this session"
                elif operation == "attach" and name != "cli":
                    status, reason = "unsupported", "This method cannot upload images. Use a permitted uploader or existing URLs"
                elif operation in {"ready", "draft"} and name in {"rest", "gh-rest"}:
                    status, reason = "unsupported", "REST has no supported readiness mutation"
                elif operation == "compare" and (name in {"graphql", "gh-graphql"} or name == "mcp" and self.routes.default.profile == "github"):
                    status, reason = "unsupported", "This binding cannot supply complete comparison patches"
                elif name in {"cli", "gh-rest", "gh-graphql"} and shutil.which("gh") is None:
                    status, reason = "unavailable", "gh is not installed"
                elif name in {"rest", "graphql"} and not any(os.environ.get(key) for key in (("GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN", "GH_TOKEN", "GITHUB_TOKEN") if self.host != "github.com" else ("GH_TOKEN", "GITHUB_TOKEN"))):
                    status, reason = "unavailable", "No environment credential for direct API execution"
                elif operation == "attach" and name == "cli" and selected.name == "cli":
                    status = "available" if self.attachments_supported() or self.supports("create_attachments") else "unsupported"
                    reason = "Standard gh attachment help checked for this host"
                methods.append({"method": name, "status": status, "reason": reason})
            if probe:
                for candidate in candidates:
                    if candidate not in actors:
                        try:
                            actors[candidate] = {"status": "available", "actor": authenticated_login(self.client(candidate))}
                        except (Error, TransportError, ValueError) as error:
                            actors[candidate] = {"status": "rejected", "reason": str(error)}
                    if actors[candidate]["status"] == "available":
                        selected = candidate
                        break
            entries.append({"operation": operation, "selected": selected.record(), "methods": methods,
                            "candidates": [item.record() for item in candidates],
                            **({"probe": actors[selected]} if probe and candidates else {})})
        return {"repo": self.repo, "host": self.host, "operations": entries,
                "limits": ["MCP entries describe bindings; discover actual enabled tools and schemas before selecting them",
                           "Capability discovery is read-only and does not prove write permission"]}

    def checked_metadata(self, value):
        if (not isinstance(value, dict) or not {"body", "draft", "head", "base", "updated_at"}.issubset(value)
                or type(value["draft"]) is not bool or not isinstance(value["body"], (str, type(None)))
                or type(value.get("number")) is not int or value["number"] < 1
                or not isinstance(value.get("title"), str) or value.get("state") not in ("open", "closed")
                or not isinstance(value["updated_at"], str) or not value["updated_at"]
                or any(not isinstance(value[role], dict) or any(not isinstance(value[role].get(key), str)
                       or not value[role][key] for key in ("ref", "sha")) for role in ("head", "base"))):
            fail("github_read_failed", "Publication requires complete PR body, revision, draft and timestamp metadata")
        for role in ("base", "head"):
            repo = value[role].get("repo")
            if role == "head" and "repo" in value[role] and repo is None:
                continue
            if not isinstance(repo, dict) or not isinstance(repo.get("full_name"), str) or not repo["full_name"]:
                fail("github_read_failed", "Publication needs complete PR repository metadata")
        actual = value["base"]["repo"]["full_name"]
        if actual.casefold() != self.repo.casefold():
            fail("target_changed", "PR base repository differs from the selected repository. " + rejected_value("base", actual))
        expected = f"https://{self.host}/{self.repo}/pull/{value['number']}"
        url = value.get("html_url")
        if not isinstance(url, str) or not url:
            fail("github_read_failed", "Missing PR URL")
        if url.rstrip("/").casefold() != expected.casefold():
            fail("wrong_host", f"The PR URL does not match {expected}")
        return metadata(value)

    def pulls(self):
        partial = None
        def inventory(pages):
            nonlocal partial
            missing = []
            prs = self.checked_pulls(pages, missing)
            if missing:
                if partial is None:
                    partial = prs, missing
                fail("github_read_failed", "Open PR inventory omitted PR bodies")
            return prs
        try:
            return self.api("pulls?state=open&per_page=100", pages=True, validate=inventory)
        except Error as exc:
            if partial is None or exc.code not in RECOVERABLE:
                raise
        prs, missing = partial
        for listed in missing:
            detail = self.pr(listed["number"])
            if fingerprint([listed], compare_text=False) != fingerprint([detail], compare_text=False):
                fail("github_read_failed", "Open PR metadata changed while retrieving a missing body")
            listed.update(detail)
        return prs

    def checked_pulls(self, pages, missing):
        if not isinstance(pages, list) or not all(isinstance(page, list) for page in pages):
            fail("github_read_failed", "Expected paginated open pull requests")
        prs = []
        for page in pages:
            for item in page:
                if isinstance(item, dict) and "body" not in item:
                    listed = self.checked_metadata({**item, "body": None})
                    missing.append(listed)
                    prs.append(listed)
                else:
                    prs.append(self.checked_metadata(item))
        if any(pr["state"] != "open" for pr in prs):
            fail("github_read_failed", "Open PR inventory included closed work. Rescan before publication")
        if len({pr["number"] for pr in prs}) != len(prs):
            fail("github_read_failed", "Open PR pagination changed during the read; scan again")
        return prs

    def resolve_repository(self, base, head):
        from forge import repository_identity
        def resolve(client):
            initial = self.target(base, head) if isinstance(client, MCPTransport) and client.profile == "github" else None
            return repository_identity(client, self.host, self.repo, initial["head"]["sha"] if initial else None), initial
        identity, initial = self.read_using("metadata", resolve)
        if identity["repo"] != self.repo:
            self.repo = identity["repo"]
            self.clients.clear()
            self.writer = self.client(self.routes.default)
            self.reader = self.client(self.routes.overrides.get("read", self.routes.default))
            if initial:
                canonical = self.target(base, head)
                if any(initial[role]["sha"] != canonical[role]["sha"] for role in initial):
                    fail("target_changed", "The old and current repository names resolved to different branches")
                initial = canonical
        return identity, initial

    def target(self, base, head):
        return self.read_using("refs", lambda client: self.branches(client, base, head))

    def branches(self, client, base, head):
        if isinstance(client, GraphQLTransport) or isinstance(client, MCPTransport) and client.profile == "github":
            try:
                refs = client.target_refs(base, head)
            except TransportError as exc:
                fail(exc.code, str(exc))
            return {role: {"repo": self.repo, "ref": name, "sha": refs[role]} for role, name in (("base", base), ("head", head))}
        result = {}
        for role, ref in (("base", base), ("head", head)):
            value = client.read("git/ref/heads/" + quote(ref, safe=""))
            if not isinstance(value, dict) or value.get("ref") != "refs/heads/" + ref:
                fail("unsupported_target", "Target must be a pushed branch in the selected repository. " + rejected_value(role, ref))
            result[role] = {"repo": self.repo, "ref": ref, "sha": value["object"]["sha"]}
        return result

    def pr(self, number):
        def checked(value):
            result = self.checked_metadata(value)
            if result["number"] != number:
                fail("target_changed", "The selected method returned a different PR")
            return result
        return self.api(f"pulls/{number}", validate=checked)

    def attachments_supported(self):
        return self.supports("attachments")


def snapshot(gh, base, head):
    return {"target": gh.target(base, head), "openPrs": gh.pulls()}


def same_head(pr, scan):
    return (pr["head"]["repo"] or "").casefold() == scan["repo"].casefold() and pr["head"]["ref"] == scan["head"]


def changed_paths(comparison):
    paths = set()
    for item in comparison.get("files", []):
        if not item.get("filename") or item.get("status") == "renamed" and not item.get("previous_filename"):
            return set()
        paths.add(item["filename"])
        if item.get("previous_filename"):
            paths.add(item["previous_filename"])
    return paths


def files_coverage(files, issues, label):
    for item in files:
        if not isinstance(item.get("patch"), str):
            issues.append(f"{label}: patch unavailable for {item.get('filename', 'unknown file')}")
        elif item.get("changes", 0) and patch_changes(item["patch"]) < item["changes"]:
            issues.append(f"{label}: patch may be truncated for {item.get('filename', 'unknown file')}")


def patch_changes(patch):
    # GitHub's patch property contains hunks, without --- / +++ file headers.
    return sum(line.startswith(("+", "-")) for line in patch.splitlines())


def verify_repository(gh, scan):
    if scan.get("repositoryId"):
        from forge import repository_identity
        def check(client):
            identity = repository_identity(client, gh.host, gh.repo, scan["target"]["head"]["sha"])
            if identity["id"] != scan["repositoryId"] or identity["repo"].casefold() != scan["repo"].casefold():
                fail("target_changed", "Repository identity changed or cannot be confirmed. Rescan with the current name")
        gh.read_using("metadata", check)


def git_comparisons(gh, project, first, source, repository):
    if source == "api":
        return {}
    overrides = gh.routes.overrides if isinstance(gh, GitHub) else {}
    if source != "auto" and any(op in overrides for op in ("compare", "files")):
        fail("validation", "Use either explicit comparison routes or a Git-only source")
    pins = {}
    if "compare" not in overrides:
        pins["target"] = (first["target"]["base"]["sha"], first["target"]["head"]["sha"])
    if "files" not in overrides:
        for pr in first["openPrs"]:
            pins[pr["number"]] = (pr["base"]["sha"], pr["head"]["sha"])
    return git_evidence.collect(project, gh.host, gh.repo, pins, source, repository)


def scan_repository(gh, base, head, out, project=None, source="auto", repository=None):
    if ":" in head or ":" in base or head == base:
        fail("unsupported_target", "Use distinct pushed same-repository branch names; fork targets are unsupported")
    if Path(out).exists():
        fail("output_exists", "Scan output already exists; choose a new path")
    start = perf_counter()
    requested = gh.repo
    identity, initial = gh.resolve_repository(base, head) if project is not None and isinstance(gh, GitHub) else ({}, None)
    first = {"target": initial or gh.target(base, head), "openPrs": gh.pulls()}
    inventory = perf_counter()
    comparisons = git_comparisons(gh, project or Path.cwd(), first, source, repository)
    collected = perf_counter()
    issues = []
    report = {"version": VERSION, "createdAt": now(), "repo": gh.repo, "host": gh.host,
              "base": base, "head": head, **first, "comparison": {}, "pullRequests": []}
    if identity.get("id"):
        report["repositoryId"] = identity["id"]
    if gh.repo != requested:
        report["requestedRepo"] = requested
    if "target" in comparisons:
        report["comparison"] = comparisons["target"]
    else:
        try:
            if source in ("local", "git"):
                fail("missing_objects", "Could not verify the pinned Git commits and merge base")
            comparison = gh.api("compare/" + first["target"]["base"]["sha"] + "..." +
                                first["target"]["head"]["sha"] + "?per_page=100", pages=True)
            if not isinstance(comparison, list) or not comparison:
                fail("github_read_failed", "Comparison pages are missing")
            report["comparison"] = dict(comparison[0])
            report["comparison"]["commits"] = [commit for page in comparison for commit in page.get("commits", [])]
            files = report["comparison"].get("files")
            if not isinstance(files, list):
                fail("github_read_failed", "Target files are missing")
            if len(files) >= 300:
                issues.append("Target comparison reaches GitHub's 300-file limit; additional files may be omitted")
            if len(report["comparison"]["commits"]) < report["comparison"].get("total_commits", 0):
                issues.append("Target comparison commit list is incomplete")
            files_coverage(files, issues, "Target")
        except Error as exc:
            issues.append("Target comparison unavailable: " + str(exc))
    for index, pr in enumerate(first["openPrs"]):
        detail = dict(pr)
        detail["sameHead"] = same_head(pr, report)
        if pr["number"] in comparisons:
            evidence = comparisons[pr["number"]]
            detail.update(evidence, changedFiles=len(evidence["files"]))
            report["pullRequests"].append(detail)
            continue
        if source in ("local", "git") or index >= MAX_PRS:
            reason = "the pinned Git diff is unavailable" if source in ("local", "git") else "API detail limit reached"
            issues.append(f"PR #{pr['number']}: {reason}")
            continue
        try:
            raw = gh.api(f"pulls/{pr['number']}")
            if fingerprint([metadata(raw)], compare_text=False) != fingerprint([pr], compare_text=False):
                issues.append(f"PR #{pr['number']} metadata changed during the scan")
            pages = gh.api(f"pulls/{pr['number']}/files?per_page=100", pages=True)
            if not isinstance(pages, list) or not all(isinstance(page, list) for page in pages):
                fail("github_read_failed", "Expected paginated PR files")
            detail["files"] = [item for page in pages for item in page]
            detail["changedFiles"] = raw.get("changed_files")
            if detail["changedFiles"] is None or len(detail["files"]) != detail["changedFiles"]:
                issues.append(f"PR #{pr['number']}: changed-file count is missing or incomplete")
            if len(detail["files"]) >= 3000:
                issues.append(f"PR #{pr['number']}: GitHub's 3000-file limit reached")
            files_coverage(detail["files"], issues, f"PR #{pr['number']}")
        except Error as exc:
            detail["files"] = detail.get("files", [])
            issues.append(f"PR #{pr['number']} details unavailable: {exc}")
        report["pullRequests"].append(detail)
    compared = perf_counter()
    try:
        last = snapshot(gh, base, head)
        if (last["target"] != first["target"] or
                fingerprint(last["openPrs"], compare_text=False) != fingerprint(first["openPrs"], compare_text=False)):
            issues.append("Branches or open PR metadata changed during the scan; rescan before publication")
        else:
            report["openPrs"] = last["openPrs"]
            current = {pr["number"]: pr for pr in last["openPrs"]}
            for detail in report["pullRequests"]:
                detail.update(current[detail["number"]])
    except Error as exc:
        issues.append("Final scan consistency check failed: " + str(exc))
    if not issues and (target_paths := changed_paths(report["comparison"])):
        report["disjointPrs"] = [pr["number"] for pr in report["pullRequests"]
                                 if (paths := changed_paths(pr)) and target_paths.isdisjoint(paths)]
    report["openPrFingerprint"] = fingerprint(report["openPrs"])
    report["coverage"] = {"complete": not issues, "issues": issues, "openPrs": len(first["openPrs"]),
                          "detailedPrs": len(report["pullRequests"])}
    save_scan(report, Path(out))
    result = scan_summary(report, out)
    result["gitComparisons"] = len(comparisons)
    result["timingsMs"] = {"inventory": elapsed(start, inventory), "git": elapsed(inventory, collected),
                           "apiDiffs": elapsed(collected, compared), "checkAndSave": elapsed(compared)}
    return result


def elapsed(start, end=None):
    return round(((end or perf_counter()) - start) * 1000, 1)


def part_path(path, checksum):
    if not isinstance(checksum, str) or not re.fullmatch("[a-f0-9]{64}", checksum):
        fail("invalid_scan", "Invalid scan evidence identifier")
    return path.with_name(path.name + ".parts") / checksum


def write_block(path, block):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        stream.write(block)


def needs_parts(report):
    size = len(canonical({**report, "comparison": {}, "pullRequests": []}).encode()) + 100
    for _, record in scan_records(report):
        size += len(canonical(record).encode()) + 1
        if size > MAX_BYTES:
            return True
    return False


def save_scan(report, path):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if needs_parts(report):
        parts = {}
        path.with_name(path.name + ".parts").mkdir(mode=0o700)
        for key, record in scan_records(report):
            evidence = {name: record.pop(name) for name in ("files", "commits") if name in record}
            if not evidence:
                continue
            data = canonical(evidence).encode()
            parts[key] = []
            for offset in range(0, len(data), MAX_BYTES):
                block = data[offset:offset + MAX_BYTES]
                checksum = hashlib.sha256(block).hexdigest()
                file = part_path(path, checksum)
                if not file.exists():
                    write_block(file, block)
                parts[key].append(checksum)
        report["parts"] = parts
    report["scanId"] = digest(report)
    data = canonical(report)
    if len(data.encode()) > MAX_BYTES:
        fail("response_too_large", "Scan metadata alone exceeds 50 MiB")
    write_file(path, data, exclusive=True)


def scan_records(scan):
    yield "target", scan["comparison"]
    for pr in scan["pullRequests"]:
        yield str(pr["number"]), pr


def restore_parts(scan, path, keys=None, destination=None):
    for key, record in scan_records(scan):
        if keys is not None and key not in keys:
            continue
        blocks = []
        for checksum in scan.get("parts", {}).get(key, []):
            file = part_path(path, checksum)
            if file.is_symlink() or file.parent.is_symlink() or not file.is_file() or file.stat().st_size > MAX_BYTES:
                fail("invalid_scan", "Saved scan evidence is missing or invalid. Rescan before publishing")
            block = file.read_bytes()
            if hashlib.sha256(block).hexdigest() != checksum:
                fail("invalid_scan", "Saved scan evidence changed. Rescan before publishing")
            if destination:
                target = part_path(destination, checksum)
                target.parent.mkdir(exist_ok=True, mode=0o700)
                if not target.exists():
                    write_block(target, block)
            else:
                blocks.append(block)
        if blocks:
            record.update(json.loads(b"".join(blocks)))


def validate_scan(scan):
    if not isinstance(scan, dict) or scan.get("version") != VERSION or "scanId" not in scan:
        fail("invalid_scan", "Expected a version 1 scan")
    if digest({key: value for key, value in scan.items() if key != "scanId"}) != scan["scanId"]:
        fail("invalid_scan", "Scan content changed after its identity was calculated; rescan")
    return scan


def coverage_notes(issues):
    grouped = {}
    notes = []
    for issue in issues:
        match = re.match(r"^(Target|PR #\d+): patch (unavailable|may be truncated) for ", issue)
        if match:
            key = match.groups()
            grouped[key] = grouped.get(key, 0) + 1
        else:
            notes.append(issue)
    for (label, reason), count in grouped.items():
        kind = "without a patch" if reason == "unavailable" else "with possibly truncated patches"
        notes.append(f"{label}: {count} file{'s' if count != 1 else ''} {kind}")
    return notes


def scan_summary(scan, path=None):
    return {"status": "scanned", "scanId": scan["scanId"], "path": str(Path(path).resolve()) if path else None,
            "repo": scan["repo"], "requestedRepo": scan.get("requestedRepo", scan["repo"]),
            "target": scan["target"], "coverage": {**scan["coverage"], "issues": coverage_notes(scan["coverage"]["issues"])},
            "pullRequests": [{"number": pr["number"], "url": pr["url"], "title": pr["title"],
                              "sameHead": same_head(pr, scan)} for pr in scan["openPrs"]]}


def review_scan(scan, review):
    if not isinstance(review, dict) or review.get("version") != 1 or review.get("scanId") != scan["scanId"]:
        fail("invalid_review", "Review must reference this scanId and version 1")
    rows = review.get("reviews")
    if not isinstance(rows, list):
        fail("invalid_review", "reviews must be an array")
    prs = {pr["number"]: pr for pr in scan["openPrs"] if not same_head(pr, scan)}
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or type(row.get("number")) is not int or row["number"] not in prs:
            fail("invalid_review", "Each review must reference a scanned PR other than the same-head PR")
        if row["number"] in seen or row.get("disposition") not in DISPOSITIONS:
            fail("invalid_review", "Review numbers must be unique and dispositions supported")
        text_value(row.get("reason"), "Review reason")
        evidence = row.get("evidence")
        if not isinstance(evidence, list) or not evidence or not all(isinstance(item, str) and item.strip() for item in evidence):
            fail("invalid_review", "Each review needs at least one evidence string")
        seen.add(row["number"])
    result = {"missing": sorted(set(prs) - seen), "findings": [row for row in rows if row["disposition"] in WARNINGS],
              "complete": scan["coverage"]["complete"] and not (set(prs) - seen)}
    if result["complete"] and scan.get("disjointPrs"):
        clear = {row["number"] for row in rows if row["disposition"] == "clear"}
        result["independentPrs"] = sorted(clear.intersection(scan["disjointPrs"]))
    return result


def review_notices(scan, review, assessment):
    prs = {pr["number"]: pr for pr in scan["openPrs"]}
    lines, details = [], []
    if assessment["findings"]:
        links = ", ".join(f"[#{row['number']}]({prs[row['number']]['url']}) ({row['disposition']})"
                          for row in assessment["findings"])
        lines.append("> Overlap review needs attention: " + links + ".")
    if not assessment["complete"]:
        lines.append("> Overlap review is incomplete.")
    if assessment["missing"]:
        details.append("Missing semantic review: " + ", ".join(f"[#{number}]({prs[number]['url']})" for number in assessment["missing"]) + ".")
    issues = scan["coverage"]["issues"]
    if issues:
        notes = coverage_notes(issues)
        coverage = "\n".join("- " + issue for issue in notes[:20])
        if len(notes) > 20:
            coverage += f"\n- {len(notes) - 20} more coverage notes are recorded in the saved scan."
        details.append(f"<details>\n<summary>Scan coverage ({len(issues)} gaps)</summary>\n\n{coverage}\n\n</details>")
    for row in review["reviews"]:
        if row["disposition"] in WARNINGS:
            details.append(f"- [#{row['number']}]({prs[row['number']]['url']}) ({row['disposition']}): {row['reason']}")
    return "\n".join(lines), "\n\n".join(details)


def has_visual(value):
    return bool(VISUAL.search(value) or IMAGE.search(value) or MERMAID.search(value))


def visual_section(body):
    start = re.search(r"(?im)^##[ \t]+For visual nerds[ \t]*$", body)
    if not start:
        return None
    rest = body[start.end():]
    end = re.search(r"(?m)^##[ \t]+", rest)
    return rest[:end.start()] if end else rest


SMALL_CHANGE_FILES = 2
SMALL_CHANGE_LINES = 30


def small_change(scan):
    files = scan.get("comparison", {}).get("files", [])
    return (0 < len(files) <= SMALL_CHANGE_FILES
            and all(isinstance(item.get("patch"), str) and isinstance(item.get("changes"), int) for item in files)
            and sum(item["changes"] for item in files) <= SMALL_CHANGE_LINES)


def validate_visual(scan, body):
    section = visual_section(body)
    if section is not None and not has_visual(section):
        fail("invalid_visual", "A legacy For visual nerds section needs an image or Mermaid diagram; remove an empty section")
    if small_change(scan):
        return
    if not has_visual(body):
        fail("visual_required", f"A PR over {SMALL_CHANGE_FILES} files or {SMALL_CHANGE_LINES} changed lines "
                                "needs an image or Mermaid diagram")


def prose_word_count(body):
    body = re.sub(r"(?s)<!--.*?-->", "", body)
    lines = []
    fence = None
    for line in body.splitlines():
        marker = re.match(r"^[ \t]*(`{3,}|~{3,})", line)
        if fence is not None:
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence):
                fence = None
            continue
        if marker:
            fence = marker[1]
            continue
        lines.append(line)
    text = "\n".join(lines)
    text = re.sub(r"!?\[([^\]]+)\]\([^\)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"<[^>]+>", "", text)
    return len(re.findall(r"[\w]+(?:[’'/-][\w]+)*", text, re.UNICODE))


def validate_brief(body, length_exception=None):
    words = prose_word_count(body)
    if words > MAX_BRIEF_WORDS and length_exception is None:
        fail("body_too_long", f"PR briefing is {words} words; shorten it below {MAX_BRIEF_WORDS} or record a required-template or material-risk exception", words=words)
    if length_exception is not None:
        if not isinstance(length_exception, str) or not 12 <= len(length_exception.strip()) <= 200:
            fail("invalid_length_exception", "Give a concrete length exception between 12 and 200 characters")
    return words


def model_signature(model, evidence=None):
    if model is None:
        return "<sub><i>🤖 BStack PR · Model attribution unavailable</i></sub>"
    if not isinstance(model, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/+-]{0,159}", model):
        fail("invalid_model", "Use the exact model ID reported by the host, without prose or markup")
    qualifier = " (host-selected model)" if evidence == "selected-model" else ""
    return f"<sub><i>🤖 BStack PR · Prepared with {model}{qualifier}</i></sub>"


def image_prefix(item):
    alt = item["alt"].replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]").replace("\n", " ")
    return f"![{alt}]("


def prepare_bundle(scan_path, review_path, title, body_path, out, media_path=None, draft=False, length_exception=None, author_model=None, host_context=None, artifact_path=None):
    scan = validate_scan(read_json(scan_path))
    review = read_json(review_path)
    assessment = review_scan(scan, review)
    text_value(title, "Title")
    body = text_value(Path(body_path).read_text(), "Body")
    try:
        attribution = resolve_attribution(host_context, author_model)
    except ValueError as error:
        fail("invalid_model", str(error))
    signature = model_signature(attribution.model, attribution.evidence)
    visual_scan = {**scan, "comparison": dict(scan["comparison"])}
    restore_parts(visual_scan, Path(scan_path), {"target"})
    validate_visual(visual_scan, body)
    media = read_json(media_path) if media_path else []
    if not isinstance(media, list):
        fail("invalid_media", "Media must be an array")
    if len(media) > 50:
        fail("invalid_media", "GitHub accepts up to 50 attached files per command")
    entries = {}
    for item in media:
        if not isinstance(item, dict) or not re.fullmatch(r"[A-Za-z0-9_-]+", str(item.get("id", ""))):
            fail("invalid_media", "Media IDs must contain letters, numbers, underscores or hyphens")
        media_id = item["id"]
        if media_id in entries:
            fail("invalid_media", "Media IDs must be unique")
        text_value(item.get("alt"), "Media alt text")
        fallback = item.get("fallback")
        if fallback is not None:
            fallback = text_value(fallback, "Media fallback Markdown")
            if re.search(r"!\[|<img\b|bstack-visual:", fallback, re.I):
                fail("invalid_media", "The visual fallback must render without an image upload")
            if not MERMAID.search(fallback):
                fail("invalid_media", "An optional visual fallback must contain a Mermaid diagram")
        file = Path(text_value(item.get("file"), "Media file"))
        if not file.is_absolute():
            file = Path(media_path).resolve().parent / file
        if not file.is_file():
            fail("invalid_media", f"Media file does not exist: {file}")
        entries[media_id] = {**item, "source": file}
    used = set(VISUAL.findall(body))
    if used != set(entries):
        fail("invalid_media", "Visual placeholders and media IDs must match exactly")
    directory = Path(out).resolve()
    if directory.exists():
        fail("output_exists", "Bundle output already exists; choose a new directory")
    marker = "<!-- bstack-pr:" + uuid.uuid4().hex + " -->"
    media_records = []
    for media_id, item in entries.items():
        extension = item["source"].suffix.lower()
        if not re.fullmatch(r"\.[a-z0-9]{1,10}", extension):
            extension = ".bin"
        relative = f"assets/{media_id}{extension}"
        media_records.append({"id": media_id, "file": relative, "alt": item["alt"], "fallback": item.get("fallback")})
    mapping = {item["id"]: item for item in media_records}
    warning, attention = review_notices(scan, review, assessment)
    def render(with_media):
        def visual(match):
            item = mapping[match[1]]
            fallback = item["fallback"]
            if not with_media:
                return fallback or "Required image attachment pending."
            image = image_prefix(item) + item["file"] + ")"
            return image + (f"\n\n<details>\n<summary>Diagram fallback</summary>\n\n{fallback}\n\n</details>" if fallback else "")
        result = VISUAL.sub(visual, body)
        if attention:
            heading = re.search(r"^## Reviewer attention\s*$", result, re.M | re.I)
            if heading:
                result = result[:heading.end()] + "\n\n" + attention + "\n" + result[heading.end():]
            else:
                result = result.rstrip() + "\n\n## Reviewer attention\n\n" + attention
        rendered = ((warning + "\n\n") if warning else "") + result.rstrip() + "\n\n" + signature + "\n\n" + marker + "\n"
        if not has_marker(rendered, marker) or rendered.count("<sub><i>🤖 BStack PR · ") != 1:
            fail("validation", "Remove the prior publication marker or attribution from the source body")
        if len(rendered) > 65000:
            fail("body_too_large", "Rendered PR body exceeds 65,000 characters; shorten body, findings, or visual fallbacks")
        return rendered
    media_body = render(True)
    fallback_body = render(False)
    authored_body = VISUAL.sub(lambda match: mapping[match[1]]["fallback"] or mapping[match[1]]["alt"], body)
    words = validate_brief(authored_body, length_exception)
    if artifact_path is not None:
        if Path(artifact_path).stat().st_size > MAX_BYTES:
            fail("invalid_artifact", "The supplemental report exceeds the size limit")
        supplemental = text_value(Path(artifact_path).read_text(), "Markdown report")
    directory.mkdir(parents=True, mode=0o700)
    if artifact_path is not None:
        write_file(directory / "report.md", supplemental, True)
    if entries:
        (directory / "assets").mkdir(mode=0o700)
    for item in media_records:
        source = entries[item["id"]]["source"]
        target = directory / item["file"]
        shutil.copyfile(source, target)
        os.chmod(target, 0o600)
    restore_parts(scan, Path(scan_path), destination=directory / "scan.json")
    write_file(directory / "scan.json", canonical(scan), exclusive=True)
    write_json(directory / "review.json", review, True)
    write_file(directory / "body.source.md", body, True)
    write_file(directory / "body.fallback.md", fallback_body, True)
    write_file(directory / "body.media.md", media_body, True)
    write_json(directory / "media.json", media_records, True)
    bundle = {"version": VERSION, "createdAt": now(), "repo": scan["repo"], "host": scan["host"],
              "base": scan["base"], "head": scan["head"], "scanId": scan["scanId"], "title": title,
              "marker": marker, "requestedDraft": draft, "retainDraft": draft or bool(assessment["findings"]) or not assessment["complete"],
              "assessment": assessment, "bodyWords": words, "lengthException": length_exception,
              "authorModel": attribution.model, "attribution": attribution.record(),
              "files": {str(path.relative_to(directory)): hashlib.sha256(path.read_bytes()).hexdigest()
                                                    for path in directory.rglob("*") if path.is_file()}}
    write_json(directory / "bundle.json", bundle, True)
    save_state(directory, {"version": VERSION, "status": "prepared", "attempted": False, "pr": None, "events": []})
    return {"status": "prepared", "bundle": str(directory), "scanId": scan["scanId"],
            "retainDraft": bundle["retainDraft"], "assessment": assessment, "media": len(media_records),
            "bodyWords": words, "lengthException": length_exception, "attribution": attribution.record(),
            "attributionNotice": attribution.notice()}


def load_bundle(directory):
    bundle = read_json(directory / "bundle.json")
    if bundle.get("version") != VERSION:
        fail("invalid_bundle", "Unsupported bundle version")
    for name, expected in bundle["files"].items():
        file = directory / name
        if file.resolve().is_relative_to(directory) is False or not file.is_file() or hashlib.sha256(file.read_bytes()).hexdigest() != expected:
            fail("invalid_bundle", "Bundle files changed or are missing; prepare a new bundle")
    scan = validate_scan(read_json(directory / "scan.json"))
    for checksums in scan.get("parts", {}).values():
        for checksum in checksums:
            name = str(part_path(Path("scan.json"), checksum))
            if bundle["files"].get(name) != checksum:
                fail("invalid_bundle", "Bundled evidence differs from the saved comparison")
    review = read_json(directory / "review.json")
    assessment = review_scan(scan, review)
    expected_draft = bundle["requestedDraft"] or bool(assessment["findings"]) or not assessment["complete"]
    if (bundle["scanId"] != scan["scanId"] or bundle["assessment"] != assessment or bundle["retainDraft"] != expected_draft
            or any(bundle[key] != scan[key] for key in ("repo", "host", "base", "head"))):
        fail("invalid_bundle", "Bundle does not match its scan and review")
    return bundle, scan, read_json(directory / "publication.json")


def freshness(gh, scan, bundle, state, owned_number=None):
    fresh = snapshot(gh, scan["base"], scan["head"])
    excluded = {owned_number} if owned_number else set()
    current = {pr["number"]: pr for pr in fresh["openPrs"]}
    independent = set(bundle["assessment"].get("independentPrs", ()))
    changed = []
    expected = []
    for item in scan["openPrs"]:
        number = item["number"]
        if number in independent and number in current:
            updated = current[number]
            if (item["title"], item["body"]) != (updated["title"], updated["body"]):
                changed.append(number)
                item = dict(item, title=updated["title"], body=updated["body"])
        expected.append(item)
    state["changedContext"] = sorted(changed)
    return (fresh["target"] == scan["target"] and
            fingerprint(fresh["openPrs"], excluded) == fingerprint(expected, excluded)), fresh


def has_marker(body, marker):
    return (re.fullmatch(r"<!-- bstack-pr:[0-9a-f]{32} -->", marker) is not None
            and body.count("<!-- bstack-pr:") == 1 and marker in body.replace("\r\n", "\n").split("\n"))


def owned(pr, bundle):
    return (has_marker(pr["body"], bundle["marker"]) and (pr["head"]["repo"] or "").casefold() == bundle["repo"].casefold() and
            pr["head"]["ref"] == bundle["head"] and pr["base"]["ref"] == bundle["base"] and
            (pr["base"]["repo"] or "").casefold() == bundle["repo"].casefold())


def read_body(path):
    return path.read_bytes().decode("utf-8")


def publication_body(directory, state):
    if not state.get("resolvedBodyHash"):
        return directory / "body.fallback.md"
    path = directory / "body.resolved.md"
    if not path.is_file() or digest(read_body(path)) != state["resolvedBodyHash"]:
        fail("invalid_media", "Resolved asset body changed; inspect the saved publication")
    return path


def applied_body(directory, state):
    if state.get("pendingBaseHash"):
        path = directory / "body.previous.md"
        if not path.is_file() or digest(read_body(path)) != state["pendingBaseHash"]:
            fail("body_changed", "The saved base for the pending edit changed")
        return read_body(path)
    if state.get("mediaObservedBodyHash") and not state.get("resolvedBodyHash"):
        body = read_body(directory / "body.media.md")
        assets = {item["id"]: item["file"] for item in read_json(directory / "media.json")}
        for binding in state["mediaPartialBindings"]:
            body = body.replace("](" + assets[binding["id"]] + ")", "](" + binding["url"] + ")")
        return body
    return read_body(publication_body(directory, state))


def resolve_body(directory, state, desired):
    if state.get("pr") and not state.get("pendingBaseHash"):
        base = applied_body(directory, state)
        if base != desired:
            write_file(directory / "body.previous.md", base)
            state["pendingBaseHash"] = digest(base)
    write_file(directory / "body.resolved.md", desired)
    state["resolvedBodyHash"] = digest(desired)


def verified_body(directory, bundle, expected, actual):
    marker = bundle["marker"]
    if not has_marker(actual, marker) or not has_marker(expected, marker):
        return False
    expected, actual = (body.replace("\r\n", "\n") for body in (expected, actual))
    if expected == actual:
        return True
    signature = next((line for line in expected.split("\n") if line.startswith("<sub><i>🤖 BStack PR · ")), None)
    if not signature or signature not in actual.split(marker)[0].split("\n") or actual.count("<sub><i>🤖 BStack PR · ") != 1:
        return False
    if not actual.partition(signature)[0].strip():
        return False
    parts = [STALE_WARNING, "Required image attachment pending.", "<summary>Diagram fallback</summary>"]
    for item in read_json(directory / "media.json"):
        prefix = image_prefix(item)
        parts.append(prefix)
        if item["fallback"]:
            parts.append(item["fallback"].replace("\r\n", "\n"))
        parts.extend(re.findall(re.escape(prefix) + r"[^)\n]+\)", expected))
    parts.extend(IMAGE.findall(expected))
    if MERMAID.search(expected) and not has_visual(VISUAL.sub("", actual.partition(marker)[0])):
        scan = read_json(directory / "scan.json")
        restore_parts(scan, directory / "scan.json", {"target"})
        if not small_change(scan):
            return False
    parts.extend(re.findall(r"\[View (?:visual|supporting) evidence\]\([^)]+\)", expected))
    if not bundle["assessment"]["complete"] or bundle["assessment"]["findings"]:
        parts.extend(review_notices(read_json(directory / "scan.json"), read_json(directory / "review.json"), bundle["assessment"]))
    for part in set(parts):
        if not part:
            continue
        if (expected.count(part) != actual.count(part)
                or expected.partition(marker)[0].count(part) != actual.partition(marker)[0].count(part)):
            return False
        standalone = re.compile(r"^" + re.escape(part) + r"$", re.M)
        if len(standalone.findall(expected)) != len(standalone.findall(actual)):
            return False
    return True


def merge_body(base, live, desired, marker, next_marker):
    before = base.partition(marker)[0].splitlines()
    after = desired.partition(next_marker)[0].splitlines()
    prefix, _, suffix = live.partition(marker)
    lines = prefix.splitlines(keepends=True)
    current = prefix.splitlines()
    newline = "\r\n" if prefix.endswith("\r\n") else "\n"
    positions = {len(before): len(lines)}
    applied = set()
    anchors = {}
    for tag, start, end, left, right in SequenceMatcher(None, before, current).get_opcodes():
        if tag == "equal":
            positions.update(zip(range(start, end), range(left, right)))
        else:
            applied.add((start, end, tuple(current[left:right])))
            anchors[start] = left if start != end or marker == next_marker else None
            if start != end:
                anchors[end] = right
    for tag, start, end, left, right in reversed(SequenceMatcher(None, before, after).get_opcodes()):
        if tag == "equal" or (start, end, tuple(after[left:right])) in applied:
            continue
        index = anchors.get(start, positions.get(start)) if start == end else positions.get(start)
        if index is None or any(positions.get(i) != index + i - start for i in range(start, end)):
            fail("body_changed", "The proposed edit overlaps a change on GitHub. Reconcile those lines before retrying")
        lines[index:index + end - start] = [line + newline for line in after[left:right]]
    merged = "".join(lines) + next_marker + suffix
    if len(merged) > 65000:
        fail("body_too_large", "The merged PR body exceeds 65,000 characters")
    return merged


def prepare_media(directory, bundle, state, method, bindings_path, hosts, bridge, actual_body=None, gh=None):
    media = read_json(directory / "media.json")
    if not media:
        return
    required = any(not item.get("fallback") for item in media)
    if method == "auto" and state.get("mediaMethod") == "artifact" and (state.get("artifactPending") or state.get("artifacts")):
        method = "artifact"
    if method == "auto" and (state.get("mediaDone") or state.get("mediaAttempted")):
        method = state.get("mediaMethod", method)
    if method == "host" and not bindings_path and state.get("mediaDone") and state.get("resolvedBodyHash"):
        publication_body(directory, state)
        return
    def unavailable(message):
        fail("attachment_capability_unavailable", message, localEvidence=[str(directory / item["file"]) for item in media])

    if required and method == "fallback":
        unavailable("Required images need an upload or verified existing URL; no fallback was prepared")
    if method in {"auto", "cli"} and not state.get("mediaDone") and not state.get("mediaAttempted"):
        inline = gh.attachments_supported() or (actual_body is None and gh.supports("create_attachments"))
        planner = getattr(gh, "planner", None)
        prefer_artifact = planner and planner.automatic and planner.verified("artifact") and not planner.verified("attach")
        if (not inline or prefer_artifact) and method == "auto" and next(artifact_options(gh, None, "embedded_html"), None):
            try:
                report(directory, bundle, read_json(directory / "scan.json")["target"]["head"]["sha"])
                method = "artifact"
            except TransportError as exc:
                if exc.code != "unsupported_capability":
                    raise
                if required and not inline:
                    unavailable(str(exc))
        if not inline and method != "artifact" and (required or method == "cli"):
            unavailable(ARTIFACT_HELP)
    elif method == "artifact" and not state.get("artifactPending") and not state.get("artifacts"):
        try:
            report(directory, bundle, read_json(directory / "scan.json")["target"]["head"]["sha"])
        except TransportError as exc:
            if exc.code == "unsupported_capability":
                unavailable(str(exc))
            raise
        if not next(artifact_options(gh, None, "embedded_html"), None):
            unavailable(ARTIFACT_HELP)
    if state.get("artifactPending") and method != state.get("mediaMethod"):
        fail("artifact_uncertain", "Resume the outstanding artifact upload before changing delivery")
    state["mediaHosts"] = list(hosts)
    if state.get("mediaMethod") and state["mediaMethod"] != method:
        rejected = not state.get("assetPending") and state.get("lastMutation", {}).get("disposition") == "rejected"
        resolving = method == "existing" and bindings_path is not None
        fallback = directory / "body.fallback.md"
        verified_fallback = method == "fallback" and actual_body is not None and verified_body(directory, bundle, read_body(fallback), actual_body)
        if method == "fallback" and actual_body is not None and not verified_fallback:
            fail("media_method_changed", "Fallback recovery requires the exact prepared fallback already on the PR; use a reviewed refresh to replace other content")
        if (state.get("assetPending") or state.get("mediaAttempted") and not state.get("mediaDone")) and not (rejected or resolving or verified_fallback):
            fail("media_method_changed", "Reconcile the outstanding upload with verified URL bindings before selecting another method")
        for key in ("resolvedBodyHash", "mediaBindings", "mediaDone", "mediaResult", "mediaAttempted"):
            state.pop(key, None)
    state["mediaMethod"] = method
    if state.get("mediaAttempted") and not state.get("mediaDone"):
        if actual_body is None or not generated_media_body(actual_body, directory, state):
            fail("upload_uncertain", "The prior upload is incomplete or uncertain; inspect it before any further publication writes")
        state.update(mediaDone=True, mediaResult="attached_recovered", lastBodyHash=digest(actual_body))
        save_state(directory, state)
    if state.get("resolvedBodyHash"):
        publication_body(directory, state)
        return
    if method not in {"existing", "host"}:
        save_state(directory, state)
        return
    records = read_json(bindings_path) if bindings_path else []
    if method == "host" and not bindings_path:
        if state.get("assetPending"):
            fail("upload_uncertain", "A previous upload may have succeeded; supply its verified URL bindings before continuing")
        assets = {asset["id"]: asset for asset in media}
        records = state.get("assetReceipts", [])
        completed = set()
        try:
            for record in records:
                if record["id"] in completed:
                    raise MediaError("Saved asset receipts contain a duplicate ID")
                validate_binding(assets[record["id"]], bundle, record, hosts)
                completed.add(record["id"])
        except (MediaError, OSError, ValueError, TypeError, KeyError) as exc:
            fail("invalid_media", "Saved upload receipts need reconciliation", detail=str(exc))
        for asset in assets.values():
            if asset["id"] in completed:
                continue
            if isinstance(gh, GitHub) and not gh.routes.host_upload_allowed:
                unavailable("Project policy prohibits host uploads. Use verified existing URLs.")
            if bridge is None:
                fail("missing_bridge", "Host uploads need an active host bridge")
            event(directory, state, "uploading_asset", assetPending=asset["id"])
            arguments = {"id": asset["id"], "file": str(directory / asset["file"]),
                         "sha256": bundle["files"][asset["file"]], "repo": bundle["repo"],
                         "host": bundle["host"], "approved_hosts": list(hosts)}
            try:
                result = bridge.exchange(
                    "host.upload_asset", arguments, operation="upload_asset", write=True, bundle=directory)
                if not isinstance(result, dict) or result.get("isError"):
                    detail = github_diagnostic("", json.dumps(result, ensure_ascii=False))
                    state["assetError"] = {"diagnostic": detail, "disposition": "unknown"}
                    save_state(directory, state)
                    fail("upload_failed", "The selected upload failed; no alternate upload or PR write was attempted", detail=detail)
                validate_binding(asset, bundle, result, hosts)
            except (BridgeError, OSError, ValueError) as exc:
                detail = github_diagnostic("", str(exc))
                state["assetError"] = {"diagnostic": detail, "disposition": "unknown"}
                save_state(directory, state)
                fail("upload_uncertain", "Upload outcome could not be verified; no alternate route was attempted", detail=detail)
            records.append(result)
            state["assetReceipts"] = records
            state["assetPending"] = None
            state.pop("assetError", None)
            save_state(directory, state)
    try:
        body, bindings = resolve_media(directory, bundle, records, hosts)
    except (MediaError, OSError, ValueError, TypeError, KeyError) as exc:
        fail("invalid_media", str(exc))
    resolve_body(directory, state, body)
    state.update(mediaBindings=bindings, mediaDone=True, mediaResult="resolved", assetPending=None)
    save_state(directory, state)



def publication_limits(state):
    limits = []
    if state.get("mediaResult") == "artifact":
        limits.append("Verified the commit and embedded image data in the linked PR artifact. Browser rendering was not checked.")
    elif any(item.get("verification") == "host-receipt" for item in state.get("mediaBindings", [])):
        limits.append("Asset URLs were verified by uploader receipt and body placement; remote bytes were not independently read back")
    if state.get("changedContext"):
        numbers = ", ".join(f"#{number}" for number in state["changedContext"])
        limits.append(f"Title or description changed after review on {numbers}. The reviewed diffs still have no shared paths.")
    return limits

def generated_media_body(body, directory, state=None):
    bundle, _, saved = load_bundle(directory)
    state = saved if state is None else state
    if state.get("resolvedBodyHash"):
        return verified_body(directory, bundle, read_body(publication_body(directory, state)), body)
    expected = read_body(directory / "body.media.md")
    media = read_json(directory / "media.json")
    records = []
    for item in media:
        local = image_prefix(item) + item["file"] + ")"
        if expected.count(local) != 1:
            return False
        pattern = re.escape(image_prefix(item)) + r"([^\s)]+)\)"
        urls = re.findall(pattern, body)
        if len(urls) != len(re.findall(pattern, expected)):
            return False
        url = urls[len(re.findall(pattern, expected.partition(local)[0]))]
        if url == item["file"]:
            continue
        if not url.startswith("https://"):
            return False
        expected = expected.replace(local, image_prefix(item) + url + ")")
        records.append({"id": item["id"], "sha256": bundle["files"][item["file"]], "url": url,
                        "verification": "host-receipt", "receipt": "Selected CLI body readback; image bytes not retrieved"})
    if not verified_body(directory, bundle, expected, body):
        return False
    try:
        for record in records:
            asset = next(item for item in media if item["id"] == record["id"])
            validate_binding(asset, bundle, record, state.get("mediaHosts", ()))
    except (MediaError, ValueError, OSError):
        return False
    if len(records) != len(media):
        if not state.get("mediaObservedBodyHash"):
            observed = digest(body)
            state.update(mediaPartialBindings=records, mediaObservedBodyHash=observed, lastBodyHash=observed)
            save_state(directory, state)
        return False
    if any(previous not in records for previous in state.get("mediaPartialBindings", [])):
        return False
    resolved, bindings = resolve_media(directory, bundle, records, state.get("mediaHosts", ()))
    if resolved != expected:
        return False
    write_file(directory / "body.resolved.md", resolved)
    state.update(mediaBindings=bindings, resolvedBodyHash=digest(resolved), lastBodyHash=digest(body),
                 mediaDone=True, mediaResult="attached_recovered")
    save_state(directory, state)
    return True


ARTIFACT_HELP = ("No verified delivery method is available. If GitHub offers it, open your profile picture → "
                 "Feature preview → Pull Request Artifacts → Enable, then resume the same bundle.")


def artifact_mode(gh, client, operation="artifact"):
    if isinstance(client, MCPTransport) and not gh.mcp_artifacts and getattr(client.bridge, "local", None):
        mode = local_artifact_mode(client.bridge.local)
        if mode == "list":
            return mode if operation == "artifact_read" else None
        gh.mcp_artifacts = mode
    return gh.mcp_artifacts


def artifact_options(gh, number, kind):
    if not isinstance(gh, GitHub):
        return
    for selected in gh.choices("artifact"):
        try:
            client = gh.client(selected)
            service = ArtifactClient(client, number, mcp_mode=artifact_mode(gh, client))
            if service.supports(kind):
                yield selected, service
        except (Error, TransportError) as exc:
            if exc.code not in RECOVERABLE:
                raise


def find_artifact(gh, number, doc, actor):
    def lookup(client):
        mode = artifact_mode(gh, client, "artifact_read")
        if isinstance(client, MCPTransport) and (not mode or doc["type"] == "embedded_html" and mode not in {"publish", "list"}):
            raise TransportError("unsupported_capability", "This MCP schema cannot verify the report")
        return ArtifactClient(client, number, mcp_mode=mode).find(doc, actor)
    return gh.read_using("artifact_read", lookup)


def deliver_artifact(gh, directory, state, bundle, scan, actual, doc):
    key, number = doc["type"], actual["number"]
    receipts = state.setdefault("artifacts", {})
    pending = state.get("artifactPending")
    if key in receipts or pending:
        recorded = receipts.get(key) or pending
        if recorded["name"] != doc["name"]:
            fail("artifact_conflict", "Reconcile the outstanding report before changing delivery")
        found = find_artifact(gh, number, doc, recorded["actor"])
        if not found or key in receipts and receipts[key] != found:
            fail("artifact_uncertain", "The saved report could not be verified. Inspect the PR before trying another upload")
        if key not in receipts:
            receipts[key] = found
            state.pop("artifactPending", None)
            save_state(directory, state)
        return found
    for selected, service in artifact_options(gh, number, key):
        try:
            writer = gh.bind(scan["target"], "artifact", selected)
            found = find_artifact(gh, number, doc, writer["actor"])
        except (TransportError, Error) as exc:
            if exc.code not in RECOVERABLE:
                raise
            if gh.planner:
                gh.planner.failed("artifact", selected)
            continue
        if not found:
            fresh, actual = publication_freshness(gh, directory, scan, bundle, state, number)
            if not fresh:
                fail("review_stale", "Evidence changed before publishing the report")
            temporary = directory / (".artifact-" + uuid.uuid4().hex)
            write_json(temporary, doc, exclusive=True)
            os.replace(temporary, directory / "artifact.json")
            attempt = {**writer, "stage": "publishing_artifact", "disposition": "unknown",
                       "name": doc["name"], "mode": gh.mcp_artifacts, "reportHash": digest(doc)}
            def before_write(request):
                attempt["requestDigest"] = request_digest(request)
                event(directory, state, "publishing_artifact", lastMutation=attempt, artifactPending=attempt)
                state["events"][-1]["mutation"] = attempt
                save_state(directory, state)
            try:
                result = service.publish(doc, directory, before_write)
            except (Error, TransportError) as exc:
                if exc.code not in RECOVERABLE:
                    raise
                if "requestDigest" not in attempt:
                    continue
                result = WriteResult(False, detail=str(exc), status_code=getattr(exc, "status", None))
            found = find_artifact(gh, number, doc, writer["actor"])
            if not found:
                if not result.ok and alternate_allowed({"httpStatus": result.status_code, "diagnostic": result.detail}):
                    attempt["disposition"] = "rejected"
                    state.pop("artifactPending", None)
                    save_state(directory, state)
                    if gh.planner:
                        gh.planner.failed("artifact", selected)
                    continue
                fail("artifact_uncertain", "The report upload could not be verified. Resume this bundle to check again")
            attempt["disposition"] = "succeeded"
            state.pop("artifactPending", None)
            remember_write(gh, "artifact")
        receipts[key] = found
        save_state(directory, state)
        return found
    fail("artifact_unavailable", ARTIFACT_HELP, localEvidence=[str(directory / path) for path in bundle["files"]
                                                                if path == "report.md" or path.startswith("assets/")])


def artifact_reports(directory, bundle, state, head):
    if state.get("mediaMethod") == "artifact":
        yield report(directory, bundle, head)
    if "report.md" in bundle["files"]:
        yield report(directory, bundle, head, markdown=(directory / "report.md").read_text())


def publish_media(gh, directory, bundle, state, actual, method):
    automatic = method == "auto"
    method = state.get("mediaMethod", method)
    if method != "artifact":
        try:
            actual = publish_inline(gh, directory, bundle, state, actual, method)
        except Error as exc:
            if (method != "auto" or state.get("mediaAttempted") or state.get("mediaDone")
                    or exc.code not in RECOVERABLE | {"attachment_capability_unavailable"}
                    or not next(artifact_options(gh, actual["number"], "embedded_html"), None)):
                raise
            method = state["mediaMethod"] = "artifact"
            save_state(directory, state)
    if method != "artifact" and "report.md" not in bundle["files"]:
        return actual
    _, scan, _ = load_bundle(directory)
    reports = []
    for doc in artifact_reports(directory, bundle, state, scan["target"]["head"]["sha"]):
        try:
            receipt = deliver_artifact(gh, directory, state, bundle, scan, actual, doc)
        except Error as exc:
            if (not automatic or exc.code != "artifact_unavailable" or state.get("artifactPending")
                    or state.get("artifacts") or "report.md" in bundle["files"]
                    or not verified_body(directory, bundle, read_body(directory / "body.fallback.md"), actual["body"])):
                raise
            if getattr(gh, "planner", None) and gh.attachments_supported() and gh.planner.verified("artifact") and not state.get("mediaAttempted"):
                state["mediaMethod"] = "auto"
                save_state(directory, state)
                return publish_inline(gh, directory, bundle, state, actual, "auto")
            if any(not asset.get("fallback") for asset in read_json(directory / "media.json")):
                raise
            state.update(mediaDone=True, mediaMethod="fallback", mediaResult="fallback_attach_unavailable")
            save_state(directory, state)
            return actual
        reports.append((doc["type"] == "embedded_html", receipt["url"]))
    _, actual = edit_body(gh, directory, bundle, state, actual, directory / "body.resolved.md", reports=reports)
    if not verified_body(directory, bundle, read_body(publication_body(directory, state)), actual["body"]):
        fail("media_update_failed", "The verified evidence link could not be confirmed on the PR")
    if method == "artifact":
        state.update(mediaDone=True, mediaResult="artifact")
    save_state(directory, state)
    return actual


def link_reports(directory, bundle, state, reports):
    body = read_body(publication_body(directory, state))
    for visual, url in reports:
        label = "View visual evidence" if visual else "View supporting evidence"
        link = f"[{label}]({url})"
        if link not in body:
            if visual and "Required image attachment pending." in body:
                body = body.replace("Required image attachment pending.", link)
            else:
                body = body.replace(bundle["marker"], link + "\n\n" + bundle["marker"])
    if len(body) > 65000:
        fail("body_too_large", "Shorten the prepared PR body to leave room for evidence links")
    resolve_body(directory, state, body)
    save_state(directory, state)
    return body


def verify_reports(gh, directory, bundle, scan, state, number):
    for doc in artifact_reports(directory, bundle, state, scan["target"]["head"]["sha"]):
        saved = state.get("artifacts", {}).get(doc["type"])
        if not saved or find_artifact(gh, number, doc, saved["actor"]) != saved:
            fail("artifact_conflict", "Verify current-commit PR evidence before promotion")


def publish_inline(gh, directory, bundle, state, actual, method):
    if not read_json(directory / "media.json") or state.get("mediaDone"):
        return actual
    if method in {"auto", "cli"} and gh.attachments_supported():
        result, actual = edit_body(gh, directory, bundle, state, actual, directory / "body.media.md", attach=True)
        complete = generated_media_body(actual["body"], directory, state)
        if not result.ok and not complete:
            attempt = state.get("lastMutation", {})
            if attempt.get("errorCode") == "gh_missing" or re.match(r"^unknown flag: --attach\b", attempt.get("diagnostic", "")):
                state.pop("mediaAttempted", None)
                save_state(directory, state)
                fail("unsupported_capability", "The CLI could not start an attachment upload")
            fail("upload_uncertain", "Attachment outcome is uncertain; no fallback or alternate upload was attempted", pr=actual["url"])
        if not complete:
            fail("upload_incomplete", "The selected upload did not produce the prepared body; inspect the saved PR before continuing", pr=actual["url"])
        remember_write(gh, "attach")
        state["mediaResult"] = "attached"
        if not result.ok:
            state["mediaDone"] = True
            save_state(directory, state)
            fail("mutation_rejected", "The CLI reported an attachment error, but the exact remote body was verified. Retry to resume without uploading again", pr=actual["url"])
    else:
        if any(not item.get("fallback") for item in read_json(directory / "media.json")):
            fail("attachment_capability_unavailable", "Required images remain pending; the owned PR stays draft until attachment delivery is verified", pr=actual["url"])
        state["mediaResult"] = "fallback_selected" if method == "fallback" else "fallback_attach_unavailable"
    state["mediaDone"] = True
    save_state(directory, state)
    return actual


def check_owned_body(pr, bundle, state, directory):
    recorded = state.get("pr")
    if (not owned(pr, bundle) or pr["state"] != "open" or recorded and
            (pr["number"] != recorded["number"] or pr["url"].casefold() != recorded["url"].casefold())):
        fail("ownership_changed", "PR marker, target, or open status changed; no further writes authorized", pr=pr["url"])
    if state.get("pendingBaseHash") and verified_body(directory, bundle, read_body(publication_body(directory, state)), pr["body"]):
        state.pop("pendingBaseHash")
    base = applied_body(directory, state)
    if not verified_body(directory, bundle, base, pr["body"]):
        fail("body_changed", "PR attribution or evidence changed. Resolve the conflict before continuing", pr=pr["url"])
    if recorded and state.get("lastBodyHash") != digest(pr["body"]):
        state["lastBodyHash"] = digest(pr["body"])
        save_state(directory, state)
    return base


def publication_freshness(gh, directory, scan, bundle, state, number):
    fresh, current = freshness(gh, scan, bundle, state, number)
    actual = next((item for item in current["openPrs"] if item["number"] == number), None)
    if actual is None:
        fail("ownership_changed", "Owned PR is no longer open; no further writes authorized")
    check_owned_body(actual, bundle, state, directory)
    return fresh, actual


def event(directory, state, stage, **values):
    state.update(values)
    state["stage"] = stage
    if stage == "complete":
        state["renderHash"] = digest(read_body(publication_body(directory, state)))
    state["events"].append({"at": now(), "stage": stage})
    save_state(directory, state)


def github_diagnostic(output, error):
    detail = command_failure(output, error)
    html = re.search(r"(?is)<!doctype\s+html\b|<(?:html|head|body)\b", detail)
    if html:
        title = re.search(r"(?is)<title\b[^>]*>(.*?)</title\s*>", detail)
        summary = re.sub(r"<[^>]*>", "", unescape(title[1]))[:200] if title else "HTML error response"
        detail = command_failure("", detail[:html.start()].strip()[:200] + "\n" + summary)
    return detail


@contextmanager
def publication_locks(*directories):
    with ExitStack() as stack:
        for directory in sorted(set(directories)):
            lock = stack.enter_context((directory / ".publish.lock").open("a"))
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                fail("publication_busy", "Another publication is using this bundle")
        yield


def mutation(gh, operation, fields, directory, state, stage, *, verified_writer=None):
    planner = getattr(gh, "planner", None)
    if not planner or fields.get("attachments"):
        return dispatch(gh, operation, fields, directory, state, stage, verified_writer)
    bundle, scan, _ = load_bundle(directory)
    candidates = gh.choices(operation)
    if verified_writer:
        candidates = tuple(dict.fromkeys((gh.current[operation], *candidates)))
    error = None
    rejected = False
    for selected in candidates:
        try:
            writer = verified_writer or gh.bind(scan["target"], operation, selected)
        except Error as exc:
            if exc.code not in RECOVERABLE:
                raise
            planner.failed(operation, selected)
            error = exc
            continue
        verified_writer = None
        if rejected:
            check_retry(gh, directory, bundle, scan, state, fields.get("number"))
            if operation == "ready":
                verify_reports(gh, directory, bundle, scan, state, fields["number"])
        try:
            return dispatch(gh, operation, fields, directory, state, stage, writer)
        except Error as exc:
            if exc.code != "mutation_rejected" or not alternate_allowed(exc.details):
                raise
            planner.failed(operation, selected)
            rejected = True
            error = exc
    if error:
        raise error
    fail("unsupported_capability", f"No permitted GitHub writer for {operation}")


def check_retry(gh, directory, bundle, scan, state, number):
    fresh, current = freshness(gh, scan, bundle, state, number)
    if not fresh:
        fail("review_stale", "Branch or overlap evidence changed before retry")
    if number is None:
        if any(same_head(pr, scan) for pr in current["openPrs"]):
            fail("existing_pr", "A same-head PR appeared after the rejected creation")
        return
    actual = next((item for item in current["openPrs"] if item["number"] == number), None)
    if actual is None:
        fail("ownership_changed", "The PR is no longer open")
    if not state.get("pr") and state.get("previous"):
        directory = Path(state["previous"]["directory"])
        bundle, _, state = load_bundle(directory)
    check_owned_body(actual, bundle, state, directory)


def resume_writer(gh, *states):
    if not getattr(gh, "planner", None):
        return
    for state in states:
        actor = state.get("writerActor") or state.get("lastMutation", {}).get("actor")
        if actor:
            if not valid_login(actor) or gh.actor and actor.casefold() != gh.actor.casefold():
                fail("writer_identity_changed", "The saved publication belongs to another writer")
            gh.actor = actor


def remember_write(gh, operation):
    if getattr(gh, "planner", None) and operation in gh.current:
        gh.planner.remember(operation, gh.current[operation])


def dispatch(gh, operation, fields, directory, state, stage, verified_writer):
    outcome = {"stage": stage, "disposition": "unknown", "exitCode": None, "diagnostic": ""}
    bundle, scan, _ = load_bundle(directory)
    if verified_writer is None:
        verified_writer = gh.verify_writer(scan["target"], "attach" if fields.get("attachments") and operation == "body" else operation)
    outcome.update(verified_writer or {})
    if verified_writer and getattr(gh, "planner", None):
        state.setdefault("writerActor", verified_writer["actor"])
    if operation == "body":
        body_file = merged_payload(gh, directory, bundle, state, fields, stage)
        fields = dict(fields, body_file=body_file)
    if "body_file" in fields:
        submitted = read_body(Path(fields["body_file"]))
        if any(submitted.count(path) != 1 for path in fields.get("attachments", ())):
            fail("body_changed", "An attachment path is missing or appears more than once. Resolve the ambiguity before uploading")
        outcome["bodyHash"] = digest(submitted)
    if operation == "create" or stage == "refreshing":
        state["attempted"] = True
    event(directory, state, stage, lastMutation=outcome)
    try:
        def record_request(request):
            if fields.get("attachments"):
                state["mediaAttempted"] = True
            if stage in READINESS_STAGES:
                request = {**request, "stage": stage, "bodyHash": state["lastBodyHash"]}
            outcome["requestDigest"] = request_digest(request)
            state["events"][-1]["mutation"] = outcome.copy()
            save_state(directory, state)
        result = gh.execute(operation, fields, directory, record_request)
        outcome["exitCode"] = result.exit_code
        if result.status_code is not None:
            outcome["httpStatus"] = result.status_code
        if not result.ok:
            outcome["alternateAllowed"] = alternate_allowed({"httpStatus": result.status_code, "diagnostic": result.detail})
            outcome["diagnostic"] = github_diagnostic("", result.detail)
            outcome["disposition"] = "rejected" if not fields.get("attachments") and (result.status_code in {401, 403, 422} or rejected_response(outcome["diagnostic"])) else "unknown"
        else:
            outcome["disposition"] = "succeeded"
    except Error as exc:
        detail = str(exc) + "\n" + exc.details.get("detail", "")
        outcome["alternateAllowed"] = alternate_allowed({"errorCode": exc.code, "diagnostic": detail})
        outcome["diagnostic"] = github_diagnostic("", detail)
        outcome["disposition"] = "rejected" if exc.code in {"gh_missing", "credentials_unavailable", "unsupported_capability", "github_write_rejected"} else "unknown"
        outcome["errorCode"] = exc.code
        result = WriteResult(False, detail=outcome["diagnostic"])
    state["events"][-1]["mutation"] = outcome.copy()
    if outcome["disposition"] != "succeeded":
        state["lastError"] = outcome.copy()
    save_state(directory, state)
    if outcome["disposition"] == "rejected" and not fields.get("attachments"):
        fail("mutation_rejected", "GitHub rejected the write. Resolve the reported restriction before retrying this bundle; no further writes were made.",
             **outcome)
    return result


def created_pr(gh, bundle, state, result):
    prefix = f"https://{bundle['host']}/{bundle['repo']}/pull/"
    receipt = re.fullmatch(re.escape(prefix) + r"([1-9][0-9]*)", (result.output or "").strip(), re.I)
    if result.ok and receipt:
        try:
            candidate = gh.pr(int(receipt[1]))
        except Error as exc:
            if exc.code not in RECOVERABLE:
                raise
            candidate = None
        if candidate and candidate["number"] == int(receipt[1]) and candidate["state"] == "open" and owned(candidate, bundle):
            return candidate
    return reconcile(gh, bundle, state)


def reconcile(gh, bundle, state):
    if state.get("pr"):
        pr = gh.pr(state["pr"]["number"])
        if not owned(pr, bundle):
            fail("ownership_changed", "Recorded PR no longer contains the bundle marker and target; no changes made", pr=pr["url"])
        return pr
    prs = gh.pulls()
    candidates = [pr for pr in prs if owned(pr, bundle)]
    if len(candidates) > 1:
        fail("ambiguous_recovery", "Multiple PRs contain this bundle marker; no changes made")
    return candidates[0] if candidates else None


def merged_payload(gh, directory, bundle, state, fields, stage):
    origin, prior_bundle, prior_state = directory, bundle, state
    if stage == "refreshing":
        origin = Path(state["previous"]["directory"])
        prior_bundle, _, prior_state = load_bundle(origin)
    current = gh.pr(fields["number"])
    base = check_owned_body(current, prior_bundle, prior_state, origin)
    desired = read_body(fields["body_file"])
    merged = merge_body(base, current["body"], desired, prior_bundle["marker"], bundle["marker"])
    if not verified_body(directory, bundle, desired, merged):
        fail("body_changed", "The edit would change the prepared attribution or evidence")
    if merged == desired:
        return fields["body_file"]
    path = directory / "body.submitted.md"
    write_file(path, merged)
    return path


def edit_body(gh, directory, bundle, state, pr, body_path, attach=False, reports=()):
    if reports:
        resolved = link_reports(directory, bundle, state, reports)
        current = gh.pr(pr["number"])
        check_owned_body(current, bundle, state, directory)
        if verified_body(directory, bundle, resolved, current["body"]):
            return None, current
    fields = {"number": pr["number"], "body_file": body_path}
    if attach:
        fields["attachments"] = [item["file"] for item in read_json(directory / "media.json")]
    result = mutation(gh, "body", fields, directory, state, "attaching" if attach else "restoring_body")
    actual = gh.pr(pr["number"])
    if not owned(actual, bundle):
        fail("ownership_changed", "PR marker or target changed during publication; no further edits made")
    if not attach:
        if not verified_body(directory, bundle, read_body(body_path), actual["body"]):
            fail("body_changed", "Edited PR body differs from the submitted body; inspect it before further writes", pr=actual["url"])
        remember_write(gh, "body")
        state.pop("pendingBaseHash", None)
        state["lastBodyHash"] = digest(actual["body"])
        save_state(directory, state)
    return result, actual


def stale_draft(gh, directory, bundle, state):
    if state["status"] == "review_stale" and state.get("stage") != "returning_to_draft":
        return {"status": "review_stale", "pr": state["pr"]["url"],
                "message": "Rescan and refresh this PR with a new reviewed bundle before publication"}
    event(directory, state, "returning_to_draft", status="review_stale")
    pr = gh.pr(state["pr"]["number"])
    check_owned_body(pr, bundle, state, directory)
    if not pr["draft"]:
        result = mutation(gh, "draft", {"number": pr["number"]}, directory, state, "returning_to_draft")
        pr = gh.pr(pr["number"])
        if not result.ok or not pr["draft"]:
            fail("draft_restore_failed", "Overlap review changed, but draft status could not be verified", pr=pr["url"])
    current = read_body(publication_body(directory, state))
    resolve_body(directory, state, STALE_WARNING + "\n\n" + current)
    path = publication_body(directory, state)
    event(directory, state, "warning_pending")
    result, actual = edit_body(gh, directory, bundle, state, pr, path)
    state["pr"] = {"number": actual["number"], "url": actual["url"]}
    save_state(directory, state)
    return {"status": "review_stale", "pr": actual["url"], "draft": actual["draft"],
            "warningSaved": result.ok and STALE_WARNING in actual["body"],
            "message": "Rescan and review current branches and open PRs before marking ready"}


def require_settled_readiness(state):
    if state.get("stage") in READINESS_STAGES:
        fail("readiness_pending", "Resume the interrupted readiness change before publishing or refreshing")


def publish_bundle(directory, write=False, gh=None, media_method="auto", media_bindings=None, media_hosts=(), bridge=None):
    directory = Path(directory).resolve()
    bundle, scan, state = load_bundle(directory)
    if not write:
        return {"status": "plan", "bundle": str(directory), "repo": bundle["repo"], "base": bundle["base"],
                "head": bundle["head"], "retainDraft": bundle["retainDraft"], "publication": state,
                "steps": ["Check branch SHAs and all open PR metadata", "Resolve required images through the selected delivery method",
                          "Create draft with the prepared body and verify media", "Recheck overlap freshness before marking ready"]}
    gh = gh or GitHub(bundle["repo"], bundle["host"])
    with publication_locks(directory):
        bundle, scan, state = load_bundle(directory)
        require_settled_readiness(state)
        resume_writer(gh, state)
        verify_repository(gh, scan)
        if state["status"] == "review_stale":
            return stale_draft(gh, directory, bundle, state)
        if state.get("previous") and state["status"] not in {"ready", "draft"}:
            fail("refresh_required", "Resume the refresh with the previous bundle before publishing")
        body_path = publication_body(directory, state)
        pr = reconcile(gh, bundle, state) if state["attempted"] else None
        rejected_create = (state.get("lastMutation", {}).get("stage") == "creating" and
                           state["lastMutation"]["disposition"] == "rejected")
        if state["attempted"] and pr is None and not rejected_create:
            fail("uncertain_creation", "A previous create may have succeeded; no matching open PR was found. Do not retry creation blindly")
        if pr and pr["state"] != "open":
            fail("pr_closed", "The recorded PR is closed; no changes made", pr=pr["url"])
        if pr and state.get("lastBodyHash") and digest(pr["body"]) != state["lastBodyHash"]:
            if state.get("mediaAttempted") and not state.get("mediaDone") and generated_media_body(pr["body"], directory, state):
                state["lastBodyHash"] = digest(pr["body"])
                state["mediaDone"] = True
                state["mediaResult"] = "attached_recovered"
                save_state(directory, state)
            elif state.get("stage") == "attaching" and state["lastMutation"]["disposition"] == "unknown":
                if media_method == "fallback":
                    fail("media_method_changed", "Fallback recovery requires the exact prepared fallback already on the PR")
                fail("upload_uncertain", "The prior upload differs from the prepared body; inspect it before any further writes", pr=pr["url"])
            elif state.get("stage") == "restoring_body" and verified_body(directory, bundle, read_body(body_path), pr["body"]):
                state["lastBodyHash"] = digest(pr["body"])
                save_state(directory, state)
            else:
                check_owned_body(pr, bundle, state, directory)
                body_path = publication_body(directory, state)
        if pr and not state.get("lastBodyHash"):
            if not verified_body(directory, bundle, read_body(body_path), pr["body"]):
                complete = state.get("mediaAttempted") and generated_media_body(pr["body"], directory, state)
                if not complete and state.get("mediaObservedBodyHash") != digest(pr["body"]):
                    fail("body_changed", "Recovered PR body differs from the prepared body; inspect it before further edits", pr=pr["url"])
                if complete:
                    state.update(mediaDone=True, mediaResult="attached_recovered")
            state.update(pr={"number": pr["number"], "url": pr["url"]}, lastBodyHash=digest(pr["body"]))
            save_state(directory, state)
        fresh, current = freshness(gh, scan, bundle, state, pr["number"] if pr else None)
        if pr:
            actual = next((item for item in current["openPrs"] if item["number"] == pr["number"]), None)
            if actual is None:
                fail("ownership_changed", "Owned PR is no longer open; no further writes authorized")
            check_owned_body(actual, bundle, state, directory)
            pr = actual
        if not fresh:
            attempt = state.get("lastMutation", {})
            if (pr and state.get("stage") == "marking_ready" and attempt.get("requestDigest")
                    and attempt["disposition"] != "rejected"):
                return stale_draft(gh, directory, bundle, state)
            return {"status": "review_stale", "pr": pr["url"] if pr else None,
                    "message": "Target SHAs or open PR metadata changed; rescan and review before publication"}
        if pr and state.get("status") in {"ready", "draft"}:
            verify_reports(gh, directory, bundle, scan, state, pr["number"])
            return {"status": "draft" if pr["draft"] else "ready", "pr": pr["url"], "draft": pr["draft"], "reused": True,
                    "media": state.get("mediaResult", "none"), "limitations": publication_limits(state)}
        media = read_json(directory / "media.json")
        if pr and media:
            if media_method in {"host", "existing"} and not state.get("mediaDone"):
                gh.verify_writer(scan["target"], "body")
            prepare_media(directory, bundle, state, media_method, media_bindings, media_hosts, bridge, actual_body=pr["body"], gh=gh)
            body_path = publication_body(directory, state)
            fresh, pr = publication_freshness(gh, directory, scan, bundle, state, pr["number"])
            if not fresh:
                return {"status": "review_stale", "pr": pr["url"],
                        "message": "Review evidence changed while resolving media; rescan before publication"}
            if state.get("pendingBaseHash"):
                if not pr["draft"]:
                    fail("readiness_changed", "Resolve media changes through an authorized refresh of this ready PR")
                _, pr = edit_body(gh, directory, bundle, state, pr, body_path)
                if not verified_body(directory, bundle, read_body(publication_body(directory, state)), pr["body"]):
                    fail("media_update_failed", "The resolved asset body could not be verified; no further writes made")
        if not pr:
            existing = [item for item in current["openPrs"] if same_head(item, scan)]
            if existing:
                return {"status": "existing_pr", "pullRequests": [{"number": item["number"], "url": item["url"]} for item in existing],
                        "message": "Same-head PR already exists; no body or readiness changes authorized"}
            if media:
                gh.verify_writer(scan["target"], "create")
                prepare_media(directory, bundle, state, media_method, media_bindings, media_hosts, bridge, gh=gh)
                body_path = publication_body(directory, state)
                fresh, current = freshness(gh, scan, bundle, state)
                if not fresh:
                    return {"status": "review_stale", "pr": None,
                            "message": "Review evidence changed while resolving media; rescan before publication"}
                if any(same_head(item, scan) for item in current["openPrs"]):
                    fail("existing_pr", "A same-head PR appeared while resolving media; no creation authorized")
            fields = {"base": bundle["base"], "head": bundle["head"], "title": bundle["title"], "body_file": body_path}
            if media and not state.get("mediaDone") and state.get("mediaMethod") in {"auto", "cli"} and gh.supports("create_attachments"):
                if state.get("mediaAttempted"):
                    fail("upload_uncertain", "Reconcile the previous attachment attempt before creating or uploading again")
                fields.update(body_file=directory / "body.media.md", attachments=[item["file"] for item in media])
            result = mutation(gh, "create", fields, directory, state, "creating")
            pr = created_pr(gh, bundle, state, result)
            if pr is None:
                event(directory, state, "creation_uncertain", status="uncertain_creation")
                fail("uncertain_creation", "Creation could not be reconciled. The attempt is saved; retries will only recover, never create again")
            accepted = not fields.get("attachments") and verified_body(directory, bundle, read_body(body_path), pr["body"])
            expected_hash = None if fields.get("attachments") else digest(pr["body"] if accepted else read_body(body_path))
            event(directory, state, "created", pr={"number": pr["number"], "url": pr["url"]}, lastBodyHash=expected_hash)
            if fields.get("attachments"):
                if generated_media_body(pr["body"], directory, state):
                    state.update(mediaDone=True, mediaResult="attached", lastBodyHash=digest(pr["body"]))
                    save_state(directory, state)
                else:
                    fail("upload_incomplete", "The draft exists, but its attachment delivery is incomplete or uncertain; reconcile saved URLs before retrying", pr=pr["url"])
            elif not accepted:
                fail("body_changed", "Created PR body differs from the prepared body; inspect it before further writes", pr=pr["url"])
            remember_write(gh, "create")
            if fields.get("attachments") and getattr(gh, "planner", None):
                gh.planner.remember("attach", gh.current["create"])
        if not pr["draft"]:
            # An interrupted ready operation is safe to reconcile, but do not modify an externally readied PR.
            if state.get("stage") == "marking_ready" and can_promote(bundle):
                verify_reports(gh, directory, bundle, scan, state, pr["number"])
                event(directory, state, "complete", status="ready")
                return {"status": "ready", "pr": pr["url"], "draft": False, "reused": True,
                        "media": state.get("mediaResult", "none"), "limitations": publication_limits(state)}
            fail("readiness_changed", "PR was marked ready outside this publication; no changes made", pr=pr["url"])
        pr = publish_media(gh, directory, bundle, state, pr, media_method)
        fresh, pr = publication_freshness(gh, directory, scan, bundle, state, pr["number"])
        if not fresh:
            return stale_draft(gh, directory, bundle, state)
        verify_reports(gh, directory, bundle, scan, state, pr["number"])
        limitations = []
        if not gh.supports("ready"):
            limitations.append("No permitted readiness method is available. The PR remains a draft.")
        elif not gh.supports("draft"):
            limitations.append("The PR remains a draft because no permitted method can return to draft if the review becomes stale.")
        elif can_promote(bundle):
            result = mutation(gh, "ready", {"number": pr["number"]}, directory, state, "marking_ready")
            pr = gh.pr(pr["number"])
            check_owned_body(pr, bundle, state, directory)
            fresh, pr = publication_freshness(gh, directory, scan, bundle, state, pr["number"])
            if not fresh:
                return stale_draft(gh, directory, bundle, state)
            if pr["draft"]:
                fail("ready_failed", "PR exists with its body, but ready status could not be verified", pr=pr["url"])
            remember_write(gh, "ready")
        limitations.extend(publication_limits(state))
        event(directory, state, "complete", status="draft" if pr["draft"] else "ready", lastBodyHash=digest(pr["body"]))
        return {"status": state["status"], "pr": pr["url"], "draft": pr["draft"],
                "media": state.get("mediaResult", "none"),
                "limitations": limitations}


def verify_refresh(directory, bundle, state, old_bundle, old_state, actual):
    attempt = state.get("lastMutation", {})
    if attempt.get("stage") == "refreshing" and digest(actual["body"]) == attempt.get("bodyHash"):
        return
    observed = actual["body"].partition(bundle["marker"])[0].splitlines()
    submitted_path = directory / "body.submitted.md"
    if attempt.get("stage") == "refreshing" and submitted_path.is_file():
        submitted = read_body(submitted_path)
        if digest(submitted) == attempt.get("bodyHash") and submitted.partition(bundle["marker"])[0].splitlines() == observed:
            return
    previous = Path(state["previous"]["directory"])
    before = applied_body(previous, old_state).partition(old_bundle["marker"])[0].splitlines()
    desired = read_body(publication_body(directory, state)).partition(bundle["marker"])[0].splitlines()
    changed = set()
    removed = {}
    for tag, left, right, start, end in SequenceMatcher(None, before, desired).get_opcodes():
        if tag == "delete":
            deleted = set(before[left:right])
            removed[start] = {line for line in deleted if line.strip()} or deleted
        elif tag != "equal":
            changed.update(range(start, end))
    for tag, start, end, left, right in SequenceMatcher(None, desired, observed).get_opcodes():
        if tag == "equal":
            continue
        lower, upper = start, end
        while lower and not desired[lower - 1].strip():
            lower -= 1
        while upper < len(desired) and not desired[upper].strip():
            upper += 1
        replacement = set(observed[left:right])
        restored = any(not removed[i].isdisjoint(replacement) for i in range(lower, upper + 1) if i in removed)
        if restored or not changed.isdisjoint(range(start, end)):
            fail("refresh_failed", "The refreshed lines could not be verified on GitHub. Reconcile them before continuing",
                 pr=actual["url"])


def observe_refresh(gh, directory, bundle, scan, state, old_bundle, old_state, number):
    fresh, current = freshness(gh, scan, bundle, state, number)
    actual = next((item for item in current["openPrs"] if item["number"] == number), None)
    if actual is None:
        fail("ownership_changed", "Owned PR is no longer open; no further writes authorized")
    if owned(actual, bundle):
        path = publication_body(directory, state)
        recorded = state.get("pr") and state.get("lastBodyHash") == digest(actual["body"])
        recovered_media = state.get("stage") == "attaching" and generated_media_body(actual["body"], directory, state)
        if state.get("pr") and not recorded and not recovered_media and state.get("stage") != "restoring_body":
            check_owned_body(actual, bundle, state, directory)
            recorded = True
        if not recorded and not recovered_media and not verified_body(directory, bundle, read_body(path), actual["body"]):
            fail("body_changed", "PR body differs from the prepared or last published body; no further writes authorized", pr=actual["url"])
        if recovered_media:
            state.update(mediaDone=True, mediaResult="attached_recovered")
        if not state.get("pr"):
            verify_refresh(directory, bundle, state, old_bundle, old_state, actual)
        return fresh, actual, "current"
    check_owned_body(actual, old_bundle, old_state, Path(state["previous"]["directory"]))
    if state.get("pr") or old_state.get("supersededBy"):
        fail("body_changed", "PR body reverted after the refresh was recorded; no further writes authorized", pr=actual["url"])
    return fresh, actual, "previous"


def refresh_bundle(directory, previous, write=False, gh=None, media_method="auto", media_bindings=None, media_hosts=(), bridge=None):
    directory, previous = Path(directory).resolve(), Path(previous).resolve()
    bundle, scan, state = load_bundle(directory)
    old_bundle, _, old_state = load_bundle(previous)
    if not old_state.get("pr"):
        fail("missing_pr", "The previous bundle has no published PR to refresh")
    if directory == previous or any(bundle[key] != old_bundle[key] for key in ("repo", "host", "base", "head")):
        fail("target_changed", "Refresh needs distinct bundles targeting the same repository, base, and head")
    if not write:
        return {"status": "plan", "pr": old_state["pr"]["url"], "bundle": str(directory),
                "retainDraft": bundle["retainDraft"],
                "steps": ["Confirm the pinned PR has intact publication evidence and no conflicting edits",
                          "Check branch SHAs and all other open PRs against the new scan",
                          "Return the PR to draft when required, merge briefing changes and attach media without promoting it"]}
    gh = gh or GitHub(bundle["repo"], bundle["host"])
    with publication_locks(previous, directory):
        bundle, scan, state = load_bundle(directory)
        verify_repository(gh, scan)
        old_bundle, _, old_state = load_bundle(previous)
        require_settled_readiness(state)
        require_settled_readiness(old_state)
        resume_writer(gh, state, old_state)
        body_path = publication_body(directory, state)
        if not old_state.get("pr"):
            fail("missing_pr", "The previous bundle has no published PR to refresh")
        if any(bundle[key] != old_bundle[key] for key in ("repo", "host", "base", "head")):
            fail("target_changed", "The new bundle targets a different repository, base, or head")
        number = old_state["pr"]["number"]
        relationship = {"directory": str(previous), "marker": old_bundle["marker"], "number": number}
        if (state.get("previous") not in (None, relationship) or
                old_state.get("supersededBy") not in (None, str(directory)) or
                state.get("pr") and state["pr"]["number"] != number):
            fail("ownership_changed", "A different publication owns this refresh relationship; no changes made")
        if state["status"] == "review_stale":
            return stale_draft(gh, directory, bundle, state)
        state["previous"] = relationship
        save_state(directory, state)
        reused = state.get("status") in {"ready", "draft"}
        fresh, actual, observed = observe_refresh(gh, directory, bundle, scan, state, old_bundle, old_state, number)
        if not fresh:
            return {"status": "review_stale", "pr": actual["url"],
                    "message": "Target SHAs or other open PRs changed since the new scan; rescan before refreshing"}
        if reused and observed == "current":
            verify_reports(gh, directory, bundle, scan, state, number)
            return {"status": "draft" if actual["draft"] else "ready", "pr": actual["url"], "draft": actual["draft"],
                    "media": state.get("mediaResult", "none"), "reused": True, "limitations": publication_limits(state)}
        if bundle["retainDraft"] and not actual["draft"] and not gh.supports("draft"):
            fail("unsupported_capability", "This refresh needs a draft transition; select an allowed capable route before writing")
        if observed == "current":
            body_path = publication_body(directory, state)
            state.update(pr={"number": number, "url": actual["url"]}, lastBodyHash=digest(actual["body"]))
            save_state(directory, state)
        if read_json(directory / "media.json"):
            if media_method in {"host", "existing"} and not state.get("mediaDone"):
                gh.verify_writer(scan["target"], "body")
            prepare_media(directory, bundle, state, media_method, media_bindings, media_hosts, bridge, actual_body=actual["body"], gh=gh)
            body_path = publication_body(directory, state)
            fresh, actual, observed = observe_refresh(gh, directory, bundle, scan, state, old_bundle, old_state, number)
            if not fresh:
                return {"status": "review_stale", "pr": actual["url"],
                        "message": "Review evidence changed while resolving media; rescan before refreshing"}
        if bundle["retainDraft"] and not actual["draft"]:
            mutation(gh, "draft", {"number": number}, directory, state, "returning_to_draft")
            actual = gh.pr(number)
            check_owned_body(actual, bundle if observed == "current" else old_bundle,
                             state if observed == "current" else old_state, directory if observed == "current" else previous)
            if not actual["draft"]:
                fail("draft_restore_failed", "The refreshed review requires draft, but draft status could not be verified", pr=actual["url"])
            fresh, actual, observed = observe_refresh(gh, directory, bundle, scan, state, old_bundle, old_state, number)
            if not fresh:
                return {"status": "review_stale", "pr": actual["url"],
                        "message": "Target SHAs or other open PRs changed since the new scan; rescan before refreshing"}
        if observed == "previous":
            mutation(gh, "body", {"number": number, "body_file": body_path},
                     directory, state, "refreshing")
            actual = gh.pr(number)
            if owned(actual, old_bundle) and digest(actual["body"]) == old_state.get("lastBodyHash"):
                fail("refresh_failed", "The prepared body was not applied; inspect the saved mutation outcome before retrying", pr=actual["url"])
            check_owned_body(actual, bundle, state, directory)
            verify_refresh(directory, bundle, state, old_bundle, old_state, actual)
        elif state.get("pendingBaseHash"):
            _, actual = edit_body(gh, directory, bundle, state, actual, body_path)
        if not verified_body(directory, bundle, read_body(body_path), actual["body"]):
            fail("refresh_failed", "The selected refresh body could not be verified", pr=actual["url"])
        remember_write(gh, "body")
        event(directory, state, "refreshed", attempted=True,
              pr={"number": number, "url": actual["url"]}, lastBodyHash=digest(actual["body"]))
        if old_state.get("supersededBy") != str(directory):
            event(previous, old_state, "superseded", status="superseded", supersededBy=str(directory))
        actual = publish_media(gh, directory, bundle, state, actual, media_method)
        fresh, actual = publication_freshness(gh, directory, scan, bundle, state, number)
        if not fresh:
            return stale_draft(gh, directory, bundle, state)
        if bundle["retainDraft"] and not actual["draft"]:
            mutation(gh, "draft", {"number": number}, directory, state, "returning_to_draft")
            actual = gh.pr(number)
            check_owned_body(actual, bundle, state, directory)
            if not actual["draft"]:
                fail("draft_restore_failed", "The refreshed review requires draft, but draft status could not be verified", pr=actual["url"])
        verify_reports(gh, directory, bundle, scan, state, number)
        status = "draft" if actual["draft"] else "ready"
        event(directory, state, "complete", status=status)
        return {"status": status, "pr": actual["url"], "draft": actual["draft"],
                "media": state.get("mediaResult", "none"), "reused": reused, "limitations": publication_limits(state)}


def observe_readiness(gh, directory, scan, bundle, state, desired):
    number = state["pr"]["number"]
    if desired == "ready":
        fresh, listed = publication_freshness(gh, directory, scan, bundle, state, number)
        fresh = fresh and all(listed[role]["sha"] == scan["target"][role]["sha"] for role in ("base", "head"))
    else:
        fresh = gh.target(scan["base"], scan["head"])["head"] == scan["target"]["head"]
    actual = gh.pr(number)
    check_owned_body(actual, bundle, state, directory)
    fresh = fresh and actual["head"]["sha"] == scan["target"]["head"]["sha"]
    if desired == "ready":
        fresh = fresh and actual["base"]["sha"] == scan["target"]["base"]["sha"] and listed["draft"] == actual["draft"]
    return actual, fresh


def readiness(directory, desired, write=False, gh=None):
    directory = Path(directory).resolve()
    with publication_locks(directory) if write else nullcontext():
        bundle, scan, state = load_bundle(directory)
        recorded = state.get("pr") or {}
        number = recorded.get("number")
        stage = state.get("stage")
        if (state.get("attempted") is not True or state.get("supersededBy") or state["status"] not in {"draft", "ready"}
                or stage != "complete" and stage not in READINESS_STAGES
                or type(number) is not int or number < 1 or not state.get("lastBodyHash")):
            fail("publication_required", "Use the current completed publication bundle for this PR")
        if desired == "ready" and not can_promote(bundle, explicit=True):
            fail("review_required", "Resolve outstanding findings and refresh with a complete, clear overlap review before promoting")
        media = read_json(directory / "media.json")
        if media and (not state.get("mediaDone") or state.get("assetPending")
                      or not state.get("resolvedBodyHash") and any(not item.get("fallback") for item in media)):
            fail("upload_incomplete", "Finish media delivery before changing readiness")
        body = read_body(publication_body(directory, state))
        render_hash = digest(body)
        if (state.get("pendingBaseHash") or not has_marker(body, bundle["marker"])
                or "renderHash" in state and state["renderHash"] != render_hash):
            fail("body_changed", "Publication does not match the prepared body and marker")
        if not write:
            return {"status": "plan", "bundle": str(directory), "pr": recorded["url"], "desired": desired,
                    "lastVerified": state["status"], "assessment": bundle["assessment"]}
        gh = gh or GitHub(bundle["repo"], bundle["host"])
        if (gh.host, gh.repo) != (bundle["host"], bundle["repo"]):
            fail("target_changed", "The selected repository differs from this publication")
        verify_repository(gh, scan)
        resume_writer(gh, state)
        actual = gh.pr(number)
        if "renderHash" not in state and state["lastBodyHash"] not in (render_hash, digest(actual["body"])):
            fail("body_changed", "The saved publication matches neither the prepared nor the current PR body")
        check_owned_body(actual, bundle, state, directory)
        draft = desired == "draft"
        if not draft:
            verify_reports(gh, directory, bundle, scan, state, number)
        writer = None
        if actual["draft"] != draft and stage != "readiness_rollback":
            if not gh.supports(desired) or desired == "ready" and not gh.supports("draft"):
                fail("unsupported_capability", "Select a supported readiness route, including draft recovery for promotion")
            writer = gh.verify_writer(scan["target"], desired) or {}
        actual, fresh = observe_readiness(gh, directory, scan, bundle, state, desired)
        change = fresh and writer is not None and actual["draft"] != draft
        if change:
            mutation(gh, desired, {"number": number}, directory, state, "readiness_" + desired, verified_writer=writer)
            actual, fresh = observe_readiness(gh, directory, scan, bundle, state, desired)
        if not fresh or stage == "readiness_rollback":
            attempt = state.get("lastMutation", {})
            pending = (state["stage"] == "readiness_rollback" or
                       state["stage"] == "readiness_ready" and attempt.get("requestDigest") and attempt["disposition"] != "rejected")
            if pending and not actual["draft"]:
                mutation(gh, "draft", {"number": number}, directory, state, "readiness_rollback")
                actual = gh.pr(number)
                check_owned_body(actual, bundle, state, directory)
                if not actual["draft"]:
                    fail("draft_restore_failed", "Overlap review changed and draft status could not be verified", pr=actual["url"])
            if state["stage"] in READINESS_STAGES and actual["draft"]:
                event(directory, state, "complete", status="draft")
            return {"status": "review_stale", "pr": actual["url"], "draft": actual["draft"],
                    "message": "Rescan and refresh this PR before changing readiness"}
        if actual["draft"] != draft:
            fail("readiness_failed", "The requested readiness change could not be verified", pr=actual["url"])
        if change:
            remember_write(gh, desired)
        if state["stage"] != "complete" or state["status"] != desired:
            event(directory, state, "complete", status=desired)
        return {"status": desired, "pr": actual["url"], "draft": actual["draft"], "reused": not change,
                "limitations": publication_limits(state)}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        fail("validation", message)


def main(argv=None):
    bridge = None
    started = perf_counter()
    try:
        parser = Parser(description=__doc__)
        commands = parser.add_subparsers(dest="command", required=True)
        scan = commands.add_parser("scan", help="Save pushed branch comparison and every open PR")
        scan.add_argument("--repo", required=True)
        scan.add_argument("--host", default="github.com")
        scan.add_argument("--base", required=True)
        scan.add_argument("--head", required=True)
        scan.add_argument("--out", type=Path, required=True)
        scan.add_argument("--source", choices=("auto", "git", "local", "api"), default="auto",
                          help="Prefer available Git objects, allow a Git fetch, require local objects, or use API diffs only")
        scan.add_argument("--source-repo", type=Path, help="Local Git repository containing the pinned commits")
        show = commands.add_parser("show", help="Read a saved scan or one PR's full details")
        show.add_argument("--scan", type=Path, required=True)
        selection = show.add_mutually_exclusive_group()
        selection.add_argument("--number", type=int, action="append")
        selection.add_argument("--target", action="store_true")
        selection.add_argument("--full", action="store_true")
        prepare = commands.add_parser("prepare", help="Render a self-contained publication bundle")
        for flag in ("scan", "review", "body", "out"):
            prepare.add_argument("--" + flag, type=Path, required=True)
        prepare.add_argument("--title", required=True)
        prepare.add_argument("--artifact", type=Path, help="Prepared Markdown evidence for the PR Artifacts tab")
        prepare.add_argument("--media", type=Path)
        prepare.add_argument("--draft", action="store_true")
        prepare.add_argument("--length-exception")
        prepare.add_argument("--author-model")
        prepare.add_argument("--host-context", help=argparse.SUPPRESS)
        publish = commands.add_parser("publish", help="Plan, or explicitly publish, a saved bundle")
        refresh = commands.add_parser("refresh", help="Replace an owned PR's body from a newly prepared bundle")
        refresh.add_argument("--from", dest="previous", type=Path, required=True)
        transition = commands.add_parser("readiness", help="Change only the draft state of a completed publication")
        transition.add_argument("desired", choices=("ready", "draft"))
        for command in (publish, refresh, transition):
            command.add_argument("--bundle", type=Path, required=True)
            command.add_argument("--write", action="store_true")
        capabilities = commands.add_parser("capabilities", help="Report supported methods and selected routes without writing")
        capabilities.add_argument("--repo", required=True)
        capabilities.add_argument("--host", default="github.com")
        capabilities.add_argument("--probe", action="store_true")
        for command in (scan, publish, refresh, transition, capabilities):
            add_arguments(command)
            command.add_argument("--mcp-artifacts", choices=("upsert", "publish"))
            command.add_argument("--mcp-profile", choices=("github", "codex"), default="github")
            command.add_argument("--mcp-server", default="github")
            command.add_argument("--project", type=Path, default=default_project())
            command.add_argument("--bridge-timeout", type=int, default=180)
            command.add_argument("--bridge-mode", choices=("stdio", "file"), default="stdio")
        for command in (publish, refresh):
            command.add_argument("--media-method", choices=("auto", "cli", "existing", "host", "artifact", "fallback"), default="auto")
            command.add_argument("--media-bindings", type=Path)
            command.add_argument("--media-host", action="append", default=[])
        args = parser.parse_args(argv)
        gh = None
        if args.command in {"scan", "publish", "refresh", "readiness", "capabilities"}:
            if not 1 <= args.bridge_timeout <= 1800:
                fail("validation", "Bridge timeout must be between 1 and 1800 seconds")
            active = args.command in {"scan", "capabilities"} or args.write
            connection = project_settings(args.project, {}, vars(args))
            routes = Routes.from_settings(connection)
            publication_reads = {"refs", "inventory", "metadata", "actor"}
            operations = {
                "scan": {"refs", "inventory", "metadata", "compare", "files"},
                "capabilities": READS | WRITES,
                "publish": publication_reads | {"create", "body", "ready", "draft", "artifact_read", "artifact"},
                "refresh": publication_reads | {"body", "draft", "artifact_read", "artifact"},
                "readiness": publication_reads | {"ready", "draft"},
            }[args.command]
            if args.command == "readiness" and args.desired == "ready":
                operations.add("artifact_read")
            target = {"repo": args.repo, "host": args.host} if args.command in {"scan", "capabilities"} else read_json(args.bundle / "bundle.json")
            local = local_mcp(target["host"], routes, args, operations, connection) if active else None
            mcp = bool(local or args.with_mcp or args.mcp_artifacts or routes.needs_bridge(operations))
            if active and (args.command != "capabilities" or args.probe) and (mcp or getattr(args, "media_method", None) == "host"):
                bridge = HostBridge(args.project, args.bridge_timeout, mode=args.bridge_mode, local=local)
            if active:
                gh = GitHub(target["repo"], target["host"], args.transport or "cli", None,
                            args.mcp_profile, args.mcp_server, bridge, connection.get("routes"), connection.get("exclude_methods", ()))
                gh.routes = routes
                gh.planner = Planner(args.project, gh.host, gh.repo, routes, automatic=args.transport is None, mcp=mcp,
                                     prefer_mcp_writes=bool(local or args.with_mcp))
                gh.mcp_artifacts = args.mcp_artifacts
        if args.command == "capabilities":
            result = gh.capabilities(args.probe)
        elif args.command == "scan":
            result = scan_repository(gh, args.base, args.head, args.out, args.project, args.source, args.source_repo)
        elif args.command == "show":
            value = validate_scan(read_json(args.scan))
            if args.full or args.target or args.number:
                restore_parts(value, args.scan, None if args.full else {"target"} if args.target else set(map(str, args.number)))
            if args.full:
                result = value
            elif args.target:
                result = {"scanId": value["scanId"], "target": value["target"],
                          "comparison": value["comparison"], "coverage": {**value["coverage"], "issues": coverage_notes(value["coverage"]["issues"])}}
            elif args.number is not None:
                by_number = {pr["number"]: pr for pr in value["pullRequests"]}
                missing = sorted(set(args.number) - by_number.keys())
                if missing:
                    fail("pr_not_scanned", "PR details are not present in this scan", numbers=missing)
                selected = [by_number[number] for number in args.number]
                result = selected[0] if len(selected) == 1 else selected
            else:
                result = scan_summary(value, args.scan)
        elif args.command == "prepare":
            result = prepare_bundle(args.scan, args.review, args.title, args.body, args.out, args.media, args.draft,
                                    args.length_exception, args.author_model, args.host_context, args.artifact)
        elif args.command == "refresh":
            result = refresh_bundle(args.bundle, args.previous, args.write, gh, args.media_method, args.media_bindings, args.media_host, bridge)
        elif args.command == "readiness":
            result = readiness(args.bundle, args.desired, args.write, gh)
        else:
            result = publish_bundle(args.bundle, args.write, gh, args.media_method, args.media_bindings, args.media_host, bridge)
        if args.command in ("scan", "prepare", "publish", "refresh", "readiness"):
            result.setdefault("timingsMs", {})["total"] = elapsed(started)
        if gh and gh.planner and gh.planner.trace:
            result["routes"] = gh.planner.trace
        output = {"ok": True, "value": result}
        bridge.finish(output) if bridge else print(canonical(output))
        return 0
    except Error as exc:
        output = {"ok": False, "error": {"code": exc.code, "message": str(exc), **exc.details}}
        bridge.finish(output) if bridge else print(canonical(output))
        return 1
    except (OSError, KeyError, TypeError, ValueError, TransportError) as exc:
        output = {"ok": False, "error": {"code": getattr(exc, "code", "invalid_input"), "message": str(exc)}}
        bridge.finish(output) if bridge else print(canonical(output))
        return 1
    finally:
        if bridge:
            bridge.close()


if __name__ == "__main__":
    sys.exit(main())
