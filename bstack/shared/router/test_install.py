"""Exercise migration through the public installer without changing host settings."""
from pathlib import Path
import json
import re
import tempfile
import unittest
from unittest.mock import patch

import install

SELECTION = json.loads((install.ROOT / "bstack/package/selection.json").read_text())


class InstallTests(unittest.TestCase):
    def snapshot(self, root):
        return {str(path.relative_to(root)): ("link", str(path.readlink())) if path.is_symlink()
                else ("file", path.read_bytes()) if path.is_file() else ("directory", None)
                for path in root.rglob("*")}

    def prepare(self, root):
        selection = root / "bstack/package/selection.json"
        selection.parent.mkdir(parents=True)
        selection.write_text(json.dumps(SELECTION))
        paths = list(SELECTION["owned_skills"].values()) + ["shared/skills/" + name for name in ("bstack-router", "unslop", "verify-bstack")]
        paths += ["release/bstack/engineering/" + name for name in SELECTION["skills"] if not name.startswith("principle-")]
        paths += ["release/bstack/shared/" + name for name in ("bstack-setup", "bstack-auto")]
        for relative in paths:
            entry = root / "bstack" / relative / ("INSTRUCTIONS.md" if relative.startswith("release/") else "SKILL.md")
            entry.parent.mkdir(parents=True, exist_ok=True)
            entry.write_text("Fixture skill\n")

    def test_committed_host_configs_include_generated_hooks(self):
        for relative, expected in install.configurations().items():
            with self.subTest(path=relative):
                path = install.ROOT / relative
                self.assertTrue(path.is_file(), f"Missing committed host configuration: {relative}")
                actual = json.loads(path.read_text())
                for event, groups in expected["hooks"].items():
                    for group in groups:
                        self.assertIn(group, actual.get("hooks", {}).get(event, []), f"Missing {event} in {relative}")

    def test_github_mcp_guard_bindings_remain_active_without_automatic_routing(self):
        for host in ("codex", "claude"):
            with self.subTest(host=host):
                config = install.configuration(host, "reminder", "guard", False)
                matchers = [group["matcher"] for group in config["hooks"]["PreToolUse"]]
                for tool in ("Bash", "mcp__github__create_pull_request", "mcp__github__update_pull_request",
                             "mcp__team-github__create_pull_request", "mcp__codex_apps__github_update_pull_request",
                             "mcp__codex_apps__github_mark_pull_request_ready_for_review"):
                    self.assertTrue(any(re.search(matcher, tool) for matcher in matchers), tool)
                for tool in ("Read", "Write", "OtherBash"):
                    self.assertFalse(any(re.search(matcher, tool) for matcher in matchers), tool)

    def test_configs_only_repairs_hooks_without_touching_conflicting_skills(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(install, "ROOT", Path(folder)):
            root = Path(folder)
            skill = root / ".agents/skills/no-comments"
            skill.parent.mkdir(parents=True)
            skill.symlink_to("../../custom/no-comments")
            settings = root / ".claude/settings.json"
            settings.parent.mkdir()
            custom = {"hooks": [{"type": "command", "command": "keep-me"}]}
            settings.write_text(json.dumps({"hooks": {"PreToolUse": [custom], "Stop": [custom]}}))
            before = self.snapshot(root)
            changes = install.install(configs_only=True)
            self.assertIn(".codex/hooks.json", changes)
            self.assertEqual(self.snapshot(root), before)
            self.assertEqual(install.install(True, configs_only=True), changes)
            self.assertEqual(skill.readlink(), Path("../../custom/no-comments"))
            hooks = json.loads(settings.read_text())["hooks"]
            self.assertEqual(hooks["Stop"], [custom])
            self.assertIn(custom, hooks["PreToolUse"])
            self.assertTrue(any("pr_guard.py" in json.dumps(group) for group in hooks["PreToolUse"]))
            self.assertFalse((root / ".bstack").exists())
            self.assertFalse((root / ".amp").exists())
            self.assertFalse((root / ".opencode").exists())
            self.assertFalse((root / ".cursor/rules").exists())
            self.assertEqual(install.install(configs_only=True), [])

    def test_migrate_known_rule_and_preserve_other_hooks(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(install, "ROOT", Path(folder)):
            root = Path(folder)
            self.prepare(root)
            rule = root / ".cursor/rules/bstack-router.mdc"
            rule.parent.mkdir(parents=True)
            rule.write_text(install.desired_rule("bstack/engineering/skills/poteto-mode/SKILL.md"))
            settings = root / ".claude/settings.json"
            settings.parent.mkdir()
            settings.write_text('{"hooks":{"Stop":[{"hooks":[{"type":"command","command":"keep-me"}]}]}}')
            install.install(True)
            self.assertIn("bstack/shared/skills/bstack-router/SKILL.md", rule.read_text())
            self.assertIn("keep-me", settings.read_text())
            self.assertEqual((root / ".agents/skills/unslop").readlink(), Path("../../bstack/shared/skills/unslop"))
            self.assertEqual(install.install(), [])

    def test_release_wrappers_migrate_only_exact_previous_development_links(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(install, "ROOT", Path(folder)):
            root = Path(folder)
            self.prepare(root)
            previous = root / ".agents/skills/how"
            previous.parent.mkdir(parents=True)
            previous.symlink_to("../../bstack/release/bstack/engineering/how")
            personal = root / ".bstack/development/skills/setup-bstack/personal.md"
            personal.parent.mkdir(parents=True)
            personal.write_text("Keep this note\n")
            retired = []
            for host in (".agents", ".claude", ".cursor", ".grok"):
                path = root / host / "skills/setup-bstack"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.symlink_to("../../bstack/release/bstack/shared/setup-bstack" if host == ".agents"
                                else "../../.bstack/development/skills/setup-bstack")
                retired.append(path)
            install.install(True)
            self.assertTrue(all(not path.is_symlink() for path in retired))
            self.assertEqual(personal.read_text(), "Keep this note\n")
            custom_setup = root / ".grok/skills/setup-bstack"
            custom_setup.symlink_to("../../custom/setup")
            self.assertEqual(previous.readlink(), Path("../../.bstack/development/skills/how"))
            entry = (previous / "SKILL.md").read_text()
            self.assertIn(str(root / "bstack/release/bstack/engineering/how/INSTRUCTIONS.md"), entry)
            self.assertTrue((root / ".claude/skills/how/SKILL.md").is_file())
            self.assertEqual(install.install(), [])
            self.assertEqual(custom_setup.readlink(), Path("../../custom/setup"))
            previous.unlink()
            previous.symlink_to("../../custom/how")
            before = self.snapshot(root)
            with self.assertRaisesRegex(ValueError, "Existing entry would be replaced"):
                install.install(True)
            self.assertEqual(self.snapshot(root), before)

    def test_refuse_changed_rule(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(install, "ROOT", Path(folder)):
            self.prepare(Path(folder))
            rule = Path(folder) / ".cursor/rules/bstack-router.mdc"
            rule.parent.mkdir(parents=True)
            rule.write_text("user policy\n")
            with self.assertRaisesRegex(ValueError, "Review changed rule"):
                install.install(True)
            self.assertEqual(rule.read_text(), "user policy\n")
            self.assertFalse((Path(folder) / ".codex/config.toml").exists())

    def test_owned_skills_and_portable_dependencies_on_all_hosts(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(install, "ROOT", Path(folder)):
            root = Path(folder)
            self.prepare(root)
            custom = root / ".grok/skills/my-skill/SKILL.md"
            custom.parent.mkdir(parents=True)
            custom.write_text("User skill\n")
            install.install(True)
            for host in (".agents", ".claude", ".cursor", ".grok"):
                for name in ("wayfinder", "prototype", "research", "handoff", "implement", "how", "bstack-setup"):
                    self.assertTrue((root / host / "skills" / name / "SKILL.md").is_file())
                self.assertFalse((root / host / "skills/setup-bstack").exists())
            self.assertEqual(custom.read_text(), "User skill\n")
            self.assertEqual(install.install(), [])

    def test_skill_collision_refuses_before_mutating_configuration(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(install, "ROOT", Path(folder)):
            root = Path(folder)
            self.prepare(root)
            custom = root / ".grok/skills/wayfinder/SKILL.md"
            custom.parent.mkdir(parents=True)
            custom.write_text("Keep user entry\n")
            with self.assertRaisesRegex(ValueError, "Existing entry would be replaced"):
                install.install(True)
            self.assertFalse((root / ".codex/config.toml").exists())
            self.assertEqual(custom.read_text(), "Keep user entry\n")

    def test_external_host_skills_directory_is_rejected_without_any_writes(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            root, external = base / "checkout", base / "shared-skills"
            root.mkdir()
            external.mkdir()
            self.prepare(root)
            (root / ".grok").mkdir()
            (root / ".grok/skills").symlink_to(external, target_is_directory=True)
            (external / "keep.md").write_text("Shared host data\n")
            before = self.snapshot(base)
            with patch.object(install, "ROOT", root):
                for apply in (False, True):
                    with self.subTest(apply=apply), self.assertRaisesRegex(ValueError, "Symlink ancestor"):
                        install.install(apply)
                    self.assertEqual(self.snapshot(base), before)

    def test_config_and_rule_ancestors_and_leaf_symlinks_are_rejected_before_writes(self):
        cases = ((".codex", True), (".cursor/rules", True), (".grok/hooks", True),
                 (".claude/settings.json", False), (".codex/config.toml", False),
                 (".cursor/rules/bstack-router.mdc", False))
        for relative, directory in cases:
            with self.subTest(relative=relative), tempfile.TemporaryDirectory() as folder:
                base = Path(folder)
                root, external = base / "checkout", base / "shared-target"
                root.mkdir()
                self.prepare(root)
                if directory:
                    external.mkdir()
                else:
                    external.write_text("{}\n")
                alias = root / relative
                alias.parent.mkdir(parents=True, exist_ok=True)
                alias.symlink_to(external, target_is_directory=directory)
                before = self.snapshot(base)
                with patch.object(install, "ROOT", root), self.assertRaisesRegex(ValueError, "Symlink"):
                    install.install(True)
                self.assertEqual(self.snapshot(base), before)

    def test_internal_symlink_ancestor_is_also_rejected(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(install, "ROOT", Path(folder)):
            root = Path(folder)
            self.prepare(root)
            (root / "shared-skills").mkdir()
            (root / ".grok").mkdir()
            (root / ".grok/skills").symlink_to("../shared-skills", target_is_directory=True)
            before = self.snapshot(root)
            with self.assertRaisesRegex(ValueError, "Symlink ancestor"):
                install.install(True)
            self.assertEqual(self.snapshot(root), before)


if __name__ == "__main__":
    unittest.main()
