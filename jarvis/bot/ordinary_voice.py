"""Source bindings for ordinary subscription voice sessions (WS-01)."""
from __future__ import annotations

from ipaddress import ip_address
from urllib.parse import urlsplit
from weakref import WeakValueDictionary

from pipecat.processors.aggregators.llm_response_universal import (
    LLMAssistantAggregator, LLMUserAggregator, UserTurnMessageAddedMessage,
)

from jarvis.privacy_policy import DataPolicy
from jarvis.private_words import (
    ASK_REPLY, DROPPED_REPLY, PrivateWords, TurnReview, gives_account, mask_for_policy, review_turn,
)
from jarvis.sensitive import detect_personal_account
from jarvis.voice_sources import UNKNOWN

HOST_PUBLIC = DataPolicy("approved_external", "host-authored-public-voice")
CONNECT = "[system] A listener just connected. Give a short greeting without using a name."
# Says only what is true: with cloud hearing on, the audio has already gone to
# the transcription service by the time there is text to check.
PRIVATE_REPLY = "That sounds like account or financial details, so I didn’t send it to the model."


def loopback_speech_url(url):
    try:
        endpoint = urlsplit(url)
        if endpoint.port == 0:
            return False
        return (endpoint.scheme in {"http", "https"} and endpoint.username is None
                and endpoint.password is None and ip_address(endpoint.hostname).is_loopback)
    except (ValueError, TypeError):
        return False


# Typed input, local decoding and spoken aggregation run on different tasks.
# SensitiveTurn is slotted and cleared between turns. Keep one bit on the
# session aggregator, which owns a strong reference to this exact holder.
# The weak index neither retains a session nor stores the user's words.
_sessions = WeakValueDictionary()


def public_utterance(text, holder):
    """The policy for one finished user turn, spoken or typed.

    Larry, 2026-12-22: "Right now only personal financial questions should be
    kept local. Meaning anything related to account numbers or the like". So a
    turn is ordinary unless it asks about his account details. This replaces
    the closed list of approved phrases that refused nearly every request.

    Passwords, logins and account-like numbers no longer refuse the turn
    (Larry, 2026-12-29, CX-50): `prepare_turn` masks them, so the question
    here is what is left once they are gone.
    """
    if type(text) is not str or not text.strip() or holder is None:
        return UNKNOWN
    session = _sessions.get(id(holder))
    words = _words(holder)
    private = detect_personal_account(
        mask_for_policy(text, words, pending=_pending(holder)),
        follow_up=session is not None and session.financial_follow_up)
    if session is not None:
        # A turn that only gives an account number goes, masked, but "how much
        # is in it?" after it is still a question about his money.
        session.financial_follow_up = private or gives_account(text, words)
    if getattr(holder, "account_info", False) or private:
        return UNKNOWN
    return HOST_PUBLIC


def _words(holder):
    words = getattr(holder, "private_words", None)
    return words if words is not None else PrivateWords()


def _pending(holder):
    return bool(getattr(holder, "credential_prompted", False)
                or getattr(holder, "credential_answer", False))


def prepare_turn(text, holder, *, answers=True):
    """(policy, review) for one finished turn: what may be sent, if anything.

    review.action "send" with an approved policy means send review.text.
    "ask" holds the turn for Larry's approval and "drop" discards it.
    """
    policy = public_utterance(text, holder)
    if policy.level != "approved_external":
        if answers:
            _words(holder).held = None
        return policy, TurnReview("refuse", "")
    held = answers and _words(holder).held is not None
    review = review_turn(text, _words(holder), pending=_pending(holder), answers=answers)
    if held and review.action == "send" and review.text != text and hasattr(holder, "arm"):
        # "Send as is" approves one request, not a transcript that later
        # memory jobs would read: keep this turn and its reply out of it.
        holder.arm("private_words", masked=True)
    if review.action == "send" and review.text != text:
        # A released turn brings back earlier words: they get the same check.
        policy = public_utterance(review.text, holder)
        if policy.level != "approved_external":
            return policy, TurnReview("refuse", "")
    return policy, review


def host_reply(review):
    return {"ask": ASK_REPLY, "drop": DROPPED_REPLY}.get(review.action, PRIVATE_REPLY)


class OrdinaryUserAggregator(LLMUserAggregator):
    def __init__(self, context, params, *, requests, holder, refuse, model_request=None):
        super().__init__(context, params=params)
        # Awaited with each finished turn; True means the host answered it
        # (a spoken model switch) and no model is to see it.
        self._model_request = model_request
        self._requests = requests
        self._holder = holder
        self.financial_follow_up = False
        _sessions[id(holder)] = self
        self._refuse = refuse

    async def push_aggregation(self):
        text = self.aggregation_string()
        owner = self._requests
        if not text:
            return await super().push_aggregation()
        policy, review = prepare_turn(text, self._holder)
        ordinary = review.action == "send"
        # Text that does not match its transcription source is still an
        # ordinary turn, but keeps the unknown label: only the Claude
        # subscription may carry it.
        if (owner.input_identity is None or owner.input_overflow
                or text != " ".join(owner.parts)):
            policy = UNKNOWN
        await self.reset()
        if ordinary and self._model_request is not None and await self._model_request(text):
            owner.parts.clear()
            owner.input_identity = None
            await owner.cancel(owner.current)
        elif ordinary:
            if review.text != text and policy is not UNKNOWN:
                # The request is matched to its input by exact text.
                owner.parts[:] = [review.text]
            message = {"role": self.role, "content": review.text}
            self.context.sources.bind(message, policy)
            self.context.add_message(message)
            await self.push_context_frame()
        else:
            owner.parts.clear()
            owner.input_identity = None
            await owner.cancel(owner.current)
            await self._refuse(host_reply(review))
        # Preserve the SDK turn-completion event in either case.
        await self._call_event_handler(
            "on_user_turn_message_added",
            UserTurnMessageAddedMessage(content=text, timestamp=self._user_turn_start_timestamp),
        )
        return text


class OrdinaryAggregators:
    """Pipecat's cascading pair with source-aware user insertion."""
    def __init__(self, context, *, user_params, requests, holder, refuse, model_request=None):
        self._user = OrdinaryUserAggregator(context, user_params, requests=requests, holder=holder,
                                            refuse=refuse, model_request=model_request)
        self._assistant = LLMAssistantAggregator(context)

    def user(self):
        return self._user

    def assistant(self):
        return self._assistant


    def __iter__(self):
        return iter((self._user, self._assistant))
