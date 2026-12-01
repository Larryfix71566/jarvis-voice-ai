import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

import gateway
import mcp_stdio


class AdapterTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.audit = self.root / "events.jsonl"

    def test_valid_frame(self):
        stream = io.BytesIO(b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n')
        self.assertEqual(json.loads(mcp_stdio.read_frame(stream))["method"], "ping")
        self.assertIsNone(mcp_stdio.read_frame(stream))

    def test_invalid_frames(self):
        for raw in (b'{', b'[]\n', b'\xff\n', b'{"id":1,"id":2}\n',
                    b' ' * gateway.MAX_REQUEST + b'\n'):
            with self.subTest(raw=raw[:20]), self.assertRaises(mcp_stdio.InvalidFrame):
                mcp_stdio.read_frame(io.BytesIO(raw))

    def test_tools_are_fixed(self):
        self.assertEqual(set(mcp_stdio.TOOL_DESCRIPTIONS),
                         {"gateway_health", "gateway_hardware", "gateway_checkout"})
        result = mcp_stdio.dispatch("gateway_health", {}, self.root, self.audit)
        self.assertTrue(result["ok"])
        self.assertEqual(result["data"]["mode"], "read_only")

    def test_reject_unknown_and_arguments(self):
        for name, args in (("shell", {}), ("gateway_checkout", {"path": "secret"}),
                           ("gateway_health", {"cmd": "secret"}), ("gateway_health", [])):
            result = mcp_stdio.dispatch(name, args, self.root, self.audit)
            self.assertEqual(result["error"], "invalid_request")
        self.assertNotIn("secret", self.audit.read_text())
        self.assertNotIn("shell", self.audit.read_text())

    def test_audit_required(self):
        self.root.chmod(0o755)
        self.addCleanup(self.root.chmod, 0o700)
        result = mcp_stdio.dispatch("gateway_health", {}, self.root, self.audit)
        self.assertEqual(result["error"], "audit_unavailable")


class FrameStreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_invalid_frame_terminates_and_audits(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            audit = root / "events.jsonl"
            stream = mcp_stdio.BoundedStdin(io.BytesIO(b'bad\n'), root, audit)
            with self.assertRaises(StopAsyncIteration):
                await anext(stream)
            self.assertEqual(json.loads(audit.read_text())["result"], "invalid_request")


@unittest.skipUnless(importlib.util.find_spec("mcp"), "pinned MCP SDK unavailable")
class MCPIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_stdio_handshake(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            params = StdioServerParameters(command=sys.executable, args=[
                str(Path(mcp_stdio.__file__).resolve()), "--checkout", str(root),
                "--audit", str(root / "events.jsonl")])
            async with stdio_client(params) as (reader, writer):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    tools = await session.list_tools()
                    self.assertEqual({tool.name for tool in tools.tools}, set(mcp_stdio.TOOL_DESCRIPTIONS))
                    good = await session.call_tool("gateway_health", {})
                    self.assertFalse(good.isError)
                    self.assertTrue(good.structuredContent["ok"])
                    bad = await session.call_tool("gateway_checkout", {"path": "secret"})
                    self.assertTrue(bad.isError)
                    self.assertEqual(bad.structuredContent["error"], "invalid_request")


if __name__ == "__main__":
    unittest.main()
