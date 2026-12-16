#!/usr/bin/env python3
"""Scan overlapping PRs, prepare a reviewable bundle, and explicitly publish it.

No command pushes a branch. Only publish, refresh and readiness can write to GitHub with --write.
Semantic review is agent-authored data; shared paths never imply a conflict.
"""

import argparse
from contextlib import ExitStack, contextmanager, nullcontext
import datetime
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
from bridge import READINESS_STAGES, BridgeError, HostBridge, can_promote
from media import MediaError, resolve as resolve_media, validate_binding
from forge import CLITransport, GraphQLTransport, MCPTransport, RESTTransport, TransportError, WriteResult, request_digest
from routes import (METHODS, READS, WRITES, Routes, add_arguments, apply_write_policy, default_project,
                    mcp_writes_required, settings_overrides)

VERSION = 1
MAX_PRS = 500
MAX_BYTES = 50 * 1024 * 1024
MAX_BRIEF_WORDS = 650
VISUAL = re.compile(r"<!--\s*bstack-visual:([A-Za-z0-9_-]+)\s*-->")
IMAGE = re.compile(r"!\[[^\]\n]+\]\(https://[^\)\n]+\)")
MERMAID = re.compile(r"(?im)^[ \t]*(?:`{3,}|~{3,})[ \t]*mermaid\b")
DISPOSITIONS = {"clear", "related", "duplicate", "contradiction", "hard-conflict"}
WARNINGS = {"duplicate", "contradiction", "hard-conflict"}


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


def fingerprint(prs, excluded=()):
    return digest(sorted([item for item in prs if item["number"] not in excluded], key=lambda item: item["number"]))


