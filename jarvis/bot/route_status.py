"""Where each stage of the voice loop runs: hearing (speech to text),
thinking (the voice model) and voice (text to speech).

The app draws this as a three-part ring on the orb and, on connect, as one
line of words under it. The bot sends it as one ``voice/routes`` app message.

Every fact here is read from what the pipeline actually built for the
session (the service objects and the resolved voice route), never from
``.env`` and never from a model. A part that cannot be identified is
reported as ``unknown``; it is never guessed to be local.

Stdlib only, so tests need no pipecat.
"""
from __future__ import annotations

import ipaddress
import re
from typing import Any
from urllib.parse import urlsplit

MESSAGE_TYPE = "voice/routes"

LOCAL = "local"
CLOUD = "cloud"
UNKNOWN = "unknown"

PARTS = ("hearing", "thinking", "voice")

# Speech services the pipeline can construct, by class name. A class missing
# from this table is reported as unknown.
_CLOUD_SERVICES = {
    "DeepgramFluxSTTService": "Deepgram",
}
# Our own localhost speech client: where it runs is read from its URL.
_URL_SERVICES = {
    "LocalSpeechTTSService": "Kokoro",
}

# A designed voice runs on a different local engine from the Kokoro presets.
_DESIGNED_PREFIX = "designed:"
_DESIGNED_LABEL = "Designed voice (Qwen3-TTS)"

# The subscription command-line tools run on this Mac, but the model they
# call does not, so these routes are cloud.
_SUBSCRIPTION_LABELS = {
    "subscription_runtime": "Claude subscription",
    "codex_subscription_runtime": "Codex subscription",
    "kimi_subscription_runtime": "Kimi subscription",
}
_LOCAL_ADAPTER = "local_runtime"
_PROVIDER_LABELS = {
    "anthropic": "Anthropic",
    "openai": "OpenAI",
    "openrouter": "OpenRouter",
    "moonshot": "Moonshot",
    "saygm": "SAYGM",
    "google": "Google",
}


def _part(where: str, provider: str, detail: Any = None, *, on_this_mac: bool = False) -> dict:
    text = str(detail).strip() if detail is not None else ""
    return {
        "where": where,
        "on_this_mac": bool(on_this_mac and where == LOCAL),
        "provider": provider,
        "detail": text[:80] or None,
    }


def unknown_part() -> dict:
    return _part(UNKNOWN, "")


def place_for_url(url: Any) -> tuple[str, bool]:
    """``(where, on_this_mac)`` for a service URL. A loopback address is this
    Mac; a private or link-local address, a ``.local`` name or a bare host
    name is local but another machine; anything else is cloud."""
    if not isinstance(url, str) or not url.strip():
        return UNKNOWN, False
    text = url.strip()
    try:
        host = urlsplit(text if "//" in text else "//" + text).hostname
    except ValueError:
        return UNKNOWN, False
    if not host:
        return UNKNOWN, False
    host = host.lower().rstrip(".")
    if host == "localhost" or host.endswith(".localhost"):
        return LOCAL, True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if host.endswith(".local") or "." not in host:
            return LOCAL, False
        return CLOUD, False
    if address.is_loopback:
        return LOCAL, True
    if address.is_private or address.is_link_local:
        return LOCAL, False
    return CLOUD, False


def speech_part(service: Any) -> dict:
    """Describe a built speech-to-text or text-to-speech service."""
    name = type(service).__name__
    if name == "LocalHearing" and service.ready:
        return _part(LOCAL, "Cohere Nano", "On-device transcription", on_this_mac=True)
    if name == "AppleSpeechSTTService" and service.ready:
        return _part(LOCAL, "Apple", "macOS speech recognition", on_this_mac=True)
    if name in _CLOUD_SERVICES:
        return _part(CLOUD, _CLOUD_SERVICES[name])
    if name in _URL_SERVICES:
        where, on_this_mac = place_for_url(getattr(service, "_base_url", None))
        # The voice being heard: the fallback while it stands in. The engine
        # follows the voice, which can change during a session.
        voice = getattr(service, "_stand_in", None) or getattr(service, "_voice", None)
        designed = isinstance(voice, str) and voice.startswith(_DESIGNED_PREFIX)
        return _part(where, _DESIGNED_LABEL if designed else _URL_SERVICES[name],
                     voice, on_this_mac=on_this_mac)
    return unknown_part()


