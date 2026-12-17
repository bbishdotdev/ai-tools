"""Install and configure the bstack package for one local project."""
from __future__ import annotations

import sys

if sys.version_info < (3, 11):
    sys.exit(f"BStack needs Python 3.11 or newer, but this is Python {sys.version_info.major}.{sys.version_info.minor}. "
             "Run the same command with a newer interpreter, for example python3.11.")

import argparse
from contextlib import contextmanager, nullcontext
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import signal
import shutil
import stat
import subprocess
import tempfile
import tomllib
from urllib.parse import quote

sys.dont_write_bytecode = True
if __name__ == "__main__":
    sys.pycache_prefix = os.devnull
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared"))

SCHEMA = 2
HOSTS = ("codex", "claude", "cursor", "grok", "amp", "copilot", "opencode")
DEFAULT_HOSTS = ("codex", "claude", "cursor", "grok")
STATE = ".bstack/config.json"
PACKAGE = ".bstack/package"
PYTHON = ".bstack/python.path"
CLAUDE_LOCAL = ".claude/settings.local.json"
SHARED_STATE = ("config.json", "instructions.md", "package/")
BASELINE = "shared/references/baseline-agents.md"
PR_TEMPLATE = "github/pull_request_template.md"
PR_TEMPLATE_DESTINATION = ".github/pull_request_template.md"
PR_GUARD = "shared/github/pr_guard.py"
VERIFICATION_POLICY = "shared/references/verification-policy.md"
VERIFICATION_MODES = ("off", "ask", "auto")
POINTER = "Read and follow `.bstack/instructions.md` for bstack project instructions. Resolve this path from the project root.\n"
BEGIN = "<!-- bstack:begin -->"
END = "<!-- bstack:end -->"
IGNORE_BEGIN = "# bstack generated bindings:begin"
IGNORE_END = "# bstack generated bindings:end"
HISTORICAL_BASELINE_BLOCK_HASHES = {
    "7d4146f18a9eabe12f1f01c64c8e624b829a2162fcaaf514c8365acaeab928a8",
}
RETIRED_351 = {
    "engineering/poteto-mode/playbooks/eval.md": "4544eda7c769b213ebd6cfbb157dbb195ab114cd40991e3ef594dd8a7e4d3112",
    "shared/setup-bstack/INSTRUCTIONS.md": "7260759ff4656e67f80478fea8fa108a98a459501fa3673590ef342e58362055",
    "shared/setup-bstack/agents/openai.yaml": "a1499d95abd8447558c535fe5554adcc3c9b988a0a39264a6283d430effe1e94",
}
SETUP_COMMAND = "python3.11 -B .bstack/package/scripts/bstack.py setup"
RELOAD = "Start a fresh agent session after these bstack binding or package changes. Existing conversation context is not erased."


class Conflict(ValueError):
    pass


def session_guidance(auto, hosts, changed=False, codex_disabled=False):
    codex_hooks = "codex" in hosts and not codex_disabled
    hook_trust = "unavailable" if "codex" in hosts and codex_disabled else "not_checked" if codex_hooks else "not_applicable"
    notices = [RELOAD] if changed else []
    if changed and "claude" in hosts:
        notices.append("In Claude desktop, start a new Code chat in this project so the installed skills appear in `/`. "
                       "An existing chat may keep its earlier skill list.")
    if codex_hooks:
        notices.append("Codex hook trust was not checked. To review it, open `codex` in a terminal in this project, "
                       "then run `/hooks` inside the Codex terminal CLI. `/hooks` in desktop chat is not the same command. "
                       "Setup does not grant trust, and configuration does not prove live hook delivery.")
    elif "codex" in hosts:
        notices.append("Codex hooks are disabled in `.codex/config.toml`; the PR creation guard cannot run there. "
                       "Enable hooks and rerun setup when you want Codex hook delivery.")
    if "amp" in hosts:
        notices.append("Amp loads `.amp/plugins/bstack.ts` from this project. Check it with `amp plugins list`.")
    if "opencode" in hosts:
        notices.append("OpenCode 1.x loads `.opencode/plugins/bstack.js`; check `opencode debug config`. "
                       "Its `--pure` flag skips plugins. OpenCode 2.x loads `.opencode/plugins/bstack/index.js`.")
    if "copilot" in hosts:
        notices.append("Copilot runs `.github/hooks/bstack.json` only in a trusted folder. Trust the project when "
                       "Copilot asks, or pass `--trust-folder` for one prompt-mode session.")
    return {"fresh_session_required": changed,
            "native_hook_trust": hook_trust,
            "notice": " ".join(notices)}


def codex_hooks_disabled(project, hosts):
    if "codex" not in hosts:
        return False
    path = safe_path(project, ".codex/config.toml")
    content = text_snapshot(snapshot(path), path)
    try:
        parsed = tomllib.loads(content)
    except tomllib.TOMLDecodeError:
        return False
    features = parsed.get("features", {})
    return isinstance(features, dict) and features.get("hooks") is False


def capsule_root():
    return Path(__file__).resolve().parent.parent


def read_json(path):
    try:
        value = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as error:
        raise Conflict(f"Cannot read JSON {path}: {error}") from error
    if not isinstance(value, dict):
        raise Conflict(f"Expected a JSON object: {path}")
    return value


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def known_cache(path, listed):
    if path.parent.name != "__pycache__":
        return False
    match = re.fullmatch(r"(.+)\.(?:cpython-3\d{2}t?|pypy3\d{2})(?:\.opt-[12])?\.pyc", path.name)
    return bool(match and str(path.parent.parent / (match[1] + ".py")) in listed)


def package_files(directory):
    for path in directory.iterdir():
        mode = path.lstat().st_mode
        if stat.S_ISDIR(mode):
            yield from package_files(path)
        else:
            yield path, mode


def package_check(capsule, legacy=False, extras=None):
    if (capsule / "manifest.json").is_symlink() or not (capsule / "manifest.json").is_file():
        raise Conflict(f"Missing or unsafe package manifest: {capsule}")
    manifest = read_json(capsule / "manifest.json")
    errors = []
    version = manifest.get("schema_version")
    if manifest.get("name") != "bstack" or version != 2 and not (legacy and version == 1):
        errors.append("Unsupported bstack package manifest")
    files = manifest.get("files")
    if not isinstance(files, list):
        raise Conflict("Package manifest needs a files array")
    seen = set()
    for entry in files:
        relative = entry.get("path") if isinstance(entry, dict) else None
        if not isinstance(relative, str) or not relative or Path(relative).is_absolute() or ".." in Path(relative).parts:
            errors.append(f"Invalid package path: {relative!r}")
            continue
        if relative in seen:
            errors.append(f"Duplicate package path: {relative}")
        seen.add(relative)
        path = capsule / relative
        if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(capsule.resolve()):
            errors.append(f"Missing or unsafe package file: {relative}")
        elif digest(path) != entry.get("sha256"):
            errors.append(f"Package content changed: {relative}")
        elif "mode" in entry:
            mode = entry["mode"]
            expected = int(mode, 8) if isinstance(mode, str) else mode
            if stat.S_IMODE(path.stat().st_mode) != expected:
                errors.append(f"Package file mode changed: {relative}")
    unknown = []
    for path, mode in package_files(capsule):
        relative = path.relative_to(capsule)
        name = str(relative)
        if name in seen or name == "manifest.json":
            continue
        if not stat.S_ISREG(mode):
            unknown.append(name)
        elif path.name == ".DS_Store":
            if extras is not None:
                extras[name] = snapshot(path)
        elif extras is not None and known_cache(relative, seen):
            extras[name] = snapshot(path)
        elif extras is not None and name in RETIRED_351:
            value = snapshot(path)
            if value["mode"] != 0o644 or hashlib.sha256(value["data"]).hexdigest() != RETIRED_351[name]:
                errors.append(f"Retired package file changed: {name}")
            else:
                extras[name] = value
        else:
            unknown.append(name)
    if unknown:
        hint = f"Run {SETUP_COMMAND} for known leftovers." if extras is None else "Review unexpected files and move them aside."
        errors.append("Unlisted package files: " + ", ".join(sorted(unknown)) + ". " + hint)
    entrypoints = manifest.get("entrypoints", {})
    if not isinstance(entrypoints, dict):
        entrypoints = {}
    required = ("router",) if version == 1 else ("router", "unslop", "mode", "controller", "reminder", "index", "setup", "verification")
    for name in required:
        relative = entrypoints.get(name)
        if not isinstance(relative, str) or relative not in seen:
            errors.append(f"Manifest {name} entrypoint must identify a hashed package file")
    if version == 2:
        public = manifest.get("public_skills")
        if not isinstance(public, dict) or not public:
            errors.append("Manifest needs a public_skills object")
        else:
            paths = set()
            for name, skill in public.items():
                if not isinstance(name, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name):
                    errors.append(f"Invalid public skill name: {name!r}")
                if not isinstance(skill, dict):
                    errors.append(f"Invalid public skill: {name!r}")
                    continue
                relative = skill.get("path")
                if not isinstance(relative, str) or relative not in seen or not relative.endswith(("/INSTRUCTIONS.md", "/SKILL.md")):
                    errors.append(f"Public skill must identify a hashed instruction entry: {name}")
                elif relative in paths:
                    errors.append(f"Duplicate public skill path: {relative}")
                else:
                    paths.add(relative)
                if not isinstance(skill.get("description"), str) or not skill["description"].strip():
                    errors.append(f"Public skill needs a description: {name}")
                if not isinstance(skill.get("implicit"), bool):
                    errors.append(f"Public skill needs a boolean implicit setting: {name}")
            setup_name = "bstack-setup" if "bstack-setup" in public else "setup-bstack"
            for name, entrypoint in (("poteto-mode", "mode"), ("unslop", "unslop"), (setup_name, "setup"), ("verify-bstack", "verification")):
                if not isinstance(public.get(name), dict) or public[name].get("path") != entrypoints.get(entrypoint):
                    errors.append(f"Public skill does not match its entrypoint: {name}")
            if "bstack-auto" not in public:
                errors.append("Missing public skill: bstack-auto")
    if errors:
        raise Conflict("; ".join(errors))
    return manifest


