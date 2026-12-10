"""Source bindings for ordinary subscription voice sessions (WS-01)."""
from __future__ import annotations

import re
from ipaddress import ip_address
from urllib.parse import urlsplit

from pipecat.processors.aggregators.llm_response_universal import (
    LLMAssistantAggregator, LLMUserAggregator, UserTurnMessageAddedMessage,
)

from jarvis.privacy_policy import DataPolicy
from jarvis.voice_sources import UNKNOWN

HOST_PUBLIC = DataPolicy("approved_external", "host-authored-public-voice")
CONNECT = "[system] A listener just connected. Give a short greeting without using a name."
PRIVATE_REPLY = "I can’t process that privately on this Mac yet."
# Closed grammars with no free-text slot. Authentication of a speaker or a
# successful sensitive-data scan alone never approves an utterance for egress.
_GREETING = re.compile(
    r"(?:hi|hello|hey|good (?:morning|afternoon|evening))(?:,? mortimer)?[.!?]?",
    re.IGNORECASE | re.ASCII,
)
_NUMBER = r"(?:[0-9]{1,3}|zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
_ARITHMETIC = re.compile(
    rf"(?:what is|what's) {_NUMBER} (?:plus|minus|times|divided by) {_NUMBER}[?!.]?",
    re.IGNORECASE | re.ASCII,
)


def loopback_speech_url(url):
    try:
        endpoint = urlsplit(url)
        if endpoint.port == 0:
            return False
        return (endpoint.scheme in {"http", "https"} and endpoint.username is None
                and endpoint.password is None and ip_address(endpoint.hostname).is_loopback)
    except (ValueError, TypeError):
        return False


# Project-owned names and bounded public intents; never forward a private
# place, file path, search string, or trailing instruction as a match.
_PUBLIC_PROJECT = re.compile(
    r"(?:show|open|read) (?:the |mortimer's )?(?:project )?roadmap(?: status)?[.?!]?"
    r"|(?:what is|explain) (?:photosynthesis|gravity|a solar eclipse|the water cycle)[.?!]?",
    re.ASCII | re.IGNORECASE,
)


def public_utterance(text, holder):
    if (type(text) is not str or holder is None or holder.is_armed()
            or holder.credential_prompted or len(text) > 80):
        return UNKNOWN
    if _GREETING.fullmatch(text) or _ARITHMETIC.fullmatch(text) or _PUBLIC_PROJECT.fullmatch(text):
        return HOST_PUBLIC
    return UNKNOWN


class OrdinaryUserAggregator(LLMUserAggregator):
    def __init__(self, context, params, *, requests, holder, refuse):
        super().__init__(context, params=params)
        self._requests = requests
        self._holder = holder
        self._refuse = refuse

    async def push_aggregation(self):
        text = self.aggregation_string()
        owner = self._requests
        policy = UNKNOWN
        if not text:
            return await super().push_aggregation()
        if owner.input_identity is not None and not owner.input_overflow and text == " ".join(owner.parts):
            policy = public_utterance(text, self._holder)
        await self.reset()
        if policy.level == "approved_external":
            message = {"role": self.role, "content": text}
            self.context.sources.bind(message, policy)
            self.context.add_message(message)
            await self.push_context_frame()
        else:
            owner.parts.clear()
            owner.input_identity = None
            await owner.cancel(owner.current)
            await self._refuse()
        # Preserve the SDK turn-completion event in either case.
        await self._call_event_handler(
            "on_user_turn_message_added",
            UserTurnMessageAddedMessage(content=text, timestamp=self._user_turn_start_timestamp),
        )
        return text


class OrdinaryAggregators:
    """Pipecat's cascading pair with source-aware user insertion."""
    def __init__(self, context, *, user_params, requests, holder, refuse):
        self._user = OrdinaryUserAggregator(context, user_params, requests=requests, holder=holder, refuse=refuse)
        self._assistant = LLMAssistantAggregator(context)

    def user(self):
        return self._user

    def assistant(self):
        return self._assistant


    def __iter__(self):
        return iter((self._user, self._assistant))
