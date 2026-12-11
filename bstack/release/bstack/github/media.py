import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit


class MediaError(ValueError):
    pass


def validate_binding(asset, bundle, item, approved_hosts=()):
    expected = bundle["files"][asset["file"]]
    if item.get("id") != asset["id"] or item.get("sha256") != expected:
        raise MediaError("Asset binding does not match the prepared ID and file hash")
    url = item.get("url", "")
    parsed = urlsplit(url)
    hosts = {bundle["host"], *approved_hosts}
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password
            or parsed.port not in {None, 443} or parsed.hostname not in hosts
            or any(char.isspace() or char in "()<>\\" for char in url)):
        raise MediaError("Asset URL must use HTTPS on the selected GitHub host or an explicitly approved media host")
    verification = item.get("verification")
    if verification == "readback":
        file = Path(item.get("readback_file", ""))
        if (not file.is_file() or file.is_symlink() or file.stat().st_size > 50 * 1024 * 1024
                or hashlib.sha256(file.read_bytes()).hexdigest() != expected):
            raise MediaError("Uploaded asset readback does not match the prepared bytes")
    elif verification != "host-receipt" or not isinstance(item.get("receipt"), str) or not item["receipt"].strip():
        raise MediaError("Asset binding needs matching readback bytes or an explicit host receipt")
    binding = {key: item[key] for key in ("id", "sha256", "url", "verification")}
    binding["receipt"] = str(item.get("receipt", "readback bytes matched"))[:500]
    return binding


def resolve(directory, bundle, records, approved_hosts=()):
    media = json.loads((directory / "media.json").read_text())
    if not isinstance(records, list) or len(records) != len(media):
        raise MediaError("Provide exactly one URL binding for every prepared asset")
    by_id = {item.get("id"): item for item in records if isinstance(item, dict)}
    if len(by_id) != len(records) or set(by_id) != {item["id"] for item in media}:
        raise MediaError("Asset binding IDs must match the prepared assets exactly")
    body = (directory / "body.media.md").read_text()
    bindings = []
    for asset in media:
        binding = validate_binding(asset, bundle, by_id[asset["id"]], approved_hosts)
        bindings.append(binding)
        local = "](" + asset["file"] + ")"
        if body.count(local) != 1:
            raise MediaError("Prepared body does not contain one reference to this asset")
        body = body.replace(local, "](" + binding["url"] + ")")
    return body, bindings