def authenticated_login(client):
    if isinstance(client, (MCPTransport, GraphQLTransport)):
        login = client.actor()
    else:
        account = client.read("user", global_path=True)
        login = account.get("login") if isinstance(account, dict) else None
    if not valid_login(login):
        fail("writer_identity_unavailable", "The selected writer did not identify its authenticated GitHub account. " + rejected_value("login", login))
    return login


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

    def selected_client(self, operation):
        selected = self.routes.for_operation(operation)
        if operation in READS and selected == self.routes.overrides.get("read", self.routes.default):
            return self.reader
        if operation in WRITES and selected == self.routes.default:
            return self.writer
        return self.client(selected)

    def run(self, args, cwd=None, data=None):
        try:
            result = subprocess.run(["gh", *args], cwd=cwd, text=True, capture_output=True, input=data,
                                    timeout=120, env={**os.environ, "GH_HOST": self.host, "GH_PROMPT_DISABLED": "1"})
        except FileNotFoundError:
            fail("gh_missing", "The selected GitHub method needs gh; select an available permitted method or install gh")
        except subprocess.TimeoutExpired as exc:
            fail("gh_timeout", "gh timed out; a publication attempt may have succeeded",
                 detail=github_diagnostic(exc.stdout or "", exc.stderr or ""))
        if len(result.stdout.encode()) > MAX_BYTES:
            fail("response_too_large", "GitHub response exceeds the 50 MiB read limit")
        return result

    def api(self, suffix, pages=False, operation=None):
        operation = operation or ("refs" if suffix.startswith("git/ref/") else "compare" if suffix.startswith("compare/") else
                                  "files" if "/files" in suffix else "inventory" if suffix.split("?", 1)[0] == "pulls" else "metadata")
        try:
            return self.selected_client(operation).read(suffix, pages)
        except (TransportError, ValueError) as error:
            fail(getattr(error, "code", "github_read_failed"), str(error))

    def verify_writer(self, target, operation=None):
        if operation is None:
            return None
        selected = self.routes.for_operation(operation)
        writer = self.selected_client(operation)
        try:
            if isinstance(writer, (MCPTransport, GraphQLTransport)):
                writer.verify_target(target["head"]["sha"])
            else:
                value = writer.read("commits/" + target["head"]["sha"])
                expected = f"https://{self.host}/{self.repo}/commit/{target['head']['sha']}"
                if value.get("sha") != target["head"]["sha"] or value.get("html_url", "").casefold() != expected.casefold():
                    fail("writer_target_mismatch", "The selected writer did not verify the pinned commit in the requested repository")
            actor = authenticated_login(writer)
            return {**selected.record(), "actor": actor, "target": {"host": self.host, "repo": self.repo, "head": target["head"]["sha"]}}
        except (TransportError, ValueError) as error:
            fail(getattr(error, "code", "writer_verification_failed"), str(error))

    def execute(self, operation, fields, directory, before_write=None):
        try:
            writer = self.selected_client("attach" if fields.get("attachments") and operation == "body" else operation)
            writer.before_write = before_write
            if isinstance(writer, GraphQLTransport):
                writer.executor.before_write = before_write
            return writer.write(operation, fields, directory)
        except TransportError as error:
            fail(error.code, str(error))

    def supports(self, operation):
        route = "attach" if operation == "attachments" else "create" if operation == "create_attachments" else operation
        try:
            if operation == "create_attachments" and self.routes.for_operation("attach").name != "cli":
                return False
            return self.selected_client(route).supports(operation)
        except (Error, TransportError, ValueError):
            return False

    def capabilities(self, probe=False, *, require_mcp=False):
        entries, actors = [], {}
        for operation in sorted(READS | WRITES):
            try:
                selected = self.routes.for_operation(operation)
            except ValueError as error:
                entries.append({"operation": operation, "selected": None, "status": "unavailable", "reason": str(error)})
                continue
            methods = []
            for name in METHODS:
                status, reason = "unverified", "Authentication and server capability have not been probed"
                if name in self.routes.excluded:
                    status, reason = "unavailable", "Excluded by the selected execution preferences"
                elif require_mcp and operation in WRITES and name != "mcp":
                    status, reason = "unavailable", "Project github_writes requires MCP"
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
                    status = "available" if self.client(selected).supports("attachments") else "unsupported"
                    reason = "Standard gh attachment help checked for this host"
                methods.append({"method": name, "status": status, "reason": reason})
            if probe and selected not in actors:
                try:
                    actors[selected] = {"status": "available", "actor": authenticated_login(self.client(selected))}
                except (Error, TransportError, ValueError) as error:
                    actors[selected] = {"status": "rejected", "reason": str(error)}
            entries.append({"operation": operation, "selected": selected.record(), "methods": methods,
                            **({"probe": actors[selected]} if probe else {})})
        return {"repo": self.repo, "host": self.host, "operations": entries,
                "limits": ["MCP entries describe bindings; discover actual enabled tools and schemas before selecting them",
                           "Capability discovery is read-only and does not prove write permission"]}

    def checked_metadata(self, value):
        if (not isinstance(value, dict) or not {"body", "draft", "head", "base", "updated_at"}.issubset(value)
                or type(value["draft"]) is not bool or not isinstance(value["body"], (str, type(None)))
                or type(value.get("number")) is not int or value["number"] < 1
                or not isinstance(value.get("title"), str) or value.get("state") not in {"open", "closed"}
                or not isinstance(value["updated_at"], str) or not value["updated_at"]
                or any(not isinstance(value[role], dict) or any(not isinstance(value[role].get(key), str)
                       or not value[role][key] for key in ("ref", "sha")) for role in ("head", "base"))):
            fail("github_read_failed", "Publication requires complete PR body, revision, draft and timestamp metadata")
        base = value["base"].get("repo")
        actual = base.get("full_name") if isinstance(base, dict) else None
        if not isinstance(actual, str) or actual.casefold() != self.repo.casefold():
            fail("target_changed", "PR base repository differs from the selected repository. " + rejected_value("base", actual))
        expected = f"https://{self.host}/{self.repo}/pull/{value['number']}"
        url = value.get("html_url")
        if not isinstance(url, str) or url.rstrip("/").casefold() != expected.casefold():
            fail("wrong_host", f"The PR URL does not match {expected}")
        return metadata(value)

    def pulls(self):
        pages = self.api("pulls?state=open&per_page=100", pages=True)
        if not isinstance(pages, list) or not all(isinstance(page, list) for page in pages):
            fail("github_read_failed", "Expected paginated open pull requests")
        prs = [self.checked_metadata(pr) for page in pages for pr in page]
        if any(pr["state"] != "open" for pr in prs):
            fail("github_read_failed", "Open PR inventory included closed work. Rescan before publication")
        if len({pr["number"] for pr in prs}) != len(prs):
            fail("github_read_failed", "Open PR pagination changed during the read; scan again")
        return prs

    def resolve_repository(self, base, head):
        from forge import repository_identity
        client = self.selected_client("metadata")
        initial = self.target(base, head) if isinstance(client, MCPTransport) and client.profile == "github" else None
        identity = repository_identity(client, self.host, self.repo, initial["head"]["sha"] if initial else None)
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
        client = self.selected_client("refs")
        if isinstance(client, GraphQLTransport) or isinstance(client, MCPTransport) and client.profile == "github":
            try:
                refs = client.target_refs(base, head)
            except TransportError as exc:
                fail(exc.code, str(exc))
            return {role: {"repo": self.repo, "ref": name, "sha": refs[role]} for role, name in (("base", base), ("head", head))}
        result = {}
        for role, ref in (("base", base), ("head", head)):
            value = self.api("git/ref/heads/" + quote(ref, safe=""))
            if not isinstance(value, dict) or value.get("ref") != "refs/heads/" + ref:
                fail("unsupported_target", "Target must be a pushed branch in the selected repository. " + rejected_value(role, ref))
            result[role] = {"repo": self.repo, "ref": ref, "sha": value["object"]["sha"]}
        return result

    def pr(self, number):
        return self.checked_metadata(self.api(f"pulls/{number}"))

    def attachments_supported(self):
        return self.supports("attachments")


def snapshot(gh, base, head):
    return {"target": gh.target(base, head), "openPrs": gh.pulls()}


