import json
import os
import select
import signal
import subprocess
import time


PROTOCOL = "2025-06-18"
COMPATIBLE = {PROTOCOL, "2025-11-25", "2025-03-26", "2024-11-05"}
RPC_ERRORS = (OSError, EOFError, ValueError, TypeError, RecursionError, OverflowError, subprocess.SubprocessError)


def unique_fields(pairs):
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("Ambiguous MCP response")
    return value


class StdioClient:
    def __init__(self, argv: list[str], timeout: int, max_bytes: int):
        self.argv = tuple(argv)
        self.timeout = timeout
        self.max_bytes = max_bytes
        self.process = None
        self.closed = False
        self.sequence = 0
        self.buffer = bytearray()
        self.tools = None

    def close(self):
        self.closed = True
        process, self.process = self.process, None
        self.buffer.clear()
        if process is None:
            return
        process.stdin.close()
        process.stdout.close()
        for action in (signal.SIGTERM, signal.SIGKILL):
            try:
                process.wait(timeout=0.2)
                return
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, action)
                except ProcessLookupError:
                    pass
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            raise ValueError("Local MCP server did not stop") from None

    def _wait(self, read, write):
        remaining = self.deadline - time.monotonic()
        if remaining > 0:
            readable, writable, _ = select.select(read, write, [], remaining)
            if readable or writable:
                return
        raise TimeoutError

    def _send(self, message):
        data = json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        view = memoryview((data + "\n").encode())
        if len(view) > self.max_bytes:
            raise ValueError("MCP request exceeds the limit")
        fd = self.process.stdin.fileno()
        while view:
            self._wait([], [fd])
            count = os.write(fd, view)
            if not count:
                raise OSError
            view = view[count:]

    def _receive(self):
        fd = self.process.stdout.fileno()
        start = 0
        while (end := self.buffer.find(b"\n", start)) < 0:
            start = len(self.buffer)
            if start >= self.max_bytes:
                raise ValueError("MCP response exceeds the limit")
            self._wait([fd], [])
            chunk = os.read(fd, min(65536, self.max_bytes - start))
            if not chunk:
                raise EOFError
            self.buffer.extend(chunk)
        self.frame_size = end + 1
        message = json.loads(self.buffer[:end].decode(), object_pairs_hook=unique_fields)
        del self.buffer[:end + 1]
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            raise ValueError("Invalid MCP frame")
        return message

    def _request(self, method, params):
        self.sequence += 1
        self._send({"id": self.sequence, "method": method, "params": params})
        while time.monotonic() < self.deadline:
            message = self._receive()
            if "method" in message and "result" not in message and "error" not in message:
                if "id" not in message and isinstance(message["method"], str) and message["method"].startswith("notifications/"):
                    if message["method"] == "notifications/tools/list_changed":
                        self.tools = None
                    continue
                if message["method"] == "ping" and type(message.get("id")) in (str, int):
                    self._send({"id": message["id"], "result": {}})
                    continue
            if (type(message.get("id")) is not int or message["id"] != self.sequence or "method" in message
                    or "error" in message or not isinstance(message.get("result"), dict)):
                raise ValueError("Invalid MCP reply")
            return message["result"]
        raise TimeoutError

    def _start(self):
        self.process = subprocess.Popen(self.argv, cwd="/", stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, bufsize=0, start_new_session=True)
        for pipe in (self.process.stdin, self.process.stdout):
            os.set_blocking(pipe.fileno(), False)
        server = self._request("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                              "clientInfo": {"name": "bstack", "version": "1"}})
        if (server.get("protocolVersion") not in COMPATIBLE or not isinstance(server.get("capabilities"), dict)
                or not isinstance(server["capabilities"].get("tools"), dict)):
            raise ValueError("Incompatible MCP server")
        self._send({"method": "notifications/initialized"})

    def _discover(self):
        tools, cursors = {}, set()
        remaining = self.max_bytes
        params = {}
        for _ in range(100):
            page = self._request("tools/list", params)
            remaining -= self.frame_size
            if remaining < 0 or not isinstance(page.get("tools"), list):
                raise ValueError("Invalid or oversized MCP tool list")
            for tool in page["tools"]:
                name = tool.get("name") if isinstance(tool, dict) else None
                if not isinstance(name, str) or not name or name in tools:
                    raise ValueError("Invalid MCP tool name")
                tools[name] = tool.get("inputSchema", {})
            cursor = page.get("nextCursor")
            if cursor is None:
                return tools
            if not isinstance(cursor, str) or not cursor or cursor in cursors:
                break
            cursors.add(cursor)
            params = {"cursor": cursor}
        raise ValueError("Invalid MCP pagination")

    def supports(self, name: str) -> bool:
        if self.closed:
            raise ValueError("Local MCP connection is closed")
        try:
            self.deadline = time.monotonic() + self.timeout
            if self.process is None:
                self._start()
            if self.tools is None:
                self.tools = self._discover()
            return name in self.tools
        except RPC_ERRORS:
            self.close()
            raise ValueError("Local MCP discovery failed or timed out") from None

    def call(self, name: str, arguments: dict) -> dict:
        if not self.supports(name):
            raise ValueError("Requested tool is unavailable on the local MCP server")
        try:
            return self._request("tools/call", {"name": name, "arguments": arguments})
        except RPC_ERRORS:
            self.close()
            raise ValueError("Local MCP request failed or timed out. Check for a completed write before retrying.") from None
