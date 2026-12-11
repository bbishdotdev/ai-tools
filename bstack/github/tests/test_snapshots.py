import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[2] / "engineering/review-pr/scripts"
sys.path.insert(0, str(SCRIPTS))

import host
from contracts import ReviewError


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="bstack-snapshot-test-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.repository = self.root / "objects"
        subprocess.run(["git", "init", "--bare", "--quiet", str(self.repository)], check=True)

    def git(self, *arguments, data=None):
        return subprocess.check_output(["git", "-C", str(self.repository), *arguments], input=data)

    def tree(self, files):
        entries = []
        for name, mode, data in files:
            sha = self.git("hash-object", "-w", "--stdin", data=data).strip()
            entries.append(mode.encode() + b" blob " + sha + b"\t" + name.encode() + b"\0")
        return self.git("mktree", "-z", data=b"".join(entries)).decode().strip()

    def test_snapshot_reads_raw_files_with_bounded_git_processes(self):
        files = [(f"file-{number:03}.txt", "100644", f"value {number}\n".encode()) for number in range(80)]
        files += [(".gitattributes", "100644", b"*.txt text eol=crlf\nomitted.txt export-ignore\nexpanded.txt export-subst\n"),
                  ("omitted.txt", "100644", b"keep this file\n"),
                  ("expanded.txt", "100644", b"$Format:%H$\n"),
                  ("tab\tand\n雪.txt", "100644", b"unchanged\n"),
                  ("binary", "100644", b"\x00\xff\x01"),
                  ("run", "100755", b"#!/bin/sh\nexit 0\n"),
                  ("outside", "120000", b"../../outside")]
        tree = self.tree(files)
        destination = self.root / "snapshot"
        with patch.object(host.subprocess, "Popen", wraps=subprocess.Popen) as processes:
            index, limits = host.materialize(self.repository, tree, destination)
        self.assertEqual(limits, [])
        self.assertEqual(set(index), {name for name, _, _ in files})
        for name, mode, data in files:
            self.assertEqual(index[name]["mode"], mode)
            self.assertEqual(index[name]["sha"], self.git("hash-object", "--stdin", data=data).decode().strip())
            if mode == "120000":
                self.assertFalse(os.path.lexists(destination / name))
                self.assertIsNone(index[name]["lines"])
            else:
                self.assertEqual((destination / name).read_bytes(), data)
                self.assertEqual((destination / name).stat().st_mode & 0o777, 0o400)
                self.assertEqual(index[name]["lines"], None if b"\x00" in data else len(data.decode().splitlines()))
        self.assertLessEqual(processes.call_count, 3)

    def test_snapshot_larger_than_command_limit_keeps_the_tree_limit(self):
        data = b"\0" * (28 * 1024 * 1024)
        tree = self.tree([("first", "100644", data), ("second", "100644", data)])
        index, _ = host.materialize(self.repository, tree, self.root / "large")
        self.assertEqual(set(index), {"first", "second"})
        self.assertEqual((self.root / "large/first").read_bytes(), data)
        self.assertEqual((self.root / "large/second").read_bytes(), data)
        oversized = self.tree([(str(number), "100644", data) for number in range(10)])
        with self.assertRaisesRegex(ReviewError, "Snapshot exceeds 250 MiB"):
            host.materialize(self.repository, oversized, self.root / "oversized")

    def test_missing_blob_reports_a_snapshot_failure(self):
        tree = self.tree([("missing", "100644", b"missing content\n")])
        sha = self.git("rev-parse", tree + ":missing").decode().strip()
        (self.repository / "objects" / sha[:2] / sha[2:]).unlink()
        with self.assertRaisesRegex(ReviewError, "snapshot blob size"):
            host.materialize(self.repository, tree, self.root / "snapshot")


if __name__ == "__main__":
    unittest.main()
