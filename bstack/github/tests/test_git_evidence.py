import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from git_evidence import collect


class PinnedEvidenceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repo = self.root / "work"
        self.repo.mkdir()
        self.git("init", "--quiet")
        (self.repo / "file").write_text("before\n")
        (self.repo / "tool").write_text("contents\n")
        (self.repo / "link").write_text("old link\n")
        self.base = self.commit("initial")

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), "-c", "user.name=Author",
                                        "-c", "user.email=author@example.com", *args]).decode().strip()

    def commit(self, message):
        self.git("add", ".")
        self.git("commit", "--quiet", "-m", message)
        return self.git("rev-parse", "HEAD")

    def test_large_diffs_use_their_own_history_and_ignore_checkout_changes(self):
        (self.repo / "upstream").write_text("unrelated\n")
        trunk = self.commit("advance trunk")
        self.git("checkout", "--detach", "--quiet", self.base)
        (self.repo / "file").rename(self.repo / "name with\ntwo lines")
        (self.repo / "tool").chmod(0o755)
        (self.repo / "link").unlink()
        (self.repo / "link").symlink_to("tool")
        (self.repo / "image").write_bytes(b"\0\x81\x82")
        for i in range(305):
            (self.repo / str(i)).write_text(f"line {i}\n")
        feature = self.commit("introduce files")
        (self.repo / "304").write_text("final\n")
        head = self.commit("revise last file")
        (self.repo / "304").write_text("uncommitted\n")
        self.git("replace", head, self.base)
        pins = {"target": (trunk, head), 1: (feature, head), 2: (self.base, "e" * 40), 3: (head[:8], head)}
        result = collect(self.repo, "example.com", "org/repo", pins)
        self.assertEqual(set(result), {"target", 1})
        self.assertFalse((self.repo / ".bstack/pr-diffs").exists())
        target = result["target"]
        self.assertEqual(target["merge_base_commit"]["sha"], self.base)
        self.assertEqual([item["sha"] for item in target["commits"]], [head, feature])
        files = {item["filename"]: item for item in target["files"]}
        self.assertEqual(len(files), 309)
        self.assertEqual(files["link"]["mode"], "120000")
        self.assertIn("-old link", files["link"]["patch"])
        self.assertIn("+tool", files["link"]["patch"])
        self.assertNotIn("upstream", files)
        self.assertEqual(files["name with\ntwo lines"]["previous_filename"], "file")
        self.assertEqual((files["tool"]["previous_mode"], files["tool"]["mode"]), ("100644", "100755"))
        self.assertTrue(files["image"]["binary"])
        self.assertEqual(files["image"]["sha"], self.git("rev-parse", feature + ":image"))
        self.assertIn("+final", files["304"]["patch"])
        self.assertEqual(result[1]["merge_base_commit"]["sha"], feature)
        change, = result[1]["files"]
        self.assertEqual((change["filename"], change["changes"]), ("304", 2))
        self.assertIn("-line 304\n+final", change["patch"])

    def test_bulk_fetch_requires_opt_in_and_reuses_only_intact_matching_pairs(self):
        (self.repo / "trunk").write_text("other change\n")
        trunk = self.commit("advance")
        self.git("checkout", "--detach", "--quiet", self.base)
        (self.repo / "file").write_text("after\n")
        head = self.commit("change")
        project = self.root / "project"
        project.mkdir()
        subprocess.run(["git", "init", "--quiet", str(project)], check=True)
        subprocess.run(["git", "-C", str(project), "fetch", "--quiet", "--depth=1", self.repo.as_uri(), trunk, head], check=True)
        for tip in (trunk, head):
            subprocess.run(["git", "-C", str(project), "cat-file", "-e", tip], check=True)
        (project / ".gitignore").write_text(".bstack/\n")
        shim = self.root / "git"
        shim.write_text(f"""#!{sys.executable}
import json, os, subprocess, sys
args = sys.argv[1:]
if "fetch" in args:
    with open({str(self.root / "fetches")!r}, "a") as stream:
        stream.write(json.dumps(args) + "\\n")
    args[args.index("https://example.com/org/repo.git")] = {str(self.repo)!r}
    os.environ["GIT_ALLOW_PROTOCOL"] = "file"
raise SystemExit(subprocess.call([{shutil.which("git")!r}, *args]))
""")
        shim.chmod(0o755)
        pins = {"target": (trunk, head), 1: (trunk, head), 2: (head, head), 3: (head, trunk)}
        args = project, "example.com", "org/repo", pins
        events = self.root / "fetches"
        with patch.dict(os.environ, PATH=str(self.root) + os.pathsep + os.environ["PATH"]):
            self.assertEqual(set(collect(*args)), {2})
            self.assertEqual(set(collect(*args, source="local")), {2})
            self.assertFalse(events.exists())
            first = collect(*args, source="git")
            self.assertEqual(set(first), set(pins))
            self.assertEqual(first["target"]["merge_base_commit"]["sha"], self.base)
            self.assertEqual(first["target"]["commits"][0]["sha"], head)
            self.assertNotIn("commits", first[1])
            self.assertEqual(collect(project, "example.com", "org/repo", {4: (trunk, head)}), {4: first[1]})
            self.assertEqual(first[2]["files"], [])
            self.assertEqual(collect(*args, source="git"), first)
            self.assertEqual(set(collect(project, "example.com", "org/other", pins)), {2})
            request, = [json.loads(line) for line in events.read_text().splitlines()]
            self.assertTrue({head, trunk}.issubset(request))
            for path in (project / ".bstack/pr-diffs").iterdir():
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                path.write_bytes(path.read_bytes().replace(b"+after", b"+other"))
            self.assertEqual(set(collect(*args)), {2, 3})
            self.assertEqual(collect(*args, source="git"), first)
            self.assertEqual(len(events.read_text().splitlines()), 2)
