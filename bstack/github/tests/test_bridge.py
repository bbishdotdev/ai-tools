from contextlib import closing
import json
import os
from pathlib import Path
import pty
import select
import shutil
import subprocess
import sys
import tempfile
import termios
import time
import unittest


BRIDGE = Path(__file__).resolve().parents[2] / "shared/github"


sys.path.insert(0, str(BRIDGE))
from bridge import HostBridge, authorize_pending, relay_result


class BridgeTests(unittest.TestCase):
    def line(self, descriptor):
        value = bytearray()
        deadline = time.monotonic() + 5
        while not value.endswith(b"\n"):
            if not select.select([descriptor], [], [], max(0, deadline - time.monotonic()))[0]:
                self.fail("Bridge did not return a bounded control frame")
            value.extend(os.read(descriptor, 1))
            self.assertLess(len(value), 4096)
        return json.loads(value)

    def test_real_pty_uses_private_large_payload_files_and_restores_terminal(self):
        with tempfile.TemporaryDirectory() as root:
            master, slave = pty.openpty()
            self.addCleanup(os.close, master)
            self.addCleanup(os.close, slave)
            before = termios.tcgetattr(slave)
            code = "\n".join(["import sys", f"sys.path.insert(0, {str(BRIDGE)!r})", "from bridge import HostBridge",
                               f"bridge = HostBridge({root!r}, timeout=3)", "try:",
                               " value = bridge.exchange('mcp__github__read', {'body': 'x' * 200000}, operation='read')",
                               " bridge.finish({'length': len(value['body'])})", "finally:", " bridge.close()"])
            child = subprocess.Popen([sys.executable, "-B", "-c", code], stdin=slave, stdout=slave, stderr=slave)
            self.addCleanup(lambda: child.kill() if child.poll() is None else None)
            frame = self.line(master)
            self.assertEqual(frame["kind"], "request")
            self.assertFalse(termios.tcgetattr(slave)[3] & (termios.ECHO | termios.ICANON))
            path = Path(frame["file"])
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            request = json.loads(path.read_text())
            response = {"id": request["id"], "tool": request["tool"], "arguments": request["arguments"],
                        "call_id": None, "result": {"body": "z" * 400000}}
            Path(frame["response_file"]).write_text(json.dumps(response))
            signal = {"kind": "response", "id": request["id"], "file": frame["response_file"]}
            os.write(master, (json.dumps(signal) + "\n").encode())
            result = self.line(master)
            self.assertEqual(json.loads(Path(result["file"]).read_text()), {"length": 400000, "hostBridge": {"nativeVerifiedWrites": 0, "workflowVerifiedWrites": 0}})
            self.assertEqual(child.wait(timeout=5), 0)
            self.assertEqual(termios.tcgetattr(slave), before)
            self.assertFalse(path.exists())
            self.assertFalse(Path(frame["response_file"]).exists())

    def test_partial_control_frame_times_out_without_hanging(self):
        with tempfile.TemporaryDirectory() as root:
            code = "\n".join(["import sys", f"sys.path.insert(0, {str(BRIDGE)!r})", "from bridge import HostBridge, BridgeError",
                               f"bridge = HostBridge({root!r}, timeout=1)", "try:",
                               " bridge.exchange('read', {}, operation='read')", "except BridgeError as error:",
                               " bridge.finish({'error': str(error)})", "finally:", " bridge.close()"])
            child = subprocess.Popen([sys.executable, "-B", "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            self.addCleanup(lambda: child.kill() if child.poll() is None else None)
            self.line(child.stdout.fileno())
            child.stdin.write(b'{"kind":')
            child.stdin.flush()
            result = self.line(child.stdout.fileno())
            self.assertIn("timed out", json.loads(Path(result["file"]).read_text())["error"])
            self.assertEqual(child.wait(timeout=5), 0)
            child.stdin.close()
            child.stdout.close()

    def test_overlapping_file_reads_return_to_the_reserved_native_calls(self):
        with tempfile.TemporaryDirectory() as root, closing(HostBridge(root, timeout=2, mode="file")) as first, \
                closing(HostBridge(root, timeout=2, mode="file")) as second:
            tool = "mcp__github__get_me"

            def finish_both(frame):
                self.assertTrue(authorize_pending(root, tool, {}, "second", "claude", write=False))
                relay_result(root, tool, {}, "second", "codex", {"structuredContent": {"login": "wrong"}})
                self.assertFalse(Path(frame["response_file"]).exists())
                for call in ("second", "first"):
                    result = {"login": call} if call == "first" else {"structuredContent": {"login": call}}
                    relay_result(root, tool, {}, call, "claude", result)

            def overlap(frame):
                self.assertTrue(authorize_pending(root, tool, {}, "first", "claude", write=False))
                result = second.exchange(tool, {}, operation="actor")
                self.assertEqual(result["structuredContent"]["login"], "second")

            first.frame, second.frame = overlap, finish_both
            self.assertEqual(first.exchange(tool, {}, operation="actor")["structuredContent"]["login"], "first")

    def test_native_relay_preserves_plain_lists_and_content_blocks(self):
        with tempfile.TemporaryDirectory() as root, closing(HostBridge(root, timeout=2, mode="file")) as bridge:
            tool = "mcp__github__list_pull_requests"
            def send(frame):
                self.assertTrue(authorize_pending(root, tool, {}, frame["id"], "claude", write=False))
                relay_result(root, tool, {}, frame["id"], "claude", result)
            bridge.frame = send
            for result, key in (([{"number":7}], "structuredContent"), ([], "structuredContent"),
                                ([{"type":"text","text":"[]"}], "content")):
                self.assertEqual(bridge.exchange(tool, {}, operation="inventory"), {key: result})

    def test_file_bridge_delivers_each_raw_result_once_with_closed_stdin(self):
        with tempfile.TemporaryDirectory() as root:
            code = "\n".join(["from bridge import HostBridge", f"bridge = HostBridge({root!r}, timeout=4, mode='file')", "try:",
                               " values = [bridge.exchange('read', {'page': page}, operation='read') for page in (1, 2)]",
                               " bridge.finish({'values': values})", "finally:", " bridge.close()"])
            child = subprocess.Popen([sys.executable, "-B", "-c", code], cwd=BRIDGE, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
            self.addCleanup(child.stdout.close)
            self.addCleanup(lambda: child.kill() if child.poll() is None else None)
            installed = Path(root) / ".bstack/package/shared/github"
            shutil.copytree(BRIDGE, installed, ignore=shutil.ignore_patterns("__pycache__"))
            command = [sys.executable, "-E", str(installed / "bridge.py"), "respond", "--project", root, "--id"]
            first = self.line(child.stdout.fileno())
            raw = Path(root) / "tool.json"
            raw.write_text('{"structuredContent": {"page": 1}}')
            alias = raw.with_suffix(".link")
            alias.symlink_to(raw)
            rejected = subprocess.run([*command, first["id"], "--result", str(alias)], capture_output=True, timeout=3)
            self.assertNotEqual(rejected.returncode, 0)
            subprocess.run([*command, first["id"], "--result", str(raw)], check=True, capture_output=True, timeout=3)
            second = self.line(child.stdout.fileno())
            self.assertFalse(Path(first["file"]).exists())
            self.assertFalse(Path(first["response_file"]).exists())
            reply = b'{"isError":true,"content":[{"type":"text","text":"missing page"}]}'
            stale = subprocess.run([*command, first["id"]], input=reply, capture_output=True, timeout=3)
            self.assertNotEqual(stale.returncode, 0)
            subprocess.run([*command, second["id"], "--call-id", "read-page"], input=reply, check=True, capture_output=True, timeout=3)
            result = self.line(child.stdout.fileno())
            self.assertEqual(child.wait(timeout=5), 0)
            self.assertEqual(json.loads(Path(result["file"]).read_text())["values"],
                             [{"structuredContent": {"page": 1}}, {"isError": True, "content": [{"type": "text", "text": "missing page"}]}])
            self.assertFalse(Path(second["response_file"]).exists())
            self.assertFalse((installed / "__pycache__").exists())


if __name__ == "__main__":
    unittest.main()
