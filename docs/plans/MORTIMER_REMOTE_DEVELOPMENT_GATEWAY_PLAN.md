# Mortimer remote development gateway — WS-45

2026-12-01 · Larry-approved direction; Phase 1 claim only. Runtime acceptance remains open.

## Objective

Provide bounded Mac development diagnostics and, in a later explicitly authorized slice, controlled execution of development tasks using installed subscription CLIs. The currently deployed local voice is the protected baseline; the gateway is independent of voice synthesis and must not restart or reconfigure Mortimer. Larry merges all PRs.

## Phase 1 — diagnostics only

Implement an isolated service directory with a dependency-minimal diagnostic core and tests. Start with local stdio; no public socket, tunnel activation, launchd install or automatic startup. Candidate tools: fixed hardware/runtime summary (architecture, OS version, RAM capacity), fixed checkout revision and dirty/not-dirty state, and sanitized gateway health. The repository root is configured locally by its operator, never chosen by a remote request. Do not return usernames, paths, environment variables, Git remotes, raw logs, source contents, personal files, keys, vault data, or conversation records. No arbitrary command, caller-supplied argv, filesystem path, network URL or free-form subprocess. If Git is used, invoke only fixed read-only commands with bounded timeout/output and sanitized environment; no shell, hooks, external diff, or credential prompts. Refuse unknown tools/fields and missing configuration. Audit operation name, time, result class and request identifier without payloads; keep the bounded audit sink local and protected. Fail closed. Test with synthetic temporary repositories, mocked system data, unknown inputs, oversized/malformed messages, output minimization, and timeout/error behavior. Keep service-specific tests in the new service directory; no existing shared file modifications.

## Phase 2 — separately approved remote connection

Verify account/workspace entitlement. OpenAI's current Help Center describes full MCP support for Business and Enterprise/Edu and read/fetch-only custom MCP for Pro; local servers require remote connectivity such as Secure MCP Tunnel where supported. Source: https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt (checked 2026-12-01). Do not assume any specific account entitlement. Prefer private connectivity with authenticated scoped identity, revocation, bounded requests and explicit user setup; do not expose a raw local port to the internet. Validate that only approved diagnostic data is disclosed. Do not implement transport or activate tunnel under Phase 1.

## Phase 3 — separate controlled task-execution proposal

If permitted, add a locally authorized queue and worker using the installed Codex/Claude subscription CLIs. An external request is a draft, not executable authority. Local owner approval binds exact immutable task, repository, base revision, allowed paths, operation class, time/resource limits and expiry; reject replay or modifications after approval. No caller-controlled shell commands, arbitrary executable, broad filesystem grants, secrets, personal data, privilege escalation, production checkout edits, deployment, restart, or merge. Run in isolated dedicated worktrees with least-privilege sandbox, local redacted output and cancellation. Any dependency provisioning, network access, or changed scope is separately authorized. Do not assume CLI flags or automation terms; verify installed versions and applicable subscription rules before implementing. A read-only ChatGPT connector can report status; if write tools are unavailable, any task intake must be designed and approved separately, not treated as an existing capability. Do not bypass account restrictions.

## Acceptance sequence

1. Claim merged on main; next-based branch reconciled with current main; no overlapping owner paths.
2. Phase 1 isolated unit tests pass, including denial and output-minimization tests; independent reviewer checks exact source (Larry decides merge).
3. Local Mac operator runs read-only diagnostic smoke tests with synthetic data; existing local voice and service configuration unchanged.
4. Explicitly approve remote transport and identity separately; prove authentication, revocation, limits and no secret egress.
5. Explicitly approve worker scope; prove local approval, least privilege, sandbox isolation, cancellation and refusal.
6. Only then use an isolated Jarvis voice benchmark task as a practical pilot, without changing production voice.

No implementation, installation, connection, task execution or live acceptance is implied by this document.
