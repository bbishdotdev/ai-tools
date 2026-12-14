import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

MAX_BYTES = 50 * 1024 * 1024
OBJECT_ID = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
STATUS = {"A": "added", "D": "removed", "M": "modified", "R": "renamed", "T": "changed"}
CACHE_VERSION = 1
GIT_ERRORS = (OSError, ValueError, subprocess.SubprocessError)


def git_environment(native=False):
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_") or key.startswith("GIT_TRACE")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1", LC_ALL="C")
    if native:
        for key in ("GIT_ASKPASS", "GIT_SSH", "GIT_SSH_COMMAND", "GIT_SSL_CAINFO", "GIT_SSL_CAPATH"):
            if key in os.environ:
                env[key] = os.environ[key]
    else:
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_ATTR_NOSYSTEM="1")
    return env


def git_command(repo, *args):
    return ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.attributesFile=/dev/null", "-C", str(repo), *args]


def fetch_command(repository, kind, remote, refs, *options):
    credentials = ("-c", "credential.helper=!gh auth git-credential") if kind == "cli" else ()
    return git_command(repository, *credentials, *options, "fetch", "--quiet", "--no-tags", "--no-auto-maintenance",
                       "--no-recurse-submodules", "--", remote, *refs)


def merge_base(repository, base, head, read):
    if not all(OBJECT_ID.fullmatch(sha) for sha in (base, head)):
        raise ValueError("Expected full Git commit IDs")
    common = read(repository, "merge-base", "--all", base, head).decode().strip()
    if not OBJECT_ID.fullmatch(common):
        raise ValueError("A unique merge base is required")
    return common


def run(args, data=None, env=None):
    with tempfile.TemporaryFile() as stream:
        subprocess.run(args, input=data or b"", stdout=stream, stderr=subprocess.DEVNULL, check=True,
                       timeout=120, env=env or git_environment())
        if stream.tell() > MAX_BYTES:
            raise ValueError("Git evidence exceeds the read limit")
        stream.seek(0)
        return stream.read()


def git(repository, *args):
    return run(git_command(repository, *args))


def local_objects(repository, source):
    path = git(source, "rev-parse", "--path-format=absolute", "--git-path", "objects").removesuffix(b"\n")
    if not path.startswith(b"/") or b"\n" in path:
        raise ValueError("Invalid object directory")
    (repository / "objects/info/alternates").write_bytes(path + b"\n")


def commits_present(repository, revisions):
    checks = run(git_command(repository, "cat-file", "--batch-check=%(objectname) %(objecttype)"),
                 "".join(sha + "\n" for sha in revisions).encode()).decode().splitlines()
    return {line.split()[0] for line in checks if line.endswith(" commit")}


def fetch_missing(repository, host, repo, missing):
    if (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*", host)
            or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo)
            or set(repo.split("/")) & {".", ".."}):
        return
    remote = f"https://{host}/{repo}.git"
    env = dict(git_environment(native=True), GIT_ALLOW_PROTOCOL="https")
    if run(git_command(repository, "ls-remote", "--get-url", remote), env=env).decode().strip() != remote:
        return
    run(fetch_command(repository, "git", remote, sorted(missing), "-c", "http.followRedirects=false"), env=env)


def file_changes(data):
    if not data:
        return []
    raw, separator, patches = data.partition(b"\0\0")
    if not separator:
        raise ValueError("Incomplete Git diff")
    entries = iter(raw.decode().split("\0"))
    files = []
    sections = iter(patches.decode().split("\ndiff --git "))
    for header in entries:
        old_mode, mode, old_sha, sha, kind = header.removeprefix(":").split()
        filename = next(entries, "")
        item = {"mode": mode, "previous_mode": old_mode, "previous_sha": old_sha, "sha": sha,
                "status": STATUS.get(kind[:1])}
        if item["status"] == "renamed":
            item["previous_filename"] = filename
            filename = next(entries, "")
        if not item["status"] or not filename:
            raise ValueError("Incomplete Git file metadata")
        hunks = []
        binary = False
        for _ in range(2 if kind == "T" else 1):
            section = next(sections, None)
            if not section:
                raise ValueError("Git diff is missing a patch section")
            metadata, marker, body = section.partition("\n@@ ")
            binary |= "\nBinary files " in metadata
            if marker:
                hunks.append("@@ " + body)
        patch = "\n".join(hunks)
        additions = deletions = 0
        for line in patch.split("\n"):
            additions += line.startswith("+")
            deletions += line.startswith("-")
        files.append(dict(item, filename=filename, binary=binary, patch=patch, additions=additions,
                          deletions=deletions, changes=additions + deletions))
    if next(sections, None) is not None:
        raise ValueError("Git diff has an extra patch section")
    return files


