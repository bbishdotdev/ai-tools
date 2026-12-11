import hashlib
import json
import os
from pathlib import Path
import re
import stat
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from cli_output import command_failure


MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_RESPONSE_BYTES = 64 * 1024
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
               ".webp": "image/webp", ".svg": "image/svg+xml"}


class AttachmentError(ValueError):
    def __init__(self, code, message, disposition="rejected", status=None):
        super().__init__(command_failure("", message))
        self.code, self.disposition, self.status = code, disposition, status


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, stream, code, message, headers, url):
        return None


def prepared_image(directory, bundle, asset):
    directory = Path(directory).resolve()
    path = directory / asset["file"]
    if path.is_symlink() or not path.resolve().is_relative_to(directory):
        raise AttachmentError("invalid_media", "An attachment must be a regular file inside its prepared bundle")
    try:
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_IMAGE_BYTES:
            raise AttachmentError("invalid_media", "An image attachment must be a nonempty regular file of at most 10 MiB")
        content_type = IMAGE_TYPES.get(path.suffix.lower())
        if content_type is None:
            raise AttachmentError("invalid_media", "Native attachments support PNG, JPEG, GIF, WebP and SVG images")
        data = path.read_bytes()
    except OSError as error:
        raise AttachmentError("invalid_media", "The prepared attachment could not be read") from error
    if len(data) != info.st_size or hashlib.sha256(data).hexdigest() != bundle["files"].get(asset["file"]):
        raise AttachmentError("invalid_media", "Attachment bytes no longer match the prepared bundle")
    return path.name, content_type, data


class NativeUploader:
    def __init__(self, directory, bundle, assets):
        self.directory, self.bundle = Path(directory), bundle
        if bundle["host"] != "github.com":
            raise AttachmentError("unsupported_capability", "Native attachment upload currently supports github.com only")
        self.token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
        if not self.token:
            raise AttachmentError("credentials_unavailable", "Native upload needs GH_TOKEN or GITHUB_TOKEN; it does not read gh credentials")
        for asset in assets:
            prepared_image(directory, bundle, asset)
        self.opener = build_opener(NoRedirect())
        repo = bundle["repo"]
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
            raise AttachmentError("invalid_media", "Invalid attachment repository")
        value = self.request("GET", "https://api.github.com/repos/" + repo)
        if (not isinstance(value, dict) or type(value.get("id")) is not int or value["id"] < 1
                or str(value.get("full_name", "")).casefold() != repo.casefold()
                or str(value.get("html_url", "")).casefold() != ("https://github.com/" + repo).casefold()):
            raise AttachmentError("upload_target_mismatch", "The upload credential did not verify the selected repository")
        permissions = value.get("permissions")
        if isinstance(permissions, dict) and permissions.get("push") is False:
            raise AttachmentError("upload_rejected", "Native attachment upload requires write access to the repository")
        self.repository_id = value["id"]

    def request(self, method, url, data=None):
        headers = {"Authorization": "Bearer " + self.token, "Accept": "application/vnd.github+json",
                   "User-Agent": "bstack", "X-GitHub-Api-Version": "2022-11-28"}
        if data is not None:
            headers.update({"Content-Type": "application/octet-stream", "Content-Length": str(len(data))})
        request = Request(url, data=data, headers=headers, method=method)
        disposition = "unknown" if method == "POST" else "rejected"
        try:
            with self.opener.open(request, timeout=120) as response:
                status = response.status
                raw = response.read(MAX_RESPONSE_BYTES + 1)
        except HTTPError as error:
            try:
                raw = error.read(MAX_RESPONSE_BYTES).decode(errors="replace")
            except OSError:
                raw = "The error response could not be read"
            finally:
                error.close()
            if error.code in {400, 401, 403, 404, 405, 409, 410, 413, 415, 422, 429}:
                disposition = "rejected"
            code = "upload_rejected" if disposition == "rejected" else "upload_uncertain"
            raise AttachmentError(code, f"HTTP {error.code}: {raw}", disposition, error.code) from error
        except (URLError, OSError) as error:
            code = "upload_uncertain" if disposition == "unknown" else "upload_unavailable"
            raise AttachmentError(code, str(error), disposition) from error
        if not 200 <= status < 300 or len(raw) > MAX_RESPONSE_BYTES:
            raise AttachmentError("upload_uncertain", "The attachment service returned an invalid or oversized response", disposition, status)
        try:
            return json.loads(raw)
        except (ValueError, UnicodeError) as error:
            raise AttachmentError("upload_uncertain", "The attachment service returned no valid JSON receipt", disposition, status) from error

    def upload(self, asset):
        name, content_type, data = prepared_image(self.directory, self.bundle, asset)
        query = urlencode({"name": name, "content_type": content_type, "repository_id": self.repository_id})
        value = self.request("POST", "https://uploads.github.com/user-attachments/assets?" + query, data)
        url = value.get("url") if isinstance(value, dict) else None
        try:
            parsed = urlsplit(url) if isinstance(url, str) else None
            valid = (parsed is not None and parsed.scheme == "https" and parsed.netloc == "github.com"
                     and re.fullmatch(r"/user-attachments/assets/[A-Za-z0-9_-]+", parsed.path)
                     and not parsed.query and not parsed.fragment)
        except ValueError:
            valid = False
        if not valid:
            raise AttachmentError("upload_uncertain", "The attachment service returned no valid native asset URL", "unknown")
        return {"id": asset["id"], "sha256": hashlib.sha256(data).hexdigest(), "url": url,
                "verification": "host-receipt", "receipt": "Native GitHub upload returned this asset URL; remote image bytes were not independently read back"}
