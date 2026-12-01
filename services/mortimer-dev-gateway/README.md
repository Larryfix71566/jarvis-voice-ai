# WS-45: local development diagnostics (phase 1)

Experimental, opt-in, local-only. This is a newline-delimited JSON CLI core, with an optional local stdio MCP adapter; **not a remote MCP service**. No listener, network connection, arbitrary shell tool, file-reading API, model calls, service restart or job execution. Do not configure a tunnel to it. No changes to the active voice or production services. The diagnostic core requires no third-party packages; Python 3.10+ on macOS or Linux. The optional MCP adapter requires the pinned SDK.

From a dedicated non-production checkout, run the tests:

    cd services/mortimer-dev-gateway
    python3 -m unittest -v

For an operator-selected trusted development checkout (never the production checkout), create a fresh private audit directory outside the repository, and run a local smoke test:

    audit_dir="$(mktemp -d)"
    chmod 700 "$audit_dir"
    printf '%s\n' '{"operation":"health"}' '{"operation":"hardware"}' '{"operation":"checkout"}' | python3 gateway.py --checkout /absolute/path/to/development-checkout --audit "$audit_dir/events.jsonl"

Allowed operations: health (gateway mode only, not production service health), hardware (OS, version, architecture, RAM capacity), checkout (commit hash only; dirty state explicitly unmeasured). No caller-supplied paths or arguments. Git status is intentionally deferred because configured filters can execute during status scans. Only run with a trusted, operator-selected repository and local filesystem. The production directory name is rejected as a precaution, not a full sandbox. Audit entries contain generated request ID, operation, timestamp and result class only; no request text or paths. Audit directory and file must have modes 0700 and 0600; the 1 MiB cap fails closed, operator rotation not implemented. Do not expose raw stdout or logs as a remote tool.

Tests run on Linux with synthetic data; macOS smoke, independent review, actual connector entitlement, authenticated transport and worker all remain open. The gateway has no authority to approve or execute jobs. Any future remote transport must enforce a separate authenticated access boundary and explicit data-egress policy, and must not publish a generic shell or allow arbitrary paths.

## Optional local MCP adapter

The stdio adapter uses the exact SDK version pinned in Mortimer's requirements-lock.txt (mcp==1.29.0). Source contract: https://github.com/modelcontextprotocol/python-sdk/tree/v1.29.0/src/mcp/server . It is intended only for a locally launched, trusted client; it is not a security boundary for remote callers. No HTTP listener, authentication, tunnel, or remote activation is implemented.

Expose only gateway_health, gateway_hardware and gateway_checkout, with no arguments. Frames exceeding 16 KiB, malformed UTF-8/JSON, duplicate keys or incomplete frames terminate the local transport. Known application errors are sanitized; denied tool calls are locally audited. SDK logging is disabled to avoid payload leakage. No resources, prompts or job execution tools are registered.

To provision only after operator approval, use a separate environment outside the production checkout (the base core needs no SDK). For example, from this service directory:

    python3 -m venv /absolute/path/to/isolated-gateway-venv
    /absolute/path/to/isolated-gateway-venv/bin/python -m pip install -r requirements-mcp.txt
    /absolute/path/to/isolated-gateway-venv/bin/python -m unittest -v

Use a local stdio MCP client to launch mcp_stdio.py with --checkout and --audit exactly as for gateway.py. Do not point a tunnel at the process. The direct dependency is pinned; a fully resolved environment and Mac validation remain required.

Evidence: 14 dependency-free tests passed in Linux, one real SDK subprocess handshake test skipped because mcp==1.29.0 was unavailable. This is not MCP wire compatibility or Mac acceptance. Run the full test suite in the pinned SDK environment; a skipped handshake is not a pass. Do not activate remote transport until separately claimed and validated.