def portable_aliases(project, path):
    pending, aliases = [path], set()
    while pending:
        candidate = pending.pop()
        for entry in reversed((candidate, *candidate.parents)):
            if not entry.is_relative_to(project) or not entry.is_symlink():
                continue
            alias = entry.parent.resolve() / entry.name
            if alias in aliases:
                continue
            if not alias.is_relative_to(project):
                raise Conflict(f"Refusing a symlink outside project: {alias}")
            target = alias.readlink()
            if target.is_absolute():
                raise Conflict(f"Absolute symlink cannot be shared across checkouts: {alias}. "
                               "Replace it with a relative link inside the repository before setup; BStack will not rewrite it")
            destination = Path(os.path.abspath(alias.parent / target))
            if not destination.is_relative_to(project):
                raise Conflict(f"Refusing a symlink target outside project: {alias}. "
                               "Use a relative link that stays inside the repository before setup")
            aliases.add(alias)
            pending.append(destination)
    return aliases


def safe_path(project, relative, follow_leaf=False):
    relative = Path(relative)
    if relative.is_absolute() or ".." in relative.parts:
        raise Conflict(f"Unsafe managed path: {relative}")
    path = project / relative
    resolved = path.resolve() if follow_leaf else path.parent.resolve() / path.name
    if not resolved.is_relative_to(project):
        raise Conflict(f"Refusing to write outside project through a symlink: {path}")
    portable_aliases(project, path if follow_leaf else path.parent)
    return resolved if follow_leaf else path


def state_read(project):
    if (project / ".bstack").is_symlink():
        raise Conflict("The .bstack directory must stay inside the repository as a regular directory")
    path = safe_path(project, STATE)
    if not path.exists():
        return None
    if path.is_symlink():
        raise Conflict(f"State file must not be a symlink: {path}")
    state = read_json(path)
    if state.get("schema") not in (1, SCHEMA) or not isinstance(state.get("managed"), dict):
        raise Conflict(f"Unsupported or malformed bstack state: {path}")
    if not isinstance(state.get("auto"), bool) or not isinstance(state.get("hosts"), list) or any(h not in HOSTS for h in state["hosts"]):
        raise Conflict(f"Malformed bstack mode or host settings: {path}")
    if state.get("verification", "ask") not in VERIFICATION_MODES:
        raise Conflict(f"Malformed bstack verification setting: {path}")
    if state.get("github_writes", "auto") not in ("auto", "mcp", "off"):
        raise Conflict(f"Malformed bstack github_writes setting: {path}")
    state.setdefault("verification", "ask")
    if state["schema"] == SCHEMA:
        if state.get("capsule") != PACKAGE or "python" in state:
            raise Conflict(f"Malformed portable bstack state: {path}")
        state["capsule"] = str(safe_path(project, PACKAGE))
    if "python" in state and (not isinstance(state["python"], str) or not Path(state["python"]).is_absolute()):
        raise Conflict(f"Malformed bstack Python runtime: {path}")
    return state


def display_path(path):
    resolved = Path(os.path.realpath(path))
    return str(path) if path == resolved else f"{path} (resolved to {resolved})"


def snapshot(path):
    if path.is_symlink():
        return {"kind": "link", "target": os.readlink(path)}
    if path.exists():
        if not path.is_file():
            raise Conflict(f"Expected a file, found another object: {display_path(path)}")
        return {"kind": "file", "data": path.read_bytes(), "mode": stat.S_IMODE(path.stat().st_mode)}
    return None


def text_snapshot(value, path):
    if value is None:
        return ""
    if value["kind"] != "file":
        raise Conflict(f"Refusing to replace unmanaged symlink: {display_path(path)}")
    try:
        return value["data"].decode()
    except UnicodeDecodeError as error:
        raise Conflict(f"Expected a UTF-8 text file: {path}") from error


def marker_block(body, style="markdown"):
    begin, end = (BEGIN, END) if style == "markdown" else ("# bstack:begin", "# bstack:end")
    return f"{begin}\n{body.rstrip()}\n{end}\n"


def historical_baseline_block(text):
    if text.count(BEGIN) != 1 or text.count(END) != 1:
        return None
    match = re.search(r"(?ms)^<!-- bstack:begin -->\n.*?^<!-- bstack:end -->\n?", text)
    if match and hashlib.sha256(match.group().encode()).hexdigest() in HISTORICAL_BASELINE_BLOCK_HASHES:
        return match.group()
    return None


def without_block(text, record, path):
    block = record["text"]
    if text.count(block) != 1:
        raise Conflict(f"Managed bstack block changed or disappeared: {path}. "
                       "Restore the original managed block and keep project edits outside it before rerunning setup")
    return text.replace(block, "", 1)


def markdown_block(prefix, block):
    if not prefix or prefix.endswith("\n\n"):
        return block
    return ("\n" if prefix.endswith("\n") else "\n\n") + block


def insert_block(text, record, path):
    block = record["text"]
    if "bstack:begin" in text or "bstack:end" in text:
        raise Conflict(f"Unowned or malformed bstack block: {path}")
    anchor = record.get("anchor")
    if anchor:
        matches = list(re.finditer(r"^\s*" + re.escape(anchor) + r"\s*(?:#.*)?$", text, re.MULTILINE))
        if len(matches) != 1:
            raise Conflict(f"Cannot identify TOML section {anchor}: {path}")
        position = matches[0].end()
        suffix = text[position:]
        return text[:position] + "\n" + block + (suffix[1:] if suffix.startswith("\n") else suffix)
    if block.startswith(BEGIN):
        record["text"] = markdown_block(text, block)
    elif text and not text.endswith("\n"):
        record["text"] = "\n" + block
    return text + record["text"]


def missing_instruction_blocks(project, previous, desired):
    missing = set()
    for name in ("AGENTS.md", "CLAUDE.md"):
        path = safe_path(project, name, follow_leaf=True)
        relative = str(path.relative_to(project))
        old, new = previous.get(relative), desired.get(relative)
        if old and new and old["kind"] == new["kind"] == "block" and snapshot(path) is None:
            missing.add(relative)
    return sorted(missing)


def wrapper(name, description, body, manual=True):
    return (f"---\nname: {name}\ndescription: {json.dumps(description)}\ndisable-model-invocation: {str(manual).lower()}\n"
            "metadata:\n  package: bstack\n---\n\n" + body.rstrip() + "\n")


def read_baseline(capsule, manifest):
    if BASELINE not in {entry["path"] for entry in manifest["files"]}:
        return ""
    return (capsule / BASELINE).read_text().rstrip()


def existing_pr_templates(project):
    found = []
    for directory in (project, project / "docs", project / ".github"):
        if not directory.is_dir():
            continue
        for entry in directory.iterdir():
            name = entry.name.casefold()
            if name in ("pull_request_template.md", "pull_request_template.txt"):
                found.append(str(entry.relative_to(project)))
            if name == "pull_request_template" and entry.is_dir() and any(
                    child.is_file() and child.suffix.casefold() in (".md", ".txt") for child in entry.iterdir()):
                found.append(str(entry.relative_to(project)))
    return sorted(found)


SKILL_HELPERS = {"to-pr": "github/pr.py"}
PLUGINS = {"opencode": ((".opencode/plugins/bstack.js", "runtime/opencode-plugin.js"),
                        (".opencode/plugins/bstack/index.js", "runtime/opencode-plugin-v2.js")),
           "amp": ((".amp/plugins/bstack.ts", "runtime/amp-plugin.ts"),)}


def startup(command, *, shell=False, cwd=None, env=None):
    with subprocess.Popen(command, shell=shell, cwd=cwd, env=env, text=True, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True) as process:
        try:
            stdout, stderr = process.communicate("{}", timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.communicate()
            raise
        return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)


def runtime_python(current=None, select=False, project=None):
    executable = os.path.abspath(sys.executable) if select else (current or {}).get("python")
    if not select and project is not None:
        preference = safe_path(project, PYTHON)
        if preference.is_symlink():
            raise Conflict(f"Python runtime preference must not be a symlink: {preference}")
        if preference.exists():
            executable = preference.read_bytes().decode().rstrip("\n")
        elif (current or {}).get("schema") == SCHEMA:
            for candidate in ("python3", "python3.14", "python3.13", "python3.12", "python3.11", "python"):
                found = shutil.which(candidate)
                if found:
                    try:
                        return runtime_python({"python": os.path.abspath(found)})
                    except Conflict:
                        continue
            raise Conflict("BStack needs Python 3.11 or newer on PATH; run bstack-setup to select a local interpreter")
    if not executable:
        raise Conflict("This installation has no saved Python runtime; run setup with Python 3.11 or newer")
    if not Path(executable).is_absolute() or "\n" in executable or "\r" in executable:
        raise Conflict("Saved Python runtime must be one absolute path; run bstack-setup to repair it")
    try:
        probe = "import json,os,sys,tomllib; print(json.dumps([sys.version_info[:3],os.path.abspath(sys.executable)]))"
        result = startup([executable, "-B", "-c", probe])
        report = json.loads(result.stdout) if result.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired, ValueError) as error:
        raise Conflict(f"Saved Python runtime cannot start: {executable}; run setup with Python 3.11 or newer") from error
    version, reported = report if isinstance(report, list) and len(report) == 2 else (None, None)
    if (not isinstance(version, list) or len(version) != 3 or any(type(part) is not int for part in version)
            or version < [3, 11, 0] or not isinstance(reported, str) or not os.path.isabs(reported)):
        raise Conflict(f"Python 3.11 or newer with tomllib is required: {executable}; run setup with a supported interpreter")
    return executable, reported


