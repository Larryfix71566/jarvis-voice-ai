"""Optional WS-45 stdio-only MCP adapter; never a remote listener."""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path
from typing import BinaryIO

import gateway

TOOL_DESCRIPTIONS = {
    "gateway_health": ("health", "Read gateway mode, not Mortimer service health."),
    "gateway_hardware": ("hardware", "Read OS, architecture and installed RAM capacity."),
    "gateway_checkout": ("checkout", "Read the operator-selected checkout's commit hash; dirty state is unmeasured."),
}


class InvalidFrame(ValueError):
    """Invalid or oversized stdio frame; close transport without echoing it."""


def read_frame(stream: BinaryIO) -> str | None:
    raw = stream.readline(gateway.MAX_REQUEST + 1)
    if not raw:
        return None
    if len(raw) > gateway.MAX_REQUEST or not raw.endswith(b"\n"):
        raise InvalidFrame("invalid frame")
    try:
        line = raw.decode("utf-8")
        if type(json.loads(line, object_pairs_hook=gateway.reject_duplicates)) is not dict:
            raise ValueError("object required")
    except (ValueError, UnicodeError, RecursionError):
        raise InvalidFrame("invalid frame") from None
    return line


def dispatch(name: str, arguments: dict | None, root: Path, audit_path: Path) -> dict:
    # Reject arbitrary arguments independently of the SDK's schema validation.
    if (type(name) is not str or name not in TOOL_DESCRIPTIONS
            or (arguments is not None and (type(arguments) is not dict or arguments))):
        return gateway.handle(b"{}", root, audit_path)
    operation = TOOL_DESCRIPTIONS[name][0]
    return gateway.handle(json.dumps({"operation": operation}).encode(), root, audit_path)


class BoundedStdin:
    """Async iterable accepted by the pinned SDK's stdio transport."""

    def __init__(self, stream: BinaryIO, root: Path, audit_path: Path):
        self.stream = stream
        self.root = root
        self.audit_path = audit_path

    def __aiter__(self):
        return self

    async def __anext__(self) -> str:
        try:
            line = await asyncio.to_thread(read_frame, self.stream)
        except InvalidFrame:
            await asyncio.to_thread(gateway.handle, b"{}", self.root, self.audit_path)
            raise StopAsyncIteration from None
        if line is None:
            raise StopAsyncIteration
        return line


def build_server(root: Path, audit_path: Path):
    from mcp import types
    from mcp.server import Server

    server = Server("mortimer-dev-gateway", version="0.1.0")
    lock = asyncio.Lock()

    @server.list_tools()
    async def list_tools():
        return [types.Tool(name=name, description=description + " Writes a local audit receipt.",
                           inputSchema={"type": "object", "properties": {}, "additionalProperties": False},
                           annotations=types.ToolAnnotations(readOnlyHint=True, openWorldHint=False))
                for name, (_, description) in TOOL_DESCRIPTIONS.items()]

    @server.call_tool(validate_input=False)
    async def call_tool(name: str, arguments: dict | None):
        # SDK input validation is replaced by the strict, audited dispatch above.
        async with lock:
            response = await asyncio.to_thread(dispatch, name, arguments, root, audit_path)
        return types.CallToolResult(content=[types.TextContent(type="text", text=json.dumps(response))],
                                    structuredContent=response, isError=not response["ok"])

    return server


async def serve(root: Path, audit_path: Path) -> None:
    # SDK diagnostics may echo arbitrary caller strings. Keep the only audit
    # trail in the bounded local sink, never log MCP payloads.
    logging.disable(logging.CRITICAL)
    from mcp.server.stdio import stdio_server

    server = build_server(root, audit_path)
    async with stdio_server(stdin=BoundedStdin(sys.stdin.buffer, root, audit_path)) as (reader, writer):
        await server.run(reader, writer, server.create_initialization_options())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--audit", type=Path, required=True)
    args = parser.parse_args()
    root = args.checkout.resolve(strict=True)
    if "jarvis-voice-ai-clean" in root.parts or not root.is_dir():
        parser.error("dedicated non-production checkout required")
    try:
        from importlib.metadata import version

        if version("mcp") != "1.29.0":
            parser.error("isolated mcp==1.29.0 required")
    except ImportError:
        parser.error("isolated mcp==1.29.0 required")
    asyncio.run(serve(root, args.audit))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