def thinking_part(resolved: Any) -> dict:
    """Describe the resolved voice model route (``ResolvedModelRoute``)."""
    route = getattr(resolved, "route", None)
    adapter = getattr(route, "adapter", None)
    if not isinstance(adapter, str) or not adapter:
        return unknown_part()
    model = getattr(resolved, "model", None)
    if adapter in _SUBSCRIPTION_LABELS:
        return _part(CLOUD, _SUBSCRIPTION_LABELS[adapter], model)
    base_url = getattr(resolved, "base_url", None) or getattr(route, "base_url", None)
    if adapter == _LOCAL_ADAPTER:
        where, on_this_mac = place_for_url(base_url)
        if where == CLOUD:
            # A local-only route pointed at a public address contradicts itself.
            return _part(UNKNOWN, "Local model", model)
        # No address: local by the route's own policy, machine not stated.
        return _part(LOCAL, "Local model", model, on_this_mac=on_this_mac)
    where, on_this_mac = place_for_url(base_url)
    provider = str(getattr(resolved, "provider", "") or "")
    label = _PROVIDER_LABELS.get(provider.lower(), provider)
    return _part(where, label, model, on_this_mac=on_this_mac)


def model_name(part: dict) -> str | None:
    """The short model name shown under the orb: "claude-opus-5-5" becomes
    "Opus 5.5". An id of another shape is shown as it is; None when unknown."""
    model = part.get("detail")
    if not isinstance(model, str) or not model:
        return None
    match = re.fullmatch(r"claude-([a-z]+)-(\d+)(?:-(\d+))?", model)
    if match is None:
        return model
    family, major, minor = match.groups()
    return f"{family.capitalize()} {major}" + (f".{minor}" if minor else "")


def _short_voice(voice: Any) -> str | None:
    """"designed:jarvis" -> "Jarvis", "bm_daniel" -> "Daniel"."""
    if not isinstance(voice, str):
        return None
    name = re.sub(r"^(?:designed:|[a-z]{2}_)", "", voice.strip()).replace("_", " ").strip()
    return name[:40].title() or None


def voice_name(service: Any) -> str | None:
    """The voice shown under the orb: the one being heard. When the fallback
    stands in for the chosen voice (still loading, or failed) it says so."""
    chosen = _short_voice(getattr(service, "_voice", None))
    stand_in = _short_voice(getattr(service, "_stand_in", None))
    if stand_in and chosen and stand_in != chosen:
        return f"{stand_in} ({chosen} not ready)"
    return stand_in or chosen


def _place_words(part: dict) -> tuple[int, str]:
    where = part.get("where")
    if where == LOCAL and part.get("on_this_mac"):
        return 0, "on this Mac"
    if where == LOCAL:
        return 1, "on your own hardware"
    if where == CLOUD:
        return 2, "in the cloud"
    return 3, "not reported"


def _join(names: list[str]) -> str:
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def _grouped(parts: dict, label) -> str:
    groups: dict[tuple[int, str], list[str]] = {}
    for name in PARTS:
        groups.setdefault(_place_words(parts[name]), []).append(label(name, parts[name]))
    text = " · ".join(f"{_join(names)} {words}"
                      for (_order, words), names in sorted(groups.items()))
    return text[:1].upper() + text[1:]


def summary(parts: dict) -> str:
    """One short line: local parts first, e.g. "Voice on this Mac · hearing
    and thinking in the cloud"."""
    return _grouped(parts, lambda name, _part: name)


def providers(parts: dict) -> str:
    """The same grouping naming who does each job, e.g. "Kokoro on this Mac ·
    Deepgram and Claude subscription in the cloud". A part with no known
    provider keeps its own name."""
    return _grouped(parts, lambda name, part: part.get("provider") or name)


def detail(parts: dict) -> str:
    """The longer line with provider names, for hover and VoiceOver."""
    pieces = []
    for name in PARTS:
        part = parts[name]
        words = _place_words(part)[1]
        provider = part.get("provider") or ""
        extra = f" ({part['detail']})" if provider and part.get("detail") else ""
        described = f"{provider}{extra}, {words}" if provider else words
        pieces.append(f"{name.capitalize()}: {described}")
    return " · ".join(pieces)


def voice_routes_message(*, stt: Any, voice_route: Any, tts: Any) -> dict:
    """The ``voice/routes`` app message. Never raises: a part that cannot be
    described is reported as unknown, so this cannot stop a session."""
    parts = {}
    for name, describe, subject in (
        ("hearing", speech_part, stt),
        ("thinking", thinking_part, voice_route),
        ("voice", speech_part, tts),
    ):
        try:
            parts[name] = describe(subject)
        except Exception:
            parts[name] = unknown_part()
    message = {"type": MESSAGE_TYPE, **parts, "model": model_name(parts["thinking"]),
               "voice_name": voice_name(tts),
               "summary": summary(parts),
               "providers": providers(parts), "detail": detail(parts)}
    if type(stt).__name__ == "LocalHearing":
        if stt.ready:
            message["capture"] = "local-v1"
        else:
            for key in ("summary", "providers", "detail"):
                message[key] = f"{stt.reason}. Type or reconnect. · " + message[key]
    if type(stt).__name__ == "AppleSpeechSTTService" and not stt.ready:
        for key in ("summary", "providers", "detail"):
            message[key] = f"{stt.reason}. Type or reconnect. · " + message[key]
    return message
