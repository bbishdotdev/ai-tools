#!/usr/bin/env python3
"""Assemble and check the reviewed, self-contained bstack consumer release."""
import argparse
from dataclasses import dataclass, replace
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import posixpath
import re
import shutil
import stat
import sys
import tempfile
import zipfile

import layers


ROOT = Path(__file__).resolve().parents[1]
BUNDLE = "bstack"
TRANSPORT = "skills-sh/install-bstack"
ROUTER = "shared/router/WORKFLOW.md"
UNSLOP = "shared/unslop/INSTRUCTIONS.md"
LINK = re.compile(r"(\[[^\]\n]*\]\()([^\s)]+)(\))")
CODE = re.compile(r"`([^`\n]+)`")
PSTACK_PATH = re.compile(r"(?<![\w/])pstack/(?:skills|agents)/[A-Za-z0-9_./-]+")
SUPPORT_PATH = re.compile(r"(?<![\w/.])(?:scripts|references|playbooks)/[A-Za-z0-9_./-]+")
ENTRYPOINTS = {
    "installer": "SKILL.md",
    "mode": "engineering/poteto-mode/INSTRUCTIONS.md",
    "router": ROUTER,
    "unslop": UNSLOP,
    "setup": "shared/bstack-setup/INSTRUCTIONS.md",
    "index": "index.json",
    "controller": "scripts/bstack.py",
    "reminder": "runtime/reminder.py",
    "verification": "shared/verify-bstack/INSTRUCTIONS.md",
    "workspace": "workspace/cli.py",
    "workflow": "shared/workflow.py",
    "model_cli": "shared/model_cli.py",
    "pull_requests": "github/pr.py",
    "pr_review": "engineering/review-pr/scripts/review.py",
    "pr_resolution": "engineering/resolve-pr/scripts/feedback.py",
    "memory": "shared/memory/scripts/portable.py",
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def json_bytes(value):
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


@dataclass(frozen=True)
class Asset:
    data: bytes
    mode: int
    source: str
    source_sha256: str
    transforms: tuple = ()

    def record(self, path):
        return {"path": path, "sha256": sha(self.data), "mode": self.mode,
                "source": self.source, "source_sha256": self.source_sha256,
                "transforms": list(self.transforms)}


def source_asset(relative, root=ROOT):
    if PurePosixPath(relative).is_absolute() or ".." in PurePosixPath(relative).parts:
        raise ValueError(f"Unsafe source path: {relative}")
    path = root.parent / relative
    for ancestor in (path, *path.parents):
        if ancestor == root.parent:
            break
        if ancestor.is_symlink():
            raise ValueError(f"Symlink source is not a release input: {relative}")
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Expected regular source file: {relative}")
    data = path.read_bytes()
    return Asset(data, stat.S_IMODE(path.stat().st_mode), relative, sha(data))


def generated_asset(data, source="bstack/scripts/package.py", root=ROOT, transforms=()):
    origin = source_asset(source, root)
    return Asset(data if isinstance(data, bytes) else data.encode(), 0o644,
                 origin.source, origin.source_sha256, tuple(transforms))


def package_path(source, upstream):
    if source.startswith("shared/skills/memory-policy/"):
        tail = source.removeprefix("shared/skills/memory-policy/")
        return "shared/memory/" + ("WORKFLOW.md" if tail == "SKILL.md" else tail)
    if source == "shared/rules/memory-policy.md":
        return "shared/memory/policy.md"
    if source.startswith(upstream + "/skills/"):
        tail = source[len(upstream + "/skills/"):]
        name = tail.split("/", 1)[0]
        path = PurePosixPath("engineering") / ("principles" if name.startswith("principle-") else "") / tail
        if path.name == "SKILL.md" and (name.startswith("principle-") or name == "poteto-mode"):
            path = path.with_name("WORKFLOW.md")
        elif path.name == "SKILL.md":
            path = path.with_name("INSTRUCTIONS.md")
        return str(path)
    if source.startswith(upstream + "/agents/"):
        return "engineering/agents/" + source[len(upstream + "/agents/"):]
    path = PurePosixPath(source.replace("sdlc/skills/", "sdlc/", 1).replace("shared/skills/", "shared/", 1).replace("shared/bstack-router/", "shared/router/", 1))
    if str(path) == "shared/router/SKILL.md":
        path = path.with_name("WORKFLOW.md")
    elif path.name == "SKILL.md":
        path = path.with_name("INSTRUCTIONS.md")
    return str(path)


def local_target(source, target, mapping):
    base, separator, anchor = target.partition("#")
    if not base or ":" in base or base.startswith(("/", "~")):
        return None
    if base.startswith("bstack/"):
        canonical = base[len("bstack/"):]
    elif base.startswith("pstack/"):
        canonical = base
    else:
        canonical = posixpath.normpath(posixpath.join(posixpath.dirname(source), base))
    result = mapping.get(canonical)
    if result is None and base.startswith(("scripts/", "references/", "playbooks/")) and "/skills/" in source:
        prefix, skill = source.split("/skills/", 1)
        skill_root = prefix + "/skills/" + skill.split("/", 1)[0]
        result = mapping.get(skill_root + "/" + base)
    if result is None:
        prefix = canonical.rstrip("/") + "/"
        children = [path for path in mapping if path.startswith(prefix)]
        if children:
            destinations = {str(PurePosixPath(mapping[path]).parents[len(PurePosixPath(path[len(prefix):]).parts) - 1])
                            for path in children}
            if len(destinations) == 1:
                result = destinations.pop() + "/"
    return result + (separator + anchor if separator else "") if result else None


def relative_target(destination, target):
    path, separator, anchor = target.partition("#")
    result = posixpath.relpath(path, posixpath.dirname(destination))
    return result + ("/" if path.endswith("/") and not result.endswith("/") else "") + (separator + anchor if separator else "")


def transform_markdown(asset, source, destination, mapping, policy=False):
    text = asset.data.decode()
    changed = []

    if destination == "engineering/poteto-mode/WORKFLOW.md":
        retired = ("- Any PR-status request →", "- Asked to land or ship a green stack →",
                   "- **Babysit.**", "- **Shipping.**", "- **Orchestrate.**",
                   "- **Autopilot-full.**", "- **Autopilot-stack.**",
                   "- **Multi-phase or multi-PR plan.**", "- **Worktree and simulator cleanup.**")
        lines = text.splitlines()
        for prefix in retired:
            if sum(line.startswith(prefix) for line in lines) != 1:
                raise ValueError("Review changed quarantined router branch: " + prefix)
        lines = [line for line in lines if not line.startswith(retired)]
        text = "\n".join(lines) + "\n"
        old = " A standing project-scale program (multi-day, many stacked PRs, a fleet of subagents under one coordinator) routes to **Orchestrate** instead. figure-it-out designs one bespoke run, orchestrate runs the program."
        if old not in text:
            raise ValueError("Review changed Orchestrate router fallback")
        text = text.replace(old, "")
        old = "- Bugbot or the agentic security review commented → skeptical posture. They catch real bugs and also file non-issues and nitpicks, so assess each on its merits and dismiss noise with a concrete reason instead of churning code. Triage fix / dismiss / ask per `references/bugbot-triage.md`."
        if old not in text:
            raise ValueError("Review changed review-feedback route")
        text = text.replace(old, "- Review feedback on your PR → use bstack's resolve-pr entry. Test each claim against evidence and scope before changing code.")
        changed.append("remove-quarantined-router-branches")

    def link(match):
        target = local_target(source, match[2], mapping)
        if target is None:
            return match[0]
        value = relative_target(destination, target)
        return match[1] + value + match[3]

    rewritten = LINK.sub(link, text)
    if rewritten != text:
        changed.append("rewrite-local-markdown-links")
    text = rewritten

    def code(match):
        value = match[1]
        if "/" in value and " " not in value:
            target = local_target(source, value, mapping)
            if target:
                return "`" + relative_target(destination, target) + "`"
        return match[0]

    rewritten = CODE.sub(code, text)
    if rewritten != text:
        changed.append("rewrite-concrete-code-paths")
    text = rewritten

    def upstream_path(match):
        target = local_target(source, match[0], mapping)
        return relative_target(destination, target) if target else match[0]

    # Installed dependencies may be outside the consumer's Git history.
    def git_read(match):
        target = local_target(source, match[1], mapping)
        return "cat " + relative_target(destination, target) if target else match[0]

    rewritten = re.sub(r"git show origin/main:(pstack/(?:skills|agents)/[A-Za-z0-9_./-]+)", git_read, text)
    if rewritten != text:
        changed.append("replace-upstream-git-read-with-installed-file-read")
    text = rewritten
    rewritten = PSTACK_PATH.sub(upstream_path, text)
    if rewritten != text:
        changed.append("rewrite-concrete-upstream-paths")
    text = rewritten
    rewritten = SUPPORT_PATH.sub(upstream_path, text)
    if rewritten != text:
        changed.append("rewrite-skill-root-support-paths")
    text = rewritten
    if destination == "engineering/typescript-best-practices/references/patterns.md":
        text = text.replace("in `SKILL.md`", "in `../INSTRUCTIONS.md`")
        changed.append("rewrite-known-parent-workflow-reference")
    if not source.startswith("upstream/"):
        rewritten = re.sub(r"(?m)^(  attribution:) .+$", r"\1 " + relative_target(destination, "ATTRIBUTION.md"), text)
        if rewritten != text:
            changed.append("rewrite-attribution-metadata")
        text = rewritten
    if policy:
        banner = (
            "> This packaged dependency follows [bstack's policy](" + relative_target(destination, ROUTER) + "). "
            "Read or reuse that policy before following these instructions. Resolve skill names through the "
            "[workflow index](" + relative_target(destination, "index.json") + "). "
            "Use bundled workflows and replacements; do not fetch upstream latest. "
            "Resolve packaged paths relative to this document; use resolved helper paths from the consumer project.\n\n"
        )
        if text.startswith("---\n"):
            boundary = text.find("\n---\n", 4)
            if boundary == -1:
                raise ValueError(f"Unclosed frontmatter: {source}")
            boundary += len("\n---\n")
            text = text[:boundary] + "\n" + banner + text[boundary:].lstrip("\n")
        else:
            text = banner + text
        changed.append("bind-bstack-policy")
    if source.endswith("/SKILL.md") and destination.endswith(("/WORKFLOW.md", "/INSTRUCTIONS.md")):
        changed.append("private-workflow-filename")
    return replace(asset, data=text.encode(), transforms=asset.transforms + tuple(changed))


def attribution_asset(root, mapping, sources):
    asset = source_asset("bstack/ATTRIBUTION.md", root)
    text = asset.data.decode()
    origins = {}
    for manifest in sources.values():
        for entry in manifest["files"]:
            source = manifest["destination"] + "/" + entry["path"]
            origins[source] = (manifest["repository"] + "/blob/" + manifest["commit"] + "/"
                               + layers.candidate_path(manifest, entry))
            if PurePosixPath(entry["path"]).name == "LICENSE" or entry["path"].startswith("licenses/"):
                notice = source_asset("bstack/" + source, root).data.decode().strip()
                if notice not in text:
                    raise ValueError("Canonical attribution is missing the complete notice: " + source)

    def link(match):
        target = local_target("ATTRIBUTION.md", match[2], mapping)
        if target is not None:
            return match[1] + target + match[3]
        path, separator, anchor = match[2].partition("#")
        if not path or ":" in path:
            return match[0]
        path = posixpath.normpath(path)
        if path in origins:
            return match[1] + origins[path] + (separator + anchor if separator else "") + match[3]
        label = match[1][1:-2]
        return label + " (`" + posixpath.normpath("bstack/" + path) + "`, source repository only)"

    return replace(asset, data=LINK.sub(link, text).encode(), transforms=("render-canonical-attribution-links",))


def public_skill(asset, name, implicit=False):
    text = asset.data.decode()
    header, body = text[4:].split("\n---\n", 1)
    header = re.sub(r"(?m)^name:.*$", "name: " + name, header)
    match = re.search(r"(?m)^description: (.+)$", header)
    if match is None:
        raise ValueError("Public skill needs a description: " + asset.source)
    description = match[1]
    if description in (">", ">-", "|", "|-"):
        description = " ".join(re.findall(r"^  (.+)$", header[match.end():], re.MULTILINE))
    elif description.startswith('"'):
        description = json.loads(description)
    elif description.startswith("'"):
        description = description[1:-1].replace("''", "'")
    invocation = "disable-model-invocation: " + str(not implicit).lower()
    if re.search(r"(?m)^disable-model-invocation:", header):
        header = re.sub(r"(?m)^disable-model-invocation:.*$", invocation, header)
    else:
        header += "\n" + invocation
    return replace(asset, data=("---\n" + header + "\n---\n" + body).encode(),
                   transforms=asset.transforms + ("public-skill-invocation-policy",)), description


def archive(assets):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for path, asset in sorted(assets.items()):
            entry = zipfile.ZipInfo(path, date_time=(1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = (stat.S_IFREG | asset.mode) << 16
            entry.compress_type = zipfile.ZIP_DEFLATED
            bundle.writestr(entry, asset.data)
    return output.getvalue()


def assemble(root=ROOT):
    checked = layers.check(root)
    if checked["errors"]:
        raise ValueError("Source layers are invalid: " + "; ".join(checked["errors"]))
    selection = json.loads((root / "package/selection.json").read_text())
    if selection.get("schema_version") != 1 or selection.get("name") != "bstack":
        raise ValueError("Unsupported release selection")
    if len(selection["skills"]) != len(set(selection["skills"])):
        raise ValueError("Duplicate skill selection")
    _, sources = layers.load(root)
    pinned = sources["pstack"]
    upstream = pinned["destination"]
    selected = []
    quarantined = selection.get("quarantined_playbooks", {})
    for skill in selection["skills"]:
        directory = layers.safe_path(root, upstream + "/skills/" + skill)
        if not (directory / "SKILL.md").is_file():
            raise ValueError(f"Selected workflow missing: {skill}")
        selected.extend(upstream + "/skills/" + skill + "/" + path for path in sorted(layers.tree_files(directory))
                        if not (skill == "poteto-mode" and (
                            path.startswith("scripts/") or path == "references/bugbot-triage.md"
                            or path.startswith("playbooks/") and PurePosixPath(path).stem in quarantined)))
    selected.extend(upstream + "/agents/" + agent for agent in selection["agents"])
    playbook_root = upstream + "/skills/poteto-mode/playbooks/"
    playbook_overrides = {
        playbook_root + "prototype.md": "engineering/prototype/WORKFLOW.md",
        playbook_root + "opening-a-pr.md": "engineering/to-pr/SKILL.md",
        playbook_root + "eval.md": "shared/skills/bstack-router/playbooks/eval.md",
    }
    for source in playbook_overrides:
        selected.remove(source)
    for name, source in selection["owned_skills"].items():
        directory = layers.safe_path(root, source)
        if not (directory / "SKILL.md").is_file():
            raise ValueError("Selected owned skill missing: " + name)
        selected.extend(source + "/" + path for path in sorted(layers.tree_files(directory))
                        if not path.startswith("agents/") and path != "REVIEW.md"
                        and "__pycache__" not in PurePosixPath(path).parts and not path.endswith((".pyc", ".pyo")))
    selected.extend(selection["owned_resources"])
    memory = "shared/skills/memory-policy"
    selected.extend(memory + "/" + path for path in sorted(layers.tree_files(root / memory))
                    if path == "SKILL.md" or path.startswith("references/")
                    or path.startswith("scripts/") and path.endswith(".py")
                    and "__pycache__" not in PurePosixPath(path).parts
                    and path not in ("scripts/install.py", "scripts/status.py"))
    selected.append("shared/rules/memory-policy.md")
    for directory in ("workspace/wayfinder", "workspace/assets"):
        selected.extend(directory + "/" + path for path in sorted(layers.tree_files(root / directory))
                        if "__pycache__" not in PurePosixPath(path).parts
                        and (directory.endswith("assets") or path.endswith(".py")))
    for skill in ("bstack-router", "unslop"):
        directory = root / "shared/skills" / skill
        selected.extend("shared/skills/" + skill + "/" + path for path in sorted(layers.tree_files(directory))
                        if not path.startswith("agents/"))
    selected.extend("shared/skills/verify-bstack/scripts/" + name
                    for name in ("installation.py", "verify.py", "fallback.py", "codex_hooks.py"))
    mapping = {source: package_path(source, upstream) for source in selected}
    for source, owned in playbook_overrides.items():
        mapping[source] = mapping[owned]
    for name, source in selection["owned_skills"].items():
        upstream_entry = upstream + "/skills/" + name + "/SKILL.md"
        owned_entry = source + "/SKILL.md"
        if upstream_entry not in mapping and (root / upstream_entry).is_file():
            mapping[upstream_entry] = mapping[owned_entry]
    mapping.update({
        upstream + "/skills/unslop/SKILL.md": UNSLOP,
        upstream + "/skills/setup-pstack/SKILL.md": ENTRYPOINTS["setup"],
        "ATTRIBUTION.md": "ATTRIBUTION.md",
        "../LICENSE": "LICENSE",
        "layers.json": "layers.json",
    })
    for manifest in (sources["matt-pocock-sdlc"], sources["matt-pocock-handoff"], sources["matt-pocock-dependencies"]):
        for entry in manifest["files"]:
            parts = PurePosixPath(entry["path"]).parts
            if len(parts) < 3 or parts[0] != "skills":
                continue
            name = parts[1]
            if name == "setup-matt-pocock-skills":
                target = ENTRYPOINTS["setup"] if parts[-1] == "SKILL.md" else None
            else:
                owned = selection["owned_skills"].get(name)
                tail = "/".join(parts[2:])
                if name == "prototype":
                    tail = {"UI.md": "references/ui.md", "LOGIC.md": "references/logic.md"}.get(tail, tail)
                target = mapping.get(owned + "/" + tail) if owned else None
            if target:
                mapping[manifest["destination"] + "/" + entry["path"]] = target
    mapping.update({"pstack/" + source[len(upstream) + 1:]: target for source, target in list(mapping.items())
                    if source.startswith(upstream + "/")})
    assets = {}
    for source in selected:
        destination = mapping[source]
        asset = source_asset("bstack/" + source, root)
        if source.endswith(".md"):
            asset = transform_markdown(asset, source, destination, mapping, policy=source.startswith(upstream + "/"))
        assets[destination] = asset

    for template, target in (("SKILL.md", ENTRYPOINTS["mode"]), ("folder-install.md", ENTRYPOINTS["installer"]),
                             ("README.md", "README.md"),
                             ("setup.md", ENTRYPOINTS["setup"]),
                             ("auto.md", "shared/bstack-auto/INSTRUCTIONS.md"),
                             ("verify.md", ENTRYPOINTS["verification"])):
        asset = source_asset("bstack/package/templates/" + template, root)
        data = asset.data.decode().replace("@VERSION@", selection["version"]).replace("@PSTACK_COMMIT@", pinned["commit"])
        assets[target] = replace(asset, data=data.encode(), transforms=("render-release-template",))
    assets["ATTRIBUTION.md"] = attribution_asset(root, mapping, sources)
    for source, target in (("LICENSE", "LICENSE"),
                           ("bstack/package/runtime.py", ENTRYPOINTS["controller"]),
                           ("bstack/package/launch.sh", "runtime/launch.sh"),
                           ("bstack/shared/host_hooks.py", "shared/host_hooks.py"),
                           ("bstack/shared/router/hook.py", ENTRYPOINTS["reminder"]),
                           ("bstack/shared/router/reminder.txt", "runtime/reminder.txt"),
                           ("bstack/shared/router/opencode-plugin.js", "runtime/opencode-plugin.js"),
                           ("bstack/shared/router/opencode-plugin-v2.js", "runtime/opencode-plugin-v2.js"),
                           ("bstack/shared/router/amp-plugin.ts", "runtime/amp-plugin.ts")):
        assets[target] = source_asset(source, root)
    skills = {skill: mapping[upstream + "/skills/" + skill + "/SKILL.md"] for skill in selection["skills"]}
    skills.update({name: mapping[source + "/SKILL.md"] for name, source in selection["owned_skills"].items()})
    skills.update({"poteto-mode": ENTRYPOINTS["mode"], "bstack-router": ROUTER, "unslop": UNSLOP,
                   "setup-pstack": ENTRYPOINTS["setup"], "bstack-setup": ENTRYPOINTS["setup"],
                   "setup-matt-pocock-skills": ENTRYPOINTS["setup"],
                   "bstack-auto": "shared/bstack-auto/INSTRUCTIONS.md",
                   "verify-bstack": ENTRYPOINTS["verification"]})
    public = {}
    public_names = [name for name in selection["skills"] if not name.startswith("principle-")]
    available = public_names + list(selection["owned_skills"]) + ["unslop", "bstack-setup", "bstack-auto", "verify-bstack"]
    implicit_skills = selection.get("implicit_skills", [])
    if not isinstance(implicit_skills, list) or len(implicit_skills) != len(set(implicit_skills)) or not set(implicit_skills) <= set(available):
        raise ValueError("implicit_skills must list unique public skill names")
    for name in available:
        path = skills[name]
        implicit = name in implicit_skills
        assets[path], description = public_skill(assets[path], name, implicit)
        public[name] = {"path": path, "description": description, "implicit": implicit}
        metadata = str(PurePosixPath(path).parent / "agents/openai.yaml")
        assets[metadata] = generated_asset(
            "policy:\n  allow_implicit_invocation: " + str(implicit).lower() + "\n",
            root=root, transforms=("public-skill-invocation-policy",))
    installer = assets[ENTRYPOINTS["installer"]]
    dependencies = "\n".join("    - " + json.dumps("./" + record["path"]) for record in public.values())
    assets[ENTRYPOINTS["installer"]] = replace(
        installer, data=installer.data.decode().replace("@DEPENDENCIES@", dependencies).encode(),
        transforms=(*installer.transforms, "public-skill-dependencies"))
    agents = {Path(agent).stem: mapping[upstream + "/agents/" + agent] for agent in selection["agents"]}
    all_playbooks = {PurePosixPath(source).stem: target for source, target in mapping.items()
                     if source.startswith(playbook_root) and source.endswith(".md")}
    source_playbooks = {path.stem for path in (root / playbook_root).glob("*.md")}
    if not isinstance(quarantined, dict) or not set(quarantined) <= source_playbooks or any(
        not isinstance(reason, str) or not reason.strip() for reason in quarantined.values()
    ):
        raise ValueError("quarantined_playbooks must name pinned playbooks with reasons")
    playbooks = all_playbooks
    index = {"schema_version": 2, "paths_relative_to": "package", "policy": ROUTER,
             "skills": skills, "agents": agents, "playbooks": playbooks,
             "quarantined_playbooks": quarantined,
             "workspace": {"cli": ENTRYPOINTS["workspace"], "operations": "workspace/OPERATIONS.md"},
             "workflow": ENTRYPOINTS["workflow"],
             "pull_requests": {"cli": ENTRYPOINTS["pull_requests"], "template": "github/pull_request_template.md"},
             "pull_request_reviews": {"cli": ENTRYPOINTS["pr_review"]},
             "pull_request_resolutions": {"cli": ENTRYPOINTS["pr_resolution"]},
             "memory": {"cli": ENTRYPOINTS["memory"], "policy": "shared/memory/WORKFLOW.md"},
             "upstream_router": mapping[upstream + "/skills/poteto-mode/SKILL.md"]}
    assets["index.json"] = generated_asset(json_bytes(index), "bstack/package/selection.json", root,
                                                   ("resolve-selected-workflows-and-overrides",))
    layer_summary = {"schema_version": 1, "package": "bstack", "policy": ROUTER,
                     "source_revision": pinned["commit"],
                     "replacements": {"unslop": UNSLOP, "setup-pstack": ENTRYPOINTS["setup"],
                                      "setup-matt-pocock-skills": ENTRYPOINTS["setup"],
                                      **{name: skills[name] for name in selection["owned_skills"]}},
                     "reviewed_layers": [{key: layer[key] for key in ("id", "kind", "source", "upstream_files")}
                                         for layer in layers.load(root)[0]["layers"]],
                     "source_revisions": {name: source["commit"] for name, source in sources.items()},
                     "note": "Review source history and original hashes in manifest.json. This is the runtime layer summary."}
    assets["layers.json"] = generated_asset(json_bytes(layer_summary), "bstack/layers.json", root,
                                                    ("emit-portable-runtime-layer-summary",))
    manifest = {"schema_version": 2, "name": selection["name"], "version": selection["version"],
                "entrypoints": ENTRYPOINTS, "source_revision": pinned["commit"],
                "public_skills": public,
                "source_repository": pinned["repository"], "upstream_updates": "reviewed-build-only",
                "installation_source": "bundled-files-only",
                "native_plugin_deferred": ["codex", "claude", "cursor"],
                "files": [assets[path].record(path) for path in sorted(assets)]}
    assets["manifest.json"] = generated_asset(json_bytes(manifest), root=root, transforms=("manifest-excludes-own-hash",))
    release = {BUNDLE + "/" + path: asset for path, asset in assets.items()}
    release[TRANSPORT + "/assets/bstack.zip"] = generated_asset(archive(assets), root=root,
                                                                transforms=("deterministic-package-archive",))
    release[TRANSPORT + "/scripts/install.py"] = source_asset("bstack/package/transport.py", root)
    release[TRANSPORT + "/install.py"] = source_asset("bstack/package/download.py", root)
    release[TRANSPORT + "/SKILL.md"] = source_asset("bstack/package/templates/install.md", root)
    release[TRANSPORT + "/agents/openai.yaml"] = generated_asset(
        "policy:\n  allow_implicit_invocation: true\n", root=root, transforms=("discoverable-installer-metadata",))
    release["README.md"] = generated_asset(
        "# bstack release\n\nVersion " + selection["version"] + ". The [bstack package](bstack/README.md) contains the "
        "engineering, SDLC and shared skills, local workspace app, internal references, controller, and notices.\n\n"
        "## Quick start from GitHub\n\n"
        "From your project, run:\n\n"
        "```sh\nnpx skills add bbishdotdev/ai-tools --skill install-bstack\n```\n\n"
        "Choose your agent and project scope if prompted. Then open your agent in that project and ask:\n\n"
        "> Install bstack in this project.\n\n"
        "Or invoke `$install-bstack` in Codex, `/install-bstack` in Claude Code or Cursor. "
        "If the skill does not appear, start a fresh session in the same project.\n\n"
        "skills.sh downloads the [installer skill](skills-sh/install-bstack/SKILL.md); your agent runs it to install "
        "the full bundled package. Keep both the repository name and `--skill install-bstack` in the command. "
        "New installs enable automatic routing; upgrades keep the saved choice. "
        "After `doctor` succeeds, the agent explains how to turn routing off or back on. Python 3.11+ on POSIX is required.\n\n"
        "For reuse across projects, add `-g` to install only the installer skill at user scope. "
        "Invoke it from each target project; the full bstack package remains project-local.\n\n"
        "## Distribute the complete folder\n\n"
        "Copy `bstack/` intact into a skill catalog and select its `bstack` entry, then invoke `/bstack setup` or "
        "`$bstack setup`. That invocation completes installation and the requested setup. After installation, use "
        "`bstack-setup` to configure or check the project. The root skill declares optional relative-path dependencies "
        "for importers that support them. Other importers can use the same bootstrap invocation. Keep the complete "
        "folder; dependency metadata does not execute setup or grant host trust. No archive is required.\n\n"
        "Run `python3.12 bstack/scripts/bstack.py install --project <project-root>` directly if preferred, using any "
        "Python 3.11+ interpreter. One maintainer can commit the portable package, skill entries, project defaults, "
        "and host bindings after reviewing the installer's sharing report. Teammates receive them when cloning "
        "without repeating repository setup. Local Python selection, model launch commands, credentials, host trust, "
        "and work records remain individual.\n\n"
        "## Install this release offline\n\n"
        "From this release directory, run `python3 skills-sh/install-bstack/install.py --project <project-root>`. "
        "Add `--hosts` with the tools you want. The installer creates `.bstack/package/`, binds the public skills, "
        "and runs `doctor`. This route needs no npm, skills.sh, Git, or network access.\n\n"
        "Both methods install the reviewed bundled files without fetching upstream. Native plugin managers and desktop apps are not validated by these CLI installers.\n", root=root,
        transforms=("release-entry-guide",))
    errors = closure_errors(release)
    if errors:
        raise ValueError("Release dependency validation failed: " + "; ".join(errors))
    for path, asset in release.items():
        if str(root).encode() in asset.data:
            raise ValueError(f"Absolute source checkout leaked into release: {path}")
    return release


def closure_errors(release):
    errors = []
    paths = set(release)
    directories = {str(parent) for path in paths for parent in PurePosixPath(path).parents}
    manifest = json.loads(release[BUNDLE + "/manifest.json"].data)
    exposed = {path for path in paths if PurePosixPath(path).name == "SKILL.md"}
    expected = {BUNDLE + "/SKILL.md", TRANSPORT + "/SKILL.md"}
    if not {BUNDLE + "/" + record["path"] for record in manifest["public_skills"].values()} <= paths:
        errors.append("Missing public skill instruction files")
    if exposed != expected:
        errors.append("Public skill catalog does not match discoverable entries")
    for path, asset in release.items():
        if not path.endswith(".md"):
            continue
        for match in LINK.finditer(asset.data.decode()):
            target = match[2].split("#", 1)[0]
            if not target or ":" in target or target == "url":
                continue
            resolved = posixpath.normpath(posixpath.join(posixpath.dirname(path), target))
            if target.startswith("/") or resolved.startswith("../") or resolved not in paths | directories:
                errors.append(f"Unresolved packaged link: {path}: {target}")
    index = json.loads(release[BUNDLE + "/index.json"].data)
    for target in [index["policy"], index["upstream_router"], *index["skills"].values(), *index["agents"].values(), *index["playbooks"].values()]:
        if BUNDLE + "/" + target not in paths:
            errors.append("Unresolved workflow index target: " + target)
    for name, target in ENTRYPOINTS.items():
        if BUNDLE + "/" + target not in paths:
            errors.append("Missing entrypoint: " + name)
    return errors


def file_set(directory):
    return layers.tree_files(directory)


def check(package, root=ROOT):
    expected = assemble(root)
    errors = []
    actual = file_set(package)
    for path in sorted(actual - expected.keys()):
        errors.append("Unexpected release file: " + path)
    for path in sorted(expected):
        file = package / path
        asset = expected[path]
        if path not in actual:
            errors.append("Missing release file: " + path)
        elif file.read_bytes() != asset.data:
            errors.append("Stale or altered release file: " + path)
        elif stat.S_IMODE(file.stat().st_mode) != asset.mode:
            errors.append("Release mode differs: " + path)
    return {"status": "invalid" if errors else "clean", "errors": errors,
            "files": len(expected), "public_skills": sorted(json.loads(expected[BUNDLE + "/manifest.json"].data)["public_skills"]), "name": "bstack"}


def build(output, root=ROOT):
    expected = assemble(root)
    output = output.absolute()
    if output.is_symlink():
        raise ValueError("Release output cannot be a symlink")
    output = output.resolve()
    if output == root or root.is_relative_to(output) or (output.is_relative_to(root) and output != root / "release"):
        raise ValueError("Build output must be bstack/release or outside the source tree")
    if output.exists() and any(output.iterdir()) and not any((output / path / "manifest.json").is_file() for path in (BUNDLE, "skills/poteto-mode")):
        raise ValueError("Refusing to replace a non-release directory")
    output.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".bstack-release-", dir=output.parent))
    try:
        for relative, asset in expected.items():
            path = staging / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(asset.data)
            path.chmod(asset.mode)
        if output.exists():
            previous = staging.with_name(staging.name + "-previous")
            output.rename(previous)
            try:
                staging.rename(output)
            except BaseException:
                previous.rename(output)
                raise
            shutil.rmtree(previous)
        else:
            staging.rename(output)
    finally:
        if staging.exists():
            shutil.rmtree(staging)
    return {"status": "built", "files": len(expected), "public_skills": sorted(json.loads(expected[BUNDLE + "/manifest.json"].data)["public_skills"]), "name": "bstack"}


def dist(output, root=ROOT):
    release = assemble(root)
    version = json.loads(release[BUNDLE + "/manifest.json"].data)["version"]
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9.-]+)?", version):
        raise ValueError("Release version must be a numeric semantic version with an optional prerelease")
    files = {BUNDLE + "/" + path.removeprefix(TRANSPORT + "/"): asset
             for path, asset in release.items() if path.startswith(TRANSPORT + "/")}
    files[BUNDLE + "/README.md"] = source_asset("bstack/package/templates/download.md", root)
    data = archive(files)
    filename = "bstack-" + version + ".zip"
    checksum = sha(data)
    artifacts = {filename: data, "SHA256SUMS": (checksum + "  " + filename + "\n").encode()}
    output = output.absolute()
    if output.is_symlink():
        raise ValueError("Distribution output cannot be a symlink")
    for name, content in artifacts.items():
        target = output / name
        if target.is_symlink() or (target.exists() and (not target.is_file() or target.read_bytes() != content)):
            raise ValueError("Refusing to replace an existing release artifact: " + str(target))
    output.mkdir(parents=True, exist_ok=True)
    for name, content in artifacts.items():
        target = output / name
        try:
            with target.open("xb") as stream:
                stream.write(content)
        except FileExistsError:
            if target.is_symlink() or not target.is_file() or target.read_bytes() != content:
                raise ValueError("Release artifact changed while writing: " + str(target))
    return {"status": "built", "name": "bstack", "version": version,
            "archive": str(output / filename), "checksums": str(output / "SHA256SUMS"), "sha256": checksum}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    build_parser = sub.add_parser("build")
    build_parser.add_argument("--output", type=Path, default=ROOT / "release")
    check_parser = sub.add_parser("check")
    check_parser.add_argument("--package", type=Path, default=ROOT / "release")
    dist_parser = sub.add_parser("dist", help="Build a versioned downloadable ZIP and SHA256SUMS")
    dist_parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "dist":
            result = dist(args.output)
        else:
            result = build(args.output) if args.command == "build" else check(args.package)
    except (ValueError, KeyError, OSError) as error:
        result = {"status": "invalid", "errors": [str(error)]}
    print(json.dumps(result, indent=2))
    return 1 if result["status"] == "invalid" else 0


if __name__ == "__main__":
    sys.exit(main())