def same_head(pr, scan):
    return (pr["head"]["repo"] or "").casefold() == scan["repo"].casefold() and pr["head"]["ref"] == scan["head"]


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
        identity = repository_identity(gh.selected_client("metadata"), gh.host, gh.repo, scan["target"]["head"]["sha"])
        if identity["id"] != scan["repositoryId"] or identity["repo"].casefold() != scan["repo"].casefold():
            fail("target_changed", "Repository identity changed or cannot be confirmed. Rescan with the current name")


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
            if metadata(raw) != pr:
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
        if last != first:
            issues.append("Branches or open PR metadata changed during the scan; rescan before publication")
    except Error as exc:
        issues.append("Final scan consistency check failed: " + str(exc))
    report["openPrFingerprint"] = fingerprint(first["openPrs"])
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
    return {"missing": sorted(set(prs) - seen), "findings": [row for row in rows if row["disposition"] in WARNINGS],
            "complete": scan["coverage"]["complete"] and not (set(prs) - seen)}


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


def prepare_bundle(scan_path, review_path, title, body_path, out, media_path=None, draft=False, length_exception=None, author_model=None, host_context=None):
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
            alt = item["alt"].replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]").replace("\n", " ")
            image = f"![{alt}]({item['file']})"
            return image + (f"\n\n<details>\n<summary>Diagram fallback</summary>\n\n{fallback}\n\n</details>" if fallback else "")
        result = VISUAL.sub(visual, body)
        if attention:
            heading = re.search(r"^## Reviewer attention\s*$", result, re.M | re.I)
            if heading:
                result = result[:heading.end()] + "\n\n" + attention + "\n" + result[heading.end():]
            else:
                result = result.rstrip() + "\n\n## Reviewer attention\n\n" + attention
        rendered = ((warning + "\n\n") if warning else "") + result.rstrip() + "\n\n" + signature + "\n\n" + marker + "\n"
        if len(rendered) > 65000:
            fail("body_too_large", "Rendered PR body exceeds 65,000 characters; shorten body, findings, or visual fallbacks")
        return rendered
    media_body = render(True)
    fallback_body = render(False)
    authored_body = VISUAL.sub(lambda match: mapping[match[1]]["fallback"] or mapping[match[1]]["alt"], body)
    words = validate_brief(authored_body, length_exception)
    directory.mkdir(parents=True, mode=0o700)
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


def freshness(gh, scan, owned_number=None):
    fresh = snapshot(gh, scan["base"], scan["head"])
    excluded = {owned_number} if owned_number else set()
    return (fresh["target"] == scan["target"] and
            fingerprint(fresh["openPrs"], excluded) == fingerprint(scan["openPrs"], excluded)), fresh


def owned(pr, bundle):
    return (bundle["marker"] in pr["body"] and (pr["head"]["repo"] or "").casefold() == bundle["repo"].casefold() and
            pr["head"]["ref"] == bundle["head"] and pr["base"]["ref"] == bundle["base"] and
            (pr["base"]["repo"] or "").casefold() == bundle["repo"].casefold())


def publication_body(directory, state):
    if state.get("resolvedBodyHash"):
        path = directory / "body.resolved.md"
        if not path.is_file() or digest(path.read_text()) != state["resolvedBodyHash"]:
            fail("invalid_media", "Resolved asset body changed; inspect the saved publication")
        return path
    return directory / "body.fallback.md"


def prepare_media(directory, bundle, state, method, bindings_path, hosts, bridge, actual_body=None, gh=None):
    media = read_json(directory / "media.json")
    if not media:
        return
    required = any(not item.get("fallback") for item in media)
    if required and method == "fallback":
        fail("attachment_capability_unavailable", "Required images need an upload or verified existing URL; no fallback was prepared")
    if method in {"auto", "cli"} and (required or method == "cli") and not (gh.attachments_supported() or gh.supports("create_attachments")):
        fail("attachment_capability_unavailable", "The selected attachment route cannot upload images; select a capable allowed route, host upload or verified existing URLs")
    state["mediaHosts"] = list(hosts)
    if state.get("mediaMethod") and state["mediaMethod"] != method:
        rejected = not state.get("assetPending") and state.get("lastMutation", {}).get("disposition") == "rejected"
        resolving = method == "existing" and bindings_path is not None
        verified_fallback = method == "fallback" and actual_body == (directory / "body.fallback.md").read_text()
        if method == "fallback" and actual_body is not None and not verified_fallback:
            fail("media_method_changed", "Fallback recovery requires the exact prepared fallback already on the PR; use a reviewed refresh to replace other content")
        if (state.get("assetPending") or state.get("mediaAttempted") and not state.get("mediaDone")) and not (rejected or resolving or verified_fallback):
            fail("media_method_changed", "Reconcile the outstanding upload with verified URL bindings before selecting another method")
        for key in ("resolvedBodyHash", "mediaBindings", "mediaDone", "mediaResult", "mediaAttempted"):
            state.pop(key, None)
    state["mediaMethod"] = method
    save_state(directory, state)
    if state.get("resolvedBodyHash"):
        publication_body(directory, state)
        return
    if method not in {"existing", "host"}:
        return
    records = read_json(bindings_path) if bindings_path else []
    if method == "host" and not bindings_path:
        if state.get("assetPending"):
            fail("upload_uncertain", "A previous upload may have succeeded; supply its verified URL bindings before continuing")
        if bridge is None:
            fail("missing_bridge", "Host uploads need an active host bridge")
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
    write_file(directory / "body.resolved.md", body)
    state.update(mediaBindings=bindings, resolvedBodyHash=digest(body), mediaDone=True, mediaResult="resolved", assetPending=None)
    save_state(directory, state)



