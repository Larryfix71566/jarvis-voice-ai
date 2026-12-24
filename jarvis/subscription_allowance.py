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
    shared_caps: bool | None = None


@dataclass(frozen=True, kw_only=True)
class ActivityEvidence:
    """Synthetic facts supplied together for one task, never provider credentials.

    The caller must establish the effective operation after any delegation or
    escalation. An exclusion requires positive evidence for this exact outcome.
    These fields cannot verify a real subscription or prevent a charge.
    """

    pool: Pool
    task: str
    observed_at: int
    requested: str
    effective: str
    privacy: str
    authentication: str
    billing: str
    speed: str
    allowance: str
    eligible: bool = False
    credits_blocked: bool = False
    auto_reload_blocked: bool = False
    paid_resets_blocked: bool = False
    separate_charges_blocked: bool = False
    api_fallback_blocked: bool = False


# Only explicitly recognized transitions have a classification. Never infer
# an exclusion from a requested mode, an estimate of zero, or a missing field.
_ACTIVITY = {
    ("instant", "instant_text"): "outside_shared",
    ("instant", "chatgpt_reasoning"): "chatgpt_reasoning",
    ("dot", "independent_dot"): "outside_shared",
    ("dot", "chatgpt"): "delegated_chatgpt",
    ("dot", "codex"): "delegated_codex",
    ("codex", "codex"): "codex",
    ("safety_review", "safety_review"): "safety_review",
    ("chatgpt_reasoning", "chatgpt_reasoning"): "chatgpt_reasoning",
    ("voice", "voice"): "voice",
    ("image", "image"): "image",
}
_FEATURES = frozenset({"voice", "image"})


def _classify(item: ActivityEvidence) -> str:
    if (
        item.privacy != "public"
        or item.authentication != "subscription"
        or item.billing != "subscription"
        or item.speed != "standard"
        or item.eligible is not True
        or item.credits_blocked is not True
        or item.auto_reload_blocked is not True
        or item.paid_resets_blocked is not True
        or item.separate_charges_blocked is not True
        or item.api_fallback_blocked is not True
        or type(item.requested) is not str
        or type(item.effective) is not str
    ):
        return "ineligible"
    kind = _ACTIVITY.get((item.requested, item.effective))
    if kind is None:
        return "ineligible"
    expected = "excluded" if kind in {"outside_shared", "safety_review"} else "shared"
    return kind if item.allowance == expected else "ineligible"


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
        seats: tuple[str, ...] = (),
        shared_caps: bool | None = None,
    ):
        team = type(pool) is Pool and (pool.provider, pool.plan) == ("anthropic", "team")
        if team:
            if (type(seats) is not tuple or not seats or not all(map(_id, seats))
                    or len(set(seats)) != len(seats) or type(shared_caps) is not bool
                    or extra_limits != ()):
                raise ValueError("require verified roster and shared cap applicability")
        elif seats != () or shared_caps is not None:
            raise ValueError("unexpected team policy")
        if (
            type(pool) is not Pool
            or (not team and pool.provider != "openai")
            or not _id(pool.account)
            or not _id(pool.workspace)
            or not _id(pool.plan)
            or (not team and pool.plan not in _PLANS)
            or not _positive(freshness_s)
            or not _positive(hold_ttl_s)
            or type(floor_bp) is not int
            or not 0 <= floor_bp <= 10_000
            or type(extra_limits) is not tuple
            or not all(map(_id, extra_limits))
        ):
            raise ValueError("invalid shadow policy")
        self._seats = frozenset(seats)
        self._shared_caps = shared_caps
        self._org_limits = frozenset({"org_day", "org_week"} if shared_caps else ())
        if team:
            limits = tuple(self._org_limits) + tuple("seat_" + seat for seat in seats)
        else:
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
                or reading.shared_caps is not self._shared_caps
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

    def reserve_team(
        self, pool: Pool, seat: str, task: str, amounts_bp: dict[str, int], *,
        privacy: str, billing: str, now: int,
    ) -> str:
        """One host-verified organization snapshot, with seat_<id> and applicable
        org_day/org_week windows. The host binds the opaque seat to the signed-in
        principal. Reconcile global task IDs only with a complete new snapshot.
        Any outcome other than shadow_reserved means pause, never use credits.
        """
        if (pool != self._pool or not _id(seat) or seat not in self._seats
                or not _id(task) or privacy != "public" or billing != "subscription_standard"):
            return "ineligible"
        return self._reserve(task, amounts_bp, now, self._org_limits | {"seat_" + seat})

    def reserve_activity(
        self, task: str, evidence: ActivityEvidence, amounts_bp: dict[str, int], *, now: int
    ) -> str:
        """Classify and simulate a hold against the current pool snapshot.

        An outside_shared result only describes the shared allowance. It gives
        no permission to execute. Pass an empty estimate for such a finding.
        Recheck the same task with new evidence if its effective mode changes.
        Voice and image each require a matching extra limit. Other declared
        limits apply to every metered operation.
        """
        if (
            self._seats
            or type(evidence) is not ActivityEvidence
            or evidence.pool != self._pool
            or not _id(task)
            or evidence.task != task
            or not _positive(now)
            or not _positive(evidence.observed_at)
            or not 0 <= now - evidence.observed_at < self._freshness
        ):
            return "ineligible"
        kind = _classify(evidence)
        if kind == "ineligible" or (kind in _FEATURES and kind not in self._limits):
            return "ineligible"
        limits = self._limits - (_FEATURES - {kind})
        return self._reserve(
            task,
            amounts_bp,
            now,
            limits,
            observed_at=evidence.observed_at,
            exclusion=kind if kind in {"outside_shared", "safety_review"} else None,
        )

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
        """Simulate a preclassified estimate against all declared windows."""
        if (
            self._seats
            or pool != self._pool
            or not _id(task)
            or activity not in _METERED
            or privacy != "public"
            or billing != "subscription_standard"
        ):
            return "ineligible"
        return self._reserve(task, amounts_bp, now, self._limits)

    def _reserve(
        self,
        task: str,
        amounts_bp: dict[str, int],
        now: int,
        limits: frozenset[str],
        *,
        observed_at: int | None = None,
        exclusion: str | None = None,
    ) -> str:
        with self._lock:
            if not self._tick(now) or self._blocked or now - self._as_of >= self._freshness:
                return "refresh"
            # A concurrent refresh can invalidate evidence before lock acquisition.
            if observed_at is not None and observed_at < self._as_of:
                return "ineligible"
            if task in self._seen:
                return "duplicate"
            if any(now >= w.resets_at for w in self._windows.values()):
                return "refresh"
            if any(now >= h.issued_at + self._ttl for h in self._holds.values()):
                return "reconcile"
            if type(amounts_bp) is not dict:
                return "invalid_estimate"
            if exclusion is not None:
                return "invalid_estimate" if amounts_bp else exclusion
            amounts = amounts_bp.copy()
            if amounts.keys() != limits or not all(
                _positive(cost) and cost <= 10_000 for cost in amounts.values()
            ):
                return "invalid_estimate"
            for name, cost in amounts.items():
                held = sum(h.amounts.get(name, 0) for h in self._holds.values())
                if held + cost + self._floor > self._windows[name].remaining_bp:
                    return "insufficient"
            self._holds[task] = _Hold(now, amounts)
            self._seen.add(task)
            return "shadow_reserved"
