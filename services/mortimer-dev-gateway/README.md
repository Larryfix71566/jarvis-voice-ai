# WS-45: local development diagnostics (phase 1)

Experimental, opt-in, local-only. This is a newline-delimited JSON CLI core, **not yet an MCP server**. No listener, network connection, arbitrary shell tool, file-reading API, model calls, service restart or job execution. Do not configure a tunnel to it. No changes to the active voice or production services. No third-party packages required; Python 3.10+ on macOS or Linux.

From a dedicated non-production checkout, run the tests:

    cd services/mortimer-dev-gateway
    python3 -m unittest -v

For an operator-selected trusted development checkout (never the production checkout), create a fresh private audit directory outside the repository, and run a local smoke test:

    audit_dir="$(mktemp -d)"
    chmod 700 "$audit_dir"
    printf '%s\n' '{"operation":"health"}' '{"operation":"hardware"}' '{"operation":"checkout"}' | python3 gateway.py --checkout /absolute/path/to/development-checkout --audit "$audit_dir/events.jsonl"

Allowed operations: health (gateway mode only, not production service health), hardware (OS, version, architecture, RAM capacity), checkout (commit hash only; dirty state explicitly unmeasured). No caller-supplied paths or arguments. Git status is intentionally deferred because configured filters can execute during status scans. Only run with a trusted, operator-selected repository and local filesystem. The production directory name is rejected as a precaution, not a full sandbox. Audit entries contain generated request ID, operation, timestamp and result class only; no request text or paths. Audit directory and file must have modes 0700 and 0600; the 1 MiB cap fails closed, operator rotation not implemented. Do not expose raw stdout or logs as a remote tool.

Tests run on Linux with synthetic data; macOS smoke, independent review, actual connector entitlement, authenticated transport and worker all remain open. The gateway has no authority to approve or execute jobs. A future MCP adapter must enforce a separate authenticated access boundary and explicit data-egress policy, and must not publish a generic shell or allow arbitrary paths.