def media_limits(state):
    if any(item.get("verification") == "host-receipt" for item in state.get("mediaBindings", [])):
        return ["Asset URLs were verified by uploader receipt and body placement; remote bytes were not independently read back"]
    return []

def generated_media_body(body, directory, state=None):
    bundle, _, saved = load_bundle(directory)
    state = saved if state is None else state
    if state.get("resolvedBodyHash"):
        return body == publication_body(directory, state).read_text()
    expected = (directory / "body.media.md").read_text()
    pattern = re.escape(expected)
    media = read_json(directory / "media.json")
    for index, item in enumerate(media):
        local = "](" + item["file"] + ")"
        if local not in expected:
            return False
        pattern = pattern.replace(re.escape(local), rf"\]\((?P<asset_{index}>https://[^\s)]+|{re.escape(item['file'])})\)", 1)
    match = re.fullmatch(pattern, body)
    if match is None:
        return False
    records = [{"id": item["id"], "sha256": bundle["files"][item["file"]], "url": match[f"asset_{index}"],
                "verification": "host-receipt", "receipt": "Selected CLI body readback; image bytes not retrieved"}
               for index, item in enumerate(media) if match[f"asset_{index}"].startswith("https://")]
    try:
        for record in records:
            asset = next(item for item in media if item["id"] == record["id"])
            validate_binding(asset, bundle, record, state.get("mediaHosts", ()))
    except (MediaError, ValueError, OSError):
        return False
    state["mediaPartialBindings"] = records
    state["mediaObservedBodyHash"] = digest(body)
    save_state(directory, state)
    if len(records) != len(media):
        return False
    resolved, bindings = resolve_media(directory, bundle, records, state.get("mediaHosts", ()))
    if resolved != body:
        return False
    write_file(directory / "body.resolved.md", resolved)
    state.update(mediaBindings=bindings, resolvedBodyHash=digest(resolved))
    save_state(directory, state)
    return True


def publish_media(gh, directory, bundle, state, actual, method):
    if not read_json(directory / "media.json") or state.get("mediaDone"):
        return actual
    if method in {"auto", "cli"} and gh.attachments_supported():
        if state.get("mediaAttempted"):
            if generated_media_body(actual["body"], directory, state):
                state.update(mediaDone=True, mediaResult="attached_recovered")
                save_state(directory, state)
                return actual
            fail("upload_uncertain", "The prior upload is incomplete or uncertain; inspect it before any further publication writes", pr=actual["url"])
        state["mediaAttempted"] = True
        save_state(directory, state)
        result, actual = edit_body(gh, directory, bundle, state, actual, directory / "body.media.md", attach=True)
        complete = generated_media_body(actual["body"], directory, state)
        if not result.ok and not complete:
            fail("upload_uncertain", "Attachment outcome is uncertain; no fallback or alternate upload was attempted", pr=actual["url"])
        if not complete:
            fail("upload_incomplete", "The selected upload did not produce the prepared body; inspect the saved PR before continuing", pr=actual["url"])
        saved = read_json(directory / "publication.json")
        state.update({key: saved[key] for key in ("mediaBindings", "resolvedBodyHash")})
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


def check_owned_body(pr, bundle, state):
    recorded = state.get("pr")
    if (not owned(pr, bundle) or pr["state"] != "open" or recorded and
            (pr["number"] != recorded["number"] or pr["url"].casefold() != recorded["url"].casefold())):
        fail("ownership_changed", "PR marker, target, or open status changed; no further writes authorized", pr=pr["url"])
    expected_hash = state.get("lastBodyHash") or state.get("mediaObservedBodyHash")
    if (state.get("pr") or expected_hash) and digest(pr["body"]) != expected_hash:
        fail("body_changed", "PR body changed outside this publication; no further writes authorized", pr=pr["url"])


def publication_freshness(gh, scan, bundle, state, number):
    fresh, current = freshness(gh, scan, number)
    actual = next((item for item in current["openPrs"] if item["number"] == number), None)
    if actual is None:
        fail("ownership_changed", "Owned PR is no longer open; no further writes authorized")
    check_owned_body(actual, bundle, state)
    return fresh, actual