def hook_commands(hosts, auto, controller="scripts/bstack.py"):
    commands = {}
    for host in hosts:
        location = '${CLAUDE_PROJECT_DIR:-${BSTACK_PROJECT_DIR:-$PWD}}' if host == "claude" else '${BSTACK_PROJECT_DIR:-$PWD}'
        locate = (f'bstack_root="{location}"; '
                  'case "$bstack_root" in /*) ;; *) printf "%s\\n" "BStack needs an absolute project directory" >&2; exit 2;; esac; '
                  'while [ ! -f "$bstack_root/.bstack/config.json" ]; do '
                  'if [ -e "$bstack_root/.git" ] || [ "$bstack_root" = / ]; then '
                  'printf "%s\\n" "BStack is not installed in this project" >&2; exit 2; fi; '
                  'bstack_root=$(dirname "$bstack_root"); done; ')
        launcher = 'exec sh "$bstack_root/.bstack/package/runtime/launch.sh" "$bstack_root" '
        reminder = shlex.join(["sh", "-c", locate + launcher + shlex.join([controller, "hook", "--host", host]) +
                              ' --project "$bstack_root" "$@"', "bstack"])
        guard = shlex.join(["sh", "-c", locate + launcher + shlex.join([PR_GUARD, "--host", host]) + ' "$@"', "bstack"])
        events = {event: f"{reminder} --event {event}" for event in
                  ("sessionStart", "userPromptSubmitted", "subagentStart")} if host == "copilot" and auto else {}
        commands[host] = {"guard": guard, "reminder": reminder, "events": events}
    return commands


def probe_commands(project, commands, auto, executable):
    checks = []
    for host, plan in commands.items():
        selected = [("guard", plan["guard"])]
        if auto:
            selected.extend(("reminder", command) for command in (list(plan["events"].values()) or [plan["reminder"]]))
        for purpose, command in selected:
            try:
                completed = startup(command + " --probe", shell=True, cwd=project,
                                    env={**os.environ, "CLAUDE_PROJECT_DIR": str(project), "BSTACK_PROJECT_DIR": str(project)})
                observed = json.loads(completed.stdout) if completed.returncode == 0 else None
            except (OSError, subprocess.TimeoutExpired, ValueError) as error:
                raise Conflict(f"Hook command startup failed for {host} {purpose}; run setup to repair its runtime") from error
            if observed != {"host": host, "purpose": purpose, "python": executable}:
                raise Conflict(f"Hook command startup failed for {host} {purpose}; run setup to repair its runtime")
            checks.append({"host": host, "purpose": purpose, "command": command, "status": "passed"})
    return {"status": "passed", "checks": checks,
            "scope": "Command startup only; native host loading, trust, and delivery require a fresh host session."}


def plugin_source(template, reminder, guard, auto):
    return (template.replace("__BSTACK_HOOK__", json.dumps(reminder))
            .replace("__BSTACK_GUARD__", json.dumps(guard)).replace("__BSTACK_AUTO__", json.dumps(auto)))


def shared_settings(content):
    obj = json.loads(content) if content else {}
    if obj.get("hooks") == {}:
        obj.pop("hooks")
    return bool(obj)


def legacy_ignore_block(content):
    if content.count("bstack:begin") != 1 or content.count("bstack:end") != 1:
        return None
    match = re.search(r"(?m)^# bstack:begin\n((?:[^\n]*\n)*?)# bstack:end(?:\n|$)", content)
    dedicated = {".bstack/", "/.bstack/", "/.cursor/rules/bstack.mdc", "/.codex/hooks.json",
                 "/.claude/settings.local.json", "/.cursor/hooks.json", "/.grok/hooks/bstack.json",
                 "/.github/hooks/bstack.json", *("/" + target for entries in PLUGINS.values() for target, _ in entries)}
    if match and match.group(1) and all(pattern in dedicated or re.fullmatch(r"/\.agents/skills/[a-z0-9]+(?:-[a-z0-9]+)*/", pattern)
                     or re.fullmatch(r"/\.(?:claude|cursor|grok)/skills/[a-z0-9]+(?:-[a-z0-9]+)*", pattern)
                     for pattern in match.group(1).splitlines()):
        return match
    return None


def merge_ignore_policy(content, rules, path):
    match = re.search(r"(?m)^" + re.escape(IGNORE_BEGIN) + r"\n([\s\S]*?)^" + re.escape(IGNORE_END) + r"(?:\n|$)", content)
    if IGNORE_BEGIN in content or IGNORE_END in content:
        if content.count(IGNORE_BEGIN) != 1 or content.count(IGNORE_END) != 1 or match is None:
            raise Conflict(f"Malformed shared bstack ignore policy: {path}. Repair its generated-bindings markers before setup")
    original_lines = match.group(1).splitlines() if match else []
    lines = [line for line in original_lines if line not in rules.get("remove", [])]
    positive = sorted(set(rules["ignored"]) - set(lines))
    negative = sorted({"!" + name for name in rules["visible"]} - set(lines))
    if not positive and not negative and lines == original_lines:
        return content
    block = IGNORE_BEGIN + "\n" + "\n".join([*positive, *lines, *negative]) + "\n" + IGNORE_END + "\n"
    return content[:match.start()] + block + content[match.end():] if match else block + content


def local_claude_path(project):
    path = (project / ".claude").resolve() / "settings.local.json"
    return str(path.relative_to(project)) if path.is_relative_to(project) else None


