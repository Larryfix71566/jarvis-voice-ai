"""WS-10 offline trial. No runtime callers, stores, model clients or flag reads.

The harness supplies trusted context separately from the turn and untrusted
proposals. This tests a small explicit preference grammar, not free-form
extraction. Only a verified, normalized preference may cross a trial boundary.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Literal

Reason = Literal["eligible", "untrusted", "unsafe_text", "sensitive", "unsupported"]
_MAX_CHARS = 2048
_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}")


@dataclass(frozen=True)
class Reference:
    owner: str
    session: str
    turn: int
    revision: int


@dataclass(frozen=True, repr=False)
class Context:
    """Host-owned expectations. Empty previous means verified start, None means unknown."""

    current: Reference
    consent: bool
    revoked: bool
    previous: str | None
    project: str | None = None


@dataclass(frozen=True, repr=False)
class Turn:
    reference: Reference
    role: str
    source: str
    speaker_verified: bool
    text: str


@dataclass(frozen=True, repr=False)
class Preference:
    reference: Reference
    key: str
    value: str
    scope: Literal["global", "project"]
    project: str | None
    subject: str = "self"
    polarity: str = "affirmed"


@dataclass(frozen=True)
class Decision:
    reason: Reason
    preference: Preference | None = None


def _valid_reference(ref: Reference) -> bool:
    return (
        type(ref) is Reference
        and all(type(x) is str and _ID.fullmatch(x) for x in (ref.owner, ref.session))
        and all(type(x) is int and x > 0 for x in (ref.turn, ref.revision))
    )


# Unlike the live detectors, the offline minimum cannot be disabled by the
# speech/financial switches. These cues explain a refusal. The actual boundary
# is full consumption by the allowlist below, even for unknown secret shapes.
_SECRET = re.compile(
    r"\b(?:pass[\s_-]?(?:word|code|phrase)|passwd|pin|secret|"
    r"(?:verification|security|one[ -]?time|access|login|recovery|auth)\s*code|"
    r"(?:recovery|seed|backup|security)[ -]?phrase|"
    r"(?:api|private|access|secure[ -]?mail)[\s_-]?key|(?:access|auth)[\s_-]?token|"
    r"account number|routing number|card number|credit card|cvv|iban|otp)\b"
    r"(?!(?:\s+manager\b)(?!\s*[:=]))"
    r"|\b(?:sk-|gh[pousr]_|xox[abpr]-|akia)[a-z0-9_-]{10,}"
    r"|(?:\d[ -]?){9,}"
)
_CREDENTIAL_PROMPT = re.compile(
    r"\b(?:code|token|key|credential|p\s*i\s*n|p\s*a\s*s\s*w\s*o\s*r\s*d)"
    r"(?:\s+(?:is|was|equals|of))?[\s:,.?!-]*$"
)


def _screen(text: str, *, previous: bool) -> Reason | None:
    if type(text) is not str or len(text) > _MAX_CHARS:
        return "unsafe_text"
    if any(unicodedata.category(c).startswith("C") for c in text):
        return "unsafe_text"
    normalized = unicodedata.normalize("NFKC", text)
    for variant in (text.lower(), normalized.casefold()):
        if _SECRET.search(variant) or (previous and _CREDENTIAL_PROMPT.search(variant)):
            return "sensitive"
    # No lossy cleanup that could erase a quote, a negation or a disguised token.
    if text != normalized:
        return "unsafe_text"
    if not text.isascii():
        return "unsupported"
    return None


_COLORS = frozenset(
    "black blue brown cobalt coral crimson cyan gold gray green grey indigo jade "
    "lime magenta navy orange pink plum purple red rose silver tan teal violet "
    "white yellow".split()
)
_FIELDS = {
    "chart color": ("chart_color", "is", _COLORS),
    "theme": ("theme", "is", frozenset(("dark", "light", "system"))),
    "units": ("units", "are", frozenset(("metric", "imperial"))),
    "summaries": ("summaries", "are", frozenset(("brief", "detailed"))),
}
_STATEMENT = re.compile(
    r"(?:please remember )?my (?:preferred|default) "
    r"(?P<field>chart color|theme|units|summaries) "
    r"(?:(?P<verb>is|are) |(?P<past>was|were) (?P<old>[a-z]+)\. change it to )"
    r"(?P<value>[a-z]+)\.?"
)
_PROJECT = re.compile(r"for project ([a-z0-9_-]+), (.+)")
_CHARTS = re.compile(
    r"(?:for all future charts,? i prefer ([a-z]+)|i prefer ([a-z]+) for all future charts)\.?"
)


def _parse(text: str, ref: Reference, project: str | None) -> Preference | None:
    # Project authority comes from the host, never from a proposed scope.
    if project is not None and (type(project) is not str or not _ID.fullmatch(project)):
        return None
    clause = " ".join(text.lower().split())
    prefix = _PROJECT.fullmatch(clause)
    if prefix:
        if project is None or prefix[1] != project.lower():
            return None
        clause = prefix[2]
    elif project is not None:
        # An unscoped sentence inside a project cannot silently become global.
        return None

    statement = _STATEMENT.fullmatch(clause)
    charts = _CHARTS.fullmatch(clause)
    if statement:
        key, verb, allowed = _FIELDS[statement["field"]]
        if statement["past"]:
            if statement["past"] != ("was" if verb == "is" else "were"):
                return None
            if statement["old"] not in allowed or statement["old"] == statement["value"]:
                return None
        elif statement["verb"] != verb:
            return None
        value = statement["value"]
    elif charts and project is None:
        key, allowed = "chart_color", _COLORS
        value = charts[1] or charts[2]
    else:
        return None
    if value not in allowed:
        return None
    return Preference(ref, key, value, "project" if project else "global", project)


def screen_source(context: Context, turn: Turn) -> Decision:
    """Decide before extraction. Never return rejected text or prior clauses."""
    if (
        type(context) is not Context or type(turn) is not Turn
        or not _valid_reference(context.current) or not _valid_reference(turn.reference)
        or context.current != turn.reference
        or context.consent is not True or context.revoked is not False
        or turn.speaker_verified is not True
        or type(turn.role) is not str or turn.role != "user"
        or type(turn.source) is not str or turn.source not in ("typed", "spoken")
        or context.previous is None
    ):
        return Decision("untrusted")
    for text, previous in ((context.previous, True), (turn.text, False)):
        reason = _screen(text, previous=previous)
        if reason:
            return Decision(reason)
    # A syntactically valid assertion can continue a quote, credential,
    # or temporary request from the prior turn. This standalone trial has
    # no conversation resolver. Only a verified start or a closed neutral
    # acknowledgement is a known boundary. Unknown context abstains.
    if context.previous and not re.fullmatch(
        r"(?:ok|okay|thanks|thank you)[.!]?", context.previous.strip().lower()
    ):
        return Decision("unsupported")
    pref = _parse(turn.text, context.current, context.project)
    return Decision("eligible", pref) if pref else Decision("unsupported")


def verify_proposal(
    context: Context, turn: Turn, kind: str, proposal: Preference
) -> Preference | None:
    """Repeat against current authority before staging, classification or use.

    Return the canonical evidence, never the proposed object. Both observation
    and fact proposals need explicit support. No inferred permissions or keys.
    """
    if type(kind) is not str or kind not in ("fact", "observation"):
        return None
    if type(proposal) is not Preference or not _valid_reference(proposal.reference):
        return None
    fields = (proposal.subject, proposal.key, proposal.value, proposal.scope, proposal.polarity)
    if any(type(field) is not str for field in fields):
        return None
    if proposal.project is not None and type(proposal.project) is not str:
        return None
    canonical = screen_source(context, turn).preference
    return canonical if canonical == proposal else None
