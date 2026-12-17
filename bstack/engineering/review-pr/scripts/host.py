import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import signal
import subprocess
import sys
import tempfile
from urllib.parse import urlparse

from contracts import ReviewError, canonical, digest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared"))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared/github"))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "github"))
from cli_output import command_failure, diagnostic_text
from forge import write_failure
from git_evidence import OBJECT_ID, fetch_command, git_command, git_environment, local_objects, merge_base

MAX_BYTES = 50 * 1024 * 1024


class CommandFailure(ReviewError):
    def __init__(self, executable, exit_code, detail):
        self.exit_code = exit_code
        self.detail = detail
        super().__init__(f"Command failed ({executable}, exit {exit_code}): {detail}")


def command(args, cwd=None, data=None, timeout=120, env=None, capture=None, inherit_env=True):
    timed_out = False
    try:
        process = subprocess.Popen(args, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   start_new_session=True, env={**(os.environ if inherit_env else {}), **(env or {})})
        try:
            output, error = process.communicate(data.encode() if isinstance(data, str) else data, timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            output, error = process.communicate()
            timed_out = True
    except FileNotFoundError:
        raise ReviewError(f"Required executable not found: {args[0]}")
    oversized = len(output) > MAX_BYTES or len(error) > MAX_BYTES
    if capture is not None:
        for suffix, value in ((".raw", output), (".stderr", error)):
            path = Path(capture).with_suffix(suffix)
            path.write_text(diagnostic_text(value[:MAX_BYTES]))
            path.chmod(0o600)
        write_json(Path(capture).with_suffix(".process.json"), {"exit_code": process.returncode, "timed_out": timed_out, "output_truncated": oversized})
    if timed_out:
        raise ReviewError(f"Command timed out after {timeout}s: {args[0]}")
    if oversized:
        raise ReviewError(f"Command output exceeds {MAX_BYTES} bytes: {args[0]}")
    if process.returncode:
        detail = (write_failure(output.decode(errors="replace"), error.decode(errors="replace"))
                  if args[0] == "gh" and "--method" in args else command_failure(output, error))
        raise CommandFailure(args[0], process.returncode, detail)
    return output


def write_json(path, value):
    path = Path(path)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    temporary.chmod(0o600)
    os.replace(temporary, path)


def read_json(path):
    try:
        if Path(path).stat().st_size > MAX_BYTES:
            raise ReviewError(f"JSON file too large: {path}")
        return json.loads(Path(path).read_text())
    except (ValueError, OSError) as exc:
        raise ReviewError(f"Cannot read JSON {path}: {exc}")


def parse_pr(url):
    parts = urlparse(url)
    match = re.fullmatch(r"/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/([1-9][0-9]*)/?", parts.path)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.port or parts.query or parts.fragment or not match:
        raise ReviewError("Use an HTTPS GitHub pull request URL")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*", parts.hostname):
        raise ReviewError("Invalid GitHub hostname")
    return {"host": parts.hostname, "repo": match[1], "number": int(match[2])}


def git(repo, *args):
    return command(git_command(repo, *args), env=git_environment(), inherit_env=False)


def fetch_snapshot(directory, state, prior_head=None, source=None):
    repository = directory / "objects"
    repository.mkdir()
    target, pr = state["target"], state["pr"]
    source = source or {"kind": "cli", "repository": None}
    kind = source["kind"]
    remote = source.get("repository") or f"https://{target['host']}/{target['repo']}.git"
    base, head = pr["base"]["sha"], pr["head"]["sha"]
    if not all(OBJECT_ID.fullmatch(sha) for sha in (base, head)):
        raise ReviewError("Expected full Git commit IDs")
    git(repository, "init", "--bare", "--quiet", "--template=", "--object-format=" + ("sha256" if len(base) == 64 else "sha1"))

    def acquire(refs):
        return command(fetch_command(repository, kind, remote, refs),
                       env=git_environment(native=kind == "git"), inherit_env=False)

    try:
        if kind == "local":
            local_objects(repository, remote)
        else:
            acquire([base, f"refs/pull/{target['number']}/head:refs/bstack/head"])
            git(repository, "merge-base", "--is-ancestor", head, "refs/bstack/head")
        for commit in (head, base):
            if git(repository, "cat-file", "-t", commit).strip() != b"commit":
                raise ReviewError("Expected a commit object")
        merge_base(repository, base, head, git)
    except (ReviewError, ValueError, OSError, subprocess.SubprocessError) as exc:
        raise ReviewError(f"The selected {kind} source lacks the complete pinned base/head history. Fetch those revisions through an allowed Git connection and retry: {exc}") from exc
    if prior_head and OBJECT_ID.fullmatch(prior_head):
        try:
            git(repository, "cat-file", "-e", prior_head + "^{commit}")
        except ReviewError:
            if kind == "local":
                return repository, None
            try:
                acquire([prior_head])
            except ReviewError:
                prior_head = None
    else:
        prior_head = None
    return repository, prior_head


def snapshot_blobs(repository, blobs):
    if not blobs:
        return
    expected = sum(len(f"{sha} blob {size}\n".encode()) + size + 1 for _, _, sha, size in blobs)
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
        try:
            process = subprocess.Popen(git_command(repository, "cat-file", "--batch"), stdin=subprocess.PIPE,
                                       stdout=output, stderr=errors, start_new_session=True, env=git_environment())
        except FileNotFoundError:
            raise ReviewError("Required executable not found: git")
        try:
            process.communicate("".join(sha + "\n" for _, _, sha, _ in blobs).encode(), timeout=120)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate()
            raise ReviewError("Command timed out after 120s: git")
        except BaseException:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGKILL)
            process.communicate()
            raise
        if errors.tell() > MAX_BYTES:
            raise ReviewError(f"Command output exceeds {MAX_BYTES} bytes: git")
        errors.seek(0)
        if process.returncode:
            raise CommandFailure("git", process.returncode, command_failure(b"", errors.read(MAX_BYTES)))
        if output.tell() != expected:
            raise ReviewError("Git returned an incomplete or oversized snapshot batch")
        output.seek(0)
        for name, mode, sha, size in blobs:
            header = f"{sha} blob {size}\n".encode()
            if output.read(len(header)) != header:
                raise ReviewError("Git returned an unexpected snapshot object")
            data = output.read(size)
            if len(data) != size or output.read(1) != b"\n":
                raise ReviewError("Git returned an incomplete snapshot object")
            yield name, mode, sha, data