def local_claude_hooks(project, changes=None):
    def unique_keys(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("Duplicate key in private Claude settings")
        return obj

    path = safe_path(project, CLAUDE_LOCAL)
    warning = f"BStack could not verify ownership of the local hooks in {path}."
    try:
        before = snapshot(path)
        if not before:
            return [], None
        obj = json.loads(text_snapshot(before, path), object_pairs_hook=unique_keys)
    except (ValueError, OSError):
        return [], warning
    hooks = obj.get("hooks", {}) if isinstance(obj, dict) else None
    if not isinstance(hooks, dict) or any(not isinstance(entries, list) for entries in hooks.values()):
        return [], warning
    prefix = 'test ! -f "${CLAUDE_PROJECT_DIR}/.bstack/config.json" || sh "${CLAUDE_PROJECT_DIR}/.bstack/hooks/'
    removed = []
    for event in ("PreToolUse", "SessionStart", "UserPromptSubmit", "SubagentStart"):
        guard = event == "PreToolUse"
        command = prefix + ('guard.sh"' if guard else 'reminder.sh"')
        entry = {"hooks": [{"type": "command", "command": command, "timeout": 5}]}
        if guard:
            entry["matcher"] = "Bash"
        entries = hooks.get(event, [])
        if entries.count(entry) == 1:
            entries.remove(entry)
            removed.append(event)
            if not entries:
                hooks.pop(event)
    if removed and changes is not None:
        if not hooks:
            obj.pop("hooks")
        changes[CLAUDE_LOCAL] = (before, {**before, "data": (json.dumps(obj, indent=2) + "\n").encode()})
    return removed, warning if ".bstack/" in json.dumps(hooks) else None


def legacy_hook_blocker(project, current, capsule, controller):
    if not current or current["schema"] != SCHEMA or CLAUDE_LOCAL in current["managed"]:
        return "Finish the BStack upgrade in this checkout before removing legacy hooks."
    for name, args in (
        ("guard.sh", [str(capsule / PR_GUARD), "--host", "claude"]),
        ("reminder.sh", [str(capsule / controller), "hook", "--host", "claude", "--project", str(project)]),
    ):
        relative = ".bstack/hooks/" + name
        path = project / relative
        if relative in current["managed"] or path.parent.is_symlink():
            return f"Check the BStack upgrade and review {path} manually before removing legacy hooks."
        if not os.path.lexists(path):
            continue
        if not path.is_symlink() and path.is_file():
            data = path.read_bytes()
            if data == b"printf '{}\\n'\n":
                continue
            try:
                _, executable, *_ = shlex.split(data.decode())
            except ValueError:
                executable = ""
            expected = "exec " + shlex.join([executable, *args]) + ' "$@"\n'
            if (Path(executable).is_absolute() and re.fullmatch(r"python(?:3(?:\.\d+)?)?", Path(executable).name)
                    and data == expected.encode()):
                continue
        return f"Cannot verify {path} after the BStack upgrade. Review the launcher manually before removing legacy hooks."
    return None


def cleanup_claude_hooks(project, capsule, write):
    if project != Path.cwd().resolve() or capsule != project / PACKAGE:
        raise Conflict(f"Run cleanup-claude-hooks from {project} with its installed package.")
    with project_lock(project):
        current = state_read(project)
        if (project / ".claude").is_symlink():
            raise Conflict("Review the symlinked .claude directory manually.")
        manifest = package_check(capsule)
        changes = {}
        events, warning = local_claude_hooks(project, changes)
        if warning:
            raise Conflict(warning + " Review the file manually.")
        blocked = legacy_hook_blocker(project, current, capsule, manifest["entrypoints"]["controller"])
        if blocked:
            if write:
                raise Conflict(blocked)
            return {"project": str(project), "mode": "preview", "events": events, "changes": [], "blocked": blocked}
        if events:
            tracked = subprocess.run(["git", "-C", str(project), "ls-files", "--", CLAUDE_LOCAL], capture_output=True)
            if tracked.returncode or tracked.stdout:
                raise Conflict(f"Cannot confirm {project / CLAUDE_LOCAL} is untracked. Review the file manually.")
            if "claude" in current["hosts"]:
                from host_hooks import configuration
                shared = ".claude/settings.json"
                path = safe_path(project, shared)
                plan = hook_commands(["claude"], current["auto"], manifest["entrypoints"]["controller"])["claude"]
                expected = configuration("claude", plan["reminder"], plan["guard"], current["auto"])
                record = current["managed"].get(shared, {})
                if not isinstance(record, dict) or record.get("entries") != expected["hooks"]:
                    raise Conflict(f"Run setup in {project} to upgrade the shared Claude hooks first.")
                json_reconcile(text_snapshot(snapshot(path), path), record, None, path)
            if write:
                apply(project, changes)
        return {"project": str(project), "mode": "apply" if write else "preview", "events": events,
                "changes": list(changes), **({"notice": RELOAD} if write and changes else {})}


def local_ignores(project, records, old, public):
    ignore = safe_path(project, ".gitignore", follow_leaf=True)
    key = str(ignore.relative_to(project))
    content = text_snapshot(snapshot(ignore), ignore)
    paths = {f"/.agents/skills/{name}/" for name in public}
    paths.update(f"/{directory}/skills/{name}" for directory in (".claude", ".cursor", ".grok") for name in public)
    paths.update("/" + path for path in set(old) | set(records)
                 if not path.startswith(".bstack/") and path not in ("AGENTS.md", "CLAUDE.md", key))
    paths.update({"/.codex/hooks.json", "/.claude/settings.local.json", "/.claude/settings.json",
                  "/.cursor/hooks.json", "/.grok/hooks/bstack.json", "/.github/hooks/bstack.json"})
    prior = old.get(key, {})
    paths.update(prior.get("ignore_policy", {}).get("ignored", []))
    paths.update(prior.get("ignore_policy", {}).get("remove", []))
    private = {"/.claude/settings.local.json"}
    local = local_claude_path(project)
    if local:
        private.add("/" + local)
    paths.difference_update(private)
    paths.update("!" + name for name in private)
    text = "/.bstack/*\n" + "\n".join("!/.bstack/" + path for path in SHARED_STATE)
    record = {"kind": "block", "text": marker_block(text, "shell"), "adopt": True,
              "ignore_policy": {"ignored": sorted(private), "visible": [], "remove": sorted(paths)}}
    if prior.get("restore"):
        record["restore"] = prior["restore"]
    elif not prior:
        bare = next((match for match in re.finditer(r"(?m)^/?\.bstack/(?:\n|$)", content)
                     if content.rfind(IGNORE_BEGIN, 0, match.start()) <= content.rfind(IGNORE_END, 0, match.start())), None)
        if bare and content.count(bare.group()) == 1:
            record["restore"] = bare.group()
    records[key] = record


def claude_hook_issues(project):
    roots = [project]
    if (project / ".git").is_file() and shutil.which("git"):
        worktrees = subprocess.run(["git", "-C", str(project), "worktree", "list", "--porcelain", "-z"],
                                   text=True, capture_output=True)
        first = worktrees.stdout.partition("\0\0")[0].split("\0")
        if not worktrees.returncode and first[0].startswith("worktree ") and "bare" not in first:
            main = Path(first[0].removeprefix("worktree ")).resolve()
            if main != project:
                roots.append(main)
    for root in roots:
        try:
            events, warning = local_claude_hooks(root)
        except (Conflict, OSError) as error:
            events, warning = [], str(error)
        path = root / CLAUDE_LOCAL
        if events:
            remedy = (f"In {root}, preview with sh .bstack/package/runtime/launch.sh . scripts/bstack.py "
                      "cleanup-claude-hooks and add --apply after review. If this checkout still uses legacy hooks, "
                      "upgrade it with setup first.")
            if warning:
                remedy = f"Review ambiguous hooks in {path} manually before running setup in {root}."
            yield {"type": "legacy_claude_hooks", "path": str(path), "checkout": str(root),
                   "cause": f"Legacy BStack hooks remain in {path} for {', '.join(events)}.", "remedy": remedy}
        elif warning:
            yield {"type": "unverified_claude_hooks", "path": str(path), "checkout": str(root),
                   "cause": warning, "remedy": f"Review {path} manually."}


def report_sharing(result, project, records, hosts):
    result["sharing"] = sharing_status(project, records, hosts)
    issues = list(claude_hook_issues(project))
    if issues:
        result["binding_issues"] = issues
        result["claude_hook_warnings"] = [f"{item['cause']} {item['remedy']}" for item in issues]
        result["sharing"]["local_claude_hooks"] = " ".join(result["claude_hook_warnings"])
        if any(item["type"] == "legacy_claude_hooks" for item in issues):
            result["bindings"] = "conflict"


def sharing_status(project, records, hosts):
    shared = {STATE, PACKAGE + "/", ".bstack/instructions.md"}
    for relative in records:
        path = safe_path(project, relative)
        shared.add(str((path.parent.resolve() / path.name).relative_to(project)))
        shared.update(str(alias.relative_to(project)) for alias in portable_aliases(project, path.parent))
    references = [".gitignore", "AGENTS.md", *(("CLAUDE.md",) if "claude" in hosts else ()),
                  *(f".{host}/skills" for host in hosts if host in ("claude", "cursor", "grok"))]
    for relative in references:
        shared.update(str(alias.relative_to(project)) for alias in portable_aliases(project, project / relative))
    shared = sorted(shared)
    ignored = None
    tracked = []
    tracked_private = []
    visible_private = []
    local = local_claude_path(project)
    if shutil.which("git"):
        result = subprocess.run(["git", "-C", str(project), "ls-files", "-z", "--", *shared],
                                text=True, capture_output=True)
        if result.returncode == 0:
            tracked = sorted(filter(None, result.stdout.split("\0")))
            result = subprocess.run(["git", "-C", str(project), "ls-files", "-z", "--", ".bstack", *([local] if local else [])],
                                    text=True, capture_output=True)
            if result.returncode == 0:
                tracked_private = sorted(path for path in result.stdout.split("\0")
                                         if path and path not in (STATE, ".bstack/instructions.md")
                                         and not path.startswith(PACKAGE + "/"))
            result = subprocess.run(["git", "-C", str(project), "check-ignore", "--no-index", "-z", "--stdin"],
                                    input="\0".join(shared) + "\0", text=True, capture_output=True)
            if result.returncode in (0, 1):
                ignored = sorted(filter(None, result.stdout.split("\0")))
            private = [path for path in (PYTHON, ".bstack/model-clis.json", local)
                       if path and (project / path).exists()]
            if private:
                result = subprocess.run(["git", "-C", str(project), "check-ignore", "--no-index", "-z", "--stdin"],
                                        input="\0".join(private) + "\0", text=True, capture_output=True)
                if result.returncode in (0, 1):
                    visible_private = sorted(set(private) - set(result.stdout.split("\0")))
    mixed = []
    for relative, record in records.items():
        if record["kind"] != "json" and not (record["kind"] == "block" and relative.endswith(".toml")):
            continue
        path = safe_path(project, relative)
        content = text_snapshot(snapshot(path), path)
        remaining = (shared_settings(json_reconcile(content, record, None, path)) if record["kind"] == "json"
                     else bool(without_block(content, record, path).strip()))
        if remaining:
            mixed.append(relative)
    needs_setup = False
    policy_error = None
    for relative, record in records.items():
        if "ignore_policy" in record:
            path = safe_path(project, relative)
            content = text_snapshot(snapshot(path), path)
            try:
                needs_setup = (merge_ignore_policy(content, record["ignore_policy"], path) != content
                               or bool(legacy_ignore_block(content)))
            except Conflict as error:
                needs_setup, policy_error = True, str(error)
    installers = []
    for host in (".agents", ".claude", ".cursor", ".grok"):
        skills = project / host / "skills"
        if (skills / "bstack/manifest.json").is_file():
            installers.append(f"{host}/skills/bstack")
        if (skills / "install-bstack/install.py").is_file() and (skills / "install-bstack/assets/bstack.zip").is_file():
            installers.append(f"{host}/skills/install-bstack")
    return {"shared_paths": shared, "ignored_shared_paths": ignored, "visible_private_paths": visible_private,
            "installer_paths": installers,
            "tracked_private_paths": tracked_private,
            "tracked_generated_paths": tracked, "mixed_host_settings": mixed,
            "ignore_rules_need_setup": needs_setup, **({"ignore_policy_error": policy_error} if policy_error else {}),
            "guidance": "Before sharing, tell teammates the PR guard requires Python 3.11 or newer even when automatic "
                        "routing is off. Without it, guarded tools can be blocked. To repair, open a terminal outside "
                        f"the agent, run {SETUP_COMMAND} from the project root with a supported interpreter and restart the agent. "
                        "Review and commit the shared paths so teammates receive BStack with the repository. "
                        "Stage only reviewed paths. Check any installer folders and distributor lockfiles separately. "
                        "Review unrelated content in mixed host settings before committing. "
                        "Keep local Python selection, model launchers, credentials and work records private. "
                        "Resolve any ignored shared paths in the repository's own ignore rules." +
                        (" Review tracked private paths and remove them from the Git index while keeping the local files; "
                         "ignore rules do not untrack existing files." if tracked_private else "")}


def build_records(project, capsule, hosts, auto, old, manifest=None, baseline=None, verification="ask"):
    manifest = manifest or package_check(capsule)
    from host_hooks import configuration
    included = {entry["path"] for entry in manifest["files"]}
    for relative in (PR_GUARD, VERIFICATION_POLICY):
        if relative not in included:
            raise Conflict(f"Package lacks required setup file: {relative}")
    baseline = read_baseline(capsule, manifest) if baseline is None else baseline
    router = capsule / manifest["entrypoints"]["router"]
    unslop = capsule / manifest["entrypoints"]["unslop"]
    commands = hook_commands(hosts, auto, manifest["entrypoints"]["controller"])
    records = {}

    def add(relative, value, instructions=False):
        path = safe_path(project, relative, follow_leaf=instructions)
        key = str(path.relative_to(project))
        if key in records and records[key] != value:
            raise Conflict(f"Conflicting generated bindings: {key}")
        records[key] = value

    for name, skill in manifest["public_skills"].items():
        source = capsule / skill["path"]
        entry = safe_path(project, f".agents/skills/{name}/SKILL.md")
        relative = lambda path: quote(os.path.relpath(path, entry.parent.resolve()), safe="/.-_")
        helper = f"Its [helper]({relative(capsule / SKILL_HELPERS[name])}) runs from this repository. " if name in SKILL_HELPERS else ""
        body = (f"Read [BStack policy]({relative(router)}) and [{name}]({relative(source)}) in full, then follow the skill under that policy. {helper}"
                "Resolve these links from this entry's real file location, following any directory symlink. "
                "For installed Python helpers, run `sh .bstack/package/runtime/launch.sh . SCRIPT` from the project root with a package-relative script path. "
                "Resolve the selected workflow's own bundled references from that workflow file, not this entry directory.\n\n"
                f"This entry selects `{name}` and the dependencies needed for the user's requested deliverable. "
                "Keep that scope. Invoking a planning, explanation, or review skill does not authorize implementation.\n")
        text = wrapper(name, skill["description"], body, manual=not skill["implicit"])
        add(f".agents/skills/{name}/SKILL.md", {"kind": "file", "text": text})
        add(f".agents/skills/{name}/agents/openai.yaml", {"kind": "file", "text": f"policy:\n  allow_implicit_invocation: {str(skill['implicit']).lower()}\n"})
    for host in hosts:
        directory = {"claude": ".claude", "cursor": ".cursor", "grok": ".grok"}.get(host)
        if directory:
            skills = safe_path(project, f"{directory}/skills", follow_leaf=True)
            for name in manifest["public_skills"]:
                if skills == (project / ".agents/skills").resolve():
                    continue
                entry = safe_path(project, f"{directory}/skills/{name}")
                target = os.path.relpath(safe_path(project, f".agents/skills/{name}").resolve(), entry.parent.resolve())
                add(f"{directory}/skills/{name}", {"kind": "link", "target": target})

    instruction = f"Resolve BStack paths from the repository root. Apply `{PACKAGE}/{manifest['entrypoints']['unslop']}` to prose. Read it when its instructions are unavailable.\n"
    if auto:
        instruction += (f"Use `{PACKAGE}/{manifest['entrypoints']['router']}` as the engineering router. Read it in full before substantive engineering work, "
                        "reuse available instructions, and reread after compaction if missing. Continue the active workflow. "
                        "Preserve the router path, active workflow, and next step when compacting.\n")
    else:
        instruction += ("Engineering routing is manual. Load an engineering skill and its needed dependencies only "
                        "when the user explicitly invokes that bstack skill. Poteto Mode selects the engineering router; "
                        "other entries select their named workflow within the user's requested scope. Continue an "
                        "explicitly invoked workflow across turns. Otherwise follow ordinary project guidance without "
                        "activating bstack engineering workflows.\n")
    instruction += (f"Project verification mode: {verification}. Read `{PACKAGE}/{VERIFICATION_POLICY}` "
                    "when changing a feature or fixing a bug.\n")
    add(".bstack/instructions.md", {"kind": "file", "text": "# bstack project instructions\n\n" + instruction})
    body = baseline + "\n\n" + POINTER if baseline else POINTER
    instruction_record = {"kind": "block", "text": marker_block(body), "adopt": True}
    if baseline:
        instruction_record["adopt_from"] = [marker_block(POINTER)]
    add("AGENTS.md", dict(instruction_record), instructions=True)
    if "claude" in hosts:
        claude_path = safe_path(project, "CLAUDE.md", follow_leaf=True)
        claude_key = str(claude_path.relative_to(project))
        agents_import = {"kind": "block", "text": marker_block("@AGENTS.md"), "adopt": True}
        previous = old.get(claude_key)
        imports_agents = previous["text"].strip() == agents_import["text"].strip() if previous else snapshot(claude_path) is None
        shares_agents_file = claude_key in records
        add("CLAUDE.md", agents_import if imports_agents and not shares_agents_file else dict(instruction_record), instructions=True)
    if "cursor" in hosts:
        rule = "---\ndescription: bstack prose and optional engineering routing\nalwaysApply: true\n---\n\n" + POINTER
        add(".cursor/rules/bstack.mdc", {"kind": "file", "text": rule})

    for host in hosts:
        plan = commands[host]
        command, guard = plan["reminder"], plan["guard"]
        if host in PLUGINS:
            for target, template in PLUGINS[host]:
                add(target, {"kind": "file", "text": plugin_source(
                    (capsule_root() / template).read_text(), command, guard, auto)})
        else:
            paths = {"codex": ".codex/hooks.json", "claude": ".claude/settings.json",
                     "cursor": ".cursor/hooks.json", "copilot": ".github/hooks/bstack.json",
                     "grok": ".grok/hooks/bstack.json"}
            config = configuration(host, command, guard, auto, plan["events"])
            entries = config.pop("hooks")
            add(paths[host], {"kind": "json", "entries": entries, "defaults": config})
    if "codex" in hosts:
        relative = ".codex/config.toml"
        path = safe_path(project, relative)
        content = text_snapshot(snapshot(path), path)
        previous = old.get(relative)
        if previous:
            content = without_block(content, previous, path)
        try:
            parsed = tomllib.loads(content)
        except tomllib.TOMLDecodeError as error:
            raise Conflict(f"Malformed Codex TOML: {error}") from error
        features = parsed.get("features", {})
        if not isinstance(features, dict):
            raise Conflict("Codex features must be a TOML table")
        if features.get("hooks") is False:
            if auto:
                raise Conflict("Codex hooks are disabled. Enable them for automatic routing, or install with --auto off; "
                               "the PR guard cannot run while hooks remain disabled")
        elif features.get("hooks") is not True:
            if "features" in parsed:
                add(relative, {"kind": "block", "text": marker_block("hooks = true", "shell"), "anchor": "[features]"})
            else:
                add(relative, {"kind": "block", "text": marker_block("[features]\nhooks = true", "shell")})
    local_ignores(project, records, old, manifest["public_skills"])
    return records


def json_reconcile(content, previous, wanted, path):
    try:
        obj = json.loads(content) if content else {}
    except json.JSONDecodeError as error:
        raise Conflict(f"Malformed host JSON {path}: {error}") from error
    if not isinstance(obj, dict):
        raise Conflict(f"Host configuration must be an object: {path}")
    preserve_empty = previous.get("preserve_empty", False) if previous else bool(content)
    preserve_hooks = previous.get("preserve_hooks", False) if previous else "hooks" in obj
    hooks = obj.get("hooks", {})
    if not isinstance(hooks, dict) or any(not isinstance(v, list) for v in hooks.values()):
        raise Conflict(f"Host hooks must map events to arrays: {path}")
    if previous:
        for event, entries in previous["entries"].items():
            actual = hooks.get(event, [])
            for entry in entries:
                if actual.count(entry) != 1:
                    raise Conflict(f"Managed hook changed or disappeared: {path}:{event}")
                actual.remove(entry)
            if not actual:
                hooks.pop(event, None)
        for key, value in previous.get("owned_defaults", {}).items():
            if obj.get(key) != value:
                raise Conflict(f"Managed configuration key changed: {path}:{key}")
            if not (hooks and key == "version"):
                obj.pop(key)
    if wanted:
        wanted["preserve_empty"] = preserve_empty
        wanted["preserve_hooks"] = preserve_hooks
        owned_defaults = {}
        for key, value in wanted.get("defaults", {}).items():
            if key not in obj:
                obj[key] = value
                owned_defaults[key] = value
            elif obj[key] != value:
                raise Conflict(f"Unsupported host configuration version: {path}:{key}")
        wanted["owned_defaults"] = owned_defaults
        for event, entries in wanted["entries"].items():
            actual = hooks.setdefault(event, [])
            for entry in entries:
                if entry in actual:
                    raise Conflict(f"An unowned identical bstack hook exists: {path}:{event}")
                actual.append(entry)
    if hooks or preserve_hooks:
        obj["hooks"] = hooks
    else:
        obj.pop("hooks", None)
    return json.dumps(obj, indent=2, sort_keys=True) + "\n" if obj or preserve_empty else None


def reconcile(project, previous, desired, restore_missing=(), update_ignore_policy=True):
    changes = {}
    ignore_path = safe_path(project, ".gitignore", follow_leaf=True)
    for relative in sorted(set(previous) | set(desired)):
        path = safe_path(project, relative)
        before = snapshot(path)
        old, new = previous.get(relative), desired.get(relative)
        kind = (old or new)["kind"]
        if old and new and old["kind"] != new["kind"]:
            raise Conflict(f"Managed binding type changed: {relative}")
        if kind == "link":
            if old and before != {"kind": "link", "target": old["target"]}:
                raise Conflict(f"Managed skill link changed or disappeared: {path}")
            if not old and before is not None:
                raise Conflict(f"Existing skill entry would be replaced: {display_path(path)}")
            after = {"kind": "link", "target": new["target"]} if new else None
        else:
            text = text_snapshot(before, path)
            legacy_paths = []
            inherited_ignore = None
            if kind == "block" and path == ignore_path:
                inherited_ignore = legacy_ignore_block(text)
                if inherited_ignore:
                    legacy_paths = sorted(set(inherited_ignore.group(1).splitlines()) - {".bstack/", "/.bstack/"})
                    recorded_ignore = legacy_ignore_block(old["text"]) if old else None
                    if recorded_ignore:
                        old = dict(old)
                        recorded_rules = set(recorded_ignore.group(1).splitlines())
                        recorded_paths = recorded_rules - {".bstack/", "/.bstack/"}
                        private_content = inherited_ignore.group(1) if recorded_rules & {".bstack/", "/.bstack/"} else text
                        if (text.count(old["text"]) != 1 and (legacy_paths or recorded_paths)
                                and re.search(r"(?m)^/?\.bstack/$", private_content)):
                            old["text"] = inherited_ignore.group()
                        if old.get("restore") not in (".bstack/\n", "/.bstack/\n", ".bstack/", "/.bstack/"):
                            old.pop("restore", None)
            if kind == "file":
                if old and text != old["text"]:
                    raise Conflict(f"Managed file changed or disappeared: {path}")
                if not old and before is not None:
                    raise Conflict(f"Existing file would be replaced: {display_path(path)}. Restore this project's .bstack/config.json ownership state or explicitly resolve the collision before setup; copied machine-specific bindings are not adopted automatically")
                output = new["text"] if new else None
            elif kind == "block":
                previous_block = old["text"] if old and not (before is None and relative in restore_missing) else None
                if previous_block is None and new and "ignore_policy" in new:
                    if inherited_ignore:
                        previous_block = inherited_ignore.group()
                    elif new.get("restore") and text.count(new["restore"]) == 1:
                        previous_block = new["restore"]
                if previous_block is None and new and new.get("adopt"):
                    for block in (new["text"], *new.get("adopt_from", [])):
                        if text.count(block) == 1:
                            previous_block = block
                            if block.startswith(BEGIN) and text.partition(block)[0].endswith("\n\n"):
                                previous_block = "\n" + block
                            break
                    if previous_block is None and relative in ("AGENTS.md", "CLAUDE.md"):
                        previous_block = historical_baseline_block(text)
                if previous_block is not None:
                    surrounding = without_block(text, {"text": previous_block}, path)
                    if new:
                        if "bstack:begin" in surrounding or "bstack:end" in surrounding:
                            raise Conflict(f"Unowned or malformed bstack block: {path}")
                        if new["text"].startswith(BEGIN):
                            new["text"] = markdown_block(text.partition(previous_block)[0], new["text"])
                        elif previous_block.startswith("\n") and not new["text"].startswith("\n"):
                            new["text"] = "\n" + new["text"]
                        output = text.replace(previous_block, new["text"], 1)
                    else:
                        output = text.replace(previous_block, old["restore"], 1) if old and old.get("restore") else surrounding or None
                else:
                    output = insert_block(text, new, path) if new else (text or None)
            elif kind == "json":
                output = json_reconcile(text, old, new, path)
            else:
                raise Conflict(f"Unknown managed binding: {kind}")
            if kind == "block" and path == ignore_path:
                if not update_ignore_policy:
                    output = text or None
                elif (new and "ignore_policy" in new) or legacy_paths:
                    rules = new["ignore_policy"] if new and "ignore_policy" in new else {"ignored": [], "visible": []}
                    rules = {**rules, "ignored": [*rules["ignored"], *(path for path in legacy_paths if path not in rules.get("remove", []))]}
                    output = merge_ignore_policy(output or "", rules, path)
            after = {"kind": "file", "data": output.encode(), "mode": before.get("mode", 0o644) if before else 0o644} if output is not None else None
        if before != after:
            changes[relative] = (before, after)
    return changes


def replace(path, value):
    if value is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".bstack-", dir=path.parent)
    temp = Path(temporary)
    try:
        if value["kind"] == "link":
            os.close(fd)
            temp.unlink()
            temp.symlink_to(value["target"])
        else:
            with os.fdopen(fd, "wb") as output:
                output.write(value["data"])
                output.flush()
                os.fsync(output.fileno())
            temp.chmod(value["mode"])
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def apply(project, changes):
    written = []
    try:
        for relative, (before, after) in changes.items():
            path = safe_path(project, relative)
            if snapshot(path) != before:
                raise Conflict(f"File changed during configuration: {path}")
            replace(path, after)
            written.append((path, before))
    except Exception:
        for path, before in reversed(written):
            replace(path, before)
        raise


