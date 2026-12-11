import json
import os
from pathlib import Path
import pty
import select
import subprocess
import sys
import tempfile
import termios
import time
import unittest


BRIDGE = Path(__file__).resolve().parents[2] / "shared/github"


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


if __name__ == "__main__":
    unittest.main()
