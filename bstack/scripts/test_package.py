#!/usr/bin/env python3
"""Check release completeness, transformations, determinism, and stale-file detection."""
import io
from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile
from urllib.parse import unquote
from unittest.mock import patch

import package


class PackageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.assets = package.assemble()

    def test_public_skills_are_direct_and_internal_principles_are_not_discoverable(self):
        manifest = json.loads(self.assets["bstack/manifest.json"].data)
        expected = {"architect", "arena", "automate-me", "benchmark-checklist", "blast-radius", "bro", "control-cli", "control-ui",
                    "create-verification-skill", "deslop", "figure-it-out", "how", "interrogate",
                    "maintain-verification-skill", "no-comments", "poteto-mode", "recall", "reflect", "reframe", "worktree-cleanup",
                    "sharpen", "show-me-your-work", "swarm", "tdd", "teach", "technical-writing",
                    "typescript-best-practices", "why", "unslop", "bstack-setup", "bstack-auto", "verify-bstack",
                    "grilling", "grill-me", "grill-with-docs", "design-principles", "project-goals", "domain-modeling",
                    "wayfinder", "to-spec", "to-tickets", "triage", "to-questionnaire", "handoff", "research",
                    "empirical-research", "prototype", "implement", "to-pr", "review-pr", "resolve-pr", "bstack-guide", "configure-pr"}
        self.assertEqual(set(manifest["public_skills"]), expected)
        for name in ("benchmark-checklist", "reframe", "sharpen", "design-principles", "project-goals", "empirical-research"):
            self.assertFalse(manifest["public_skills"][name]["implicit"], name)
        self.assertFalse(any("/setup-bstack/" in path for path in self.assets))
        public_files = {path for path in self.assets if path.endswith("/SKILL.md")}
        paths = {"bstack/" + record["path"] for record in manifest["public_skills"].values()}
        self.assertEqual(public_files, {"bstack/SKILL.md", "skills-sh/install-bstack/SKILL.md"})
        self.assertEqual(len(paths), len(manifest["public_skills"]))
        self.assertTrue(paths <= set(self.assets))
        for path in paths:
            self.assertFalse({"", ".", ".."} & set(path.split("/")), path)
        implicit = set(json.loads((package.ROOT / "package/selection.json").read_text())["implicit_skills"])
        for name, record in manifest["public_skills"].items():
            entry = self.assets["bstack/" + record["path"]].data.decode()
            self.assertIn("name: " + name + "\n", entry)
            self.assertEqual(record["implicit"], name in implicit)
            self.assertIn("disable-model-invocation: " + str(name not in implicit).lower(), entry)
            metadata = str(Path("bstack") / Path(record["path"]).parent / "agents/openai.yaml")
            self.assertIn("allow_implicit_invocation: " + str(name in implicit).lower(), self.assets[metadata].data.decode())
        self.assertFalse(any("automations/" in path or "benny" in path for path in self.assets))
        self.assertFalse(any("/content/" in path or "engineering/skills/" in path for path in self.assets))
        self.assertFalse(any("principles/" in path for path in public_files))
        self.assertEqual(manifest["entrypoints"]["mode"], "engineering/poteto-mode/INSTRUCTIONS.md")

    def test_installer_allows_agent_selection(self):
        skill = self.assets[package.TRANSPORT + "/SKILL.md"].data.decode()
        header = skill.split("---", 2)[1]
        self.assertNotIn("disable-model-invocation: true", header)
        self.assertNotIn("user-invocable: false", header)
        policy = self.assets[package.TRANSPORT + "/agents/openai.yaml"].data.decode()
        self.assertIn("allow_implicit_invocation: true", policy)

    def test_installers_require_no_separate_catalog_entries(self):
        for installer in ("bstack", package.TRANSPORT):
            with self.subTest(installer=installer):
                header = self.assets[installer + "/SKILL.md"].data.decode().split("---", 2)[1]
                self.assertNotRegex(header, r"(?m)^\s*dependencies\s*:")
                message = re.search(r"(?m)^ +installMessage: +(.+)$", header)
                if installer == "bstack":
                    self.assertIsNotNone(message)
                    self.assertIn("/bstack", message[1])
                    self.assertIn("$bstack", message[1])
                else:
                    self.assertIsNone(message)

    def test_folder_installer_is_the_only_discoverable_entry_and_survives_source_removal(self):
        with tempfile.TemporaryDirectory(prefix="bstack folder distribution ") as directory:
            root = Path(directory)
            release, project = root / "release", root / "project"
            package.build(release)
            project.mkdir()
            transport = project / ".agents/skills/bstack"
            shutil.copytree(release / "bstack", transport)
            self.assertEqual([str(path.relative_to(transport)) for path in transport.rglob("SKILL.md")], ["SKILL.md"])
            manifest = json.loads((transport / "manifest.json").read_text())
            self.assertIn("name: bstack\n", (transport / "SKILL.md").read_text())
            self.assertNotIn("bstack", manifest["public_skills"])
            shutil.rmtree(release)
            before = {str(path.relative_to(transport)): path.read_bytes() for path in transport.rglob("*") if path.is_file()}
            installed = subprocess.run([sys.executable, "-B", str(transport / "scripts/bstack.py"), "install",
                                        "--project", str(project), "--hosts", "claude"], capture_output=True, text=True)
            self.assertEqual(installed.returncode, 0, installed.stderr)
            self.assertEqual({str(path.relative_to(transport)): path.read_bytes() for path in transport.rglob("*") if path.is_file()}, before)
            self.assertEqual(json.loads((project / ".bstack/package/manifest.json").read_text()), manifest)
            discovered = [path.parent.name for path in (project / ".agents/skills").rglob("SKILL.md")]
            self.assertEqual(set(discovered), {"bstack", *manifest["public_skills"]})
            self.assertEqual(len(discovered), len(set(discovered)))
            shutil.rmtree(transport)
            controller = project / ".bstack/package/scripts/bstack.py"
            doctor = subprocess.run([sys.executable, "-B", str(controller), "doctor", "--project", str(project)],
                                   capture_output=True, text=True)
            self.assertEqual(doctor.returncode, 0, doctor.stderr)
            self.assertEqual(json.loads(doctor.stdout)["hook_commands"]["status"], "passed")

    def test_transport_reinstall_preserves_hosts_and_routing(self):
        with tempfile.TemporaryDirectory(prefix="bstack transport upgrade ") as directory:
            root = Path(directory)
            release, consumer = root / "release", root / "consumer"
            package.build(release)
            consumer.mkdir()
            installer = release / package.TRANSPORT / "scripts/install.py"
            controller = consumer / ".bstack/package/scripts/bstack.py"

            def run(script, *args):
                result = subprocess.run([sys.executable, "-B", str(script), *args],
                                        text=True, capture_output=True, cwd=consumer)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                return json.loads(result.stdout)

            first = run(installer, "--hosts", "claude")
            self.assertEqual(first["hosts"], ["claude"])
            self.assertTrue(first["auto"])
            self.assertTrue((consumer / ".claude/skills/wayfinder/SKILL.md").is_file())
            run(controller, "github-writes", "mcp")
            for enabled in (False, True):
                with self.subTest(auto=enabled):
                    run(controller, "auto", "on" if enabled else "off", "--project", str(consumer))
                    upgraded = run(installer)
                    self.assertEqual(upgraded["hosts"], ["claude"])
                    self.assertEqual(upgraded["auto"], enabled)
                    health = run(controller, "doctor", "--project", str(consumer))
                    self.assertEqual(health["bindings"], "passed")
                    self.assertEqual(health["package_integrity"], "passed")
                    self.assertFalse((consumer / ".cursor/skills").exists())
                    self.assertFalse((consumer / ".grok/skills").exists())

            launcher = consumer / ".bstack/package/runtime/launch.sh"
            result = subprocess.run(["sh", launcher, consumer, "github/pr.py", "capabilities", "--repo", "owner/repo"],
                                    cwd=root, text=True, capture_output=True, check=True)
            operations = json.loads(result.stdout)["value"]["operations"]
            creation = next(item for item in operations if item["operation"] == "create")
            self.assertEqual(creation["selected"]["method"], "mcp")
            for method in creation["methods"]:
                if method["method"] != "mcp":
                    self.assertEqual(method["status"], "unavailable")

    def test_shared_parent_package_needs_child_bindings_for_claude_auto(self):
        with tempfile.TemporaryDirectory(prefix="bstack parent workspace ") as directory:
            root = Path(directory)
            release, parent, child = root / "release", root / "workspace", root / "workspace/code-maverick"
            package.build(release)
            child.mkdir(parents=True)
            subprocess.run(["git", "init", "-q", str(child)], check=True)
            source = release / "bstack/scripts/bstack.py"

            def run(script, *args, payload=None):
                result = subprocess.run([sys.executable, "-B", str(script), *args], input=payload,
                                        text=True, capture_output=True, cwd=child)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                return json.loads(result.stdout)

            run(source, "install", "--project", str(parent), "--hosts", "claude")
            controller = parent / ".bstack/package/scripts/bstack.py"
            run(controller, "auto", "on", "--project", str(parent))
            self.assertEqual(run(controller, "doctor", "--project", str(child))["bindings"], "not_configured")
            self.assertFalse((child / ".claude/skills/poteto-mode/SKILL.md").exists())
            run(controller, "setup", "--project", str(child), "--hosts", "claude")
            child_controller = child / ".bstack/package/scripts/bstack.py"
            run(child_controller, "auto", "on", "--project", str(child))
            self.assertEqual(run(child_controller, "doctor", "--project", str(child))["bindings"], "passed")
            self.assertTrue((child / ".claude/skills/poteto-mode/SKILL.md").is_file())
            hook = run(child_controller, "hook", "--host", "claude", "--project", str(child),
                       payload=json.dumps({"hook_event_name": "UserPromptSubmit", "session_id": "child-session"}))
            self.assertIn(str(child / ".bstack/package/shared/router/WORKFLOW.md"),
                          hook["hookSpecificOutput"]["additionalContext"])

    def test_custom_unslop_and_local_setup_are_indexed(self):
        index = json.loads(self.assets["bstack/index.json"].data)
        self.assertEqual(index["skills"]["poteto-mode"], package.ENTRYPOINTS["mode"])
        self.assertEqual(index["skills"]["unslop"], package.UNSLOP)
        self.assertEqual(index["skills"]["setup-pstack"], "shared/bstack-setup/INSTRUCTIONS.md")
        adapted = self.assets["bstack/" + package.UNSLOP]
        self.assertEqual(adapted.source, "bstack/shared/skills/unslop/SKILL.md")
        _, metadata, instructions = adapted.data.decode().split("---", 2)
        author = re.search(r"(?m)^ +author: (\S+)", metadata).group(1)
        description = json.loads(self.assets["bstack/manifest.json"].data)["public_skills"]["unslop"]["description"]
        self.assertNotIn(author, description + instructions)
        interface = (package.ROOT / "shared/skills/unslop/agents/openai.yaml").read_text()
        self.assertNotIn(author, interface)
        self.assertNotEqual(adapted.data, (package.ROOT / "upstream/pstack/skills/unslop/SKILL.md").read_bytes())
        self.assertEqual(adapted.source_sha256, package.sha((package.ROOT / "shared/skills/unslop/SKILL.md").read_bytes()))

    def test_concrete_parent_paths_rewritten_and_authoring_examples_preserved(self):
        prefix = "bstack/engineering/"
        rationale = self.assets[prefix + "architect/references/rationale-template.md"].data.decode()
        self.assertIn("(../INSTRUCTIONS.md#phase-a-ground-the-problem)", rationale)
        self.assertIn("(../../arena/INSTRUCTIONS.md)", rationale)
        authoring = self.assets[prefix + "poteto-mode/playbooks/authoring-a-skill.md"].data.decode()
        self.assertIn("authoring SKILL.md files", authoring)
        creator = self.assets[prefix + "create-verification-skill/INSTRUCTIONS.md"].data.decode()
        self.assertIn(".agents/skills/verify-<app>/SKILL.md", creator)
        self.assertNotIn(".cursor/skills/verify-<app>/SKILL.md", creator)
        quarantined = json.loads((package.ROOT / "package/selection.json").read_text())["quarantined_playbooks"]
        index = json.loads(self.assets["bstack/index.json"].data)
        mode = self.assets[prefix + "poteto-mode/WORKFLOW.md"].data.decode()
        self.assertEqual(set(quarantined), set(index["quarantined_playbooks"]))
        self.assertFalse(set(quarantined) & set(index["playbooks"]))
        for name in quarantined:
            self.assertNotIn(prefix + f"poteto-mode/playbooks/{name}.md", self.assets)
            self.assertNotIn(f"playbooks/{name}.md", mode)
            self.assertTrue((package.ROOT / f"upstream/pstack/skills/poteto-mode/playbooks/{name}.md").is_file())
        self.assertFalse(any(prefix + "poteto-mode/scripts/" in path for path in self.assets))
        self.assertIn("resolve-pr", mode)
        self.assertIn(prefix + "worktree-cleanup/INSTRUCTIONS.md", self.assets)

    def test_all_dependency_links_resolve_and_missing_leaf_fails(self):
        self.assertEqual(package.closure_errors(self.assets), [])
        broken = dict(self.assets)
        del broken["bstack/engineering/how/INSTRUCTIONS.md"]
        errors = package.closure_errors(broken)
        self.assertTrue(any("Unresolved workflow index target" in error for error in errors), errors)

    def test_sdlc_owned_sources_and_workspace_are_portable(self):
        index = json.loads(self.assets["bstack/index.json"].data)
        self.assertEqual(index["skills"]["wayfinder"], "sdlc/wayfinder/INSTRUCTIONS.md")
        self.assertEqual(index["skills"]["setup-matt-pocock-skills"], package.ENTRYPOINTS["setup"])
        self.assertEqual(index["playbooks"]["prototype"], "engineering/prototype/WORKFLOW.md")
        self.assertEqual(index["workspace"]["cli"], "workspace/cli.py")
        self.assertEqual(index["workflow"], "shared/workflow.py")
        for name in ("design-principles", "project-goals", "wayfinder", "to-spec", "to-tickets", "triage"):
            asset = self.assets["bstack/" + index["skills"][name]]
            self.assertEqual(asset.source, "bstack/sdlc/skills/" + name + "/SKILL.md")
            self.assertNotIn("sdlc/skills/", asset.data.decode())
        self.assertFalse(any(asset.source.startswith("bstack/upstream/matt-pocock/") for asset in self.assets.values()))
        for file in ("cli.py", "wayfinder/core.py", "wayfinder/kanban.py", "wayfinder/migration.py",
                     "wayfinder/server.py", "wayfinder/requests.py", "OPERATIONS.md", "assets/index.html"):
            self.assertIn("bstack/workspace/" + file, self.assets)
        self.assertFalse(any("node_modules" in path or "workspace/tests/" in path or "workspace/web/" in path
                             or "__pycache__" in path for path in self.assets))

    def test_installed_workspace_runs_after_source_distribution_is_removed(self):
        with tempfile.TemporaryDirectory(prefix="bstack offline ") as directory:
            root = Path(directory)
            release, consumer = root / "release", root / "consumer"
            package.build(release)
            consumer.mkdir()
            subprocess.run(["git", "init", "-q", str(consumer)], check=True)
            def run(script, *args, payload=None):
                result = subprocess.run([sys.executable, str(script), *args], input=payload,
                                        text=True, capture_output=True, cwd=root)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                return json.loads(result.stdout)
            run(release / "bstack/scripts/bstack.py", "install", "--project", str(consumer),
                "--hosts", "codex", "claude", "cursor", "grok")
            shutil.rmtree(release)
            installed = consumer / ".bstack/package"
            for relative in ("github/pr.py", "engineering/review-pr/scripts/review.py"):
                helper = subprocess.run([sys.executable, str(installed / relative), "--help"],
                                        text=True, capture_output=True, cwd=root)
                self.assertEqual(helper.returncode, 0, helper.stdout + helper.stderr)
                self.assertIn("publish", helper.stdout)
            helper = subprocess.run([sys.executable, str(installed / "shared/verify-bstack/scripts/fallback.py"), "--help"],
                                    text=True, capture_output=True, cwd=root,
                                    env={key: value for key, value in os.environ.items()
                                         if key not in {"PYTHONDONTWRITEBYTECODE", "PYTHONPYCACHEPREFIX"}})
            self.assertEqual(helper.returncode, 0, helper.stdout + helper.stderr)
            initial = run(installed / "workspace/cli.py", "--project", str(consumer), "init")
            self.assertTrue(initial["ok"])
            current = run(installed / "workspace/cli.py", "--project", str(consumer), "call",
                          payload='{"op":"workspace.read","input":{}}')
            self.assertEqual(initial["value"], current["value"])
            payload = root / "map-input.json"
            payload.write_text(json.dumps({"title": "Offline helper", "destination": "Packaged CLI", "scope": "Test"}))
            receipt = consumer / ".bstack/workspace/map-created.json"
            created = run(installed / "workspace/cli.py", "--project", str(consumer), "request", "map.create",
                          "--input-file", str(payload), "--actor", "package-test", "--receipt", str(receipt))
            repeated = run(installed / "workspace/cli.py", "--project", str(consumer), "replay", "--receipt", str(receipt))
            self.assertEqual(created, repeated)
            run(installed / "shared/workflow.py", "--project", str(consumer), "preflight", "--mode", "manual")
            self.assertEqual(run(installed / "scripts/bstack.py", "doctor", "--project", str(consumer))["bindings"], "passed")
            self.assertFalse(list(installed.rglob("__pycache__")))

    def test_installed_adr_catalog_runs_without_workspace_after_source_removal(self):
        with tempfile.TemporaryDirectory(prefix="bstack offline adr ") as directory:
            root = Path(directory)
            release, consumer = root / "release", root / "consumer"
            package.build(release)
            consumer.mkdir()
            subprocess.run(["git", "init", "-q", str(consumer)], check=True)

            def run(script, *args):
                result = subprocess.run([sys.executable, str(script), *args],
                                        text=True, capture_output=True, cwd=root)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(result.stderr, "")
                return json.loads(result.stdout)

            run(release / "bstack/scripts/bstack.py", "install", "--project", str(consumer), "--hosts", "codex")
            shutil.rmtree(release)
            installed = consumer / ".bstack/package"
            decision = consumer / "ADR.md"
            decision.write_text("# Keep work offline\n\nStatus: accepted\n\nRemote access is optional.\n")
            before = {str(path.relative_to(consumer)): (path.stat().st_mtime_ns, path.read_bytes() if path.is_file() else None)
                      for path in [consumer, *consumer.rglob("*")]}
            result = run(installed / "shared/workflow.py", "--project", str(consumer), "adr", "--path", "ADR.md")
            self.assertTrue(result["ok"])
            self.assertEqual(result["value"]["root"], str(consumer))
            self.assertEqual(result["value"]["entries"][0]["title"], "Keep work offline")
            self.assertEqual(result["value"]["findings"], [])
            after = {str(path.relative_to(consumer)): (path.stat().st_mtime_ns, path.read_bytes() if path.is_file() else None)
                     for path in [consumer, *consumer.rglob("*")]}
            self.assertEqual(before, after)
            self.assertFalse((consumer / ".bstack/workspace").exists())
            self.assertFalse(list(installed.rglob("__pycache__")))
            reference = installed / "shared/references/architecture-decisions.md"
            self.assertTrue(reference.is_file())
            for target in re.findall(r"\[[^\]]+\]\(([^)]+)\)", reference.read_text()):
                if not re.match(r"[a-z]+:", target):
                    self.assertTrue((reference.parent / target.split("#", 1)[0]).resolve().exists(), target)

    def test_memory_payload_is_private_and_bundled_offline(self):
        manifest = json.loads(self.assets["bstack/manifest.json"].data)
        index = json.loads(self.assets["bstack/index.json"].data)
        self.assertEqual(manifest["entrypoints"]["memory"], "shared/memory/scripts/portable.py")
        self.assertEqual(index["memory"]["policy"], "shared/memory/WORKFLOW.md")
        self.assertNotIn("memory-policy", manifest["public_skills"])
        for name in ("WORKFLOW.md", "policy.md", "scripts/portable.py", "scripts/sync.py",
                     "scripts/layout.py", "references/installation.md", "references/native-interfaces.md"):
            self.assertIn("bstack/shared/memory/" + name, self.assets)
        self.assertFalse(any("shared/memory/tests/" in path or path.endswith("shared/memory/SKILL.md")
                             for path in self.assets))
        self.assertNotIn("bstack/shared/memory/scripts/install.py", self.assets)
        self.assertNotIn("bstack/shared/memory/scripts/status.py", self.assets)
        self.assertIn("memory setup", self.assets["bstack/shared/bstack-setup/INSTRUCTIONS.md"].data.decode())

    def test_eval_resolves_to_the_owned_playbook_from_both_routers(self):
        index = json.loads(self.assets["bstack/index.json"].data)
        target = index["playbooks"]["eval"]
        self.assertEqual(self.assets["bstack/" + target].source, "bstack/shared/skills/bstack-router/playbooks/eval.md")
        self.assertNotIn("bstack/engineering/poteto-mode/playbooks/eval.md", self.assets)
        for router in (index["policy"], index["upstream_router"]):
            self.assertIn(os.path.relpath(target, Path(router).parent), self.assets["bstack/" + router].data.decode())

    def test_owned_pr_replaces_opening_playbook_and_ships_helper(self):
        index = json.loads(self.assets["bstack/index.json"].data)
        self.assertEqual(index["skills"]["to-pr"], "engineering/to-pr/INSTRUCTIONS.md")
        self.assertEqual(index["playbooks"]["opening-a-pr"], index["skills"]["to-pr"])
        self.assertEqual(index["pull_requests"]["cli"], "github/pr.py")
        self.assertIn("bstack/" + index["pull_requests"]["template"], self.assets)
        self.assertNotIn("bstack/engineering/poteto-mode/playbooks/opening-a-pr.md", self.assets)
        self.assertEqual(self.assets["bstack/github/pr.py"].data,
                         (package.ROOT / "github/pr.py").read_bytes())
        router = self.assets["bstack/shared/router/WORKFLOW.md"].data.decode()
        self.assertIn("../../engineering/to-pr/INSTRUCTIONS.md", router)
        for path, asset in self.assets.items():
            if path.endswith(".md"):
                self.assertNotIn("playbooks/opening-a-pr.md", asset.data.decode(), path)

    def test_all_imported_markdown_is_bound_to_bstack(self):
        dependencies = [asset for path, asset in self.assets.items()
                        if asset.source.startswith("bstack/upstream/") and path.endswith(".md")]
        self.assertGreater(len(dependencies), 50)
        for asset in dependencies:
            self.assertIn("bind-bstack-policy", asset.transforms)
            self.assertIn("This packaged dependency follows [bstack's policy]", asset.data.decode())

    def test_attribution_comes_from_module_and_preserves_complete_notices(self):
        asset = self.assets["bstack/ATTRIBUTION.md"]
        self.assertEqual(asset.source, "bstack/ATTRIBUTION.md")
        self.assertEqual(asset.source_sha256, package.sha((package.ROOT / "ATTRIBUTION.md").read_bytes()))
        text = asset.data.decode()
        notices = (
            "upstream/pstack/LICENSE",
            "upstream/pstack/licenses/cursor-team-kit.txt",
            "upstream/matt-pocock/sdlc/LICENSE",
        )
        for source in notices:
            self.assertIn((package.ROOT / source).read_text().strip(), text)
        self.assertFalse(any("/licenses/" in path for path in self.assets))

    def test_owned_metadata_points_to_installed_attribution(self):
        checked = []
        for path, asset in self.assets.items():
            if not path.startswith(package.BUNDLE + "/") or not path.endswith(".md"):
                continue
            match = re.search(r"(?m)^  attribution: (.+)$", asset.data.decode())
            if match:
                resolved = package.posixpath.normpath(package.posixpath.join(package.posixpath.dirname(path), match[1]))
                self.assertEqual(resolved, package.BUNDLE + "/ATTRIBUTION.md", path)
                checked.append(path.removeprefix(package.BUNDLE + "/"))
        for path in (package.ENTRYPOINTS["mode"], package.ROUTER, package.UNSLOP):
            self.assertIn(path, checked)

    def test_distribution_rejects_an_incomplete_copyright_notice(self):
        original = package.source_asset

        def without_copyright(relative, root):
            asset = original(relative, root)
            if relative == "bstack/ATTRIBUTION.md":
                return package.replace(asset, data=asset.data.replace(b"Copyright (c) 2026 Cursor", b""))
            return asset

        with patch.object(package, "source_asset", side_effect=without_copyright):
            with self.assertRaisesRegex(ValueError, "Canonical attribution is missing the complete notice"):
                package.assemble()

    def test_source_relocation_keeps_runtime_paths_and_provenance(self):
        prefix = "bstack/engineering/"
        imported = self.assets[prefix + "how/INSTRUCTIONS.md"]
        self.assertEqual(imported.source, "bstack/upstream/pstack/skills/how/SKILL.md")
        self.assertEqual(imported.source_sha256, package.sha((package.ROOT.parent / imported.source).read_bytes()))
        router = self.assets[package.BUNDLE + "/" + package.ROUTER].data.decode()
        self.assertIn("../../engineering/poteto-mode/WORKFLOW.md", router)
        self.assertNotIn("upstream/pstack", router)

    def test_canonical_attribution_links_resolve_without_source_checkout(self):
        text = self.assets["bstack/ATTRIBUTION.md"].data.decode()
        self.assertIn("shared/unslop/INSTRUCTIONS.md", text)
        self.assertIn("https://github.com/cursor/plugins/blob/e31650eea443aaea1e84cc15d88c13f40080b275/pstack/README.md", text)
        self.assertIn("(`bstack/pstack-provenance.json`, source repository only)", text)
        self.assertIn("(`bstack/engineering/prototype/REVIEW.md`, source repository only)", text)
        self.assertIn("](LICENSE)", text)
        self.assertNotIn("](../LICENSE)", text)
        self.assertEqual(self.assets["bstack/LICENSE"].data, (package.ROOT.parent / "LICENSE").read_bytes())
        self.assertEqual(package.closure_errors(self.assets), [])

    def test_manifest_matches_every_capsule_file_and_source(self):
        manifest = json.loads(self.assets["bstack/manifest.json"].data)
        selection = json.loads((package.ROOT / "package/selection.json").read_text())
        self.assertEqual((manifest["schema_version"], manifest["name"], manifest["version"]), (2, "bstack", selection["version"]))
        self.assertEqual(manifest["installation_source"], "bundled-files-only")
        self.assertEqual(manifest["upstream_updates"], "reviewed-build-only")
        actual = {path.removeprefix("bstack/") for path in self.assets
                  if path.startswith("bstack/") and path != "bstack/manifest.json"}
        self.assertEqual(actual, {entry["path"] for entry in manifest["files"]})
        for entry in manifest["files"]:
            asset = self.assets["bstack/" + entry["path"]]
            self.assertEqual(entry["sha256"], package.sha(asset.data))
            self.assertEqual(entry["mode"], asset.mode)
            self.assertIs(type(entry["mode"]), int)
            source = package.ROOT.parent / entry["source"]
            self.assertEqual(entry["source_sha256"], package.sha(source.read_bytes()))

    def test_packaged_files_with_shebangs_are_executable(self):
        for path, asset in self.assets.items():
            if path.startswith(package.BUNDLE + "/") and asset.data.startswith(b"#!"):
                with self.subTest(path=path):
                    self.assertEqual(asset.mode, 0o755)

    def test_transport_contains_exact_canonical_package_and_native_support_is_deferred(self):
        manifest = json.loads(self.assets["bstack/manifest.json"].data)
        self.assertEqual(manifest["native_plugin_deferred"], ["codex", "claude", "cursor"])
        self.assertFalse(any("-plugin/" in path for path in self.assets))
        data = self.assets[package.TRANSPORT + "/assets/bstack.zip"].data
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            expected = {path.removeprefix("bstack/"): asset for path, asset in self.assets.items()
                        if path.startswith("bstack/")}
            self.assertEqual(set(archive.namelist()), set(expected))
            for path, asset in expected.items():
                self.assertEqual(archive.read(path), asset.data)
                self.assertEqual(stat.S_IMODE(archive.getinfo(path).external_attr >> 16), asset.mode)
                self.assertTrue(stat.S_ISREG(archive.getinfo(path).external_attr >> 16))

    def test_consumer_package_omits_maintainer_evaluations_and_runs_installation_verifier(self):
        maintenance = (
            "engineering/review-pr/scripts/security_eval.py",
            "engineering/review-pr/scripts/browsing_eval.py",
            "shared/verify-bstack/scripts/policy.py",
            "shared/verify-bstack/scripts/test_policy.py",
            "shared/verify-bstack/scripts/compact.py",
        )
        with tempfile.TemporaryDirectory(prefix="bstack consumer verification ") as directory:
            consumer = Path(directory) / "package"
            data = self.assets[package.TRANSPORT + "/assets/bstack.zip"].data
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                archive.extractall(consumer)
            for path in maintenance:
                with self.subTest(path=path):
                    self.assertFalse("bstack/" + path in self.assets, path)
                    self.assertFalse((consumer / path).exists())
            verifier = subprocess.run(
                [sys.executable, "-B", str(consumer / "shared/verify-bstack/scripts/installation.py"), "--help"],
                cwd=directory, capture_output=True, text=True,
            )
            self.assertEqual(verifier.returncode, 0, verifier.stderr)
            self.assertIn("--release", verifier.stdout)
            self.assertIn("--methods", verifier.stdout)

    def test_build_is_deterministic_and_independent_of_output_location(self):
        with tempfile.TemporaryDirectory(prefix="bstack build ") as directory:
            first, second = Path(directory) / "one", Path(directory) / "two"
            package.build(first)
            package.build(second)
            self.assertEqual(package.file_set(first), package.file_set(second))
            for relative in package.file_set(first):
                self.assertEqual((first / relative).read_bytes(), (second / relative).read_bytes())
                self.assertEqual(stat.S_IMODE((first / relative).stat().st_mode), stat.S_IMODE((second / relative).stat().st_mode))
                self.assertNotIn(str(package.ROOT).encode(), (first / relative).read_bytes())
            self.assertEqual(package.check(first)["status"], "clean")
            package.build(first)
            self.assertEqual(package.check(first)["status"], "clean")

    def test_moved_capsule_retains_all_dependencies_and_notices(self):
        with tempfile.TemporaryDirectory() as directory:
            release = Path(directory) / "release"
            package.build(release)
            consumer = Path(directory) / "consumer/.bstack/package"
            consumer.parent.mkdir(parents=True)
            shutil.copytree(release / "bstack", consumer)
            shutil.rmtree(release)
            manifest = json.loads((consumer / "manifest.json").read_text())
            for entry in manifest["files"]:
                self.assertEqual(package.sha((consumer / entry["path"]).read_bytes()), entry["sha256"])
            for relative in ("ATTRIBUTION.md", "LICENSE", package.ROUTER, package.UNSLOP):
                self.assertTrue((consumer / relative).is_file(), relative)

    def test_altered_missing_extra_and_symlink_files_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            release = Path(directory) / "release"
            package.build(release)
            router = release / "bstack" / package.ROUTER
            router.write_text("Changed workflow\n")
            (release / "README.md").unlink()
            (release / "extra.txt").write_text("untracked\n")
            errors = package.check(release)["errors"]
            self.assertTrue(any("Stale or altered" in error for error in errors))
            self.assertTrue(any("Missing release file" in error for error in errors))
            self.assertTrue(any("Unexpected release file" in error for error in errors))
            (release / "escape").symlink_to(directory)
            with self.assertRaisesRegex(ValueError, "Symlink"):
                package.check(release)

    def test_build_refuses_source_or_unrelated_output(self):
        with self.assertRaisesRegex(ValueError, "outside the source tree"):
            package.build(package.ROOT / "upstream")
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "notes"
            destination.mkdir()
            (destination / "keep.txt").write_text("keep\n")
            with self.assertRaisesRegex(ValueError, "non-release directory"):
                package.build(destination)
            self.assertEqual((destination / "keep.txt").read_text(), "keep\n")


class DownloadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.release = tempfile.TemporaryDirectory(prefix="bstack downloadable ")
        cls.addClassCleanup(cls.release.cleanup)
        cls.distribution = package.dist(Path(cls.release.name))

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="bstack extracted ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        with zipfile.ZipFile(self.distribution["archive"]) as source:
            source.extractall(self.root)
        self.installer = self.root / "bstack/install.py"
        self.consumer = self.root / "project with spaces"
        self.consumer.mkdir()

    def install(self, *args):
        return subprocess.run([sys.executable, "-B", str(self.installer), "--project", str(self.consumer), *args],
                              text=True, capture_output=True, cwd=self.root)

    def test_distribution_contents_checksums_and_determinism(self):
        other = package.dist(self.root / "another output")
        data = Path(self.distribution["archive"]).read_bytes()
        self.assertEqual(Path(other["archive"]).read_bytes(), data)
        expected_checksum = package.sha(data) + "  " + Path(other["archive"]).name + "\n"
        self.assertEqual(Path(other["checksums"]).read_text(), expected_checksum)
        self.assertEqual(package.dist(self.root / "another output"), other)
        with zipfile.ZipFile(io.BytesIO(data)) as source:
            self.assertEqual(set(source.namelist()), {
                "bstack/README.md", "bstack/SKILL.md", "bstack/install.py", "bstack/scripts/install.py",
                "bstack/agents/openai.yaml", "bstack/assets/bstack.zip",
            })
            release = package.assemble()
            self.assertEqual(source.read("bstack/assets/bstack.zip"), release[package.TRANSPORT + "/assets/bstack.zip"].data)
        Path(other["archive"]).write_bytes(b"another release")
        with self.assertRaisesRegex(ValueError, "Refusing to replace"):
            package.dist(self.root / "another output")
        self.assertEqual(Path(other["archive"]).read_bytes(), b"another release")

    def test_extracted_installer_verifies_and_preserves_upgrade_preferences(self):
        self.assertEqual(stat.S_IMODE(self.installer.stat().st_mode) & 0o111, 0)
        installed = self.install("--hosts", "claude")
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        first = json.loads(installed.stdout)
        self.assertEqual(first["status"], "installed")
        self.assertEqual(first["hosts"], ["claude"])
        self.assertTrue(first["auto"])
        self.assertTrue(first["fresh_session_required"])
        self.assertIn("new Code chat", first["notice"])
        self.assertFalse(first["doctor"]["fresh_session_required"])
        self.assertEqual(first["doctor"]["bindings"], "passed")
        self.assertEqual(first["doctor"]["package_integrity"], "passed")
        manifest = json.loads((self.consumer / ".bstack/package/manifest.json").read_text())
        for name, record in manifest["public_skills"].items():
            for prefix in (".agents", ".claude"):
                skill = self.consumer / prefix / "skills" / name / "SKILL.md"
                self.assertTrue(skill.is_file())
                targets = [(skill.parent / unquote(link)).resolve() for link in re.findall(r"\]\(([^)]+)\)", skill.read_text())]
                self.assertIn(self.consumer / ".bstack/package" / manifest["entrypoints"]["router"], targets)
                self.assertIn(self.consumer / ".bstack/package" / record["path"], targets)
                self.assertEqual(skill.resolve(), self.consumer / ".agents/skills" / name / "SKILL.md")
        for enabled in (False, True):
            mode = subprocess.run([sys.executable, "-B", str(self.consumer / ".bstack/package/scripts/bstack.py"),
                                   "auto", "on" if enabled else "off", "--project", str(self.consumer)], text=True, capture_output=True)
            self.assertEqual(mode.returncode, 0, mode.stdout + mode.stderr)
            result = self.install()
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            current = json.loads(result.stdout)
            self.assertEqual(current["auto"], enabled)
            self.assertEqual(current["hosts"], ["claude"])
            self.assertEqual(current["doctor"]["bindings"], "passed")
            self.assertFalse(current["fresh_session_required"])
            self.assertFalse((self.consumer / ".codex").exists())
            self.assertFalse((self.consumer / ".cursor/skills").exists())

    def test_tampered_payload_fails_before_installation(self):
        archive_path = self.root / "bstack/assets/bstack.zip"
        with zipfile.ZipFile(archive_path) as source:
            entries = [(entry, source.read(entry)) for entry in source.infolist()]
        with zipfile.ZipFile(archive_path, "w") as target:
            for entry, content in entries:
                target.writestr(entry, b"tampered" if entry.filename == "scripts/bstack.py" else content)
        result = self.install()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn("Bundle content or mode changed", result.stderr)
        self.assertFalse((self.consumer / ".bstack").exists())

    def test_installation_conflict_propagates_without_a_success_receipt(self):
        owned_by_user = self.consumer / ".agents/skills/how/SKILL.md"
        owned_by_user.parent.mkdir(parents=True)
        owned_by_user.write_text("my existing skill\n")
        result = self.install("--hosts", "claude")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn("error", result.stderr)
        self.assertEqual(owned_by_user.read_text(), "my existing skill\n")

    def test_doctor_failure_propagates_without_a_success_receipt(self):
        spec = importlib.util.spec_from_file_location("bstack_download", self.installer)
        download = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(download)
        stdout, stderr = io.StringIO(), io.StringIO()
        with patch.object(download.subprocess, "run", side_effect=[
            subprocess.CompletedProcess([], 0, '{"installed": true}', ""),
            subprocess.CompletedProcess([], 7, "", "doctor rejected package"),
        ]) as execute, redirect_stdout(stdout), redirect_stderr(stderr):
            code = download.main(["--project", str(self.consumer)])
        self.assertEqual(code, 7)
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("verification failed", stderr.getvalue())
        self.assertEqual(execute.call_args.args[0][-3:], ["doctor", "--project", str(self.consumer)])


if __name__ == "__main__":
    unittest.main()