def event(directory, state, stage, **values):
    state.update(values)
    state["stage"] = stage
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


def rejected_response(detail):
    return re.match(r"(?i)^(?:(?:gh:|pull request (?:create|update|edit|ready) failed:)\s*)?"
                    r"HTTP(?:/\d(?:\.\d)?)?\s+(?:401|403|422)\b", detail) is not None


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
    outcome = {"stage": stage, "disposition": "unknown", "exitCode": None, "diagnostic": ""}
    _, scan, _ = load_bundle(directory)
    if verified_writer is None:
        verified_writer = gh.verify_writer(scan["target"], "attach" if fields.get("attachments") and operation == "body" else operation)
    outcome.update(verified_writer or {})
    if "body_file" in fields:
        outcome["bodyHash"] = digest(Path(fields["body_file"]).read_text())
    if operation == "create" or stage == "refreshing":
        state["attempted"] = True
    event(directory, state, stage, lastMutation=outcome)
    try:
        def record_request(request):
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
            outcome["diagnostic"] = github_diagnostic("", result.detail)
            outcome["disposition"] = "rejected" if not fields.get("attachments") and (result.status_code in {401, 403, 422} or rejected_response(outcome["diagnostic"])) else "unknown"
        else:
            outcome["disposition"] = "succeeded"
    except Error as exc:
        outcome["diagnostic"] = github_diagnostic("", str(exc) + "\n" + exc.details.get("detail", ""))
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
        except Error:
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


def edit_body(gh, directory, bundle, state, pr, body_path, attach=False):
    check_owned_body(gh.pr(pr["number"]), bundle, state)
    fields = {"number": pr["number"], "body_file": body_path}
    if attach:
        fields["attachments"] = [item["file"] for item in read_json(directory / "media.json")]
    result = mutation(gh, "body", fields, directory, state, "attaching" if attach else "restoring_body")
    actual = gh.pr(pr["number"])
    if not owned(actual, bundle):
        fail("ownership_changed", "PR marker or target changed during publication; no further edits made")
    state["lastBodyHash"] = digest(actual["body"])
    save_state(directory, state)
    return result, actual


