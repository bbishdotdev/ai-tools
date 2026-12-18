"""Publication contract tests. GitHub mutations run only against the fake transport."""

import copy
import fcntl
import importlib.util
import itertools
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


HELPER = Path(__file__).resolve().parents[1] / "pr.py"
spec = importlib.util.spec_from_file_location("bstack_pr", HELPER)
pr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pr)


def raw_pr(number=7, head="other", body="Fix a separate behavior", files=1):
    return {"number": number, "html_url": f"https://github.com/acme/tool/pull/{number}",
            "title": "Other improvement", "body": body, "state": "open", "draft": False,
            "updated_at": "2026-01-01T00:00:00Z", "changed_files": files,
            "head": {"ref": head, "sha": "other-sha", "repo": {"full_name": "acme/tool"}},
            "base": {"ref": "main", "sha": "base-sha", "repo": {"full_name": "acme/tool"}}}


FILE = {"filename": "shared.py", "changes": 2, "additions": 1, "deletions": 1,
        "patch": "@@ -1 +1 @@\n-old\n+new"}


class FakeGitHub:
    repo = "acme/tool"
    host = "github.com"

    def __init__(self, prs=None):
        self.raw = {item["number"]: copy.deepcopy(item) for item in (prs or [])}
        self.refs = {"base": {"repo": self.repo, "ref": "main", "sha": "base-sha"},
                     "head": {"repo": self.repo, "ref": "feature", "sha": "head-sha"}}
        self.calls = []
        self.reads = []
        self.supports_attach = True
        self.partial_upload = False
        self.create_result = 0
        self.create_does_nothing = False
        self.after_create = None
        self.after_ready = None
        self.after_undo = None
        self.undo_does_nothing = False
        self.after_edit = None
        self.fail_next_pulls = False
        self.missing_patch = False
        self.compare_files = None
        self.detail_failure = False

    def target(self, base, head):
        return copy.deepcopy(self.refs)

    def pulls(self):
        if self.fail_next_pulls:
            self.fail_next_pulls = False
            pr.fail("github_read_failed", "Simulated interrupted read")
        return [pr.metadata(item) for item in self.raw.values() if item["state"] == "open"]

    def pr(self, number):
        return pr.metadata(copy.deepcopy(self.raw[number]))

    def api(self, suffix, pages=False):
        self.reads.append((suffix, pages))
        if suffix.startswith("compare/"):
            files = self.compare_files if self.compare_files is not None else [copy.deepcopy(FILE)]
            return [{"total_commits": 1, "commits": [{"sha": "head-sha"}], "files": files}]
        number = int(suffix.split("/")[1])
        if self.detail_failure:
            pr.fail("github_read_failed", "Simulated failed details")
        if "/files?" in suffix:
            file = copy.deepcopy(FILE)
            if self.missing_patch:
                file.pop("patch")
            return [[file]]
        return copy.deepcopy(self.raw[number])

    def attachments_supported(self):
        return self.supports_attach and self.host == "github.com"

    def verify_writer(self, target, operation=None):
        return None

    def execute(self, operation, fields, directory, before_write=None):
        transport = pr.CLITransport(self)
        transport.before_write = before_write
        return transport.write(operation, fields, directory)

    def supports(self, operation):
        return False if operation == "create_attachments" else self.attachments_supported() if operation == "attachments" else True

    def run(self, args, cwd=None):
        self.calls.append((list(args), str(cwd)))
        command = args[1]
        result = 0
        if command == "create":
            if self.create_does_nothing:
                return subprocess.CompletedProcess(args, 1, "", "uncertain connection failure")
            item = raw_pr(99, "feature", Path(args[args.index("--body-file") + 1]).read_bytes().decode())
            item["draft"] = True
            item["head"]["sha"] = "head-sha"
            item["title"] = args[args.index("--title") + 1]
            self.raw[99] = item
            result = self.create_result
            if self.after_create:
                self.after_create(self)
        elif command == "edit":
            number = int(args[2])
            body = Path(args[args.index("--body-file") + 1]).read_bytes().decode()
            if "--attach" in args:
                for index, arg in enumerate(args):
                    if arg == "--attach":
                        file = args[index + 1]
                        assert (Path(cwd) / file).is_file()
                        body = body.replace("](" + file + ")", "](https://github.com/user-attachments/assets/fixture)")
                if self.partial_upload:
                    result = 1
                    original = Path(args[args.index("--body-file") + 1]).read_bytes().decode()
                    body = body.split("\n", 1)[0] + "\n" + original[original.index("<!-- bstack-pr:"):]
            self.raw[number]["body"] = body
            if self.after_edit:
                self.after_edit(self)
        elif command == "ready":
            number = int(args[2])
            if "--undo" not in args or not self.undo_does_nothing:
                self.raw[number]["draft"] = "--undo" in args
            if self.after_ready and "--undo" not in args:
                self.after_ready(self)
            if self.after_undo and "--undo" in args:
                self.after_undo(self)
        else:
            raise AssertionError(args)
        return subprocess.CompletedProcess(args, result, "https://github.com/acme/tool/pull/99\n", "upload failed" if result else "")


class PRTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pr helper spaces ")
        self.root = Path(self.temp.name)
        self.scan_path = self.root / "scan.json"
        self.review_path = self.root / "review.json"
        self.body_path = self.root / "body with spaces.md"
        self.body_path.write_text("## What changed\n\nFix target behavior.\n\n## Validation\n\nUnit checks passed.\n")
        self.bundle = self.root / "bundle with spaces"

    def tearDown(self):
        self.temp.cleanup()

    def scan(self, gh):
        return pr.scan_repository(gh, "main", "feature", self.scan_path)

    def prepare(self, gh=None, disposition="clear", evidence=None, draft=False, media=False, skip_reviews=False, **options):
        gh = gh or FakeGitHub([raw_pr()])
        self.scan(gh)
        scan = pr.read_json(self.scan_path)
        review = {"version": 1, "scanId": scan["scanId"], "reviews": [] if skip_reviews else [
            {"number": item["number"], "disposition": disposition,
             "reason": "Independent behavior despite shared.py" if disposition == "clear" else "Both replace the same routing policy",
             "evidence": evidence or ["Compared target and PR patches plus title and intent"]}
            for item in scan["openPrs"] if not pr.same_head(item, scan)]}
        pr.write_json(self.review_path, review)
        media_path = None
        if media:
            self.body_path.write_text(self.body_path.read_text() + "\n<!-- bstack-visual:flow -->\n")
            (self.root / "image with spaces.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"/>')
            media_path = self.root / "media.json"
            pr.write_json(media_path, [{"id": "flow", "file": "image with spaces.svg", "alt": "Routing flow",
                                        "fallback": "```mermaid\nflowchart LR\n A --> B\n```"}])
        result = pr.prepare_bundle(self.scan_path, self.review_path, "Fix behavior $(do-not-run)", self.body_path,
                                   self.bundle, media_path, draft, **options)
        return gh, result

    def mutations(self, gh, command):
        return [args for args, _ in gh.calls if args[1] == command]

    def reject_next(self, gh, command, message="HTTP 403: Resource not accessible by integration", applied=False):
        original = gh.run
        def run(args, cwd=None):
            if args[1] != command:
                return original(args, cwd)
            gh.run = original
            if applied:
                original(args, cwd)
            else:
                gh.calls.append((list(args), str(cwd)))
            return subprocess.CompletedProcess(args, 1, "", message)
        gh.run = run

    def test_scan_contains_semantic_context_and_patches(self):
        result = self.scan(FakeGitHub([raw_pr()]))
        saved = pr.read_json(self.scan_path)
        self.assertTrue(result["coverage"]["complete"])
        self.assertEqual(saved["pullRequests"][0]["body"], "Fix a separate behavior")
        self.assertEqual(saved["pullRequests"][0]["files"][0]["patch"], FILE["patch"])
        self.assertEqual(saved["comparison"]["files"][0], FILE)
        self.assertEqual(saved["scanId"], pr.validate_scan(saved)["scanId"])

    def test_scan_presents_current_text_if_the_reviewed_revisions_still_match(self):
        gh = FakeGitHub([raw_pr()])
        original = gh.api
        def update(suffix, pages=False):
            if suffix == "pulls/7":
                gh.raw[7].update(title="Revised scope", body="Check compatibility.")
            return original(suffix, pages)
        gh.api = update
        result = self.scan(gh)
        self.assertTrue(result["coverage"]["complete"])
        saved = pr.read_json(self.scan_path)
        for item in (saved["openPrs"][0], saved["pullRequests"][0]):
            self.assertEqual((item["title"], item["body"]), ("Revised scope", "Check compatibility."))

    def test_large_scans_keep_verifiable_patch_data_in_the_bundle(self):
        gh = FakeGitHub([raw_pr(7), raw_pr(8)])
        gh.compare_files = [{**FILE, "patch": "@@ -1 +1 @@\n-old\n+" + ("long" * 3000)}]
        with mock.patch.object(pr, "MAX_BYTES", 6000):
            self.prepare(gh)
            scan = pr.read_json(self.scan_path)
            self.assertGreater(len(scan["parts"]["target"]), 1)
            first = pr.part_path(self.scan_path, scan["parts"]["target"][0])
            first.write_bytes(b"changed")
            with self.assertRaisesRegex(pr.Error, "evidence changed"):
                pr.prepare_bundle(self.scan_path, self.review_path, "Example", self.body_path, self.root / "other")
            bundle_scan = self.bundle / "scan.json"
            saved = pr.load_bundle(self.bundle)[1]
            pr.restore_parts(saved, bundle_scan)
            self.assertEqual(saved["comparison"]["files"], gh.compare_files)
        result = subprocess.run([sys.executable, str(HELPER), "show", "--scan", str(bundle_scan),
                                 "--number", "8", "--number", "7"], capture_output=True, text=True, check=True)
        self.assertEqual([(r["number"], r["files"][0]["patch"]) for r in json.loads(result.stdout)["value"]],
                         [(8, FILE["patch"]), (7, FILE["patch"])])
        pr.part_path(bundle_scan, scan["parts"]["target"][0]).unlink()
        with self.assertRaisesRegex(pr.Error, "Bundle files changed"):
            pr.publish_bundle(self.bundle, True, gh)
        self.assertEqual(gh.calls, [])

    def test_local_scan_includes_drafts_and_keeps_missing_objects_incomplete(self):
        gh = FakeGitHub([raw_pr(7), dict(raw_pr(8), draft=True)])
        gh.raw[8]["base"]["sha"] = "different-base"
        def collect(project, host, repo, pins, source, repository):
            self.assertEqual(pins[8], ("different-base", "other-sha"))
            self.assertEqual(source, "local")
            gh.refs["head"]["sha"] = "moved"
            return {"target": {"files": [FILE] * 301}, 8: {"files": [FILE]}}
        with mock.patch.object(pr.git_evidence, "collect", side_effect=collect):
            result = pr.scan_repository(gh, "main", "feature", self.scan_path, self.root, "local")
        self.assertFalse(result["coverage"]["complete"])
        self.assertEqual(gh.reads, [])
        self.assertEqual(result["gitComparisons"], 2)
        self.assertEqual(len(result["coverage"]["issues"]), 2)
        self.assertIn("#7", result["coverage"]["issues"][0])
        self.assertIn("changed during", result["coverage"]["issues"][1])
        saved = pr.read_json(self.scan_path)
        self.assertEqual(len(saved["comparison"]["files"]), 301)
        self.assertTrue(saved["pullRequests"][0]["draft"])
        self.assertEqual(pr.review_scan(saved, {"version": 1, "scanId": saved["scanId"], "reviews": []})["missing"], [7, 8])

    def test_comparison_300_file_cap_is_incomplete(self):
        gh = FakeGitHub()
        gh.compare_files = [FILE] * 300
        result = self.scan(gh)
        self.assertFalse(result["coverage"]["complete"])
        self.assertIn("300-file", result["coverage"]["issues"][0])

    def test_missing_patch_and_failed_details_are_incomplete(self):
        gh = FakeGitHub([raw_pr()])
        gh.missing_patch = True
        self.assertFalse(self.scan(gh)["coverage"]["complete"])
        self.scan_path.unlink()
        gh.detail_failure = True
        result = self.scan(gh)
        self.assertFalse(result["coverage"]["complete"])
        self.assertIn("unavailable", result["coverage"]["issues"][0])

    def test_scan_changed_while_reading_is_incomplete(self):
        gh = FakeGitHub([raw_pr()])
        original = gh.api
        def change(suffix, pages=False):
            result = original(suffix, pages)
            gh.refs["head"]["sha"] = "changed-sha"
            return result
        gh.api = change
        self.assertFalse(self.scan(gh)["coverage"]["complete"])

    def test_semantic_warning_for_different_files_keeps_draft(self):
        gh, result = self.prepare(disposition="contradiction")
        body = (self.bundle / "body.fallback.md").read_text()
        self.assertTrue(body.startswith("> Overlap review needs attention:"))
        self.assertIn("[\u00237](https://github.com/acme/tool/pull/7)", body)
        self.assertIn("Reviewer attention", body)
        self.assertNotIn("This PR remains a draft.", body)
        self.assertTrue(result["retainDraft"])
        published = pr.publish_bundle(self.bundle, True, gh)
        self.assertEqual(published["status"], "draft")
        with self.assertRaisesRegex(pr.Error, "refresh"):
            pr.readiness(self.bundle, "ready", True, gh)
        self.assertFalse(self.mutations(gh, "ready"))

    def test_shared_paths_do_not_imply_conflict_clean_review_goes_ready(self):
        gh, result = self.prepare()
        self.assertFalse(result["retainDraft"])
        body = (self.bundle / "body.fallback.md").read_text()
        self.assertNotIn("Overlap review needs attention", body)
        published = pr.publish_bundle(self.bundle, True, gh)
        self.assertEqual(published["status"], "ready")
        create = self.mutations(gh, "create")[0]
        self.assertIn("--draft", create)
        for key, value in (("--repo", "acme/tool"), ("--base", "main"), ("--head", "feature")):
            self.assertEqual(create[create.index(key) + 1], value)
        self.assertEqual(create[create.index("--body-file") + 1], str(self.bundle / "body.fallback.md"))
        self.assertEqual(create[create.index("--title") + 1], "Fix behavior $(do-not-run)")

    def test_missing_reviews_and_explicit_draft_stay_draft(self):
        gh, result = self.prepare(skip_reviews=True)
        self.assertEqual(result["assessment"]["missing"], [7])
        self.assertEqual(pr.publish_bundle(self.bundle, True, gh)["status"], "draft")
        self.assertIn("Missing semantic review", gh.raw[99]["body"])
        self.assertIn("> Overlap review is incomplete.", gh.raw[99]["body"])
        self.assertNotIn("This PR remains a draft.", gh.raw[99]["body"])
        with self.assertRaisesRegex(pr.Error, "refresh"):
            pr.readiness(self.bundle, "ready", True, gh)
        self.assertTrue(gh.raw[99]["draft"])

    def publish_then_prepare_refresh(self, **options):
        gh, _ = self.prepare(draft=True)
        self.assertEqual(pr.publish_bundle(self.bundle, True, gh)["status"], "draft")
        first = self.bundle
        self.scan_path, self.bundle = self.root / "scan two.json", self.root / "bundle two"
        self.body_path.write_text("## What changed\n\nRecorded the final results.\n")
        self.prepare(gh, **options)
        return gh, first

    def test_refresh_replaces_owned_body_and_keeps_draft(self):
        gh, first = self.publish_then_prepare_refresh()
        self.assertEqual(pr.refresh_bundle(self.bundle, first, False)["status"], "plan")
        result = pr.refresh_bundle(self.bundle, first, True, gh)
        self.assertEqual((result["status"], result["draft"]), ("draft", True))
        self.assertEqual(gh.raw[99]["body"], (self.bundle / "body.fallback.md").read_text())
        self.assertIn("Recorded the final results.", gh.raw[99]["body"])
        self.assertEqual(pr.read_json(first / "publication.json")["status"], "superseded")
        self.assertFalse(self.mutations(gh, "create")[1:])

    def test_refresh_checks_the_proposed_change_even_with_the_new_marker(self):
        gh, first = self.publish_then_prepare_refresh()
        def revert_edit(fake):
            item = fake.raw[99]
            item["body"] = item["body"].replace("Recorded the final results.", "Fix target behavior.")
        gh.after_edit = revert_edit
        with self.assertRaises(pr.Error) as error:
            pr.refresh_bundle(self.bundle, first, True, gh)
        self.assertEqual(error.exception.code, "refresh_failed")
        with self.assertRaises(pr.Error) as retry:
            pr.publish_bundle(self.bundle, True, gh)
        self.assertEqual(retry.exception.code, "refresh_required")
        self.assertTrue(gh.raw[99]["draft"])
        self.assertIn("Fix target behavior.", gh.raw[99]["body"])
        self.assertEqual(pr.read_json(first / "publication.json")["status"], "draft")

    def test_refresh_refuses_overlapping_edits(self):
        gh, first = self.publish_then_prepare_refresh()
        gh.raw[99]["body"] = gh.raw[99]["body"].replace("Fix target behavior.", "Edited by hand.")
        with self.assertRaises(pr.Error) as raised:
            pr.refresh_bundle(self.bundle, first, True, gh)
        self.assertEqual(raised.exception.code, "body_changed")
        self.assertIn("Edited by hand.", gh.raw[99]["body"])

    def test_refresh_coalesces_identical_insertions_and_refuses_competing_ones(self):
        self.body_path.write_text("Before.\nAfter.\n")
        gh, _ = self.prepare(draft=True)
        pr.publish_bundle(self.bundle, True, gh)
        first, self.bundle, self.scan_path = self.bundle, self.root / "next", self.root / "next.json"
        self.body_path.write_text("Before.\nReady.\nAfter.\n")
        self.prepare(gh)
        edited = gh.raw[99]["body"].replace("After.", "Pending.\nAfter.")
        gh.raw[99]["body"] = edited
        with self.assertRaises(pr.Error) as error:
            pr.refresh_bundle(self.bundle, first, True, gh)
        self.assertEqual(error.exception.code, "body_changed")
        self.assertEqual(gh.raw[99]["body"], edited)
        gh.raw[99]["body"] = edited.replace("Pending.", "Ready.")
        self.assertEqual(pr.refresh_bundle(self.bundle, first, True, gh)["status"], "draft")
        self.assertTrue(gh.raw[99]["body"].startswith("Before.\nReady.\nAfter.\n"))
        self.assertEqual(len(self.mutations(gh, "edit")), 1)

    def test_refresh_preserves_a_line_edited_next_to_a_deletion_on_retry(self):
        def interrupt(fake):
            raise KeyboardInterrupt
        for case in ("immediate", "interrupted", "paragraphs"):
            with self.subTest(case=case):
                self.scan_path = self.root / f"scan-{case}.json"
                self.bundle = self.root / f"bundle-{case}"
                separator = "\n\n" if case == "paragraphs" else "\n"
                self.body_path.write_text(separator.join(["Summary.", "Obsolete note.", "Checks pending."]) + "\n")
                gh, _ = self.prepare(draft=True)
                pr.publish_bundle(self.bundle, True, gh)
                previous = self.bundle
                self.scan_path = self.root / f"next-scan-{case}.json"
                self.bundle = self.root / f"next-{case}"
                self.body_path.write_text("Summary." + separator + "Checks pending.\n")
                review = "Reviewer note.\n\nChecks pending." if case == "paragraphs" else "Checks passed."
                item = gh.raw[99]
                item["body"] = item["body"].replace("Checks pending.", review)
                self.prepare(gh)
                if case != "immediate":
                    gh.after_edit = interrupt
                    with self.assertRaises(KeyboardInterrupt):
                        pr.refresh_bundle(self.bundle, previous, True, gh)
                    gh.after_edit = None
                if case == "paragraphs":
                    merged = item["body"] + "\n[example]: https://example.org/test\n"
                    restored = merged.replace("Reviewer note.", "Obsolete note.\n\nReviewer note.")
                    for summary, checks in itertools.product(("Summary.", "Revised summary."), ("Checks pending.", "Checks done.")):
                        conflict = restored.replace("Summary.", summary).replace("Checks pending.", checks)
                        item["body"] = conflict
                        with self.assertRaises(pr.Error) as error:
                            pr.refresh_bundle(self.bundle, previous, True, gh)
                        self.assertEqual(error.exception.code, "refresh_failed")
                        self.assertEqual(item["body"], conflict)
                    item["body"] = merged
                self.assertEqual(pr.refresh_bundle(self.bundle, previous, True, gh)["status"], "draft")
                self.assertTrue(pr.refresh_bundle(self.bundle, previous, True, gh)["reused"])
                self.assertTrue(item["body"].startswith("Summary." + separator + review + "\n"))
                self.assertNotIn("Obsolete note.", item["body"])
                if case == "paragraphs":
                    self.assertEqual(item["body"], merged)
                self.assertEqual(len(self.mutations(gh, "edit")), 1)

    def test_refresh_preserves_edits_made_during_writer_verification(self):
        gh, first = self.publish_then_prepare_refresh()
        def verify_writer(target, operation=None):
            if operation == "body":
                gh.raw[99]["body"] = "From review.\n\n" + gh.raw[99]["body"] + "\nBuild pending."
        gh.verify_writer = verify_writer
        self.assertEqual(pr.refresh_bundle(self.bundle, first, True, gh)["status"], "draft")
        expected = (self.bundle / "body.fallback.md").read_text()
        self.assertEqual(gh.raw[99]["body"], "From review.\n\n" + expected + "\nBuild pending.")

    def test_refresh_returns_ready_pr_to_draft_for_incomplete_review(self):
        gh, first = self.publish_then_prepare_refresh(skip_reviews=True)
        gh.raw[99]["draft"] = False
        result = pr.refresh_bundle(self.bundle, first, True, gh)
        self.assertEqual((result["status"], result["draft"]), ("draft", True))
        self.assertTrue(gh.raw[99]["draft"])
        self.assertIn("Missing semantic review", gh.raw[99]["body"])
        self.assertEqual(pr.read_json(first / "publication.json")["status"], "superseded")
        calls = len(gh.calls)
        self.assertTrue(pr.refresh_bundle(self.bundle, first, True, gh)["reused"])
        self.assertEqual(len(gh.calls), calls)

    def test_rejected_refresh_keeps_previous_ownership_and_can_retry(self):
        gh, first = self.publish_then_prepare_refresh()
        previous = gh.raw[99]["body"]
        self.reject_next(gh, "edit")
        with self.assertRaises(pr.Error) as raised:
            pr.refresh_bundle(self.bundle, first, True, gh)
        self.assertEqual(raised.exception.code, "mutation_rejected")
        self.assertEqual(gh.raw[99]["body"], previous)
        self.assertEqual(pr.read_json(first / "publication.json")["status"], "draft")
        result = pr.refresh_bundle(self.bundle, first, True, gh)
        self.assertEqual(result["status"], "draft")
        self.assertEqual(len(self.mutations(gh, "edit")), 2)
        self.assertEqual(gh.raw[99]["body"], (self.bundle / "body.fallback.md").read_text())

    def test_refresh_reconciles_exact_prepared_body_and_required_draft(self):
        gh, first = self.publish_then_prepare_refresh(draft=True)
        gh.raw[99].update(body=(self.bundle / "body.fallback.md").read_text(), draft=False)
        result = pr.refresh_bundle(self.bundle, first, True, gh)
        self.assertEqual(result["status"], "draft")
        self.assertFalse(self.mutations(gh, "edit"))
        self.assertEqual(len(self.mutations(gh, "ready")), 1)
        self.assertEqual(pr.read_json(first / "publication.json")["supersededBy"], str(self.bundle))

    def test_refresh_retry_preserves_a_subsequent_explicit_promotion(self):
        gh, first = self.publish_then_prepare_refresh(draft=True)
        pr.refresh_bundle(self.bundle, first, True, gh)
        pr.readiness(self.bundle, "ready", True, gh)
        calls = len(gh.calls)
        self.assertEqual(pr.refresh_bundle(self.bundle, first, True, gh)["status"], "ready")
        self.assertFalse(gh.raw[99]["draft"])
        self.assertEqual(len(gh.calls), calls)

    def test_refresh_recovers_applied_body_after_read_or_local_state_interruption(self):
        gh, first = self.publish_then_prepare_refresh()
        original_read = gh.pr
        def interrupted(number):
            if getattr(gh, "fail_pr_read", False):
                gh.fail_pr_read = False
                pr.fail("github_read_failed", "Transient post-edit read failure")
            return original_read(number)
        gh.pr = interrupted
        gh.after_edit = lambda fake: setattr(fake, "fail_pr_read", True)
        with self.assertRaises(pr.Error):
            pr.refresh_bundle(self.bundle, first, True, gh)
        gh.after_edit = None
        original_save = pr.save_state
        def interrupt_supersession(directory, state):
            if directory == first and state["status"] == "superseded":
                raise OSError("Interrupted local ownership transfer")
            return original_save(directory, state)
        with mock.patch.object(pr, "save_state", side_effect=interrupt_supersession), self.assertRaises(OSError):
            pr.refresh_bundle(self.bundle, first, True, gh)
        self.assertEqual(pr.read_json(self.bundle / "publication.json")["pr"]["number"], 99)
        self.assertEqual(pr.refresh_bundle(self.bundle, first, True, gh)["status"], "draft")
        self.assertEqual(len(self.mutations(gh, "edit")), 1)
        self.assertEqual(pr.read_json(first / "publication.json")["status"], "superseded")

    def test_refresh_desired_body_still_requires_target_freshness_and_attribution(self):
        gh, first = self.publish_then_prepare_refresh()
        expected = (self.bundle / "body.fallback.md").read_text()
        gh.raw[99]["body"] = expected.replace("BStack PR", "Edited by hand")
        with self.assertRaises(pr.Error) as raised:
            pr.refresh_bundle(self.bundle, first, True, gh)
        self.assertEqual(raised.exception.code, "body_changed")
        gh.raw[99]["body"] = expected
        gh.raw[99]["base"]["ref"] = "unreviewed"
        with self.assertRaises(pr.Error) as raised:
            pr.refresh_bundle(self.bundle, first, True, gh)
        self.assertEqual(raised.exception.code, "ownership_changed")
        gh.raw[99]["base"]["ref"] = "main"
        gh.refs["head"]["sha"] = "new-head"
        self.assertEqual(pr.refresh_bundle(self.bundle, first, True, gh)["status"], "review_stale")
        self.assertFalse(self.mutations(gh, "edit"))

    def test_refresh_locks_both_bundles_and_refuses_another_successor(self):
        gh, first = self.publish_then_prepare_refresh()
        for directory in (first, self.bundle):
            with self.subTest(directory=directory), (directory / ".publish.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                with self.assertRaises(pr.Error) as raised:
                    pr.refresh_bundle(self.bundle, first, True, gh)
                self.assertEqual(raised.exception.code, "publication_busy")
        state = pr.read_json(first / "publication.json")
        state.update(status="superseded", supersededBy=str(self.root / "other bundle"))
        pr.save_state(first, state)
        with self.assertRaises(pr.Error) as raised:
            pr.refresh_bundle(self.bundle, first, True, gh)
        self.assertEqual(raised.exception.code, "ownership_changed")
        self.assertFalse(self.mutations(gh, "edit"))

    def test_refresh_returns_ready_pr_to_draft_for_flagged_review(self):
        gh, first = self.publish_then_prepare_refresh(disposition="contradiction")
        gh.raw[99]["draft"] = False
        result = pr.refresh_bundle(self.bundle, first, True, gh)
        self.assertEqual((result["status"], result["draft"]), ("draft", True))
        self.assertTrue(gh.raw[99]["body"].startswith("> Overlap review needs attention:"))

    def test_refresh_preserves_ready_status_after_a_clear_review(self):
        gh, first = self.publish_then_prepare_refresh()
        gh.raw[99]["draft"] = False
        result = pr.refresh_bundle(self.bundle, first, True, gh)
        self.assertEqual((result["status"], result["draft"]), ("ready", False))
        self.assertIn("Recorded the final results.", gh.raw[99]["body"])
        self.assertFalse(self.mutations(gh, "ready"))

    def test_refresh_verifies_draft_conversion_before_replacing_body_and_can_retry(self):
        gh, first = self.publish_then_prepare_refresh(skip_reviews=True)
        gh.raw[99]["draft"] = False
        original_body = gh.raw[99]["body"]
        gh.undo_does_nothing = True
        with self.assertRaises(pr.Error) as raised:
            pr.refresh_bundle(self.bundle, first, True, gh)
        self.assertEqual(raised.exception.code, "draft_restore_failed")
        self.assertEqual(gh.raw[99]["body"], original_body)
        self.assertFalse(pr.read_json(self.bundle / "publication.json")["attempted"])
        gh.undo_does_nothing = False
        self.assertEqual(pr.refresh_bundle(self.bundle, first, True, gh)["status"], "draft")

    def test_refresh_rechecks_ownership_after_draft_conversion(self):
        gh, first = self.publish_then_prepare_refresh(skip_reviews=True)
        gh.raw[99]["draft"] = False
        gh.after_undo = lambda fake: fake.raw[99].update(body="Changed outside the helper")
        with self.assertRaises(pr.Error) as raised:
            pr.refresh_bundle(self.bundle, first, True, gh)
        self.assertEqual(raised.exception.code, "ownership_changed")
        self.assertEqual(gh.raw[99]["body"], "Changed outside the helper")

    def test_refresh_rechecks_scan_after_draft_conversion(self):
        gh, first = self.publish_then_prepare_refresh(skip_reviews=True)
        gh.raw[99]["draft"] = False
        original_body = gh.raw[99]["body"]
        gh.after_undo = lambda fake: fake.refs["head"].update(sha="new-head")
        result = pr.refresh_bundle(self.bundle, first, True, gh)
        self.assertEqual(result["status"], "review_stale")
        self.assertTrue(gh.raw[99]["draft"])
        self.assertEqual(gh.raw[99]["body"], original_body)
        self.assertFalse(pr.read_json(self.bundle / "publication.json")["attempted"])

    def test_refresh_restores_draft_if_readied_during_body_update(self):
        gh, first = self.publish_then_prepare_refresh(skip_reviews=True)
        gh.after_edit = lambda fake: fake.raw[99].update(draft=False)
        result = pr.refresh_bundle(self.bundle, first, True, gh)
        self.assertEqual((result["status"], result["draft"]), ("draft", True))
        self.assertTrue(gh.raw[99]["draft"])
        self.assertIn("Missing semantic review", gh.raw[99]["body"])

    def test_explicit_draft_with_complete_review(self):
        gh, _ = self.prepare(draft=True)
        self.assertEqual(pr.publish_bundle(self.bundle, True, gh)["status"], "draft")

    def test_later_readiness_plans_locally_and_changes_only_the_owned_pr_state(self):
        gh, _ = self.prepare(draft=True, media=True)
        with self.assertRaisesRegex(pr.Error, "completed"):
            pr.readiness(self.bundle, "ready", True, gh)
        pr.publish_bundle(self.bundle, True, gh)
        published = gh.raw[99]["body"]
        journal = self.bundle / "publication.json"
        before = journal.read_bytes()
        plan = subprocess.run([sys.executable, str(HELPER), "readiness", "ready", "--bundle", str(self.bundle),
                               "--project", str(self.root), "--route", "ready=mcp"], text=True, capture_output=True)
        self.assertEqual(plan.returncode, 0, plan.stdout + plan.stderr)
        self.assertEqual(json.loads(plan.stdout)["value"]["status"], "plan")
        self.assertEqual(journal.read_bytes(), before)
        with pr.publication_locks(self.bundle), self.assertRaisesRegex(pr.Error, "Another publication"):
            pr.readiness(self.bundle, "ready", True, gh)
        for desired in ("ready", "draft"):
            with self.subTest(desired=desired):
                result = pr.readiness(self.bundle, desired, True, gh)
                self.assertEqual(result["status"], desired)
                self.assertEqual(gh.raw[99]["draft"], desired == "draft")
                self.assertTrue(pr.readiness(self.bundle, desired, True, gh)["reused"])
                self.assertEqual(pr.read_json(journal)["status"], desired)
        self.assertEqual(gh.raw[99]["body"], published)
        self.assertEqual([args[1] for args, _ in gh.calls], ["create", "edit", "ready", "ready"])
        self.assertIn("--undo", gh.calls[-1][0])

    def test_readiness_preserves_external_note_with_an_older_receipt(self):
        gh, _ = self.prepare(draft=True)
        note = "\nReviewer note.\n"
        gh.after_create = lambda fake: fake.raw[99].update(body=fake.raw[99]["body"] + note)
        self.assertEqual(pr.publish_bundle(self.bundle, True, gh)["status"], "draft")
        published = gh.raw[99]["body"]
        self.assertTrue(published.endswith(note))
        journal = self.bundle / "publication.json"
        receipt = pr.read_json(journal)
        self.assertEqual(receipt["lastBodyHash"], pr.digest(published))
        del receipt["renderHash"]
        pr.write_json(journal, receipt)
        self.assertEqual(pr.readiness(self.bundle, "ready", True, gh)["status"], "ready")
        self.assertFalse(gh.raw[99]["draft"])
        self.assertEqual(gh.raw[99]["body"], published)

    def test_later_readiness_needs_the_current_bundle_and_exact_reviewed_pr(self):
        gh, first = self.publish_then_prepare_refresh()
        pr.refresh_bundle(self.bundle, first, True, gh)
        with self.assertRaisesRegex(pr.Error, "completed"):
            pr.readiness(first, "ready", True, gh)
        for change in ({"body": gh.raw[99]["body"].replace("BStack PR", "Edited")}, {"state": "closed"}, {"body": "no marker"}):
            with self.subTest(change=change), mock.patch.dict(gh.raw[99], change), self.assertRaises(pr.Error):
                pr.readiness(self.bundle, "ready", True, gh)
        with mock.patch.dict(gh.raw[99]["head"], sha="new-head"):
            self.assertEqual(pr.readiness(self.bundle, "ready", True, gh)["status"], "review_stale")
        changed = {**gh.pr(99), "head": {**gh.pr(99)["head"], "sha": "different-read"}}
        with mock.patch.object(gh, "pr", return_value=changed):
            self.assertEqual(pr.readiness(self.bundle, "ready", True, gh)["status"], "review_stale")
        with mock.patch.dict(gh.raw[7], title="changed overlap"):
            self.assertEqual(pr.readiness(self.bundle, "ready", True, gh)["status"], "review_stale")
        self.assertFalse(self.mutations(gh, "ready"))
        self.assertEqual(pr.readiness(self.bundle, "ready", True, gh)["status"], "ready")
        gh.raw[8] = raw_pr(8)
        self.assertEqual(pr.readiness(self.bundle, "draft", True, gh)["status"], "draft")
        self.assertTrue(gh.raw[99]["draft"])

    def test_stale_promotion_retries_the_failed_draft_restore_only(self):
        gh, _ = self.prepare(draft=True)
        pr.publish_bundle(self.bundle, True, gh)
        def change(fake):
            fake.raw[8] = raw_pr(8)
            self.reject_next(fake, "ready")
        gh.after_ready = change
        with self.assertRaisesRegex(pr.Error, "rejected"):
            pr.readiness(self.bundle, "ready", True, gh)
        self.assertFalse(gh.raw[99]["draft"])
        self.assertEqual(pr.readiness(self.bundle, "ready", True, gh)["status"], "review_stale")
        self.assertTrue(gh.raw[99]["draft"])
        self.assertEqual(["--undo" in args for args in self.mutations(gh, "ready")], [False, True, True])

    def test_readiness_reconciles_an_interrupted_promotion_and_restores_draft_if_stale(self):
        gh, _ = self.prepare(draft=True)
        pr.publish_bundle(self.bundle, True, gh)
        before = gh.raw[99]["body"]
        gh.after_ready = lambda fake: setattr(fake, "fail_next_pulls", True)
        with self.assertRaisesRegex(pr.Error, "interrupted read"):
            pr.readiness(self.bundle, "ready", True, gh)
        self.assertFalse(gh.raw[99]["draft"])
        with self.assertRaisesRegex(pr.Error, "readiness"):
            pr.publish_bundle(self.bundle, True, gh)
        gh.raw[8] = raw_pr(8)
        recovered = pr.readiness(self.bundle, "ready", True, gh)
        self.assertEqual((recovered["status"], gh.raw[99]["draft"]), ("review_stale", True))
        self.assertEqual(gh.raw[99]["body"], before)
        self.assertEqual([args[1] for args, _ in gh.calls], ["create", "ready", "ready"])
        self.assertIn("--undo", gh.calls[-1][0])

    def test_incomplete_scan_can_prepare_and_publish_draft(self):
        gh = FakeGitHub([raw_pr()])
        gh.missing_patch = True
        gh, prepared = self.prepare(gh)
        self.assertTrue(prepared["retainDraft"])
        self.assertEqual(pr.publish_bundle(self.bundle, True, gh)["status"], "draft")

    def test_timestamp_only_does_not_invalidate_overlap_or_retry(self):
        gh, _ = self.prepare()
        gh.raw[7]["updated_at"] = "2026-02-01T00:00:00Z"
        self.assertEqual(pr.publish_bundle(self.bundle, True, gh)["status"], "ready")
        gh.raw[7]["title"] += " and an overlapping change"
        self.assertEqual(pr.publish_bundle(self.bundle, True, gh)["status"], "review_stale")
        self.assertEqual(len(self.mutations(gh, "create")), 1)

    def test_unrelated_text_changes_use_the_reviewed_diff_and_report_changed_context(self):
        gh = FakeGitHub([raw_pr()])
        gh.compare_files = [dict(FILE, filename="independent.py")]
        self.prepare(gh, draft=True)
        gh.raw[7]["body"] += " Revised instructions."
        self.assertEqual(pr.publish_bundle(self.bundle, True, gh)["status"], "draft")
        gh.raw[7]["title"] += " with tests"
        result = pr.readiness(self.bundle, "ready", True, gh)
        self.assertEqual(result["status"], "ready")
        self.assertIn("#7", " ".join(result["limitations"]))
        self.assertTrue(pr.publish_bundle(self.bundle, True, gh)["reused"])
        gh.raw[7]["head"]["sha"] = "new-revision"
        self.assertEqual(pr.publish_bundle(self.bundle, True, gh)["status"], "review_stale")
        self.assertEqual([args[1] for args, _ in gh.calls], ["create", "ready"])

    def test_interrupted_promotion_reports_changed_context_on_recovery(self):
        gh = FakeGitHub([raw_pr()])
        gh.compare_files = [dict(FILE, filename="independent.py")]
        self.prepare(gh)
        gh.after_ready = lambda fake: setattr(fake, "fail_next_pulls", True)
        with self.assertRaisesRegex(pr.Error, "interrupted read"):
            pr.publish_bundle(self.bundle, True, gh)
        gh.raw[7]["body"] += " Updated documentation."
        recovered = pr.publish_bundle(self.bundle, True, gh)
        self.assertTrue(recovered["reused"])
        self.assertIn("#7", " ".join(recovered["limitations"]))
        self.assertEqual([args[1] for args, _ in gh.calls], ["create", "ready"])

    def test_text_change_still_blocks_related_renamed_or_incomplete_work(self):
        for case in ("related", "rename", "incomplete"):
            with self.subTest(case=case):
                self.scan_path = self.root / f"{case}.json"
                self.bundle = self.root / case
                gh = FakeGitHub([raw_pr()])
                gh.compare_files = [dict(FILE, filename="independent.py")]
                if case == "rename":
                    gh.compare_files[0].update(status="renamed", previous_filename="shared.py")
                gh.missing_patch = case == "incomplete"
                self.prepare(gh, disposition="related" if case == "related" else "clear")
                gh.raw[7]["body"] += " Changed requirements."
                self.assertEqual(pr.publish_bundle(self.bundle, True, gh)["status"], "review_stale")
                self.assertEqual(gh.calls, [])

    def test_linked_prose_and_external_notes_survive_publication_and_refresh(self):
        source = "See the [guide](https://example.org/guide).\n\nTests passed.\n"
        self.body_path.write_text(source)
        gh, _ = self.prepare(draft=True, media=True)
        note = "\r\n[guide]: https://example.org/guide?source=build\r\n\r\nDeployment pending.\r\n"
        def annotate(fake):
            fake.raw[99]["body"] = "Reviewer note.\n\n" + fake.raw[99]["body"] + note
        gh.after_create = annotate
        self.assertEqual(pr.publish_bundle(self.bundle, True, gh)["status"], "draft")
        published = gh.raw[99]["body"]
        self.assertIn("user-attachments", published)
        self.assertIn(source, published)
        self.assertTrue(published.startswith("Reviewer note.\n\n"))
        self.assertTrue(published.endswith(note))
        self.assertTrue(pr.publish_bundle(self.bundle, True, gh)["reused"])
        gh.raw[99]["body"] = published.replace("See the", "Consult our")
        self.assertEqual(pr.readiness(self.bundle, "ready", True, gh)["status"], "ready")
        previous, self.bundle = self.bundle, self.root / "new"
        self.scan_path = self.root / "second.json"
        self.body_path.write_text(source.replace("Tests passed.", "Release verified."))
        self.prepare(gh)
        self.assertEqual(pr.refresh_bundle(self.bundle, previous, True, gh)["status"], "ready")
        self.assertTrue(pr.refresh_bundle(self.bundle, previous, True, gh)["reused"])
        expected = (self.bundle / "body.fallback.md").read_text().replace("See the", "Consult our")
        self.assertEqual(gh.raw[99]["body"], "Reviewer note.\n\n" + expected + note)
        self.assertEqual(pr.read_json(self.bundle / "publication.json")["lastBodyHash"], pr.digest(gh.raw[99]["body"]))
        self.assertEqual([args[1] for args, _ in gh.calls], ["create", "edit", "ready", "edit"])

    def test_attachment_retry_preserves_edits_before_and_after_upload(self):
        gh, _ = self.prepare(media=True)
        footer = "\r\n[results]: https://example.org/results\r\n"
        gh.after_create = lambda fake: fake.raw[99].update(body=fake.raw[99]["body"] + footer)
        def interrupt(fake):
            fake.raw[99]["body"] = fake.raw[99]["body"].replace("Fix target behavior.", "Edited during upload.")
            raise KeyboardInterrupt
        gh.after_edit = interrupt
        with self.assertRaises(KeyboardInterrupt):
            pr.publish_bundle(self.bundle, True, gh)
        self.assertTrue(gh.raw[99]["draft"])
        gh.after_edit = None
        self.assertEqual(pr.publish_bundle(self.bundle, True, gh)["status"], "ready")
        self.assertTrue(pr.publish_bundle(self.bundle, True, gh)["reused"])
        body = gh.raw[99]["body"]
        self.assertTrue(body.endswith(footer))
        self.assertIn("Edited during upload.", body)
        self.assertIn("user-attachments", body)
        self.assertEqual(sum("--attach" in args for args, _ in gh.calls), 1)

    def test_promotion_requires_intact_evidence_and_one_standalone_marker(self):
        gh, _ = self.prepare(draft=True, media=True)
        pr.publish_bundle(self.bundle, True, gh)
        body = gh.raw[99]["body"]
        marker = pr.read_json(self.bundle / "bundle.json")["marker"]
        for edited in (body + marker + "\n", body.replace(marker, "Quoted " + marker),
                       body.replace("![Routing flow]", r"\![Routing flow]"),
                       body.replace("user-attachments/assets/fixture", "user-attachments/assets/changed")):
            with self.subTest(edited=edited), mock.patch.dict(gh.raw[99], body=edited), self.assertRaises(pr.Error):
                pr.readiness(self.bundle, "ready", True, gh)
        self.assertFalse(self.mutations(gh, "ready"))

    def test_attachment_cannot_rewrite_an_external_link_to_the_same_file(self):
        gh, _ = self.prepare(media=True)
        note = "\n[Local](assets/flow.svg)\n"
        gh.after_create = lambda fake: fake.raw[99].update(body=fake.raw[99]["body"] + note)
        with self.assertRaises(pr.Error) as error:
            pr.publish_bundle(self.bundle, True, gh)
        self.assertEqual(error.exception.code, "body_changed")
        self.assertTrue(gh.raw[99]["body"].endswith(note))
        self.assertFalse(self.mutations(gh, "edit"))

    def test_missing_or_ambiguous_fallback_stops_upload(self):
        fallback = "```mermaid\nflowchart LR\n A --> B\n```"
        for index, replacement in enumerate(("", fallback + "\n\n" + fallback)):
            with self.subTest(replacement=replacement):
                self.bundle = self.root / f"bundle-{index}"
                self.scan_path = self.root / f"scan-{index}.json"
                self.body_path.write_text("Show a flow.\n")
                gh, _ = self.prepare(media=True)
                gh.after_create = lambda fake: fake.raw[99].update(body=fake.raw[99]["body"].replace(fallback, replacement))
                with self.assertRaises(pr.Error) as error:
                    pr.publish_bundle(self.bundle, True, gh)
                self.assertEqual(error.exception.code, "body_changed")
                self.assertTrue(gh.raw[99]["draft"])
                self.assertEqual(len(gh.calls), 1)

    def test_stale_target_prevents_any_mutation(self):
        gh, _ = self.prepare()
        gh.refs["head"]["sha"] = "new-head"
        self.assertEqual(pr.publish_bundle(self.bundle, True, gh)["status"], "review_stale")
        self.assertEqual(gh.calls, [])

    def test_changed_open_pr_body_or_new_pr_prevents_mutation(self):
        gh, _ = self.prepare()
        gh.raw[7]["body"] = "Now contradicts target"
        self.assertEqual(pr.publish_bundle(self.bundle, True, gh)["status"], "review_stale")
        self.assertEqual(gh.calls, [])

    def test_same_head_is_not_classified_or_overwritten(self):
        gh, result = self.prepare(FakeGitHub([raw_pr(7, "feature")]))
        self.assertEqual(result["assessment"]["missing"], [])
        self.assertEqual(pr.publish_bundle(self.bundle, True, gh)["status"], "existing_pr")
        self.assertEqual(gh.calls, [])

    def test_post_creation_stale_review_requires_refresh_even_if_the_other_pr_closes(self):
        def interrupt_warning(fake):
            if fake.raw[99]["body"].startswith("> Overlap review needs refresh."):
                raise KeyboardInterrupt
        for media, interrupted in ((False, False), (True, False), (True, True)):
            with self.subTest(media=media, interrupted=interrupted):
                self.scan_path = self.root / f"scan-{media}-{interrupted}.json"
                self.bundle = self.root / f"bundle-{media}-{interrupted}"
                self.body_path.write_text("Show the change.\n")
                gh, _ = self.prepare(media=media)
                gh.after_create = lambda fake: fake.raw.update({8: raw_pr(8)})
                if interrupted:
                    gh.after_edit = interrupt_warning
                    with self.assertRaises(KeyboardInterrupt):
                        pr.publish_bundle(self.bundle, True, gh)
                    gh.after_edit = None
                else:
                    self.assertEqual(pr.publish_bundle(self.bundle, True, gh)["status"], "review_stale")
                self.assertTrue(gh.raw[99]["draft"])
                warned = gh.raw[99]["body"]
                self.assertTrue(warned.startswith("> Overlap review needs refresh."))
                del gh.raw[8]
                self.assertEqual(pr.publish_bundle(self.bundle, True, gh)["status"], "review_stale")
                self.assertTrue(gh.raw[99]["draft"])
                self.assertEqual(gh.raw[99]["body"], warned)
                self.assertFalse(self.mutations(gh, "ready"))

    def test_interrupted_promotion_restores_draft_when_review_is_stale_on_retry(self):
        gh, _ = self.prepare()
        gh.after_ready = lambda fake: setattr(fake, "fail_next_pulls", True)
        with self.assertRaises(pr.Error) as error:
            pr.publish_bundle(self.bundle, True, gh)
        self.assertEqual(error.exception.code, "github_read_failed")
        self.assertFalse(gh.raw[99]["draft"])
        gh.raw[8] = raw_pr(8)
        self.assertEqual(pr.publish_bundle(self.bundle, True, gh)["status"], "review_stale")
        self.assertTrue(gh.raw[99]["draft"])
        self.assertTrue(gh.raw[99]["body"].startswith("> Overlap review needs refresh."))
        self.assertIn("--undo", self.mutations(gh, "ready")[-1])

    def test_post_ready_change_returns_owned_pr_to_draft(self):
        for failed_undo in (False, True):
            with self.subTest(failed_undo=failed_undo):
                self.scan_path = self.root / f"scan-{failed_undo}.json"
                self.bundle = self.root / f"bundle-{failed_undo}"
                gh, _ = self.prepare()
                gh.after_ready = lambda fake: fake.raw.update({8: raw_pr(8)})
                if failed_undo:
                    gh.undo_does_nothing = True
                    with self.assertRaises(pr.Error) as error:
                        pr.publish_bundle(self.bundle, True, gh)
                    self.assertEqual(error.exception.code, "draft_restore_failed")
                    self.assertFalse(gh.raw[99]["draft"])
                    gh.undo_does_nothing = False
                    del gh.raw[8]
                result = pr.publish_bundle(self.bundle, True, gh)
                self.assertEqual(result["status"], "review_stale")
                self.assertTrue(gh.raw[99]["draft"])
                self.assertIn("--undo", self.mutations(gh, "ready")[-1])

    def test_owned_pr_retargeted_during_publication_is_not_promoted(self):
        gh, _ = self.prepare()
        original = gh.target
        def target(base, head):
            if 99 in gh.raw:
                gh.raw[99]["base"]["ref"] = "unreviewed"
            return original(base, head)
        gh.target = target
        with self.assertRaises(pr.Error) as raised:
            pr.publish_bundle(self.bundle, True, gh)
        self.assertEqual(raised.exception.code, "ownership_changed")
        self.assertTrue(gh.raw[99]["draft"])
        self.assertFalse(self.mutations(gh, "ready"))

    def test_closed_owned_pr_is_not_reported_ready(self):
        gh, _ = self.prepare()
        gh.after_ready = lambda fake: fake.raw[99].update(state="closed")
        with self.assertRaises(pr.Error) as raised:
            pr.publish_bundle(self.bundle, True, gh)
        self.assertEqual(raised.exception.code, "ownership_changed")

    def test_case_insensitive_repo_identity_recovers_create(self):
        gh = FakeGitHub([raw_pr()])
        gh.repo = "ACME/TOOL"
        gh.refs["base"]["repo"] = gh.repo
        gh.refs["head"]["repo"] = gh.repo
        self.prepare(gh)
        self.assertEqual(pr.publish_bundle(self.bundle, True, gh)["status"], "ready")

    def test_supported_media_upload_rewrites_local_refs_and_keeps_fallback(self):
        gh, _ = self.prepare(media=True)
        result = pr.publish_bundle(self.bundle, True, gh)
        self.assertEqual(result["media"], "attached")
        self.assertIn("user-attachments", gh.raw[99]["body"])
        self.assertIn("flowchart LR", gh.raw[99]["body"])
        self.assertNotIn("](assets/", gh.raw[99]["body"])
        edit = self.mutations(gh, "edit")[0]
        self.assertEqual(edit[edit.index("--attach") + 1], "assets/flow.svg")

    def test_partial_create_stays_draft_if_attachments_become_unavailable(self):
        gh, _ = self.prepare(media=True)
        with mock.patch.object(gh, "supports", return_value=True), self.assertRaises(pr.Error) as error:
            pr.publish_bundle(self.bundle, True, gh)
        self.assertEqual(error.exception.code, "upload_incomplete")
        self.assertIn("](assets/flow.svg)", gh.raw[99]["body"])
        gh.supports_attach = False
        with self.assertRaises(pr.Error) as error:
            pr.publish_bundle(self.bundle, True, gh)
        self.assertEqual(error.exception.code, "upload_uncertain")
        self.assertTrue(gh.raw[99]["draft"])
        self.assertEqual(len(gh.calls), 1)
        gh.raw[99]["body"] = gh.raw[99]["body"].replace("](assets/flow.svg)", "](https://github.com/user-attachments/assets/delayed)")
        result = pr.publish_bundle(self.bundle, True, gh)
        self.assertEqual((result["status"], result["media"]), ("ready", "attached_recovered"))
        self.assertEqual([args[1] for args, _ in gh.calls], ["create", "ready"])

    def test_partial_attachment_recovery_requires_intact_targets_and_verified_links(self):
        gh = self.prepare_two_visuals()
        partial = (self.bundle / "body.media.md").read_text().replace(
            "](assets/before.svg)", "](https://github.com/user-attachments/assets/before)")
        gh.after_edit = lambda fake: fake.raw[99].update(body=partial)
        with self.assertRaises(pr.Error) as error:
            pr.publish_bundle(self.bundle, True, gh)
        self.assertEqual(error.exception.code, "upload_incomplete")
        gh.after_edit = None
        bundle, _, _ = pr.load_bundle(self.bundle)
        bindings = self.root / "bindings.json"
        pr.write_json(bindings, [{"id": name, "sha256": bundle["files"][f"assets/{name}.svg"],
                                  "url": f"https://github.com/user-attachments/assets/{name}",
                                  "verification": "host-receipt", "receipt": "Confirmed upload"}
                                 for name in ("before", "logic")])
        gh.raw[99]["body"] = partial.replace("assets/logic.svg", "assets/edited.svg")
        with self.assertRaises(pr.Error) as error:
            pr.publish_bundle(self.bundle, True, gh, media_method="existing", media_bindings=bindings)
        self.assertEqual(error.exception.code, "body_changed")
        self.assertTrue(gh.raw[99]["draft"])
        gh.raw[99]["body"] = partial
        result = pr.publish_bundle(self.bundle, True, gh, media_method="existing", media_bindings=bindings)
        self.assertEqual(result["status"], "ready")
        self.assertNotIn("](assets/", gh.raw[99]["body"])
        self.assertEqual(gh.raw[99]["body"].count("user-attachments/assets/"), 2)
        self.assertEqual(sum("--attach" in args for args, _ in gh.calls), 1)

    def test_unrecognized_attachment_readback_is_never_authority_for_a_refresh(self):
        gh, _ = self.prepare(media=True)
        gh.after_edit = lambda fake: fake.raw[99].update(body=fake.raw[99]["body"].replace("https://github.com/user-attachments/assets/fixture", "unexpected/path"))
        with self.assertRaises(pr.Error) as error:
            pr.publish_bundle(self.bundle, True, gh)
        self.assertEqual(error.exception.code, "upload_incomplete")
        previous, self.bundle = self.bundle, self.root / "next"
        self.scan_path = self.root / "next.json"
        self.body_path.write_text("New content.\n")
        self.prepare(gh)
        with self.assertRaises(pr.Error) as error:
            pr.refresh_bundle(self.bundle, previous, True, gh)
        self.assertEqual(error.exception.code, "body_changed")
        self.assertEqual(len(self.mutations(gh, "edit")), 1)

    def test_missing_attach_uses_complete_fallback(self):
        gh, _ = self.prepare(media=True)
        gh.supports_attach = False
        result = pr.publish_bundle(self.bundle, True, gh)
        self.assertEqual(result["media"], "fallback_attach_unavailable")
        self.assertEqual(gh.raw[99]["body"], (self.bundle / "body.fallback.md").read_text())
        self.assertFalse(self.mutations(gh, "edit"))

    def test_successful_edit_without_images_is_not_reported_attached(self):
        gh, _ = self.prepare(media=True)
        gh.after_edit = lambda fake: fake.raw[99].update(body=(self.bundle / "body.fallback.md").read_text())
        with self.assertRaises(pr.Error) as caught:
            pr.publish_bundle(self.bundle, True, gh)
        self.assertEqual(caught.exception.code, "upload_incomplete")
        self.assertNotIn("user-attachments", gh.raw[99]["body"])
        self.assertEqual(len(self.mutations(gh, "edit")), 1)
        gh.after_edit = None
        recovered = pr.publish_bundle(self.bundle, True, gh, media_method="fallback")
        self.assertEqual(recovered["status"], "ready")
        self.assertEqual(recovered["media"], "fallback_selected")
        self.assertEqual(gh.raw[99]["body"], (self.bundle / "body.fallback.md").read_text())
        self.assertEqual(len(self.mutations(gh, "edit")), 1)

    def test_upload_success_then_read_failure_recovers_without_duplicate(self):
        gh, _ = self.prepare(media=True)
        original = gh.pr
        def interrupted(number):
            if getattr(gh, "fail_pr_read", False):
                gh.fail_pr_read = False
                pr.fail("github_read_failed", "Transient post-upload read failure")
            return original(number)
        gh.pr = interrupted
        gh.after_edit = lambda fake: setattr(fake, "fail_pr_read", True)
        with self.assertRaises(pr.Error):
            pr.publish_bundle(self.bundle, True, gh)
        gh.after_edit = None
        result = pr.publish_bundle(self.bundle, True, gh)
        self.assertEqual(result["media"], "attached_recovered")
        self.assertEqual(result["status"], "ready")
        self.assertEqual(len(self.mutations(gh, "create")), 1)

    def test_partial_upload_stops_and_retries_only_reconcile(self):
        gh, _ = self.prepare(media=True)
        gh.partial_upload = True
        for _ in range(2):
            with self.assertRaises(pr.Error) as caught:
                pr.publish_bundle(self.bundle, True, gh)
            self.assertEqual(caught.exception.code, "upload_uncertain")
        self.assertEqual(len(self.mutations(gh, "create")), 1)
        self.assertEqual(len(self.mutations(gh, "edit")), 1)
        self.assertTrue(gh.raw[99]["draft"])
        state = pr.read_json(self.bundle / "publication.json")
        self.assertTrue(state["mediaAttempted"])
        self.assertEqual(state["lastMutation"]["disposition"], "unknown")
        with self.assertRaises(pr.Error) as caught:
            pr.publish_bundle(self.bundle, True, gh, media_method="fallback")
        self.assertEqual(caught.exception.code, "media_method_changed")
        self.assertEqual(len(self.mutations(gh, "edit")), 1)


    def test_nonzero_creation_with_remote_success_is_recovered(self):
        gh, _ = self.prepare()
        gh.create_result = 1
        self.assertEqual(pr.publish_bundle(self.bundle, True, gh)["status"], "ready")
        self.assertEqual(len(self.mutations(gh, "create")), 1)

    def test_rejected_create_records_safe_diagnostics_and_retries_once(self):
        for status in (401, 403, 422):
            with self.subTest(status=status):
                self.scan_path = self.root / f"scan-{status}.json"
                self.bundle = self.root / f"bundle-{status}"
                gh, _ = self.prepare(draft=True)
                secret = "synthetic-sensitive-value"
                message = f"HTTP {status}: Request rejected\nAuthorization: Bearer {secret}\n" + "x" * 3000
                self.reject_next(gh, "create", message)
                with self.assertRaises(pr.Error) as raised:
                    pr.publish_bundle(self.bundle, True, gh)
                self.assertEqual(raised.exception.code, "mutation_rejected")
                state = pr.read_json(self.bundle / "publication.json")
                self.assertEqual(state["lastMutation"]["exitCode"], 1)
                self.assertEqual(state["lastMutation"]["disposition"], "rejected")
                self.assertNotIn(secret, json.dumps(state))
                self.assertLessEqual(len(state["lastMutation"]["diagnostic"]), 2000)
                self.assertEqual(pr.publish_bundle(self.bundle, True, gh)["status"], "draft")
                self.assertEqual(len(self.mutations(gh, "create")), 2)
                self.assertTrue(pr.publish_bundle(self.bundle, True, gh)["reused"])

    def test_rejected_create_retry_checks_new_same_head_pr(self):
        gh, _ = self.prepare(draft=True)
        self.reject_next(gh, "create")
        with self.assertRaises(pr.Error):
            pr.publish_bundle(self.bundle, True, gh)
        gh.raw[8] = raw_pr(8, "feature")
        self.assertEqual(pr.publish_bundle(self.bundle, True, gh)["status"], "review_stale")
        self.assertEqual(len(self.mutations(gh, "create")), 1)

    def test_html_rejection_diagnostic_excludes_page_body(self):
        gh, _ = self.prepare(draft=True)
        self.reject_next(gh, "create", "HTTP 403: Forbidden\n<html><head><title>Access denied</title></head>"
                         "<body>private-proxy-page</body></html>")
        with self.assertRaises(pr.Error) as raised:
            pr.publish_bundle(self.bundle, True, gh)
        self.assertEqual(raised.exception.code, "mutation_rejected")
        saved = json.dumps(pr.read_json(self.bundle / "publication.json"))
        self.assertIn("HTTP 403", saved)
        self.assertIn("Access denied", saved)
        self.assertNotIn("private-proxy-page", saved)
        self.assertNotIn("<html>", saved)

    def test_rejected_attachment_stops_even_after_remote_effect_and_can_reconcile(self):
        gh, _ = self.prepare(media=True)
        self.reject_next(gh, "edit", applied=True)
        with self.assertRaises(pr.Error) as raised:
            pr.publish_bundle(self.bundle, True, gh)
        self.assertEqual(raised.exception.code, "mutation_rejected")
        self.assertEqual(len(self.mutations(gh, "edit")), 1)
        self.assertFalse(self.mutations(gh, "ready"))
        with self.assertRaises(pr.Error) as caught:
            pr.publish_bundle(self.bundle, True, gh, media_method="fallback")
        self.assertEqual(caught.exception.code, "media_method_changed")
        self.assertEqual(len(self.mutations(gh, "edit")), 1)
        result = pr.publish_bundle(self.bundle, True, gh)
        self.assertEqual(result["status"], "ready")
        self.assertEqual(len(self.mutations(gh, "edit")), 1)

    def test_rejected_readiness_preserves_draft_and_retry_reuses_pr(self):
        gh, _ = self.prepare()
        self.reject_next(gh, "ready")
        with self.assertRaises(pr.Error) as raised:
            pr.publish_bundle(self.bundle, True, gh)
        self.assertEqual(raised.exception.code, "mutation_rejected")
        self.assertTrue(gh.raw[99]["draft"])
        self.assertEqual(pr.publish_bundle(self.bundle, True, gh)["status"], "ready")
        self.assertEqual(len(self.mutations(gh, "create")), 1)

    def test_uncertain_creation_never_blindly_creates_twice(self):
        gh, _ = self.prepare()
        gh.create_does_nothing = True
        for _ in range(2):
            with self.assertRaises(pr.Error) as raised:
                pr.publish_bundle(self.bundle, True, gh)
            self.assertEqual(raised.exception.code, "uncertain_creation")
        self.assertEqual(len(self.mutations(gh, "create")), 1)
        self.assertTrue(pr.read_json(self.bundle / "publication.json")["attempted"])
        state = pr.read_json(self.bundle / "publication.json")
        self.assertEqual(state["lastMutation"]["disposition"], "unknown")
        self.assertEqual(state["lastMutation"]["exitCode"], 1)
        self.assertIn("uncertain connection failure", state["lastMutation"]["diagnostic"])

    def test_unrelated_denial_text_does_not_authorize_duplicate_creation(self):
        gh, _ = self.prepare(draft=True)
        self.reject_next(gh, "create", "Connection lost after request; previous log contained 403 permission denied")
        for _ in range(2):
            with self.assertRaises(pr.Error) as raised:
                pr.publish_bundle(self.bundle, True, gh)
            self.assertEqual(raised.exception.code, "uncertain_creation")
        self.assertEqual(len(self.mutations(gh, "create")), 1)

    def test_timed_out_create_preserves_safe_stderr_without_retrying(self):
        gh, _ = self.prepare(draft=True)
        gh.run = lambda args, cwd=None: pr.GitHub.run(gh, args, cwd)
        timeout = subprocess.TimeoutExpired("gh", 120, stderr="Connection interrupted\nAuthorization: Bearer private-timeout-token")
        with mock.patch.object(pr.subprocess, "run", side_effect=timeout) as run:
            for _ in range(2):
                with self.assertRaises(pr.Error) as raised:
                    pr.publish_bundle(self.bundle, True, gh)
                self.assertEqual(raised.exception.code, "uncertain_creation")
            self.assertEqual(run.call_count, 1)
        outcome = pr.read_json(self.bundle / "publication.json")["lastMutation"]
        self.assertEqual(outcome["disposition"], "unknown")
        self.assertIsNone(outcome["exitCode"])
        self.assertIn("Connection interrupted", outcome["diagnostic"])
        self.assertNotIn("private-timeout-token", outcome["diagnostic"])

    def test_interrupted_create_retries_preserve_draft_edits(self):
        def check_publication(gh, expected_body, error=None):
            if error:
                with self.assertRaises(pr.Error) as caught:
                    pr.publish_bundle(self.bundle, True, gh)
                self.assertEqual(caught.exception.code, error)
            else:
                self.assertEqual(pr.publish_bundle(self.bundle, True, gh)["status"], "ready")
            self.assertEqual(gh.raw[99]["draft"], error is not None)
            self.assertEqual(gh.raw[99]["body"], expected_body)
            self.assertEqual([args[1] for args, _ in gh.calls], ["create"] if error else ["create", "ready"])

        cases = itertools.product(("receipt", "lost_response"), range(1, 4),
                                  ("clean", "edit_before_retry", "edit_between_reads"))
        for index, (response, failures, change) in enumerate(cases):
            events = (response,) + ("read_failure",) * failures + (change, "retry", "retry")
            with self.subTest(events=events):
                self.scan_path = self.root / f"scan-{index}.json"
                self.bundle = self.root / f"bundle-{index}"
                gh, _ = self.prepare()
                body = (self.bundle / "body.fallback.md").read_text()
                if response == "lost_response":
                    self.reject_next(gh, "create", "Connection reset", applied=True)
                gh.after_create = lambda fake: setattr(fake, "fail_next_pulls", True)
                for attempt in range(failures):
                    gh.fail_next_pulls = attempt > 0
                    check_publication(gh, body, "github_read_failed")

                edited = body + "\nManual changes"
                if change == "edit_before_retry":
                    gh.raw[99]["body"] = edited
                elif change == "edit_between_reads":
                    original = gh.target
                    def edit_during_snapshot(base, head):
                        gh.target = original
                        gh.raw[99]["body"] = edited
                        return original(base, head)
                    gh.target = edit_during_snapshot

                for _ in range(2):
                    check_publication(gh, body if change == "clean" else edited)

    def test_signature_and_marker_alone_cannot_be_promoted(self):
        gh, _ = self.prepare()
        def strip_description(fake):
            item = fake.raw[99]
            item["body"] = item["body"][item["body"].index("<sub><i>"):]
        gh.after_create = strip_description
        for _ in range(2):
            with self.assertRaises(pr.Error) as error:
                pr.publish_bundle(self.bundle, True, gh)
            self.assertEqual(error.exception.code, "body_changed")
        self.assertTrue(gh.raw[99]["draft"])
        self.assertEqual([args[1] for args, _ in gh.calls], ["create"])

    def test_changed_attribution_cannot_be_promoted_on_retry(self):
        gh, _ = self.prepare()
        gh.after_create = lambda server: server.raw[99].update(body=server.raw[99]["body"].replace("BStack PR", "Changed"))
        for _ in range(2):
            with self.assertRaises(pr.Error) as caught:
                pr.publish_bundle(self.bundle, True, gh)
            self.assertEqual(caught.exception.code, "body_changed")
        self.assertEqual(len(self.mutations(gh, "create")), 1)
        self.assertTrue(gh.raw[99]["draft"])

    def test_external_body_edit_never_overwritten(self):
        gh, _ = self.prepare(draft=True)
        pr.publish_bundle(self.bundle, True, gh)
        edited = gh.raw[99]["body"].replace("Fix target behavior.", "Manual changes.") + "\nResults pending."
        gh.raw[99]["body"] = edited
        before = list(gh.calls)
        self.assertTrue(pr.publish_bundle(self.bundle, True, gh)["reused"])
        self.assertEqual(gh.raw[99]["body"], edited)
        self.assertEqual(gh.calls, before)

    def test_plan_is_read_only_and_needs_no_gh(self):
        self.prepare(media=True)
        before = {path.relative_to(self.root): path.read_bytes() for path in self.root.rglob("*") if path.is_file()}
        with mock.patch.object(pr, "GitHub", side_effect=AssertionError("must not instantiate gh")):
            self.assertEqual(pr.publish_bundle(self.bundle)["status"], "plan")
        self.assertEqual(before, {path.relative_to(self.root): path.read_bytes() for path in self.root.rglob("*") if path.is_file()})

    def test_tampered_scan_and_wrong_review_scan_id_are_rejected(self):
        self.scan(FakeGitHub())
        scan = pr.read_json(self.scan_path)
        with self.assertRaises(pr.Error):
            pr.review_scan(scan, {"version": 1, "scanId": "wrong", "reviews": []})
        scan["base"] = "changed"
        with self.assertRaises(pr.Error):
            pr.validate_scan(scan)

    def test_review_unknown_pr_same_head_and_missing_evidence_rejected(self):
        self.scan(FakeGitHub([raw_pr(7, "feature"), raw_pr(8)]))
        scan = pr.read_json(self.scan_path)
        for number, evidence in ((100, ["evidence"]), (7, ["evidence"]), (8, [])):
            with self.subTest(number=number), self.assertRaises(pr.Error):
                pr.review_scan(scan, {"version": 1, "scanId": scan["scanId"], "reviews": [
                    {"number": number, "disposition": "clear", "reason": "Checked", "evidence": evidence}]})

    def test_existing_scan_and_bundle_are_not_clobbered(self):
        gh, _ = self.prepare()
        with self.assertRaises(pr.Error) as raised:
            self.scan(gh)
        self.assertEqual(raised.exception.code, "output_exists")
        with self.assertRaises(pr.Error) as raised:
            pr.prepare_bundle(self.scan_path, self.review_path, "New", self.body_path, self.bundle)
        self.assertEqual(raised.exception.code, "output_exists")

    def test_missing_visual_fallback_is_rejected(self):
        self.prepare(media=True)
        media_path = self.root / "media.json"
        entries = pr.read_json(media_path)
        entries[0]["fallback"] = "![Not a fallback](external.png)"
        pr.write_json(media_path, entries)
        with self.assertRaises(pr.Error) as raised:
            pr.prepare_bundle(self.scan_path, self.review_path, "New", self.body_path, self.root / "new", media_path)
        self.assertEqual(raised.exception.code, "invalid_media")

    def test_text_only_visual_section_is_rejected(self):
        self.body_path.write_text(self.body_path.read_text() + "\n## For visual nerds\n\n`A → B`\n")
        with self.assertRaises(pr.Error) as raised:
            self.prepare()
        self.assertEqual(raised.exception.code, "invalid_visual")

    def test_small_code_and_test_change_needs_no_visual(self):
        gh = FakeGitHub()
        gh.compare_files = [{**FILE, "changes": 12}, {**FILE, "filename": "test_shared.py", "changes": 15}]
        self.assertEqual(self.prepare(gh)[1]["status"], "prepared")

    def test_larger_change_requires_a_visual(self):
        gh = FakeGitHub()
        gh.compare_files = [{**FILE, "changes": 20}, {**FILE, "filename": "other.py", "changes": 20}]
        with self.assertRaises(pr.Error) as raised:
            self.prepare(gh)
        self.assertEqual(raised.exception.code, "visual_required")
        self.body_path.write_text(self.body_path.read_text() + "\n## For visual nerds\n\n![Diagram](./local.png)\n")
        with self.assertRaises(pr.Error) as raised:
            pr.prepare_bundle(self.scan_path, self.review_path, "New", self.body_path, self.bundle)
        self.assertEqual(raised.exception.code, "invalid_visual")
        self.body_path.write_text("## What changed\n\nChange.\n\n## For visual nerds\n\n```mermaid\nflowchart LR\n A --> B\n```\n")
        result = pr.prepare_bundle(self.scan_path, self.review_path, "New", self.body_path, self.bundle)
        self.assertEqual(result["status"], "prepared")

    def test_missing_required_authored_diagram_keeps_the_pr_in_draft(self):
        gh = FakeGitHub()
        gh.compare_files = [{**FILE, "filename": f"module{i}.py"} for i in range(3)]
        chart = "```mermaid\nflowchart LR\n A --> B\n```"
        self.body_path.write_text("Routing changes.\n\n" + chart + "\n")
        self.prepare(gh)
        gh.after_create = lambda fake: fake.raw[99].update(body=fake.raw[99]["body"].replace(chart, ""))
        with self.assertRaises(pr.Error) as error:
            pr.publish_bundle(self.bundle, True, gh)
        self.assertEqual(error.exception.code, "body_changed")
        self.assertTrue(gh.raw[99]["draft"])
        self.assertFalse(self.mutations(gh, "ready"))

    def test_bstack_template_accepts_visual_beside_explanation(self):
        gh = FakeGitHub()
        gh.compare_files = [FILE, {**FILE, "filename": "other.py"}]
        self.body_path.write_text("## What changes and why\n\nChange.\n\n## Before and after\n\n![Before](https://example.com/before.png)\n\n## How it works and why\n\nReason.\n")
        self.prepare(gh)
        self.assertNotIn("For visual nerds", (self.bundle / "body.fallback.md").read_text())

    def test_helper_notices_do_not_consume_author_brief_budget(self):
        gh = FakeGitHub([raw_pr()])
        self.scan(gh)
        scan = pr.read_json(self.scan_path)
        pr.write_json(self.review_path, {"version": 1, "scanId": scan["scanId"], "reviews": [
            {"number": 7, "disposition": "duplicate", "reason": "Duplicate " * 700,
             "evidence": ["The same behavior appears in the other PR"]}]})
        result = pr.prepare_bundle(self.scan_path, self.review_path, "New", self.body_path, self.bundle)
        self.assertLess(result["bodyWords"], pr.MAX_BRIEF_WORDS)
        self.assertIn("Duplicate", (self.bundle / "body.fallback.md").read_text())
        self.body_path.write_text("## What changes and why\n\n" + "Change " * 700 +
                                  "\n\n```mermaid\nflowchart LR\n A --> B\n```\n")
        with self.assertRaises(pr.Error) as raised:
            pr.prepare_bundle(self.scan_path, self.review_path, "New", self.body_path, self.root / "too-long")
        self.assertEqual(raised.exception.code, "body_too_long")
        result = pr.prepare_bundle(self.scan_path, self.review_path, "New", self.body_path,
                                   self.root / "exception", length_exception="Required project risk needs the full explanation")
        self.assertGreater(result["bodyWords"], pr.MAX_BRIEF_WORDS)

    def test_visual_fallback_prose_counts_toward_brief_budget(self):
        self.prepare(media=True)
        media = self.root / "media.json"
        entries = pr.read_json(media)
        entries[0]["fallback"] = "Context " * 80 + "\n\n```mermaid\nflowchart LR\n A --> B\n```"
        pr.write_json(media, entries)
        self.body_path.write_text("## What changes and why\n\n" + "Change " * 590 +
                                  "\n\n<!-- bstack-visual:flow -->\n")
        with self.assertRaises(pr.Error) as raised:
            pr.prepare_bundle(self.scan_path, self.review_path, "New", self.body_path,
                              self.root / "fallback-too-long", media)
        self.assertEqual(raised.exception.code, "body_too_long")

    def test_related_overlap_without_action_does_not_fill_reviewer_attention(self):
        self.prepare(disposition="related", evidence=["Compared both file patches"])
        body = (self.bundle / "body.fallback.md").read_text()
        self.assertNotIn("## Reviewer attention", body)
        self.assertNotIn("Compared both file patches", body)

    def test_pr_signature_reports_model_without_accepting_markup(self):
        self.prepare()
        self.assertIn("<sub><i>🤖 BStack PR · Model attribution unavailable</i></sub>",
                      (self.bundle / "body.fallback.md").read_text())
        signed = self.root / "signed"
        pr.prepare_bundle(self.scan_path, self.review_path, "New", self.body_path, signed,
                          author_model="gpt-6-astra")
        body = (signed / "body.fallback.md").read_text()
        self.assertIn("<sub><i>🤖 BStack PR · Prepared with gpt-6-astra</i></sub>", body)
        self.assertLess(body.index("## Validation"), body.index("🤖 BStack PR"))
        with self.assertRaises(pr.Error) as raised:
            pr.prepare_bundle(self.scan_path, self.review_path, "New", self.body_path,
                              self.root / "invalid", author_model="<script>alert(1)</script>")
        self.assertEqual(raised.exception.code, "invalid_model")

    def prepare_two_visuals(self):
        self.body_path.write_text("## What changes and why\n\nChange.\n\n## Before and after\n\n<!-- bstack-visual:before -->\n\n## How it works and why\n\nReason.\n\n<!-- bstack-visual:logic -->\n")
        for name in ("before", "logic"):
            (self.root / f"{name}.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"/>')
        media = self.root / "media.json"
        pr.write_json(media, [{"id": name, "file": f"{name}.svg", "alt": f"{name} visual",
                               "fallback": "```mermaid\nflowchart LR\n A --> B\n```"}
                              for name in ("logic", "before")])
        gh = FakeGitHub()
        self.scan(gh)
        scan = pr.read_json(self.scan_path)
        pr.write_json(self.review_path, {"version": 1, "scanId": scan["scanId"], "reviews": []})
        result = pr.prepare_bundle(self.scan_path, self.review_path, "New", self.body_path, self.bundle, media)
        self.assertEqual(result["media"], 2)
        return gh

    def test_two_visuals_attach_beside_their_explanations(self):
        gh = self.prepare_two_visuals()
        expected = (self.bundle / "body.media.md").read_text()
        for name in ("before", "logic"):
            expected = expected.replace(f"](assets/{name}.svg)", f"](https://github.com/user-attachments/assets/{name})")
        gh.after_edit = lambda fake: fake.raw[99].update(body=expected)
        with mock.patch.object(pr, "GitHub", return_value=gh):
            pr.publish_bundle(self.bundle, write=True)
        body = gh.raw[99]["body"]
        self.assertEqual(body, expected)
        bindings = pr.read_json(self.bundle / "publication.json")["mediaBindings"]
        self.assertEqual({item["id"]: item["url"].rsplit("/", 1)[1] for item in bindings}, {"before": "before", "logic": "logic"})
        self.assertLess(body.index("before visual"), body.index("## How it works and why"))
        self.assertGreater(body.index("logic visual"), body.index("## How it works and why"))
        self.assertEqual(sum("--attach" in args for args, _ in gh.calls), 1)

    def test_attached_visual_needs_a_diagram_fallback(self):
        self.prepare(media=True)
        media_path = self.root / "media.json"
        entries = pr.read_json(media_path)
        entries[0]["fallback"] = "A → B"
        pr.write_json(media_path, entries)
        with self.assertRaises(pr.Error) as raised:
            pr.prepare_bundle(self.scan_path, self.review_path, "New", self.body_path, self.root / "new", media_path)
        self.assertEqual(raised.exception.code, "invalid_media")

    def test_self_contained_bundle_survives_removing_sources(self):
        self.prepare(media=True)
        for path in (self.root / "image with spaces.svg", self.root / "media.json", self.scan_path, self.review_path, self.body_path):
            path.unlink()
        self.assertEqual(pr.publish_bundle(self.bundle)["status"], "plan")
        self.assertTrue((self.bundle / "assets/flow.svg").is_file())

    def test_show_cli_returns_full_saved_pr(self):
        self.scan(FakeGitHub([raw_pr()]))
        result = subprocess.run([sys.executable, str(HELPER), "show", "--scan", str(self.scan_path), "--number", "7"],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["value"]["files"][0]["patch"], FILE["patch"])

    def test_show_default_is_compact_and_target_is_selective(self):
        self.scan(FakeGitHub([raw_pr()]))
        for flags, expected in (([], "pullRequests"), (["--target"], "comparison")):
            result = subprocess.run([sys.executable, str(HELPER), "show", "--scan", str(self.scan_path), *flags],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            value = json.loads(result.stdout)["value"]
            self.assertIn(expected, value)
            if not flags:
                self.assertNotIn("comparison", value)
                self.assertNotIn("files", value["pullRequests"][0])

    def test_coverage_collapsed_and_existing_attention_heading_merged(self):
        self.body_path.write_text("## What changed\n\nChange\n\n## For visual nerds\n\n```mermaid\nflowchart LR\n A --> B\n```\n\n## Reviewer attention\n\nAuthored note.\n")
        gh = FakeGitHub([raw_pr()])
        gh.compare_files = [{"filename": f"binary-{number}", "changes": 0} for number in range(40)]
        self.prepare(gh)
        body = (self.bundle / "body.fallback.md").read_text()
        self.assertEqual(body.count("## Reviewer attention"), 1)
        self.assertIn("Authored note.", body)
        self.assertIn("<summary>Scan coverage (40 gaps)</summary>", body)
        self.assertIn("40 files without a patch", body)
        self.assertNotIn("binary-39", body)
        self.assertIn("binary-39", self.scan_path.read_text())
        self.assertTrue(pr.read_json(self.bundle / "bundle.json")["retainDraft"])

    def test_rejected_login_names_the_field_and_redacts_sensitive_content(self):
        client = mock.Mock()
        for value, fragment in [(None, "missing"), (" ", "blank"), ("sample\n", "sample"), ({"token": "hidden"}, "dict")]:
            client.read.return_value = {"login": value}
            with self.assertRaises(pr.Error) as rejected:
                pr.authenticated_login(client)
            self.assertEqual(rejected.exception.code, "writer_identity_unavailable")
            self.assertIn("login", str(rejected.exception))
            self.assertIn(fragment, str(rejected.exception))
            self.assertNotIn("hidden", str(rejected.exception))

    def test_mixed_readers_must_agree_on_the_pr_base_and_url_but_fork_heads_are_valid(self):
        gh = pr.GitHub("acme/tool")
        row = raw_pr()
        row["head"]["repo"]["full_name"] = "contributor/tool"
        with mock.patch.object(gh.reader, "read", return_value=[[row]]):
            self.assertEqual(gh.pulls()[0]["head"]["repo"], "contributor/tool")
            row["base"]["repo"]["full_name"] = "acme/other"
            with self.assertRaisesRegex(pr.Error, "acme/other"):
                gh.pulls()
            row["base"]["repo"]["full_name"] = "acme/tool"
            row["html_url"] = "https://github.com/acme/other/pull/7"
            with self.assertRaisesRegex(pr.Error, "URL"):
                gh.pulls()

    def test_api_pagination_and_branch_encoding(self):
        gh = pr.GitHub("acme/tool")
        calls = []
        def run(args, cwd=None):
            calls.append(args)
            if "pulls?" in args[3]:
                response = [[raw_pr(1)], [raw_pr(2)]]
            else:
                ref = "release/v2" if "release%2Fv2" in args[3] else "feature"
                response = {"ref": "refs/heads/" + ref, "object": {"sha": "sha"}}
            return subprocess.CompletedProcess(args, 0, json.dumps(response), "")
        gh.run = run
        self.assertEqual([item["number"] for item in gh.pulls()], [1, 2])
        self.assertIn("--paginate", calls[0])
        self.assertIn("--slurp", calls[0])
        gh.target("release/v2", "feature")
        self.assertTrue(any("release%2Fv2" in arg for call in calls for arg in call))

    def test_private_host_attachment_detection_does_not_attempt_upload(self):
        gh = pr.GitHub("acme/tool", "github.internal")
        gh.run = lambda *args, **kwargs: self.fail("GHES does not support attachments")
        self.assertFalse(gh.attachments_supported())


if __name__ == "__main__":
    unittest.main()
