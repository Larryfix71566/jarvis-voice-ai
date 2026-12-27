---
date: 2026-12-27
system: claude
rows: [WS-17]
prs: [592]
---

# WS-17: one current-request test counted frames a step too early

System: Claude. Session: https://claude.ai/code/session_01EHREETWBgj7BTTrttnsoog. Branch: `claude/ws17-arrival-test-race-20261227` into `next`.

Larry, 2026-12-27, in this session: "You have my authorization to pick up any work. The roadmap shows current working llm only to keep track of who is doing what work not to preclude any model from continuing or taking work". The test file is from the WS-17 current-request work, written by Codex.

## What was wrong

`tests/unit/test_current_request_arrival.py::test_actual_tool_result_assistant_upstream_round_keeps_original_request[interrupted-deferred-True]` fails on Python 3.11 and passes on Python 3.12, on the same commit (`9f77a014`) and the same `requirements-lock.txt`.

- Hosted CI runs Python 3.12 and is green on `9f77a014`.
- Claude's cloud sessions have used Python 3.11, which is why the 12-23 and 12-27 logs record this test as a failure "on clean `next`". It was the environment, not `next`.

The test asserted `len(upstream) == 1` right after the second tool had run. The second tool's own result is also sent upstream, a moment later. On 3.12 the assertion runs before that frame arrives and sees one. On 3.11 it runs after and sees two. Letting the event loop turn 20 times before the count makes 3.12 see two as well, both bound to the new request. So the assertion passed on 3.12 by timing, and one frame was never the settled state.

## What changed

Test only, one file. In `interrupted-deferred` mode the test now waits for the second upstream frame, lets the loop settle, and asserts the upstream frames are exactly two, both bound to the new request. An original flush that interruption had not abandoned would be a third frame, bound to the original request.

No product code changed. No test was skipped or removed, and no timeout was raised.

## What was run

Linux container, detached checkout of `next` at `9f77a014`, `requirements-lock.txt` (3.12 installed the way CI does, without `openwakeword`'s dependencies).

| Check | Python 3.12 | Python 3.11 |
|---|---|---|
| The file before the change, 3 runs | 21 passed, each run | 1 failed, 20 passed, each run |
| The file after the change, 3 runs | 21 passed, each run | 21 passed, each run |
| After the change, with the test's interruption removed (the fault the case guards) | fails | fails |
| `pytest tests/unit tests/ci` after the change | 10,724 passed, 133 skipped, 0 failed, 0 errors | not rerun |

With the interruption removed, the case fails at the earlier assertion that the first upstream frame belongs to the new request, so the fault is still caught.

The full run was made without root's permission bypass (`setpriv --bounding-set=-dac_override,-dac_read_search`). As root, one read-only fixture in `tests/unit/test_model_use_development_pilot.py` gets `.pyc` files written into it and its teardown errors; pytest reports that error against whichever test runs next. That is a property of the container, not of `next`.

## Not covered

- Not run on the Mac.
- Why 3.11 and 3.12 order these two steps differently was not established. A likely cause is that `asyncio.wait_for` returns in fewer loop turns on 3.12; this was not tested.
- The second failure the 12-23 logs name in cloud runs, `test_ws_transport.py::test_build_websocket_transport_wraps_the_fastapi_transport`: as root it was reported as an error once in these runs; the file passes alone (8 passed) and in the full run without root's bypass. Its cause as root was not traced further than the teardown error above.

## Next actor

- larry: merge into `next` if you want the test to hold on both Python versions. Nothing depends on it for the release check.
- claude: run the offline suites in cloud sessions on Python 3.12, as CI does.
