---
date: 2026-12-01
system: codex
rows: [WS-45]
prs: [452]
---
# WS-45 local stdio adapter continuation — 2026-12-01

System: ChatGPT coordinating Codex workstream. PR #452, branch codex/ws45-dev-gateway-phase1-20261201, base parent 215ef3f5c73476e9fa5e37561e3f975d47cc3f36. Scope: existing WS-45 Phase 1 optional stdio adapter, new isolated files and its tests/README, removed unused import from original test for repository F401 lint. No shared identifiers or existing Mortimer runtime changes.

Verified pinned SDK source: https://github.com/modelcontextprotocol/python-sdk/tree/v1.29.0/src/mcp/server . Added three zero-argument diagnostic tools, bounded stdio frame reader, audited strict application dispatch, exact SDK version check and optional subprocess client test. The adapter is local only; no new network transport or execution authority.

Linux unittest evidence: 15 tests collected, 14 passed, 1 skipped (real SDK handshake; isolated pip could not obtain mcp==1.29.0). Tested blobs: mcp_stdio.py 31fc90dc49e3dfa1122fe52792ff9881c2cf1e2a; test_mcp_stdio.py 7eb6758c461612ca220d2935da60989e3ebb022d; test_gateway.py b74d06601486b7e50ac8ce0356e44e0f3558e2f4; gateway.py unchanged 70182abb1802c3dd10c09b3131457acece89294f. No Mac tests, independent review, actual MCP handshake, full repo CI, connector registration or live acceptance claimed. Next actor: Larry or local Codex validates real SDK handshake and Mac smoke before remote-transport scope is claimed. Existing voice preserved.