@contextmanager
def project_lock(project):
    try:
        import fcntl
    except ImportError as error:
        raise Conflict("This runtime currently supports POSIX project configuration only") from error
    descriptor = os.open(project, os.O_RDONLY)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


def retired_setup(project, current):
    directory = ".agents/skills/setup-bstack"
    entry = f"{directory}/SKILL.md"
    policy = f"{directory}/agents/openai.yaml"
    if entry in current["managed"] or ".agents/skills/bstack-setup/SKILL.md" not in current["managed"]:
        return {}
    links = [f".{host}/skills/setup-bstack" for host in ("claude", "cursor", "grok")]
    files = {}
    for relative in (entry, policy, *links):
        path = project / relative
        if not os.path.lexists(path):
            continue
        if relative in links and path.parent.resolve() == (project / ".agents/skills").resolve():
            continue
        if relative in current["managed"] or path.parent.resolve() != path.parent:
            raise Conflict(f"Cannot verify retired setup-bstack path: {relative}")
        files[relative] = snapshot(path)
    if not files:
        return {}
    interpreter = re.search(rb"Run bundled Python helpers with `(/[^`\r\n\0]+)`\.", files.get(entry, {}).get("data", b""))
    if not interpreter:
        raise Conflict(f"Cannot verify retired setup-bstack entry: {entry}")
    package = project / PACKAGE
    source = package / "shared/setup-bstack"
    body = (f"Read `{package}/shared/router/WORKFLOW.md` and `{source}/INSTRUCTIONS.md` in full, then follow the skill under that policy. "
            f"Run bundled Python helpers with `{interpreter[1].decode()}`. Resolve its bundled references from `{source}`, not this generated entry directory.\n\n"
            "This entry selects `setup-bstack` and the dependencies needed for the user's requested deliverable. "
            "Keep that scope. Invoking a planning, explanation, or review skill does not authorize implementation.")
    text = wrapper("setup-bstack", "Configure or check bstack's local project bindings and selected agent tools.", body)
    expected = {
        entry: {"kind": "file", "data": text.encode(), "mode": 0o644},
        policy: {"kind": "file", "data": b"policy:\n  allow_implicit_invocation: false\n", "mode": 0o644},
        **{link: {"kind": "link", "target": "../../.agents/skills/setup-bstack"} for link in links if link in files},
    }
    root = project / directory
    foreign = [p for p in root.rglob("*") if p not in (root / "agents", project / entry, project / policy)
               and not (p.name == ".DS_Store" and stat.S_ISREG(p.lstat().st_mode))]
    if files != expected or foreign:
        raise Conflict(f"Retired setup-bstack files changed or contain other work. Review {directory} and its host links.")
    return files


