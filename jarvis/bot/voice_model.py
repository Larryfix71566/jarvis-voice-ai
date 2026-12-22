"""Choose Mortimer's voice model by speaking or typing (Larry, 2026-12-22:
"I should also be able to select the current model for Mortimer by voice").

The request is read from the user's own finished turn by host code, before any
model sees it. That is the human approval the ``model_route`` tool cannot give:
an argument a model wrote is never consent, words Larry said are. It also means
the switch still works while the current model is failing, and that the voice
tool menu (which every capability receipt is bound to) does not change.

Only a complete, unambiguous request matches. "Use Opus to plan the garage" is
a task for Mortimer, not a switch.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

_logger = logging.getLogger(__name__)

# For wordings the host does not recognize, so Mortimer points at one that works
# instead of saying his model cannot be changed by voice.
MODEL_REQUEST_GUIDANCE = (
    "Your own voice model is changed by the host, not by a tool. If the user wants to change it and you "
    "are reading the request, it was not worded in a way the host recognized: tell them to say "
    "\"switch to\" and the model name, for example \"switch to Opus\". Never claim you changed it.")

VOICE_WORKLOAD = "voice_supervisor"
VOICE_ROUTE = "subscription"
_FAMILIES = ("opus", "sonnet", "fable")
_MODEL_ID = re.compile(r"claude-(opus|sonnet|fable)-(\d+)(?:-(\d+))?\Z")

_WORD_DIGITS = {word: str(value) for value, word in enumerate(
    "zero one two three four five six seven eight nine".split())}
_LEAD = (r"(?:(?:hey|hi|ok|okay|yes|so|alright|mortimer|please|now|"
         r"can you|could you|would you|will you|i want you to|i'd like you to|"
         r"i want to|i'd like to|let's|go ahead and)[\s,]+)*")
_TAIL = r"(?:[\s,]+(?:please|now|instead|for me|thanks|thank you|mortimer))*"
_NAME = (r"(?:the\s+)?(?:claude\s+)?(?P<family>opus|sonnet|fable)"
         r"(?:\s+(?P<major>\d+)(?:(?:\s*\.\s*|\s+point\s+|\s+)(?P<minor>\d+))?)?(?:\s+model)?")
_TARGET = (r"(?:(?:your|the|mortimer's)\s+)?(?:current\s+)?(?:voice\s+)?(?:model\s+|yourself\s+)?"
           r"(?:over\s+)?(?:to\s+)?")
_SWITCH = re.compile(rf"{_LEAD}(?:switch|change|set|move|go|use|run on|select|pick|choose)\s+{_TARGET}{_NAME}{_TAIL}")
_CURRENT = re.compile(
    rf"{_LEAD}(?:(?:what|which)(?:'s| is)?\s+(?:(?:your|the)\s+)?(?:current\s+)?(?:voice\s+)?model"
    rf"(?:\s+(?:are you|is mortimer|are we)(?:\s+(?:using|running|running on|on|currently using|using right now))?)?"
    rf"(?:\s+(?:right now|currently|is that|is this))?){_TAIL}")
_LIST = re.compile(
    rf"{_LEAD}(?:(?:what|which)\s+(?:voice\s+)?models\s+(?:can i|can you|could i|do you|are)\s+"
    rf"(?:use|choose|pick|select|switch to|have|available|run)(?:\s+from)?|list\s+(?:your|the)\s+(?:voice\s+)?models){_TAIL}")


@dataclass(frozen=True)
class ModelRequest:
    kind: str  # "switch", "current" or "list"
    family: str = ""
    major: str | None = None
    minor: str | None = None


@dataclass(frozen=True)
class VoiceModel:
    profile: str
    model: str
    family: str
    version: tuple[int, ...]
    label: str


def _normalize(text: str) -> str:
    text = text.lower().replace("’", "'").strip()
    text = re.sub(r"\b(" + "|".join(_WORD_DIGITS) + r")\b", lambda m: _WORD_DIGITS[m.group(1)], text)
    text = re.sub(r"(?<!\d)\.|\.(?!\d)|[?!]", " ", text)
    return re.sub(r"\s+", " ", text).strip(" ,")


def parse_model_request(text: Any) -> ModelRequest | None:
    """The model request a finished user turn makes, or None. Never raises."""
    if type(text) is not str or not text.strip() or len(text) > 160:
        return None
    said = _normalize(text)
    match = _SWITCH.fullmatch(said)
    if match is not None:
        return ModelRequest("switch", match["family"], match["major"], match["minor"])
    if _LIST.fullmatch(said):
        return ModelRequest("list")
    if _CURRENT.fullmatch(said):
        return ModelRequest("current")
    return None


def model_label(model: Any) -> str:
    """"claude-opus-5-5" -> "Opus 5.5". An id of another shape is returned as
    it is, so the label can never name a model that is not running."""
    match = _MODEL_ID.match(model) if type(model) is str else None
    if match is None:
        return model.strip()[:80] if type(model) is str else ""
    family, major, minor = match.groups()
    return f"{family.capitalize()} {major}" + (f".{minor}" if minor else "")


def voice_models() -> list[VoiceModel]:
    """Registered Claude models the voice route can use, newest first."""
    from jarvis.model_routing import ModelRouteError, _load_model_registry, resolve_model_route
    found = []
    for profile in (_load_model_registry().get("profiles") or {}).values():
        match = _MODEL_ID.match(str(profile.get("model") or ""))
        if match is None:
            continue
        try:
            resolved = resolve_model_route(VOICE_WORKLOAD, explicit_profile=str(profile["name"]),
                                           explicit_route=VOICE_ROUTE)
        except ModelRouteError:
            continue
        version = tuple(int(part) for part in match.groups()[1:] if part)
        found.append(VoiceModel(resolved.profile_name, resolved.model, match[1], version,
                                model_label(resolved.model)))
    return sorted(found, key=lambda item: (item.version, item.family), reverse=True)


def choose_model(request: ModelRequest, models: list[VoiceModel]) -> VoiceModel | None:
    """An exact version when one was said, else the newest of that family."""
    family = [item for item in models if item.family == request.family]
    if request.major is None:
        return max(family, key=lambda item: item.version, default=None)
    wanted = tuple(int(part) for part in (request.major, request.minor) if part)
    return next((item for item in family if item.version == wanted), None)


def _spoken_list(labels: list[str]) -> str:
    if len(labels) < 2:
        return "".join(labels)
    return ", ".join(labels[:-1]) + " and " + labels[-1]


class VoiceModelSwitcher:
    """Answer one model request for a live session.

    ``service`` is the session's SubscriptionVoiceLLMService and ``context`` a
    callable returning its live context. ``changed`` is awaited after a switch
    so the app can redraw the model under the orb. Order matters: the receipt
    is checked first, the choice is saved next, and only then does the running
    session move, so a refusal at any step leaves the current model in place.
    """

    def __init__(self, service: Any, *, context, changed) -> None:
        self._service, self._context, self._changed = service, context, changed

    async def answer(self, text: Any) -> str | None:
        """The sentence to speak when ``text`` is a model request, else None."""
        request = parse_model_request(text)
        if request is None:
            return None
        try:
            return await self._answer(request)
        except Exception as exc:  # noqa: BLE001 - never break the voice loop
            _logger.warning("voice_model_switch_failed error=%s", type(exc).__name__)
            return f"I couldn’t change the model, so I’m still on {self._label()}."

    def _label(self) -> str:
        return model_label(self._service.resolved.model)

    async def _answer(self, request: ModelRequest) -> str:
        if request.kind == "current":
            return f"I’m running on {self._label()}."
        models = voice_models()
        if request.kind == "list":
            return f"I’m on {self._label()}. I can use {_spoken_list([item.label for item in models])}."
        chosen = choose_model(request, models)
        if chosen is None:
            said = " ".join(filter(None, (request.family.capitalize(), ".".join(
                filter(None, (request.major, request.minor))))))
            return (f"I don’t have {said} set up, so I’m staying on {self._label()}. "
                    f"I can use {_spoken_list([item.label for item in models])}.")
        if chosen.model == self._service.resolved.model:
            return f"I’m already on {chosen.label}."
        from jarvis.model_preferences import save_owner_voice_model
        from jarvis.model_routing import resolve_model_route
        from jarvis.subscription import SubscriptionCapabilityError
        resolved = resolve_model_route(VOICE_WORKLOAD, explicit_profile=chosen.profile,
                                       explicit_route=VOICE_ROUTE)
        try:
            await self._service.verify_model(resolved, self._context())
        except SubscriptionCapabilityError:
            _logger.info("voice_model_unverified model=%s", chosen.model)
            return (f"{chosen.label} hasn’t passed its safety check on this Mac yet, "
                    f"so I’m staying on {self._label()}.")
        save_owner_voice_model(chosen.profile)
        await self._service.switch_model(resolved)
        _logger.info("voice_model_switched model=%s", chosen.model)
        await self._changed()
        return f"Done. I’m on {chosen.label} now."