def materialize(repository, commit, destination):
    destination.mkdir(parents=True)
    entries = git(repository, "ls-tree", "-rlz", "--full-tree", commit).split(b"\0")
    index, limits, blobs, total = {}, [], [], 0
    for entry in entries:
        if not entry:
            continue
        header, raw_path = entry.split(b"\t", 1)
        mode, kind, sha, size = header.decode().split()
        try:
            name = raw_path.decode("utf-8")
        except UnicodeError:
            raise ReviewError("Snapshot has a non-UTF-8 filename")
        path = PurePosixPath(name)
        if path.is_absolute() or ".." in path.parts or ".git" in path.parts:
            raise ReviewError("Unsafe path in Git snapshot")
        if kind != "blob" or mode == "120000":
            index[name] = {"mode": mode, "sha": sha, "lines": None}
            continue
        if not size.isdecimal():
            raise ReviewError("Cannot read snapshot blob size")
        size = int(size)
        if size > MAX_BYTES:
            raise ReviewError(f"Command output exceeds {MAX_BYTES} bytes: git")
        total += size
        if total > 250 * 1024 * 1024:
            raise ReviewError("Snapshot exceeds 250 MiB; narrow the review before running")
        blobs.append((name, mode, sha, size))
    for name, mode, sha, data in snapshot_blobs(repository, blobs):
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        target.chmod(0o400)
        try:
            lines = len(data.decode("utf-8").splitlines()) if b"\x00" not in data else None
        except UnicodeError:
            lines = None
        index[name] = {"mode": mode, "sha": sha, "lines": lines}
    return index, limits


def diff_digest(repository, merge_base, head):
    changes = git(repository, "diff", "--raw", "-z", "--no-abbrev", "--no-renames", "--no-ext-diff",
                  "--no-textconv", "--ignore-submodules=none", merge_base, head)
    return hashlib.sha256(changes).hexdigest()


class ReviewDiff:
    def __init__(self, snapshot, fingerprint, source, excluded=()):
        self.target = snapshot["target"]
        self.fingerprint = fingerprint
        self.source = source or {"kind": "cli"}
        self.excluded = excluded
        self.comparisons = {(snapshot["pr"]["base"]["sha"], snapshot["pr"]["head"]["sha"]): True}

    def matches(self, pr):
        base, head = pr["base"]["sha"], pr["head"]["sha"]
        if (base, head) in self.comparisons:
            return self.comparisons[base, head]
        if not self.fingerprint:
            return False
        if self.source["kind"] == "cli" and "cli" in self.excluded:
            raise ReviewError("Cannot compare the changed revision with the excluded CLI source. Select a permitted source in a new run.")
        with tempfile.TemporaryDirectory(prefix="bstack-review-diff-") as temporary:
            repository, _ = fetch_snapshot(Path(temporary), {"target": self.target, "pr": pr}, source=self.source)
            merge_base = git(repository, "merge-base", base, head).decode().strip()
            self.comparisons[base, head] = diff_digest(repository, merge_base, head) == self.fingerprint
        return self.comparisons[base, head]


def require_open(pr):
    if pr["state"] != "open" or pr.get("merged") or pr.get("mergeable") is False or pr.get("mergeable_state") == "dirty":
        raise ReviewError("The PR is closed or has merge conflicts; reassess before continuing")


def diff(repository, base, head):
    return git(repository, "diff", "--no-ext-diff", "--no-textconv", "--find-renames", base, head).decode("utf-8", errors="replace")


def changed_paths(repository, base, head):
    return [name.decode("utf-8") for name in git(repository, "diff", "--no-ext-diff", "--no-renames", "--name-only", "-z", base, head).split(b"\0") if name]


def is_ancestor(repository, base, head):
    try:
        git(repository, "merge-base", "--is-ancestor", base, head)
        return True
    except ReviewError:
        return False