def package_repairs(project, current, extras, in_place):
    bindings = retired_setup(project, current)
    changes = {path: (value, None) for path, value in bindings.items()}
    retired = list(bindings)
    for name, value in extras.items():
        relative = f"{PACKAGE}/{name}"
        if Path(name).name == ".DS_Store":
            continue
        retired.append(relative)
        if name.endswith(".pyc"):
            backup = f".bstack/quarantined-{os.urandom(8).hex()}-{Path(name).name}.bak"
            changes[backup] = (None, value)
        if in_place:
            changes[relative] = (value, None)
    parents = {parent for name in retired for parent in Path(name).parents if parent.parts}
    if any(os.path.lexists(project / parent / ".git") for parent in parents):
        raise Conflict("Cannot verify tracked files inside a nested Git repository. Review " + ", ".join(retired))
    if retired and any((parent / ".git").is_file() or (parent / ".git/HEAD").exists() for parent in (project, *project.parents)):
        result = subprocess.run(["git", "--literal-pathspecs", "ls-files", "-z", "--", *retired], cwd=project, capture_output=True)
        if result.returncode or result.stdout:
            raise Conflict("Cannot remove tracked files or verify Git ownership. Review " + ", ".join(retired))
    return changes


def github_write_policy(settings):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared/github"))
    try:
        from routes import WritePolicy
        return WritePolicy.from_settings(settings).record()
    finally:
        sys.path.pop(0)


