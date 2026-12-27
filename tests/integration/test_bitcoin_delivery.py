"""WS-27: the Bitcoin chart through the real spoken and typed entry points."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from pipecat.frames.frames import InterruptionFrame

from jarvis.bitcoin import delivery
from jarvis.bot import pipeline as bot
from jarvis.bot.ordinary_voice import PRIVATE_REPLY
from tests.integration import test_ordinary_voice_privacy as privacy
from tests.integration import test_bot_wiring as wiring
from tests.unit import test_bitcoin_delivery as unit

runtime, fakes, folder = wiring.runtime, wiring.fakes, unit.folder
ASK = "Show me the Bitcoin chart."


class Transport(wiring.FakeTransport):
    def __init__(self):
        super().__init__()
        self.handlers = {}

    def event_handler(self, name):
        def deco(fn):
            self.handlers[name] = fn
            return fn
        return deco

    def said(self, kind):
        """The app messages of one type, in the order they left."""
        data = [message.get("data", message) for message in self.sent]
        return [item for item in data if item.get("type") == kind]


@pytest.fixture
async def rig(runtime, fakes, monkeypatch, tmp_path, request):
    """The real pipeline, connected from ``peer``. Yields what a turn needs."""
    peer = getattr(request, "param", "127.0.0.1")
    monkeypatch.setenv("JARVIS_TOOL_MENU_DIR", str(tmp_path / "menus"))
    monkeypatch.setenv("JARVIS_LLM_ACCESS_MODE", "subscription_only")
    monkeypatch.setenv("JARVIS_VOICE_STREAMING_ENABLED", "0")
    monkeypatch.setattr(privacy.subscription_llm, "SubscriptionVoiceLLMService", privacy.Service)
    monkeypatch.setattr(privacy.subscription_llm, "record_execution_result", Mock())
    native = privacy.Native()
    monkeypatch.setattr(privacy.subscription_llm, "make_route_client", lambda _: native)

    async def checked(transport, message):
        await bot.send_app_message(transport, message)

    monkeypatch.setattr(bot, "send_app_message_checked", checked)
    holder = privacy.current_sensitive_turn.set(runtime.sensitive_turn)
    transport, pusher = Transport(), Mock(push=AsyncMock())

    async def push(frame):
        if isinstance(frame, InterruptionFrame):
            runtime.interruption_passed._waiting[frame.id].set_result(True)

    pusher.push.side_effect = push
    pipeline, service, pair, _ = bot.build_pipeline(transport, runtime, pusher, client_messages="CLIENT")
    service.push_frame = service.push_error = AsyncMock()

    async def to_model():
        frame = privacy.LLMContextFrame(pair.user().context)
        await runtime.foreground_requests.before_push(pair.user(), frame)
        await service.process_frame(frame, privacy.DOWN)

    pair.user().push_context_frame = to_model
    await transport.handlers["on_client_connected"](
        transport, SimpleNamespace(client=SimpleNamespace(host=peer)))
    try:
        yield SimpleNamespace(runtime=runtime, transport=transport, user=pair.user(), pair=pair,
                              pusher=pusher, native=native)
        await service.cleanup()
    finally:
        privacy.current_sensitive_turn.reset(holder)


async def turn(rig, way, text=ASK):
    if way == "spoken":
        await privacy.spoken(rig.runtime, rig.user, text)
        return ("synthetic-ts", "listener")
    assert await bot.start_typed_turn(rig.runtime, rig.pusher, rig.pair, text, "typed:one")
    return (None, "typed:one")


def spoken_line(rig):
    return rig.pusher.push.await_args.args[0].text


@pytest.mark.parametrize("way", ["spoken", "typed"])
async def test_the_host_answers_and_no_model_sees_anything(folder, rig, way):
    timestamp, user_id = await turn(rig, way)
    assert rig.native.requests == []
    assert "itcoin" not in repr(rig.user.context.get_messages())
    assert spoken_line(rig) == delivery.SHOWN
    assert rig.pusher.push.await_args.args[0].append_to_context is False
    [display] = rig.transport.said("display")
    card = display["display"]
    assert card["tool"] == "bitcoin_chart" and card["data_policy"] == "local_only"
    # The app opens a card only for the request it was told about, first.
    started, cancelled = rig.transport.said("console/turn")
    assert (started["state"], cancelled["state"]) == ("started", "cancelled")
    assert started["request_id"] == cancelled["request_id"] == card["origin_request_id"]
    assert started["input_user_id"] == user_id
    assert timestamp is None or started["input_timestamp"] == timestamp
    order = [m.get("data", m).get("type") for m in rig.transport.sent]
    assert order.index("console/turn") < order.index("display")
    assert rig.runtime.foreground_requests.current is None


@pytest.mark.parametrize("way", ["spoken", "typed"])
async def test_the_next_turn_still_reaches_the_model_as_its_own_request(folder, rig, way):
    await turn(rig, way)
    await turn(rig, way, "What's on my calendar tomorrow?")
    assert [args["messages"][-1]["content"] for _, args in rig.native.requests] == [
        "What's on my calendar tomorrow?"]
    states = [(m["sequence"], m["state"]) for m in rig.transport.said("console/turn")]
    assert states[:3] == [(1, "started"), (1, "cancelled"), (2, "started")]


@pytest.mark.parametrize("way", ["spoken", "typed"])
async def test_unset_leaves_the_request_with_the_model(rig, way):
    await turn(rig, way)
    assert rig.native.requests[-1][1]["messages"][-1]["content"] == ASK
    assert rig.transport.said("display") == []


@pytest.mark.parametrize("rig", ["203.0.113.9"], indirect=True)
async def test_another_device_gets_no_card(folder, rig):
    await turn(rig, "spoken")
    assert spoken_line(rig) == delivery.NOT_HERE
    assert rig.transport.said("display") == [] and rig.native.requests == []


async def test_after_a_disconnect_nothing_is_sent(folder, rig):
    await rig.transport.handlers["on_client_disconnected"](rig.transport, None)
    await turn(rig, "spoken")
    assert rig.transport.said("display") == []


@pytest.fixture
def no_brief(monkeypatch):
    monkeypatch.setenv("JARVIS_BRIEF_ENABLED", "false")


async def test_it_does_not_depend_on_the_mail_brief(folder, no_brief, rig):
    await turn(rig, "spoken")
    assert len(rig.transport.said("display")) == 1


async def test_an_account_question_is_still_kept_back(folder, rig):
    await turn(rig, "spoken", "What's my checking account balance?")
    assert spoken_line(rig) == PRIVATE_REPLY and rig.transport.said("display") == []
    # While an account turn is open, even this request is not answered.
    rig.runtime.sensitive_turn.account_info = True
    await turn(rig, "spoken")
    assert rig.transport.said("display") == []
