import base64
from copy import copy
import hashlib
from html import escape
import json
from pathlib import Path
from urllib.parse import quote

from accounts import valid_login
from cli_output import command_failure, diagnostic_text
from forge import CLITransport, MAX_BYTES, MCPTransport, RESTTransport, TransportError, WriteResult, write_failure


def _sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def _image_type(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR") and data.endswith(b"IEND\xaeB\x60\x82"):
        return "png"
    if data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9"):
        return "jpeg"
    if data.startswith(b"RIFF") and data[8:16] in (b"WEBPVP8 ", b"WEBPVP8L", b"WEBPVP8X"):
        return "webp"
    raise TransportError("unsupported_capability", "Embedded evidence requires PNG, JPEG or WebP images")


def _visual_report(directory, bundle):
    def prepared(name):
        path = directory / name
        if (name not in bundle["files"] or not path.resolve().is_relative_to(directory)
                or path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_BYTES):
            raise TransportError("invalid_media", "Expected a prepared bundle file within the size limit")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != bundle["files"][name]:
            raise TransportError("invalid_media", "Prepared media changed before artifact delivery")
        return data

    media = json.loads(prepared("media.json"))
    if not media:
        raise TransportError("invalid_media", "Visual evidence requires at least one image")
    title = escape(bundle["title"])
    parts = ['<!doctype html><html lang="en"><meta charset="utf-8">',
             f'<title>{title}</title><body><h1>{title}</h1>']
    size = 0
    for asset in media:
        image = prepared(asset["file"])
        kind = _image_type(image)
        size += 4 * ((len(image) + 2) // 3)
        if size > MAX_BYTES:
            raise TransportError("unsupported_capability", "Embedded images exceed the readback size limit")
        encoded = base64.b64encode(image).decode("ascii")
        alt = escape(asset["alt"])
        parts.append(f'<figure><img style="max-width:100%" alt="{alt}" src="data:image/{kind};base64,{encoded}">'
                     f'<figcaption>{alt}</figcaption></figure>')
    return "".join(parts) + "</body></html>"


def report(directory, bundle, head, *, markdown=None):
    kind = "embedded_html" if markdown is None else "generic"
    body = _visual_report(Path(directory).resolve(), bundle) if markdown is None else markdown
    if not isinstance(body, str) or not body.strip():
        raise TransportError("invalid_artifact", "The artifact body cannot be empty")
    if len(body.encode()) > MAX_BYTES:
        raise TransportError("unsupported_capability", "Artifact exceeds the readback size limit")
    name = "bstack-" + kind + "-" + _sha(bundle["marker"])[:24]
    return {"name": name, "type": kind, "body": body, "commit_oid": head}


def local_artifact_mode(local):
    def options(tool, field):
        schema = local.tools[tool].get("properties", {}).get(field, {})
        choices = schema.get("enum", [schema.get("const")])
        return choices if isinstance(choices, list) else []

    read, write = "pull_request_artifact_read", "pull_request_artifact_write"
    try:
        if not local.supports(read) or "list" not in options(read, "method"):
            return None
        methods = options(write, "method") if local.supports(write) else []
        if "publish" in methods and all(kind in options(write, "type") for kind in ("generic", "embedded_html")):
            return "publish"
        if "upsert" in methods:
            return "upsert"
        return "list"
    except (AttributeError, KeyError, ValueError):
        return None


def mcp_arguments(repo, number, report, mode):
    owner, name = repo.split("/")
    args = {"owner": owner, "repo": name, "method": mode, "pull_number": number,
            "name": report["name"], "body": report["body"], "commit_oid": report["commit_oid"]}
    if mode == "publish":
        args["type"] = report["type"]
    elif mode != "upsert" or report["type"] != "generic":
        raise TransportError("unsupported_capability", "The MCP binding cannot publish this artifact type")
    return args


def _login(actor):
    login = actor.get("login") if isinstance(actor, dict) else None
    return login if valid_login(login) else None


class ArtifactClient:
    def __init__(self, client, number, *, mcp_mode=None):
        self.client, self.mcp_mode, self.number = client, mcp_mode, number
        self.path = f"pulls/{number}/artifacts"

    @property
    def url(self):
        target = self.client.owner if isinstance(self.client, CLITransport) else self.client
        return f"https://{target.host}/{target.repo}/pull/{self.number}"

    def supports(self, kind):
        if kind not in ("generic", "embedded_html"):
            return False
        if isinstance(self.client, CLITransport):
            result = self.client.owner.run(["pr-artifact", "publish", "--help"])
            return result.returncode == 0 and all(flag in result.stdout for flag in ("--body-file", "--commit", "--type", "--name"))
        if isinstance(self.client, MCPTransport):
            return self.client.profile == "github" and (self.mcp_mode == "publish" or
                                                         self.mcp_mode == "upsert" and kind == "generic")
        return isinstance(self.client, RESTTransport)

    def _pages(self, commit):
        client = self.client
        if isinstance(client, CLITransport):
            result = client.owner.run(["pr-artifact", "list", self.url, "--commit", commit, "--json",
                                       "number,name,type,commitOid,creator,updatedByActor,body"])
            if result.returncode:
                raise TransportError("github_read_failed", command_failure(result.stdout, result.stderr))
            yield json.loads(result.stdout)
        elif isinstance(client, RESTTransport):
            yield from client.read(f"{self.path}?commit_oid={quote(commit, safe='')}&per_page=100", pages=True)
        elif isinstance(client, MCPTransport) and client.profile == "github":
            size = 0
            for page in range(1, 1001):
                args = {"owner": client.owner, "repo": client.name, "pull_number": self.number,
                        "method": "list", "commit_oid": commit, "page": page, "perPage": 100}
                result = client.call("pull_request_artifact_read", args, operation="artifact_read", write=False)
                data = result.get("list") if isinstance(result, dict) else None
                if not isinstance(data, dict) or data.get("page", page) != page:
                    raise TransportError("github_read_failed", "Malformed MCP artifact page")
                size += len(json.dumps(data).encode())
                if size > MAX_BYTES:
                    raise TransportError("response_too_large", "Artifact listing exceeds the readback size limit")
                yield data.get("artifacts")
                if data.get("next_page") in (None, 0):
                    return
                if data["next_page"] != page + 1:
                    raise TransportError("github_read_failed", "Incomplete MCP artifact pagination")
            raise TransportError("response_too_large", "Artifact pagination did not finish")
        else:
            raise TransportError("unsupported_capability", "This method cannot list PR artifacts")

    def _records(self, commit):
        try:
            for page in self._pages(commit):
                if not isinstance(page, list):
                    raise TransportError("github_read_failed", "Expected a list of PR artifacts")
                for value in page:
                    if (not isinstance(value, dict) or type(value.get("number")) is not int or value["number"] < 1
                            or not isinstance(value.get("name"), str) or not value["name"].strip()
                            or not isinstance(value.get("body"), str)):
                        raise TransportError("github_read_failed", "Invalid PR artifact record")
                    yield value
        except ValueError as error:
            raise TransportError("github_read_failed", "Invalid JSON in PR artifact listing") from error

    def _summary(self, record):
        number = record["number"]
        return {"number": number, "url": f"{self.url}/artifacts/{number}", "name": record["name"],
                "type": record.get("type"), "actor": _login(record.get("creator")),
                "commit_oid": record.get("commit_oid", record.get("commitOid")), "sha256": _sha(record["body"])}

    def find(self, report, actor):
        match = None
        for record in self._records("all"):
            if record["name"] != report["name"]:
                continue
            info = self._summary(record)
            editor = record.get("updated_by_actor", record.get("updatedByActor"))
            if isinstance(self.client, MCPTransport) and self.mcp_mode == "upsert" and "type" not in record:
                info["type"] = "generic"
            key = base64.urlsafe_b64encode(report["name"].encode()).decode().rstrip("=")
            if (match or record.get("name_key", key) != key or not valid_login(actor)
                    or (info["actor"] or "").casefold() != actor.casefold()
                    or editor is not None and (_login(editor) or "").casefold() != actor.casefold()
                    or info["commit_oid"] != report["commit_oid"] or info["type"] != report["type"]
                    or record["body"] != report["body"]):
                raise TransportError("artifact_conflict", "Artifact ownership, version or contents do not match the prepared report")
            match = info
        return match

    def evidence(self, head):
        evidence = []
        for record in self._records(head):
            info = self._summary(record)
            if info["commit_oid"] != head:
                continue
            info["name"] = diagnostic_text(info["name"][:128])
            info["actor"] = (info["actor"] or "")[:128]
            editor = _login(record.get("updated_by_actor", record.get("updatedByActor")))
            if editor and editor != info["actor"]:
                info["editor"] = editor[:128]
            if info["type"] == "generic":
                info["text"] = diagnostic_text(record["body"][:2000])
                info["truncated"] = len(record["body"]) > 2000
            elif info["type"] != "embedded_html":
                info["type"] = "unknown"
            evidence.append(info)
            if len(evidence) == 10:
                break
        return evidence

    def publish(self, report, directory, before_write):
        client = self.client
        if not self.supports(report["type"]):
            raise TransportError("unsupported_capability", "This method cannot publish the requested PR artifact")
        if isinstance(client, CLITransport):
            args = ["pr-artifact", "publish", self.url, "--name", report["name"], "--type", report["type"],
                    "--commit", report["commit_oid"], "--body-file", "-"]
            before_write({"command": ["gh", *args], "host": client.owner.host, "body": report["body"]})
            result = client.owner.run(args, cwd=directory, data=report["body"])
            return WriteResult(result.returncode == 0, result.stdout, write_failure(result.stdout, result.stderr)
                               if result.returncode else "", result.returncode)
        if isinstance(client, MCPTransport):
            args = mcp_arguments(client.repo, self.number, report, self.mcp_mode)
            tool = "pull_request_artifact_write"
            before_write({"tool": client.prefix + tool, "arguments": args, "binding": client.binding})
            client.call(tool, args, operation="artifact", write=True, bundle=directory, body_file=directory / "artifact.json")
            return WriteResult(True)
        writer = copy(client)
        writer.before_write = before_write
        data = {key: report[key] for key in ("type", "body", "commit_oid")}
        status, raw = writer.request("PUT", f"{self.path}/{quote(report['name'], safe='')}", data)
        if status not in (200, 201):
            return WriteResult(False, detail=f"HTTP {status}: {write_failure(raw, '', status)}", status_code=status)
        return WriteResult(True, status_code=status)