def stale_draft(gh, directory, bundle, state, pr):
    check_owned_body(gh.pr(pr["number"]), bundle, state)
    if not pr["draft"]:
        result = mutation(gh, "draft", {"number": pr["number"]}, directory, state, "returning_to_draft")
        pr = gh.pr(pr["number"])
        if not result.ok or not pr["draft"]:
            fail("draft_restore_failed", "Overlap review changed, but draft status could not be verified", pr=pr["url"])
    warning = "> Overlap review needs refresh. Branches or open PRs changed during publication. Keep this PR in draft.\n\n"
    fallback = (directory / "body.fallback.md").read_text()
    path = directory / "body.refresh.md"
    write_file(path, warning + fallback)
    result, actual = edit_body(gh, directory, bundle, state, pr, path)
    state["status"] = "review_stale"
    state["pr"] = {"number": actual["number"], "url": actual["url"]}
    save_state(directory, state)
    return {"status": "review_stale", "pr": actual["url"], "draft": actual["draft"],
            "warningSaved": result.ok and actual["body"] == warning + fallback,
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
        verify_repository(gh, scan)
        body_path = publication_body(directory, state)
        pr = reconcile(gh, bundle, state) if state["attempted"] else None
        rejected_create = (state.get("lastMutation", {}).get("stage") == "creating" and
                           state["lastMutation"]["disposition"] == "rejected")
        if state["attempted"] and pr is None and not rejected_create:
            fail("uncertain_creation", "A previous create may have succeeded; no matching open PR was found. Do not retry creation blindly")
        if pr and pr["state"] != "open":
            fail("pr_closed", "The recorded PR is closed; no changes made", pr=pr["url"])
        if pr and state.get("lastBodyHash") and digest(pr["body"]) != state["lastBodyHash"]:
            if state.get("stage") == "attaching" and generated_media_body(pr["body"], directory, state):
                state["lastBodyHash"] = digest(pr["body"])
                state["mediaDone"] = True
                state["mediaResult"] = "attached_recovered"
                save_state(directory, state)
            elif state.get("stage") == "restoring_body" and pr["body"] == body_path.read_text():
                state["lastBodyHash"] = digest(pr["body"])
                save_state(directory, state)
            else:
                fail("body_changed", "PR body changed outside this publication; no changes made", pr=pr["url"])
        if pr and not state.get("lastBodyHash"):
            if pr["body"] != body_path.read_text():
                complete = state.get("mediaAttempted") and generated_media_body(pr["body"], directory, state)
                if not complete and state.get("mediaObservedBodyHash") != digest(pr["body"]):
                    fail("body_changed", "Recovered PR body differs from the prepared body; inspect it before further edits", pr=pr["url"])
                if complete:
                    state.update(mediaDone=True, mediaResult="attached_recovered")
            state.update(pr={"number": pr["number"], "url": pr["url"]}, lastBodyHash=digest(pr["body"]))
            save_state(directory, state)
        fresh, current = freshness(gh, scan, pr["number"] if pr else None)
        if pr:
            actual = next((item for item in current["openPrs"] if item["number"] == pr["number"]), None)
            if actual is None:
                fail("ownership_changed", "Owned PR is no longer open; no further writes authorized")
            check_owned_body(actual, bundle, state)
            pr = actual
        if not fresh:
            return {"status": "review_stale", "pr": pr["url"] if pr else None,
                    "message": "Target SHAs or open PR metadata changed; rescan and review before publication"}
        media = read_json(directory / "media.json")
        if pr and media:
            if media_method in {"host", "existing"} and not state.get("mediaDone"):
                gh.verify_writer(scan["target"], "body")
            prepare_media(directory, bundle, state, media_method, media_bindings, media_hosts, bridge, actual_body=pr["body"], gh=gh)
            body_path = publication_body(directory, state)
            fresh, pr = publication_freshness(gh, scan, bundle, state, pr["number"])
            if not fresh:
                return {"status": "review_stale", "pr": pr["url"],
                        "message": "Review evidence changed while resolving media; rescan before publication"}
            if state.get("resolvedBodyHash") and pr["body"] != body_path.read_text():
                if not pr["draft"]:
                    fail("readiness_changed", "Resolve media changes through an authorized refresh of this ready PR")
                _, pr = edit_body(gh, directory, bundle, state, pr, body_path)
                if pr["body"] != body_path.read_text():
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
                fresh, current = freshness(gh, scan)
                if not fresh:
                    return {"status": "review_stale", "pr": None,
                            "message": "Review evidence changed while resolving media; rescan before publication"}
                if any(same_head(item, scan) for item in current["openPrs"]):
                    fail("existing_pr", "A same-head PR appeared while resolving media; no creation authorized")
            fields = {"base": bundle["base"], "head": bundle["head"], "title": bundle["title"], "body_file": body_path}
            if media and not state.get("mediaDone") and media_method in {"auto", "cli"} and gh.supports("create_attachments"):
                if state.get("mediaAttempted"):
                    fail("upload_uncertain", "Reconcile the previous attachment attempt before creating or uploading again")
                fields.update(body_file=directory / "body.media.md", attachments=[item["file"] for item in media])
                state["mediaAttempted"] = True
                save_state(directory, state)
            result = mutation(gh, "create", fields, directory, state, "creating")
            pr = created_pr(gh, bundle, state, result)
            if pr is None:
                event(directory, state, "creation_uncertain", status="uncertain_creation")
                fail("uncertain_creation", "Creation could not be reconciled. The attempt is saved; retries will only recover, never create again")
            expected_hash = None if fields.get("attachments") else digest(body_path.read_text())
            event(directory, state, "created", pr={"number": pr["number"], "url": pr["url"]}, lastBodyHash=expected_hash)
            if fields.get("attachments"):
                if generated_media_body(pr["body"], directory, state):
                    state.update(mediaDone=True, mediaResult="attached", lastBodyHash=digest(pr["body"]))
                    save_state(directory, state)
                else:
                    fail("upload_incomplete", "The draft exists, but its attachment delivery is incomplete or uncertain; reconcile saved URLs before retrying", pr=pr["url"])
            elif pr["body"] != body_path.read_text():
                fail("body_changed", "Created PR body differs from the prepared body; inspect it before further writes", pr=pr["url"])
        if state.get("status") in {"ready", "draft"}:
            return {"status": "draft" if pr["draft"] else "ready", "pr": pr["url"], "draft": pr["draft"], "reused": True,
                    "media": state.get("mediaResult", "none"), "limitations": media_limits(state)}
        if not pr["draft"]:
            # An interrupted ready operation is safe to reconcile, but do not modify an externally readied PR.
            if state.get("stage") == "marking_ready" and can_promote(bundle):
                event(directory, state, "complete", status="ready")
                return {"status": "ready", "pr": pr["url"], "draft": False, "reused": True}
            fail("readiness_changed", "PR was marked ready outside this publication; no changes made", pr=pr["url"])
        pr = publish_media(gh, directory, bundle, state, pr, media_method)
        fresh, pr = publication_freshness(gh, scan, bundle, state, pr["number"])
        if not fresh:
            return stale_draft(gh, directory, bundle, state, pr)
        if can_promote(bundle) and gh.supports("ready"):
            result = mutation(gh, "ready", {"number": pr["number"]}, directory, state, "marking_ready")
            pr = gh.pr(pr["number"])
            check_owned_body(pr, bundle, state)
            fresh, pr = publication_freshness(gh, scan, bundle, state, pr["number"])
            if not fresh:
                return stale_draft(gh, directory, bundle, state, pr)
            if pr["draft"]:
                fail("ready_failed", "PR exists with its body, but ready status could not be verified", pr=pr["url"])
        event(directory, state, "complete", status="draft" if pr["draft"] else "ready", lastBodyHash=digest(pr["body"]))
        return {"status": state["status"], "pr": pr["url"], "draft": pr["draft"],
                "media": state.get("mediaResult", "none"),
                "limitations": media_limits(state) + ([] if gh.supports("ready") else ["Selected route cannot change readiness; PR remains draft"])}


def observe_refresh(gh, directory, bundle, scan, state, old_bundle, old_state, number):
    fresh, current = freshness(gh, scan, number)
    actual = next((item for item in current["openPrs"] if item["number"] == number), None)
    if actual is None:
        fail("ownership_changed", "Owned PR is no longer open; no further writes authorized")
    if owned(actual, bundle):
        selected_body = publication_body(directory, state).read_text()
        recorded = state.get("pr") and state.get("lastBodyHash") == digest(actual["body"])
        recovered_media = state.get("stage") == "attaching" and generated_media_body(actual["body"], directory, state)
        if actual["body"] != selected_body and not recorded and not recovered_media:
            fail("body_changed", "PR body differs from the prepared or last published body; no further writes authorized", pr=actual["url"])
        if recovered_media:
            state.update(mediaDone=True, mediaResult="attached_recovered")
        return fresh, actual, "current"
    check_owned_body(actual, old_bundle, old_state)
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
                "steps": ["Confirm the pinned PR has the previous or exact prepared body",
                          "Check branch SHAs and all other open PRs against the new scan",
                          "Return the PR to draft when required, then replace the body and attach media without promoting it"]}
    gh = gh or GitHub(bundle["repo"], bundle["host"])
    with publication_locks(previous, directory):
        bundle, scan, state = load_bundle(directory)
        verify_repository(gh, scan)
        old_bundle, _, old_state = load_bundle(previous)
        require_settled_readiness(state)
        require_settled_readiness(old_state)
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
        state["previous"] = relationship
        save_state(directory, state)
        reused = state.get("status") in {"ready", "draft"}
        fresh, actual, observed = observe_refresh(gh, directory, bundle, scan, state, old_bundle, old_state, number)
        if not fresh:
            return {"status": "review_stale", "pr": actual["url"],
                    "message": "Target SHAs or other open PRs changed since the new scan; rescan before refreshing"}
        if reused and observed == "current":
            return {"status": "draft" if actual["draft"] else "ready", "pr": actual["url"], "draft": actual["draft"],
                    "media": state.get("mediaResult", "none"), "reused": True, "limitations": media_limits(state)}
        if bundle["retainDraft"] and not actual["draft"] and not gh.supports("draft"):
            fail("unsupported_capability", "This refresh needs a draft transition; select an allowed capable route before writing")
        if observed == "current":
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
                             state if observed == "current" else old_state)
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
            check_owned_body(actual, bundle, state)
        elif actual["body"] != body_path.read_text():
            _, actual = edit_body(gh, directory, bundle, state, actual, body_path)
        if actual["body"] != body_path.read_text():
            fail("refresh_failed", "The selected refresh body could not be verified", pr=actual["url"])
        event(directory, state, "refreshed", attempted=True,
              pr={"number": number, "url": actual["url"]}, lastBodyHash=digest(actual["body"]))
        if old_state.get("supersededBy") != str(directory):
            event(previous, old_state, "superseded", status="superseded", supersededBy=str(directory))
        actual = publish_media(gh, directory, bundle, state, actual, media_method)
        fresh, actual = publication_freshness(gh, scan, bundle, state, number)
        if not fresh:
            return stale_draft(gh, directory, bundle, state, actual)
        if bundle["retainDraft"] and not actual["draft"]:
            mutation(gh, "draft", {"number": number}, directory, state, "returning_to_draft")
            actual = gh.pr(number)
            check_owned_body(actual, bundle, state)
            if not actual["draft"]:
                fail("draft_restore_failed", "The refreshed review requires draft, but draft status could not be verified", pr=actual["url"])
        status = "draft" if actual["draft"] else "ready"
        event(directory, state, "complete", status=status)
        return {"status": status, "pr": actual["url"], "draft": actual["draft"],
                "media": state.get("mediaResult", "none"), "reused": reused, "limitations": media_limits(state)}