def configure(project, capsule, action, hosts=None, mode=None, verification=None, installation=None, locked=False,
              executable=None, github_writes=None, manifest=None, repairs=None):
    with nullcontext() if locked else project_lock(project):
        current = state_read(project)
        if action != "setup" and not current:
            if action == "uninstall":
                return {"installed": False, "auto": False, "verification": "ask", "hosts": [], "changes": [],
                        **session_guidance(False, [])}
            raise Conflict("bstack is not configured in this project; run setup first")
        if action in ("auto", "verification", "github-writes") and current["capsule"] != str(capsule):
            raise Conflict("Run configuration commands from the installed package")
        old = current["managed"] if current else {}
        if action == "uninstall":
            desired = {}
            state = None
        else:
            if not executable:
                executable, _ = runtime_python(current, select=action == "setup", project=project)
            manifest = manifest or package_check(capsule)
            chosen_hosts = list(dict.fromkeys(hosts if hosts is not None else current["hosts"] if current else DEFAULT_HOSTS))
            enabled = mode if mode is not None else current["auto"] if current else True
            verification_mode = verification if verification is not None else current["verification"] if current else "ask"
            install_kind = installation or (current.get("installation", "external") if current else "external")
            desired = build_records(project, capsule, chosen_hosts, enabled, old, manifest=manifest,
                                    verification=verification_mode)
            if action != "setup":
                ignore_key = str(safe_path(project, ".gitignore", follow_leaf=True).relative_to(project))
                if ignore_key in old:
                    desired[ignore_key] = {**old[ignore_key], "ignore_policy": desired[ignore_key]["ignore_policy"]}
                else:
                    desired.pop(ignore_key, None)
            state = {"schema": SCHEMA, "capsule": PACKAGE, "hosts": chosen_hosts, "auto": enabled,
                     "verification": verification_mode, "managed": desired, "installation": install_kind}
            state.update(github_write_policy(github_writes if github_writes is not None else current or {}))
        restored = missing_instruction_blocks(project, old, desired) if action == "setup" else []
        changes = reconcile(project, old, desired, restore_missing=restored, update_ignore_policy=action in ("setup", "uninstall"))
        if repairs:
            if repairs.keys() & (old.keys() | desired.keys()):
                raise Conflict("Cannot retire a managed binding")
            changes = {**repairs, **changes}
        if action == "setup" and CLAUDE_LOCAL not in old:
            if "claude" in chosen_hosts or local_claude_path(project) and (project / CLAUDE_LOCAL).is_file():
                local_claude_hooks(project, changes)
        template_status = None
        if action == "setup" and PR_TEMPLATE in {entry["path"] for entry in manifest["files"]}:
            existing = existing_pr_templates(project)
            if existing:
                template_status = {
                    "status": "existing",
                    "paths": existing,
                    "bundled": str(capsule / PR_TEMPLATE),
                    "guidance": "Existing PR templates were left unchanged. Ask your agent to compare them with the bundled template and replace the file you choose, or add BStack as a named option.",
                }
            else:
                safe_path(project, PR_TEMPLATE_DESTINATION)
                changes[PR_TEMPLATE_DESTINATION] = (None, {"kind": "file", "data": (capsule / PR_TEMPLATE).read_bytes(), "mode": 0o644})
                template_status = {"status": "created", "path": PR_TEMPLATE_DESTINATION}
        bindings_changed = any(relative not in (".gitignore", PR_TEMPLATE_DESTINATION) for relative in changes)
        if action == "uninstall":
            retained = [p for p in (project / ".bstack").rglob("*")
                        if (p.is_file() or p.is_symlink()) and str(p.relative_to(project)) not in {STATE, *old}]
            if retained:
                ignore = safe_path(project, ".gitignore", follow_leaf=True)
                key = str(ignore.relative_to(project))
                before = snapshot(ignore)
                after = changes.get(key, (before, before))[1]
                text = text_snapshot(after, ignore)
                if not re.search(r"(?m)^/?\.bstack/$", text):
                    text += ("\n" if text and not text.endswith("\n") else "") + ".bstack/\n"
                    changes[key] = (before, {"kind": "file", "data": text.encode(), "mode": before.get("mode", 0o644) if before else 0o644})
        path = safe_path(project, STATE)
        before = snapshot(path)
        after = {"kind": "file", "data": (json.dumps(state, indent=2) + "\n").encode(), "mode": 0o644} if state else None
        if before != after:
            changes[STATE] = (before, after)
        if action == "setup":
            preference = safe_path(project, PYTHON)
            before_runtime = snapshot(preference)
            if before_runtime and before_runtime["kind"] != "file":
                raise Conflict(f"Python runtime preference must not be a symlink: {preference}")
            after_runtime = {"kind": "file", "data": (executable + "\n").encode(), "mode": 0o600}
            if before_runtime != after_runtime:
                changes[PYTHON] = (before_runtime, after_runtime)
        apply(project, changes)
        result = {"installed": state is not None, "auto": state["auto"] if state else False,
                "verification": state["verification"] if state else "ask",
                "hosts": state["hosts"] if state else [], "changes": list(changes),
                **session_guidance(state["auto"] if state else False, state["hosts"] if state else [], bindings_changed,
                                   codex_hooks_disabled(project, state["hosts"]) if state else False)}
        if state:
            result["python"] = executable
            result["github_writes"] = state.get("github_writes", "auto")
            result["github_write_methods"] = state.get("github_write_methods", {})
            report_sharing(result, project, desired, state["hosts"])
        elif IGNORE_BEGIN in text_snapshot(snapshot(safe_path(project, ".gitignore", follow_leaf=True)), project / ".gitignore"):
            result["sharing"] = {"retained_ignore_policy": ".gitignore",
                                 "guidance": "Shared generated-binding ignore rules remain in .gitignore. Review them before reusing those paths for unrelated files."}
        if restored:
            result["recreated_instruction_files"] = restored
            result["recovery_warning"] = ("Recreated the missing instruction file(s) with only bstack's managed block: "
                                          + ", ".join(restored) + ". Bstack cannot recover project guidance that "
                                          "was outside that block; check Git or a backup for it.")
        if template_status:
            result["pr_template"] = template_status
        return result


def install_offline(project, capsule, hosts=None, mode=None, verification=None):
    executable, _ = runtime_python(select=True)
    target = safe_path(project, PACKAGE)
    with project_lock(project):
        current = state_read(project)
        installed_manifest = None
        extras = {}
        repairs = {}
        if target.is_symlink():
            raise Conflict(f"Install will not replace a package symlink: {target}")
        if target.exists():
            if not current or current.get("installation") != "offline" or current["capsule"] != str(target):
                raise Conflict(f"Install will not replace an unowned package: {target}")
            installed_manifest = package_check(target, extras=extras)
            repairs = package_repairs(project, current, extras, target == capsule)
        manifest = installed_manifest if target == capsule else package_check(capsule)
        package_changed = installed_manifest != manifest
        legacy = safe_path(project, ".agents/skills/poteto-mode")
        if current and current.get("installation") == "offline" and current["capsule"] == str(legacy):
            if legacy.is_symlink():
                raise Conflict(f"Owned legacy package became a symlink: {legacy}")
            package_check(legacy, legacy=True)
        else:
            if legacy.is_symlink() or (legacy / "manifest.json").exists():
                raise Conflict("Existing externally installed Poteto Mode is not owned by bstack. "
                               "Remove it using its distributor before setup; its files will not be adopted or deleted")
            legacy = None
        chosen_hosts = list(dict.fromkeys(hosts if hosts is not None else current["hosts"] if current else DEFAULT_HOSTS))
        enabled = mode if mode is not None else current["auto"] if current else True
        verification_mode = verification if verification is not None else current["verification"] if current else "ask"
        previous = current["managed"] if current else {}
        desired = build_records(project, target, chosen_hosts, enabled, previous, manifest=manifest,
                                baseline=read_baseline(capsule, manifest), verification=verification_mode)
        preflight = dict(previous)
        if legacy:
            for relative in desired:
                path = safe_path(project, relative)
                if path.is_relative_to(legacy):
                    before = snapshot(path)
                    if before is not None:
                        preflight[relative] = {"kind": "file", "text": text_snapshot(before, path)}
        reconcile(project, preflight, desired,
                  restore_missing=missing_instruction_blocks(project, preflight, desired))
        if target == capsule:
            result = configure(project, target, "setup", hosts=chosen_hosts, mode=enabled,
                               verification=verification_mode, installation="offline", locked=True, executable=executable,
                               manifest=manifest, repairs=repairs)
            result["installation"] = "offline"
            result["package"] = str(target)
            result["distribution"] = {"source": str(capsule), "installed": str(target),
                                      "version": manifest.get("version"), "manifest_sha256": digest(target / "manifest.json"),
                                      "independent_copy": False}
            return result
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".bstack-install-", dir=target.parent) as temporary:
            staging = Path(temporary) / "package"
            staging.mkdir()
            for entry in manifest["files"]:
                source = capsule / entry["path"]
                destination = staging / entry["path"]
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
            shutil.copy2(capsule / "manifest.json", staging / "manifest.json")
            for name, value in extras.items():
                if Path(name).name == ".DS_Store":
                    replace(staging / name, value)
            package_check(staging)
            backup = Path(temporary) / "previous"
            old_legacy = Path(temporary) / "legacy"
            try:
                if target.exists():
                    os.replace(target, backup)
                    displaced = {}
                    if package_check(backup, extras=displaced) != installed_manifest or displaced != extras:
                        raise Conflict("Package changed during setup")
                if legacy:
                    os.replace(legacy, old_legacy)
                os.replace(staging, target)
                result = configure(project, target, "setup", hosts=chosen_hosts, mode=enabled,
                                   verification=verification_mode, installation="offline", locked=True, executable=executable,
                                   repairs=repairs)
            except Exception:
                if not staging.exists() and target.exists():
                    shutil.rmtree(target)
                if backup.exists():
                    os.replace(backup, target)
                if old_legacy.exists():
                    if legacy.exists():
                        shutil.rmtree(legacy)
                    os.replace(old_legacy, legacy)
                raise
        result["installation"] = "offline"
        result["package"] = str(target)
        result["source"] = "bundled-files-only"
        removed = [f"{PACKAGE}/{name}" for name in extras if Path(name).name != ".DS_Store"]
        if removed:
            result["changes"].extend(removed)
        if capsule.is_relative_to(project) and capsule != project:
            installers = result["sharing"]["installer_paths"]
            source_path = str(capsule.relative_to(project))
            if source_path not in installers:
                installers.append(source_path)
        result["distribution"] = {"source": str(capsule), "installed": str(target),
                                  "version": manifest.get("version"), "manifest_sha256": digest(target / "manifest.json"),
                                  "independent_copy": True,
                                  "guidance": "The installed package is independent. Keep or remove the source through its distributor."}
        result.update(session_guidance(result["auto"], result["hosts"], result["fresh_session_required"] or package_changed or bool(removed),
                                       codex_hooks_disabled(project, result["hosts"])))
        return result


