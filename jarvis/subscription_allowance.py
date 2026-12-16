"""Process-local shadow accounting for one confirmed shared subscription.

The owner must share one instance across ChatGPT and Codex. A hold is only a
simulation, never authority to run a task or proof of billing. Use explicit,
opaque account/workspace IDs and complete host-verified snapshots. No provider,
persistence, task-ledger or routing side effects. Times are UTC epoch seconds.
Each amount is in basis points of its own window, never inferred tokens.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from threading import Lock

_PLANS = {
    "plus": ("five_hour", "weekly"),
    "business_standard": ("five_hour", "weekly"),
    "pro": ("weekly",),
    "business_premium": ("weekly",),
}
_METERED = ("codex", "chatgpt_reasoning", "delegated_codex", "delegated_chatgpt")


def _id(value: object) -> bool:
    return type(value) is str and bool(re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", value))


def _positive(value: object) -> bool:
    return type(value) is int and value > 0


@dataclass(frozen=True)
class Pool:
    account: str
    workspace: str
    plan: str
    provider: str = "openai"


@dataclass(frozen=True)
class Window:
    remaining_bp: int
    resets_at: int


@dataclass(frozen=True)
class Observation:
    pool: Pool
    observed_at: int
    source: str
    windows: dict[str, Window]
    rollout_confirmed: bool = False
    subscription_confirmed: bool = False
    paid_extras_blocked: bool = False


@dataclass(frozen=True)
class _Hold:
    issued_at: int
    amounts: dict[str, int]


class ShadowAllowance:
    """One bounded planning session. Unknown or unresolved work stays charged.

    Limit names beyond the plan minimum (e.g. model or feature limits) are
    declared up front. Every estimate covers every applicable limit. The
    protected floor is left for priority work, never auto-spent here.
    """

    def __init__(
        self,
        pool: Pool,
        *,
        freshness_s: int,
        hold_ttl_s: int,
        floor_bp: int,
        extra_limits: tuple[str, ...] = (),
    ):
        if (
            type(pool) is not Pool
            or pool.provider != "openai"
            or not _id(pool.account)
            or not _id(pool.workspace)
            or not _id(pool.plan)
            or pool.plan not in _PLANS
            or not _positive(freshness_s)
            or not _positive(hold_ttl_s)
            or type(floor_bp) is not int
            or not 0 <= floor_bp <= 10_000
            or type(extra_limits) is not tuple
            or not all(map(_id, extra_limits))
        ):
            raise ValueError("invalid shadow policy")
        limits = _PLANS[pool.plan] + extra_limits
        if len(set(limits)) != len(limits):
            raise ValueError("duplicate limit")
        self._pool = pool
        self._limits = frozenset(limits)
        self._freshness = freshness_s
        self._ttl = hold_ttl_s
        self._floor = floor_bp
        self._lock = Lock()
        self._last_now = 0
        self._as_of = 0
        self._watermark = 0
        self._blocked = True
        self._windows: dict[str, Window] = {}
        self._holds: dict[str, _Hold] = {}
        self._seen: set[str] = set()

    def _tick(self, now: int) -> bool:
        if not _positive(now) or now < self._last_now:
            return False
        self._last_now = now
        return True

    def observe(
        self, reading: Observation | None, *, now: int, reconciled: tuple[str, ...] = ()
    ) -> bool:
        """Replace balances atomically. Never sum readings from the two clients.

        Supply only IDs confirmed covered by a NEW reading (including confirmed
        non-use). A timeout alone never refunds capacity. A later observation
        must resolve conflicts before further holds are possible.
        """
        with self._lock:
            if type(reading) is not Observation:
                self._blocked = True
                if self._tick(now):
                    self._watermark = now
                return False
            if reading.pool != self._pool:
                return False
            was_blocked = self._blocked
            self._blocked = True
            at = reading.observed_at
            if (
                not self._tick(now)
                or not _positive(at)
                or not 0 <= now - at < self._freshness
                or at < self._watermark
                or (at == self._watermark and was_blocked)
            ):
                return False
            self._watermark = at
            if (
                reading.source not in ("official", "manual")
                or reading.rollout_confirmed is not True
                or reading.subscription_confirmed is not True
                or reading.paid_extras_blocked is not True
                or type(reading.windows) is not dict
                or type(reconciled) is not tuple
            ):
                return False
            windows = reading.windows.copy()
            if windows.keys() != self._limits:
                return False
            for name, new in windows.items():
                if (
                    type(new) is not Window
                    or type(new.remaining_bp) is not int
                    or not 0 <= new.remaining_bp <= 10_000
                    or not _positive(new.resets_at)
                    or new.resets_at <= now
                ):
                    return False
                old = self._windows.get(name)
                if (
                    old
                    and at < old.resets_at
                    and (new.resets_at != old.resets_at or new.remaining_bp > old.remaining_bp)
                ):
                    return False
            if at == self._as_of and (was_blocked or windows != self._windows or reconciled):
                return False
            if not all(
                _id(key) and key in self._holds and at > self._holds[key].issued_at for key in reconciled
            ) or len(set(reconciled)) != len(reconciled):
                return False
            for key in reconciled:
                del self._holds[key]
            self._as_of, self._windows, self._blocked = at, windows, False
            return True

    def reserve(
        self,
        pool: Pool,
        task: str,
        amounts_bp: dict[str, int],
        *,
        activity: str,
        privacy: str,
        billing: str,
        now: int,
    ) -> str:
        """Return a fixed shadow decision, never an execution capability."""
        with self._lock:
            if (
                pool != self._pool
                or not _id(task)
                or activity not in _METERED
                or privacy != "public"
                or billing != "subscription_standard"
            ):
                return "ineligible"
            if not self._tick(now) or self._blocked or now - self._as_of >= self._freshness:
                return "refresh"
            if task in self._seen:
                return "duplicate"
            if any(now >= w.resets_at for w in self._windows.values()):
                return "refresh"
            if any(now >= h.issued_at + self._ttl for h in self._holds.values()):
                return "reconcile"
            if type(amounts_bp) is not dict:
                return "invalid_estimate"
            amounts = amounts_bp.copy()
            if amounts.keys() != self._limits or not all(
                _positive(cost) and cost <= 10_000 for cost in amounts.values()
            ):
                return "invalid_estimate"
            for name, window in self._windows.items():
                held = sum(h.amounts[name] for h in self._holds.values())
                if held + amounts[name] + self._floor > window.remaining_bp:
                    return "insufficient"
            self._holds[task] = _Hold(now, amounts)
            self._seen.add(task)
            return "shadow_reserved"