def observe_readiness(gh, scan, bundle, state, desired):
    number = state["pr"]["number"]
    if desired == "ready":
        fresh, listed = publication_freshness(gh, scan, bundle, state, number)
        fresh = fresh and all(listed[role]["sha"] == scan["target"][role]["sha"] for role in ("base", "head"))
    else:
        fresh = gh.target(scan["base"], scan["head"])["head"] == scan["target"]["head"]
    actual = gh.pr(number)
    check_owned_body(actual, bundle, state)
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
        body = publication_body(directory, state).read_text()
        if (not re.fullmatch(r"<!-- bstack-pr:[0-9a-f]{32} -->", bundle["marker"])
                or bundle["marker"] not in body or digest(body) != state["lastBodyHash"]):
            fail("body_changed", "Publication does not match the prepared body and marker")
        if not write:
            return {"status": "plan", "bundle": str(directory), "pr": recorded["url"], "desired": desired,
                    "lastVerified": state["status"], "assessment": bundle["assessment"]}
        gh = gh or GitHub(bundle["repo"], bundle["host"])
        if (gh.host, gh.repo) != (bundle["host"], bundle["repo"]):
            fail("target_changed", "The selected repository differs from this publication")
        verify_repository(gh, scan)

        actual = gh.pr(number)
        check_owned_body(actual, bundle, state)
        draft = desired == "draft"
        writer = None
        if actual["draft"] != draft and stage != "readiness_rollback":
            if not gh.supports(desired) or desired == "ready" and not gh.supports("draft"):
                fail("unsupported_capability", "Select a supported readiness route, including draft recovery for promotion")
            writer = gh.verify_writer(scan["target"], desired) or {}
        actual, fresh = observe_readiness(gh, scan, bundle, state, desired)
        change = fresh and writer is not None and actual["draft"] != draft
        if change:
            mutation(gh, desired, {"number": number}, directory, state, "readiness_" + desired, verified_writer=writer)
            actual, fresh = observe_readiness(gh, scan, bundle, state, desired)
        if not fresh or stage == "readiness_rollback":
            attempt = state.get("lastMutation", {})
            pending = (state["stage"] == "readiness_rollback" or
                       state["stage"] == "readiness_ready" and attempt.get("requestDigest") and attempt["disposition"] != "rejected")
            if pending and not actual["draft"]:
                mutation(gh, "draft", {"number": number}, directory, state, "readiness_rollback")
                actual = gh.pr(number)
                check_owned_body(actual, bundle, state)
                if not actual["draft"]:
                    fail("draft_restore_failed", "Overlap review changed and draft status could not be verified", pr=actual["url"])
            if state["stage"] in READINESS_STAGES and actual["draft"]:
                event(directory, state, "complete", status="draft")
            return {"status": "review_stale", "pr": actual["url"], "draft": actual["draft"],
                    "message": "Rescan and refresh this PR before changing readiness"}
        if actual["draft"] != draft:
            fail("readiness_failed", "The requested readiness change could not be verified", pr=actual["url"])
        if state["stage"] != "complete" or state["status"] != desired:
            event(directory, state, "complete", status=desired)
        return {"status": desired, "pr": actual["url"], "draft": actual["draft"], "reused": not change,
                "limitations": media_limits(state)}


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
            add_arguments(command, defaults=True)
            command.add_argument("--mcp-profile", choices=("github", "codex"), default="github")
            command.add_argument("--mcp-server", default="github")
            command.add_argument("--project", type=Path, default=default_project())
            command.add_argument("--bridge-timeout", type=int, default=180)
            command.add_argument("--bridge-mode", choices=("stdio", "file"), default="stdio")
        for command in (publish, refresh):
            command.add_argument("--media-method", choices=("auto", "cli", "existing", "host", "fallback"), default="auto")
            command.add_argument("--media-bindings", type=Path)
            command.add_argument("--media-host", action="append", default=[])
        args = parser.parse_args(argv)
        gh = None
        if args.command in {"scan", "publish", "refresh", "readiness", "capabilities"}:
            if not 1 <= args.bridge_timeout <= 1800:
                fail("validation", "Bridge timeout must be between 1 and 1800 seconds")
            active = args.command in {"scan", "capabilities"} or args.write
            require_mcp = mcp_writes_required(args.project)
            connection = apply_write_policy(settings_overrides({}, vars(args)), require_mcp)
            routes = Routes.from_settings(connection)
            operations = {"refs", "inventory", "metadata", "compare", "files"} if args.command == "scan" else READS | WRITES
            if active and (args.command != "capabilities" or args.probe) and (routes.needs_bridge(operations) or getattr(args, "media_method", None) == "host"):
                bridge = HostBridge(args.project, args.bridge_timeout, mode=args.bridge_mode)
            target = {"repo": args.repo, "host": args.host} if args.command in {"scan", "capabilities"} else read_json(args.bundle / "bundle.json")
            if active:
                gh = GitHub(target["repo"], target["host"], args.transport, None,
                            args.mcp_profile, args.mcp_server, bridge, connection.get("routes"), connection.get("exclude_methods", ()))
        if args.command == "capabilities":
            result = gh.capabilities(args.probe, require_mcp=require_mcp)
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
                                    args.length_exception, args.author_model, args.host_context)
        elif args.command == "refresh":
            result = refresh_bundle(args.bundle, args.previous, args.write, gh, args.media_method, args.media_bindings, args.media_host, bridge)
        elif args.command == "readiness":
            result = readiness(args.bundle, args.desired, args.write, gh)
        else:
            result = publish_bundle(args.bundle, args.write, gh, args.media_method, args.media_bindings, args.media_host, bridge)
        if args.command in ("scan", "prepare", "publish", "refresh", "readiness"):
            result.setdefault("timingsMs", {})["total"] = elapsed(started)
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