def compare(repository, base, head, target):
    common = merge_base(repository, base, head, git)
    data = git(repository, "diff", "--raw", "--no-abbrev", "-z", "--patch", "--no-ext-diff", "--no-textconv",
               "--ignore-submodules=none", "--no-color", "--find-renames", common, head, "--")
    result = {"source": "git", "merge_base_commit": {"sha": common}, "files": file_changes(data)}
    if target:
        log = git(repository, "log", "-z", "--format=%H%x00%B", f"{base}..{head}", "--").decode()
        fields = log.removesuffix("\0").split("\0") if log else []
        result["commits"] = [{"sha": sha, "commit": {"message": message}}
                             for sha, message in zip(fields[::2], fields[1::2], strict=True)]
        result["total_commits"] = len(result["commits"])
    return result


def cache_directory(project):
    root = Path(project) / ".bstack"
    directory = root / "pr-diffs"
    try:
        if root.is_symlink() or git(project, "-c", "core.fsmonitor=false", "ls-files", "-z", "--", ".bstack/pr-diffs"):
            return None
        git(project, "-c", "core.fsmonitor=false", "check-ignore", "--quiet", "--", ".bstack/pr-diffs/")
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = directory.lstat()
        if stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077:
            return directory
    except GIT_ERRORS:
        pass
    return None


def cached(path):
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_size > MAX_BYTES:
            return None
        checksum, _, data = path.read_bytes().partition(b"\n")
        if hashlib.sha256(path.name.encode() + data).hexdigest().encode() == checksum:
            return json.loads(data)
    except (OSError, ValueError):
        pass
    return None


def save(path, result):
    data = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()
    if len(data) + 65 > MAX_BYTES:
        return
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            stream.write(hashlib.sha256(path.name.encode() + data).hexdigest().encode() + b"\n" + data)
        os.replace(stream.name, path)
    except OSError:
        pass


def acquire(host, repo, pairs, target, local):
    revisions = {sha for pair in pairs for sha in pair}
    with tempfile.TemporaryDirectory(prefix="bstack-pr-git-") as directory:
        scratch = Path(directory)
        try:
            fmt = "sha256" if all(len(sha) == 64 for sha in revisions) else "sha1"
            git(scratch, "init", "--bare", "--quiet", "--template=", "--object-format=" + fmt)
            if local is None:
                fetch_missing(scratch, host, repo, revisions)
            else:
                local_objects(scratch, local)
            present = commits_present(scratch, revisions)
        except GIT_ERRORS:
            return
        for pair in pairs:
            base, head = pair
            if base not in present or head not in present:
                continue
            try:
                result = compare(scratch, base, head, pair == target)
            except GIT_ERRORS:
                continue
            yield pair, result


def collect(project, host, repo, pins, source="auto", repository=None):
    groups = {}
    for key, (base, head) in pins.items():
        if all(isinstance(sha, str) and OBJECT_ID.fullmatch(sha) for sha in (base, head)) and len(base) == len(head):
            groups.setdefault((base, head), []).append(key)
    if not groups or source not in {"auto", "local", "git"}:
        return {}
    cache = cache_directory(project)
    results, pending = {}, {}
    for pair, keys in groups.items():
        request = json.dumps([CACHE_VERSION, host, repo, *pair]).encode()
        path = cache / hashlib.sha256(request).hexdigest() if cache else None
        result = cached(path) if path else None
        if result is not None:
            results[pair] = result
        if result is None or ("target" in keys and "commits" not in result):
            pending[pair] = path
    local = Path(project) / (repository or ".")
    for location in ((local, None) if source == "git" else (local,)):
        if not pending:
            break
        for pair, result in acquire(host, repo, list(pending), pins.get("target"), location):
            path = pending.pop(pair)
            if path:
                save(path, result)
            results[pair] = result
    comparisons = {}
    for pair, result in results.items():
        detail = {key: value for key, value in result.items() if key not in {"commits", "total_commits"}}
        for key in groups[pair]:
            if key != "target":
                comparisons[key] = detail
            elif "commits" in result:
                comparisons[key] = result
    return comparisons