def uninstall_package(project, capsule):
    with project_lock(project):
        current = state_read(project)
        if not current or current.get("installation") != "offline":
            return configure(project, capsule, "uninstall", locked=True)
        owned = safe_path(project, PACKAGE)
        legacy = safe_path(project, ".agents/skills/poteto-mode")
        if current["capsule"] not in (str(owned), str(legacy)):
            raise Conflict("Owned package location is unsupported; no package files were removed")
        owned = owned if current["capsule"] == str(owned) else legacy
        if owned.is_symlink():
            raise Conflict(f"Owned package became a symlink: {owned}")
        package_check(owned, legacy=owned == legacy)
        reconcile(project, current["managed"], {})
        with tempfile.TemporaryDirectory(prefix=".bstack-uninstall-", dir=project) as temporary:
            backup = Path(temporary) / "package"
            os.replace(owned, backup)
            try:
                result = configure(project, capsule, "uninstall", locked=True)
            except Exception:
                os.replace(backup, owned)
                raise
        result["package_removed"] = True
        result.update(session_guidance(False, [], True))
        return result


def status(project, capsule, check=False):
    current = state_read(project)
    result = {"installed": current is not None, "auto": current["auto"] if current else False,
              "verification": current["verification"] if current else "ask",
              "github_writes": (current or {}).get("github_writes", "auto"),
              "github_write_methods": (current or {}).get("github_write_methods", {}),
              "project": str(project), "hosts": current["hosts"] if current else [],
              "package": current["capsule"] if current else str(capsule),
              **session_guidance(current["auto"] if current else False, current["hosts"] if current else [],
                                 codex_disabled=codex_hooks_disabled(project, current["hosts"]) if current else False)}
    if check:
        manifest = package_check(capsule)
        github_write_policy(current or {})
        if current:
            if current["capsule"] != str(capsule):
                raise Conflict("This command is from another package location; run the installed package command")
            if retired_setup(project, current):
                raise Conflict(f"Retired setup-bstack bindings remain. Run {SETUP_COMMAND}.")
            executable, reported = runtime_python(current, project=project)
            expected = build_records(project, capsule, current["hosts"], current["auto"], current["managed"],
                                     manifest=manifest, verification=current["verification"])
            changes = reconcile(project, current["managed"], expected, update_ignore_policy=False)
            if changes:
                raise Conflict("Bindings need setup reconciliation: " + ", ".join(changes))
            result["python"] = executable
            result["hook_commands"] = probe_commands(project, hook_commands(current["hosts"], current["auto"], manifest["entrypoints"]["controller"]),
                                                     current["auto"], reported)
            report_sharing(result, project, expected, current["hosts"])
        result["package_integrity"] = "passed"
        result.setdefault("bindings", "passed" if current else "not_configured")
    return result


def package_warning(host, event):
    message = ("BStack skipped its reminder because the installed package failed verification. "
               f"From the project root run {SETUP_COMMAND} with Python 3.11 or newer. "
               "If setup reports local changes, review them and restore the shared package before retrying.")
    if host == "claude":
        return {"systemMessage": message}
    if not event:
        try:
            payload = json.load(sys.stdin)
            if isinstance(payload, dict):
                event = payload.get("hook_event_name") or payload.get("hookEventName")
        except ValueError:
            pass
    if host == "cursor":
        if event == "beforeSubmitPrompt":
            return {"continue": True}
        return {"additional_context": message} if event in ("sessionStart", "postToolUse") else {}
    if host == "grok":
        if event not in ("PostToolUse", "post_tool_use"):
            return {}
        event = "PostToolUse"
    if event in ("SessionStart", "UserPromptSubmit", "SubagentStart", "PostToolUse"):
        return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": message}}
    if host == "codex":
        return {}
    return {"additionalContext": message}


def run_hook(project, capsule, host, event=None, probe=False):
    if not probe:
        current = state_read(project)
        if not current or not current["auto"] or host not in current["hosts"]:
            print("{}")
            return 0
        if current["capsule"] != str(capsule):
            print("{}")
            print("bstack stale hook ignored; run setup from the installed package", file=sys.stderr)
            return 0
    try:
        manifest = package_check(capsule)
    except (OSError, ValueError) as error:
        if probe:
            raise
        print(str(error), file=sys.stderr)
        print(json.dumps(package_warning(host, event)))
        return 0
    path = capsule / manifest["entrypoints"]["reminder"]
    spec = importlib.util.spec_from_file_location("bstack_reminder", path)
    module = importlib.util.module_from_spec(spec)
    bytecode = sys.dont_write_bytecode
    try:
        sys.dont_write_bytecode = True
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = bytecode
    if probe:
        print(json.dumps({"host": host, "purpose": "reminder", "python": os.path.abspath(sys.executable)}))
        return 0
    module.ROOT = project
    module.ROUTER = capsule / manifest["entrypoints"]["router"]
    module.TEMPLATE = capsule / "runtime/reminder.txt"
    original = sys.argv
    try:
        sys.argv = [str(path), "--host", host, *(["--event", event] if event else [])]
        return module.main()
    finally:
        sys.argv = original


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("install", "setup"):
        setup = commands.add_parser(name)
        setup.add_argument("--hosts", nargs="+", choices=HOSTS)
        setup.add_argument("--auto", choices=("on", "off"), help="Override automatic routing; new projects default on")
        setup.add_argument("--verification", choices=VERIFICATION_MODES,
                           help="Project verifier lifecycle; new projects default ask")
    auto = commands.add_parser("auto")
    auto.add_argument("mode", choices=("on", "off", "status"))
    writes = commands.add_parser("github-writes", help="Set the shared GitHub write policy without changing read routes")
    writes.add_argument("mode", choices=("mcp", "auto", "off", "status"))
    writes.add_argument("--allow", action="append", default=[], metavar="OP=METHOD,...",
                        help="Replace write restrictions in auto mode. Repeat for each operation or use OP=off.")
    verification = commands.add_parser("verification")
    verification.add_argument("mode", choices=(*VERIFICATION_MODES, "status"))
    memory = commands.add_parser("memory", help="Set up or inspect optional user-wide memory")
    memory.add_argument("mode", choices=("setup", "status"))
    memory.add_argument("--home", type=Path, help="Disposable test home; ignores native app directory overrides")
    memory.add_argument("--apply-plan", help="Apply the unchanged reviewed memory setup plan")
    doctor = commands.add_parser("doctor")
    doctor.add_argument("--live", action="store_true", help="Run short inference checks for the selected workflow")
    doctor.add_argument("--workflow", choices=("review-pr", "grilling", "to-pr"))
    cleanup = commands.add_parser("cleanup-claude-hooks", allow_abbrev=False, help="Preview legacy Claude hook removal in this checkout")
    cleanup.add_argument("--apply", action="store_true", help="Remove only recognized, inactive private hooks")
    commands.add_parser("uninstall")
    hook = commands.add_parser("hook")
    hook.add_argument("--host", required=True, choices=HOSTS)
    hook.add_argument("--event")
    hook.add_argument("--probe", action="store_true", help="Check startup without delivering a reminder")
    for command in commands.choices.values():
        command.add_argument("--project", type=Path, default=Path.cwd())
    args = parser.parse_args()
    try:
        capsule = capsule_root()
        if args.command == "memory":
            manifest = package_check(capsule)
            helper = manifest.get("entrypoints", {}).get("memory")
            if not helper or helper not in {entry["path"] for entry in manifest["files"]}:
                raise Conflict("This package does not include portable memory setup")
            if args.mode == "status" and args.apply_plan:
                raise Conflict("--apply-plan is only valid for memory setup")
            command = [sys.executable, "-B", str(capsule / helper), args.mode]
            if args.home is not None:
                command.extend(["--home", str(args.home)])
            if args.apply_plan:
                command.extend(["--apply-plan", args.apply_plan])
            return subprocess.run(command, check=False).returncode
        project = args.project.expanduser().resolve()
        if not project.is_dir():
            raise Conflict(f"Project directory does not exist: {project}")
        if args.command == "hook":
            return run_hook(project, capsule, args.host, args.event, probe=args.probe)
        if args.command in ("install", "setup"):
            result = install_offline(project, capsule, hosts=args.hosts,
                                     mode=None if args.auto is None else args.auto == "on",
                                     verification=args.verification)
        elif args.command == "cleanup-claude-hooks":
            result = cleanup_claude_hooks(project, capsule, args.apply)
        elif args.command == "uninstall":
            result = uninstall_package(project, capsule)
        elif args.command == "doctor":
            result = status(project, capsule, check=True)
            helper = capsule / "shared/model_cli.py"
            if helper.is_file():
                spec = importlib.util.spec_from_file_location("bstack_model_cli", helper)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                try:
                    result["models"] = module.diagnose(project, args.workflow, args.live)
                except module.ModelCLIError as error:
                    result["models"] = {"status": "needs_setup", "reason": str(error), "live": args.live}
            else:
                result["models"] = {"status": "needs_setup", "reason": "This package has no model CLI doctor; upgrade BStack.", "live": args.live}
        elif args.command == "github-writes" and args.allow and args.mode != "auto":
            raise Conflict("Use --allow with github-writes auto")
        elif args.mode == "status":
            result = status(project, capsule)
        elif args.command == "github-writes":
            methods = {}
            for limit in args.allow:
                operation, separator, names = limit.partition("=")
                if not separator or operation in methods:
                    raise Conflict("Use --allow OP=METHOD,... once per operation")
                methods[operation] = [] if names == "off" else names.split(",")
            result = configure(project, capsule, args.command,
                               github_writes={"github_writes": args.mode, "github_write_methods": methods})
        else:
            result = (configure(project, capsule, "auto", mode=args.mode == "on") if args.command == "auto"
                      else configure(project, capsule, "verification", verification=args.mode))
        print(json.dumps(result, indent=2))
        if args.command == "doctor" and result["bindings"] == "conflict":
            return 1
        return 1 if args.command == "doctor" and args.live and result["models"]["status"] != "passed" else 0
    except (Conflict, OSError, ValueError) as error:
        print(json.dumps({"error": str(error)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
