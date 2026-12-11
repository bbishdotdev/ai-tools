#!/usr/bin/env python3
import json
import os
import shlex
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


GUARD = Path(__file__).resolve().parents[1] / "shared/github/pr_guard.py"


class PullRequestGuardTests(unittest.TestCase):
    def run_guard(self, host, command):
        payload = {"command": command} if host == "cursor" else {
            "hook_event_name": "PreToolUse", "toolName": "run_terminal_command", "toolInput": {"command": command}
        } if host == "grok" else {
            "tool_name": "Bash", "tool_input": {"command": command}
        }
        return subprocess.run(
            [sys.executable, "-B", str(GUARD), "--host", host],
            input=json.dumps(payload), text=True, capture_output=True,
        )

    def test_direct_publication_is_redirected_on_every_host(self):
        for host in ("codex", "claude", "cursor", "grok"):
            with self.subTest(host=host):
                result = self.run_guard(host, "cd repo && gh pr create --title update")
                self.assertEqual(result.returncode, 2)
                self.assertIn("to-pr", result.stderr)

    def test_json_hosts_deny_with_a_reason_the_model_sees(self):
        for host in ("copilot", "opencode", "amp"):
            with self.subTest(host=host):
                denied = subprocess.run(
                    [sys.executable, "-B", str(GUARD), "--host", host],
                    input=json.dumps({"toolName": "bash", "toolArgs": {"command": "git push && gh pr create --fill"}}),
                    text=True, capture_output=True)
                self.assertEqual(denied.returncode, 0)
                decision = json.loads(denied.stdout)
                self.assertEqual(decision["permissionDecision"], "deny")
                self.assertIn("to-pr", decision["permissionDecisionReason"])
                runtime, helper = shlex.split(decision["permissionDecisionReason"].split("then publish steps: ", 1)[1])
                self.assertEqual(runtime, os.path.abspath(sys.executable))
                self.assertTrue(Path(helper).is_file(), helper)
                allowed = subprocess.run(
                    [sys.executable, "-B", str(GUARD), "--host", host],
                    input=json.dumps({"toolName": "bash", "toolArgs": {"command": "gh pr view 3"}}),
                    text=True, capture_output=True)
                self.assertEqual((allowed.returncode, json.loads(allowed.stdout)), (0, {}))

    def test_body_replacement_is_redirected_but_other_commands_pass(self):
        for command in ("gh pr edit 42 --body-file details.md", "gh pr edit 42 -b 'new body'"):
            self.assertEqual(self.run_guard("claude", command).returncode, 2)
        for command in ("gh pr edit 42 --title update", "echo 'gh pr create'", "gh pr view 42"):
            result = self.run_guard("cursor", command)
            self.assertEqual(result.returncode, 0)
            self.assertEqual(json.loads(result.stdout), {"permission": "allow"})

    def test_github_mcp_publication_is_redirected(self):
        cases = (
            ("create_pull_request", {"title": "Update behavior", "head": "feature", "base": "main"}),
            ("create_pull_request", {"draft": True, "body": "Prepared with fixture-model"}),
            ("update_pull_request", {"pullNumber": 42, "body": "Updated description"}),
            ("update_pull_request", {"pullNumber": 42, "body": ""}),
        )
        for host in ("codex", "claude"):
            for tool, arguments in cases:
                with self.subTest(host=host, tool=tool, arguments=arguments):
                    payload = {"hook_event_name": "PreToolUse", "tool_name": "mcp__github__" + tool,
                               "tool_input": {"owner": "owner", "repo": "repo", **arguments}}
                    result = subprocess.run([sys.executable, "-B", str(GUARD), "--host", host],
                                            input=json.dumps(payload), text=True, capture_output=True)
                    self.assertEqual(result.returncode, 2)
                    self.assertIn("to-pr", result.stderr)

    def test_github_mcp_preserves_other_operations(self):
        cases = (
            ("mcp__github__update_pull_request", {"title": "Updated title", "state": "closed"}),
            ("mcp__github__pull_request_read", {"method": "get"}),
            ("mcp__github__add_issue_comment", {"body": "Comment"}),
            ("mcp__github__pull_request_review_write", {"method": "create", "body": "Review"}),
            ("mcp__github__update_pull_request_branch", {}),
            ("mcp__other__create_pull_request", {"body": "Other service"}),
            ("mcp__github__create_pull_request_extra", {"body": "Other tool"}),
        )
        for host in ("codex", "claude"):
            for tool, arguments in cases:
                with self.subTest(host=host, tool=tool):
                    payload = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": arguments}
                    result = subprocess.run([sys.executable, "-B", str(GUARD), "--host", host],
                                            input=json.dumps(payload), text=True, capture_output=True)
                    self.assertEqual((result.returncode, json.loads(result.stdout)), (0, {}))

    def test_copilot_json_arguments_are_denied_and_recorded_without_command_text(self):
        with tempfile.TemporaryDirectory() as directory:
            payload = {"toolName": "bash", "toolArgs": json.dumps({"command": "gh pr create --title private-title"})}
            result = subprocess.run([sys.executable, "-B", str(GUARD), "--host", "copilot"],
                                    input=json.dumps(payload), text=True, capture_output=True,
                                    env=dict(os.environ, BSTACK_VERIFY_DIR=directory))
            self.assertEqual(result.returncode, 0)
            self.assertEqual(json.loads(result.stdout)["permissionDecision"], "deny")
            records = list(Path(directory).glob("guard-*.json"))
            self.assertEqual(len(records), 1)
            record = json.loads(records[0].read_text())
            self.assertTrue(record["blocked"])
            self.assertEqual(record["arguments_type"], "str")
            self.assertNotIn("private-title", records[0].read_text())

    def test_vscode_terminal_tool_is_denied_in_its_hook_format(self):
        def guard(command):
            payload = {"hook_event_name": "PreToolUse", "session_id": "vs-1", "tool_name": "run_in_terminal",
                       "tool_input": {"command": command, "explanation": "Create the PR", "isBackground": False}}
            result = subprocess.run([sys.executable, "-B", str(GUARD), "--host", "copilot"],
                                    input=json.dumps(payload), text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)
        decision = guard("gh pr create --fill")["hookSpecificOutput"]
        self.assertEqual((decision["hookEventName"], decision["permissionDecision"]), ("PreToolUse", "deny"))
        self.assertIn("to-pr", decision["permissionDecisionReason"])
        self.assertEqual(guard("gh pr view 3"), {})

    def test_multiline_shell_command_does_not_hide_pr_creation(self):
        command = "echo preparing\ngh pr create --title update"
        for host in ("codex", "claude", "cursor", "grok"):
            with self.subTest(host=host):
                self.assertEqual(self.run_guard(host, command).returncode, 2)

    def test_repository_flag_before_pr_is_not_a_bypass(self):
        for command in ("gh -R team/repo pr create --title update", "gh --repo=team/repo pr edit 12 --body update"):
            self.assertEqual(self.run_guard("claude", command).returncode, 2)


if __name__ == "__main__":
    unittest.main()
