"""WS-01 / CX-50: mask private words, ask when unsure. Every value here is invented."""
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from jarvis.bot.ordinary_voice import ASK_REPLY, DROPPED_REPLY, PRIVATE_REPLY
from jarvis.bot.sensitive_turn import SensitiveTurn, current_sensitive_turn
from jarvis.private_words import PrivateWords, mask_message, mask_messages, review_turn
from tests.integration import test_ordinary_voice_privacy as voice

from tests.unit import test_subscription_voice as subscription

runtime = voice.runtime
setup = subscription.setup
fakes = voice.fakes
session = voice.session

# Wording collected in four rounds, each written before its misses were fixed.
SECRETS = [('the netflix password got changed to Marigold88', ['Marigold88']),
 ("for the router it's admin and then blueberry12", ['blueberry12']),
 ('Can you remember that my email password is tango-lima-99', ['tango-lima-99']),
 ('I log in with jsample77', ['jsample77']),
 ('sign in as jsample77 please', ['jsample77']),
 ('my bank username is jsample', ['jsample']),
 ('the new passcode will be 5582', ['5582']),
 ('password for the alarm panel, 5582', ['5582']),
 ('5582 opens the garage', ['5582']),
 ('the safe combination is 14 left 32 right 7', ['14 left', '32']),
 ('the wifi is Marigold88', ['Marigold88']),
 ('PIN 5582', ['5582']),
 ('my debit card pin number is five five eight two', ['five five eight two']),
 ("they sent me a code, it's 773201", ['773201']),
 ('the two factor code was 773 201', ['773']),
 ("my mother's maiden name is Samplewood", ['Samplewood']),
 ('checking account ending 0045 and the full number is 220045110045', ['220045110045']),
 ('acct 22-0045-110045', ['0045-110045']),
 ('two two zero zero four five one one zero zero four five is my checking', ['zero zero four five one']),
 ('wire it to 220045110045 at First Sample Bank', ['220045110045']),
 ('my card is 5555 5555 5555 4444 expiring 12/29 cvv 737', ['5555', '737']),
 ('the security code on the back is 737', ['737']),
 ('social security number three two one five four nine eight seven six', ['three two one']),
 ('my license is S123-4567-8901', ['4567']),
 ('put Marigold88 in the password field', ['Marigold88']),
 ('tell Erin the password, Marigold88', ['Marigold88']),
 ('the key phrase to unlock it is purple otter', ['purple otter']),
 ('my apple id password starts with Mari and ends with gold88', ['gold88']),
 ('secret: Marigold88', ['Marigold88']),
 ('api token abcd1234efgh5678', ['abcd1234efgh5678']),
 ('change my login from jsample77 to jsample78', ['jsample77', 'jsample78']),
 ("password hint: the dog's name, it's Biscuit", ['Biscuit']),
 ('the hulu account uses samplehulu5 for the password', ['samplehulu5']),
 ('to get into the laptop you type Otter!41', ['Otter!41']),
 ('my username over there is still sampleuser', ['sampleuser']),
 ('the streaming password is now Copper Kettle', ['Copper', 'Kettle']),
 ("it's copperkettle9, the password I mean", ['copperkettle9']),
 ('front door is 6614', ['6614']),
 ('the keypad takes 6614 then pound', ['6614']),
 ('voicemail pin six six one four', ['six six one four']),
 ('log into the bank with sampleuser and Otter!41', ['sampleuser', 'Otter!41']),
 ("my new pin's 6614", ['6614']),
 ('the login for the cabin is sampleuser, password Otter!41', ['sampleuser', 'Otter!41']),
 ('my checking number is 330178824', ['330178824']),
 ('send the rent from 330178824 to 550019283', ['330178824', '550019283']),
 ('three three zero one seven eight eight two four', ['three three zero one']),
 ('routing 021000021 account 330178824', ['021000021', '330178824']),
 ('my amex is 3782 822463 10005', ['822463']),
 ('card ending 0005 expires 11/28 code 1234', ['1234']),
 ('SSN 321 54 9876', ['9876']),
 ('last four of my social are 9876', ['9876']),
 ('my passport is X12345678', ['X12345678']),
 ('google authenticator says 118 204', ['118 204']),
 ('the code is 118204', ['118204']),
 ('they emailed the code 118204', ['118204']),
 ('my bitcoin seed words are otter kettle stone', ['otter', 'stone']),
 ('passphrase otter kettle stone', ['kettle']),
 ("my first pet was Biscuit, that's the security answer", ['Biscuit']),
 ('remember Otter!41 for the wifi', ['Otter!41']),
 ('username sampleuser', ['sampleuser']),
 ('the password begins with Otter and then the number 41', ['Otter']),
 ('my member number is 4417 for the gym', ['4417']),
 ('the hbo one is Falcon22', ['Falcon22']),
 ('I set the ipad code to 9031', ['9031']),
 ("Erin's login is erinsample and hers is Falcon22", ['erinsample', 'Falcon22']),
 ('my password was falcon until yesterday', ['falcon']),
 ("save this for later, falcon twenty two, it's for the bank site", ['falcon twenty two']),
 ('account seven seven one two zero four four one', ['seven seven one two']),
 ('the numbers on the check are 77120441', ['77120441']),
 ('my savings is 7712-0441-22', ['7712']),
 ('visa 4242 4242 4242 4242', ['4242']),
 ('the pin for my card is nine zero three one', ['nine zero three one']),
 ('nine zero three one is the pin', ['nine zero three one']),
 ('my wifi key is falconfalcon', ['falconfalcon']),
 ('enter falconfalcon when it asks for the password', ['falconfalcon']),
 ('my routing is oh two one oh oh oh oh two one', ['oh two one oh']),
 ('the password is capital F alcon twenty two', ['alcon']),
 ('my user id is 55120', ['55120']),
 ('recovery code A7K2-99QP', ['A7K2']),
 ('just type falcon at the login screen', ['falcon']),
 ('social is 321549876', ['321549876']),
 ('the alarm is nine zero three one', ['nine zero three one']),
 ('my gmail password is Walnut-River-3', ['Walnut-River-3']),
 ('the pin on my phone is 2286', ['2286']),
 ("here's my login, walnutuser", ['walnutuser']),
 ('password is walnut river three', ['walnut']),
 ("my account number's 90210334", ['90210334']),
 ('nine zero two one zero three three four is the account', ['nine zero two one']),
 ('use card 4000 0566 5566 5556 for it', ['5566']),
 ('Walnut-River-3 gets you into the wifi', ['Walnut-River-3']),
 ("my username's walnutuser and password's walnut3", ['walnutuser', 'walnut3']),
 ('the amazon password should be walnut3 now', ['walnut3']),
 ('I changed it from walnut3 to walnut4', ['walnut3', 'walnut4']),
 ('the garage code is two two eight six', ['two two eight six']),
 ('bank login walnutuser', ['walnutuser']),
 ('tell the plumber the lockbox is 2286', ['2286']),
 ('the answer to the security question is Tulsa', ['Tulsa']),
 ("my old password, walnut3, doesn't work", ['walnut3']),
 ('for paypal I use walnut river', ['walnut river']),
 ('the number on file is 90210334', ['90210334']),
 ('their code was 228 614', ['228']),
 ("my apple password is my dog's name, Biscuit", ['Biscuit'])]

ORDINARY = ['call me at (404) 555-1234',
 "text 4045551234 that I'm late",
 "what's 1234567 times 8",
 'add 5000000 to 2500000',
 'track package 1Z999AA10123456784',
 'tracking 9400110200881234567890',
 'my order is 11298374',
 'order 112-9837465-1122334',
 'the invoice number is 20450017',
 'look up case 20450017',
 'flight 1289 on the 14th',
 'meeting id 834 5567 1200',
 'dial into 834 5567 1200 passcode 220145',
 'set a timer for 45 minutes',
 'remind me at 7 30 on January 5',
 'what happened on 12-29-2026',
 'my birthday is 03/14/1975',
 'the year 1998 or 1999',
 'zip code 30009',
 'the address is 12450 Sample Road',
 'population of 10500000',
 'the file is 4096000 bytes',
 'run 20261229 again',
 'epoch 1767042000',
 'ISBN 9780306406157',
 'upc 036000291452',
 'model number 77120045',
 'serial number 77120045',
 'flight confirmation 7712004',
 'call 1 800 555 0199',
 'eight hundred five five five zero one nine nine',
 'five five five one two three four',
 'score was 21 14 21 17',
 'temperatures 71 73 75 70',
 'PR 611 and 612 and 615',
 'deploy f2df1002',
 'version 2.1.291',
 'port 7861',
 'coordinates 34.0754 -84.2941',
 'ticket 55512345',
 'the odometer reads 1204500',
 'invoice 20450017 for 1250 dollars',
 'the number of stars is 200000000',
 'meter reading 0045120',
 'part 00451207',
 'how do I choose a good password',
 'reset the login page test',
 'my password manager is slow',
 'open the login page',
 'the password reset email never came',
 "what's a security code",
 'update my username on the test site',
 'is my password strong enough',
 'who has the door code',
 'rename the login test to login2',
 "what's the weather in 30005",
 'schedule lunch at 12 15',
 'my appointment is 1 15 2027',
 "text Erin that I'll be there at 6",
 'call the plumber at 7705551234',
 'phone 678 555 0142',
 'the tracking number is 794612345678',
 'order 33018872 shipped',
 'check on ticket 4471902',
 'read me invoice 330178',
 'what is 15 percent of 84000',
 'convert 12000000 yen to dollars',
 'the hurricane had 145 mile per hour winds',
 'the game was 27 to 24',
 'page 212 of the manual',
 'the build number is 10492233',
 'commit 4588686',
 'the serial number is 5510082736',
 'SKU 88120045',
 'the parcel id is 0612004511',
 'the case number is 2026114502',
 'reservation 88420017',
 'there are 7800000000 people',
 'distance is 384400000 meters',
 'the timer said 00 45 30',
 'model T14 gen 5',
 'my order number is 77-120045-1',
 'dial 911',
 'extension 4417',
 'years 1941 to 1945',
 'the wifi is down again',
 'is the router working',
 'the login page is slow',
 'update the password rules doc',
 'the wifi password page needs a redesign',
 'add a pin to the map',
 'pin the weather card',
 'the combination of rain and wind',
 'open the garage door app',
 'what does two factor mean',
 'the access code format in the spec',
 'the secret to good bread is time',
 'my passport is expired',
 'did they text me',
 "who is my mother's cousin",
 'is there a code review today',
 'send the code to GitHub',
 'my license renewal is in March',
 'he unlocked the door at 9',
 'the token budget is 128000',
 'move lunch to 1 30',
 'the meeting code of conduct doc',
 'my flight lands at 6 45 at gate 22',
 'gate 22 is open',
 'email erin@example.org the notes',
 'is 2027 a leap year',
 'order 5 boxes of size 12',
 'case 20260114',
 'error code 404',
 'area code 770',
 "what's 123456789 divided by 3",
 'the score is 3 to 2',
 'read chapter 14',
 'C# 12 features',
 'remind me about invoice number 0099123',
 'the package number 0099123 arrived',
 "tell Bob I'll be there at 10:30!",
 'v2.0!',
 "it's 72 degrees",
 "chess at 7pm @ Bob's"]

#: Ordinary numbers that still look like an account number, or raise a question.
KNOWN_FALSE_ALARMS = {
    "dial into 834 5567 1200 passcode 220145",
    "eight hundred five five five zero one nine nine",
    "five five five one two three four",
    "the odometer reads 1204500",
    "meter reading 0045120",
    "rename the login test to login2",
    "what's 123456789 divided by 3",
}


@pytest.mark.parametrize("text,secrets", SECRETS)
def test_private_wording_is_masked_or_asked_about(text, secrets):
    review = review_turn(text, PrivateWords())
    leaked = review.action == "send" and any(secret in review.text for secret in secrets)
    assert not leaked


#: Still sent: nothing says a secret is meant, and holding every such sentence
#: would hold ordinary ones ("for coffee I use oat milk").
AMBIGUOUS = ["for the gym I use otter kettle", "the new one is copperkettle", "it's otter then forty one"]


@pytest.mark.parametrize("text", AMBIGUOUS)
def test_the_limit_is_recorded(text):
    assert review_turn(text, PrivateWords()).text == text


@pytest.mark.parametrize("text", [
    "the gym one is copper7", "I changed it to otter41", "for spotify I use otter kettle",
    "my wifi password is my cat's name, Pepper", "the garage is six six one four", "email login otteruser",
    "remember this, kettle forty one, for the netflix account",
    # The price: harmless names that end in a number are asked about too.
    "the first one is version2", "the last one was iphone15",
])
def test_wording_like_the_first_misses_is_asked_about(text):
    assert review_turn(text, PrivateWords()).action == "ask"


@pytest.mark.parametrize("text", [
    "the alarm is set for seven thirty", "the gate is one of three", "changed it to Tuesday",
    "I changed it from blue to green", "for coffee I use oat milk", "for email I use the web app",
    "the bank login page is down", "fix the bank login redesign", "my password is the same",
    "buy apples, maybe twenty, for the site visit", "call Erin, then thirty minutes later, open the app",
])
def test_similar_harmless_wording_goes(text):
    assert review_turn(text, PrivateWords()).text == text


def test_masking_a_changed_password_hides_the_old_one_too():
    store = PrivateWords()
    review_turn("I changed it from walnut3 to walnut4", store)
    out = review_turn("mask it", store).text
    assert "walnut3" not in out and "walnut4" not in out


MONEY_QUESTIONS = [
    "What's my savings account 220045110045 balance?", "How much is in my checking account 220045110045?",
    "Show my bank account 220045110045 transactions", "Did my paycheck hit account 220045110045?",
    "what's the balance of account 220045110045", "transfer $500 from my account 220045110045",
    "my credit card number 4111 1111 1111 1111 payments due", "Is 000123456789 my account number?",
    "pay account 220045110045 now",
    # Second round: no word list was written for these.
    "move 200 dollars out of account 330078120099", "am I overdrawn on account 330078120099",
    "list the last five charges on card 4242 4242 4242 4242", "close my account 330078120099",
    "did the refund land in my account 330078120099", "is account 330078120099 frozen",
    "is there enough in my account 330078120099 for rent", "freeze card 5555 5555 5555 4444",
    "who else is on my account 330078120099", "any fees on 330078120099, my checking account",
    "my account number is 330078120099, how much is in it?",
    "remind me to check the balance on account 330078120099",
]


def allowed(text, holder):
    from jarvis.bot.ordinary_voice import prepare_turn
    return prepare_turn(text, holder)[1].action


@pytest.mark.parametrize("text", MONEY_QUESTIONS)
def test_a_money_question_is_refused_with_its_number_too(text):
    """The number used to refuse these; hiding it must not let the question out."""
    assert allowed(text, SensitiveTurn()) == "refuse"


@pytest.mark.parametrize("text", [
    "My account number is 000123456789.", "My account number is 000123456789, remind me to call the bank",
    "remind me to call the bank about account 330078120099", "my card is 5555 5555 5555 4444, book the hotel",
])
def test_giving_a_number_is_masked_not_refused(text):
    assert allowed(text, SensitiveTurn()) == "send"


@pytest.mark.parametrize("text", [
    "my wifi password is Falcon22, how much is a gift card",
    "my order number is 220045110045, how much is a sim card",
])
def test_a_price_question_beside_a_password_or_order_number_goes(text):
    assert allowed(text, SensitiveTurn()) == "send"


@pytest.mark.parametrize("text", ORDINARY)
def test_ordinary_text_goes_unchanged(text):
    review = review_turn(text, PrivateWords())
    assert (review.action == "send" and review.text == text) is (text not in KNOWN_FALSE_ALARMS)


@pytest.mark.parametrize("text", ["4471902286", "use 4471902286", "the number is 4471902286",
                                  "four four seven one nine zero two two eight six"])
def test_a_bare_account_like_number_is_masked(text):
    assert review_turn(text, PrivateWords()).text.endswith("[account detail kept on this Mac]")


@pytest.mark.parametrize("text", [
    "Track order number 4471902286", "4471902286 is my order number", "4471902286, that's a tracking number",
    "4471902286 is not an account number", "the order number is four four seven one nine zero two two eight six",
])
def test_larrys_own_label_releases_that_number(text):
    assert review_turn(text, PrivateWords()).text == text


def test_the_label_covers_one_number_only():
    text = review_turn("order 4471902286 and also 99887766", PrivateWords()).text
    assert "4471902286" in text and "99887766" not in text


def test_a_card_number_is_asked_about_even_with_a_label():
    store = PrivateWords()
    assert review_turn("order number 4111 1111 1111 1111", store).action == "ask"
    assert review_turn("send as is", store).text == "order number 4111 1111 1111 1111"


@pytest.mark.parametrize("label", ["pin", "login", "member", "bank account", "password"])
def test_a_private_label_is_not_an_exception(label):
    review = review_turn(f"my {label} number is 44719022", PrivateWords())
    assert review.action == "ask" or "44719022" not in review.text


def test_a_label_inside_other_peoples_text_does_not_count():
    assert "4471902286" not in mask_message("tool", "Email: your order number is 4471902286")
    assert "4471902286" not in mask_message("user", "order number 4471902286")


def test_a_released_number_stays_released_for_specialists():
    store = PrivateWords()
    review_turn("Track order number 4471902286", store)
    assert "4471902286" in mask_message("user", "Find order 4471902286.", store=store)


@pytest.mark.parametrize("again", ["ok now use hunter2 for the router too", "is Hunter2 any good?"])
def test_a_later_repeat_is_masked(again):
    store = PrivateWords()
    review_turn("my password is hunter2", store)
    assert "hunter2" not in review_turn(again, store).text.lower()
    assert "hunter2" not in mask_message("assistant", "I used hunter2.", store=store)


def test_a_repeated_code_is_masked_however_it_is_said():
    store = PrivateWords()
    review_turn("my pin is 4729", store)
    assert "[secret" in review_turn("try four seven two nine again", store).text


def test_tool_results_lose_private_fields_and_keep_ids():
    out = mask_message("tool", '{"username":"sampleuser","password":"Sample-Pass-9",'
                               '"event_id":"12345678901","account_id":"98765432101"}')
    assert "sampleuser" not in out and "Sample-Pass-9" not in out and "98765432101" not in out
    assert "12345678901" in out
    assert "bluefish" not in mask_message("tool", "Note: the wifi password is bluefish")


def test_source_files_are_not_rewritten():
    source = 'password: str = "Sample-Pass-9"  # 4471902286'
    assert mask_message("tool", source, tool="selfedit_read") == source


@pytest.mark.parametrize("answer,action", [
    ("send as is", "send"), ("Send it.", "send"), ("mask it", "send"), ("don't send", "drop"), ("cancel", "drop"),
])
def test_answers_to_a_held_turn(answer, action):
    store = PrivateWords()
    assert review_turn("put Marigold88 in the password field", store).action == "ask"
    review = review_turn(answer, store)
    assert review.action == action and store.held is None
    assert ("Marigold88" in review.text) is answer.lower().startswith("send")


@pytest.mark.parametrize("other", ["yes", "what's the weather?"])
def test_anything_else_does_not_send_the_held_turn(other):
    store = PrivateWords()
    review_turn("put Marigold88 in the password field", store)
    assert review_turn(other, store).text == other
    assert review_turn("send it", store).text == "send it", "the held turn is gone"


@pytest.mark.parametrize("text", ['"a":' * 40_000, "1 2 3 " * 30_000, "one two " * 30_000, "a1" * 100_000])
def test_long_text_stays_fast(text):
    import time
    start = time.perf_counter()
    mask_message("tool", text, store=PrivateWords())
    assert time.perf_counter() - start < 10


def test_kill_switch(monkeypatch):
    monkeypatch.setenv("JARVIS_SENSITIVE_GUARD_ENABLED", "false")
    assert review_turn("my password is hunter2", PrivateWords()).text == "my password is hunter2"


def test_direct_calls_are_masked_and_the_callers_list_is_kept():
    holder = current_sensitive_turn.set(SensitiveTurn())
    try:
        messages = [{"role": "user", "content": "my password is hunter2"}]
        assert "hunter2" not in repr(mask_messages(messages))
        assert messages[0]["content"] == "my password is hunter2"
    finally:
        current_sensitive_turn.reset(holder)


async def test_every_routed_call_is_masked(monkeypatch):
    """Specialists, planning, the council and the Edit tab all end in execute_chat."""
    from jarvis import model_execution as execution
    from jarvis.privacy_policy import DataPolicy

    policy = DataPolicy("approved_external", "synthetic")
    request = execution.ModelExecutionRequest(
        workload="w", task_id="t", parent_request_id="p", instructions="",
        context=("Log in with password hunter2x: password is hunter2x",
                 execution.ModelContextMessage("user", "wire it to 220045110045", policy)))
    monkeypatch.setattr(execution, "_limited_output_request", lambda value, _: value)
    seen = []

    def stop(value, _):
        seen.append(value)
        raise RuntimeError("stop before any client")

    monkeypatch.setattr(execution, "_validated_inputs", stop)
    monkeypatch.setattr("jarvis.provider_access.require_route_access", Mock())
    resolved = SimpleNamespace(
        route=SimpleNamespace(name="subscription", upstream_provider=None), provider="p", base_url=None,
        model="m", identity="i", limits=SimpleNamespace(max_output_tokens_per_call=None))
    with pytest.raises(RuntimeError, match="stop before"):
        await execution.execute_chat(request, resolved)
    assert "hunter2x" not in repr(seen) and "220045110045" not in repr(seen)


@pytest.mark.parametrize("typed", [True, False], ids=["typed", "spoken"])
async def test_mask_ask_and_approve_through_the_voice_pipeline(session, monkeypatch, typed):
    from pipecat.frames.frames import InterruptionFrame
    from jarvis.bot import pipeline

    runtime, service, pair, pusher, native = session
    runtime.alive = True
    persist = Mock()
    monkeypatch.setattr(pipeline, "_persist", persist)

    async def confirm(frame):
        if isinstance(frame, InterruptionFrame):
            runtime.interruption_passed._waiting[frame.id].set_result(True)

    pusher.push = AsyncMock(side_effect=confirm)
    count = iter(range(100))

    async def say(text):
        if typed:
            await pipeline.start_typed_turn(runtime, pusher, pair, text, f"typed:{next(count)}")
        else:
            await voice.spoken(runtime, pair.user(), text)

    def last():
        return native.requests[-1][1]["messages"][-1]["content"]

    try:
        await say("My wifi password is bluefish42, remind me to change it.")
        assert "bluefish42" not in last() and "remind me to change it" in last()
        await say("Is bluefish42 too short?")
        assert last() == "Is [secret kept on this Mac] too short?"
        await say("Track order number 4471902286")
        assert last() == "Track order number 4471902286"

        sent = len(native.requests)
        await say("Put Marigold88 in the password field")
        assert len(native.requests) == sent
        assert pusher.push.await_args.args[0].text == ASK_REPLY
        assert "Marigold88" not in repr(pair.user().context.get_messages())
        await say("don't send")
        assert len(native.requests) == sent and pusher.push.await_args.args[0].text == DROPPED_REPLY

        await say("Put Marigold88 in the password field")
        await say("send as is")
        assert last() == "Put Marigold88 in the password field"

        await say("What's my checking account balance?")
        assert pusher.push.await_args.args[0].text == PRIVATE_REPLY
        assert "bluefish42" not in repr(native.requests) + repr(persist.call_args_list)
    finally:
        await service.cleanup()


@pytest.mark.parametrize("typed", [True, False], ids=["typed", "spoken"])
async def test_a_masked_number_has_no_other_way_out(session, monkeypatch, typed, capsys, caplog):
    """Earlier turns, tool data, the request record, transcripts and logs."""
    from pipecat.frames.frames import InterruptionFrame
    from jarvis.bot import pipeline
    from jarvis.bot.sensitive_turn import is_sensitive

    runtime, service, pair, pusher, native = session
    runtime.alive = True
    persist = Mock()
    monkeypatch.setattr(pipeline, "_persist", persist)
    caplog.set_level("DEBUG")

    async def confirm(frame):
        if isinstance(frame, InterruptionFrame):
            runtime.interruption_passed._waiting[frame.id].set_result(True)

    pusher.push = AsyncMock(side_effect=confirm)
    count = iter(range(100))

    async def say(text):
        if typed:
            await pipeline.start_typed_turn(runtime, pusher, pair, text, f"typed:{next(count)}")
        else:
            await voice.spoken(runtime, pair.user(), text)

    context = pair.user().context
    try:
        await say("My account number is 220045110045, remind me to call the bank")
        request = runtime.foreground_requests.current
        assert request is not None, "a masked turn still gets its own request"
        context.add_message({"role": "tool", "tool_call_id": "t1", "content": "Call bank about 220045110045"})
        context.add_message({"role": "tool", "tool_call_id": "t2",
                             "content": {"memo": "acct 220045110045", "password": "Sample-Pass-9"}})
        service._withhold_account_details(context)
        assert "220045110045" not in repr(context.get_messages())
        assert "Sample-Pass-9" not in repr(context.get_messages())
        # These two stand-ins have no matching call, which the voice route refuses.
        context.set_messages([m for m in context.get_messages() if m.get("role") != "tool"])
        assert "220045110045" not in repr(native.requests)
        sent = len(native.requests)
        await say("How much is in it?")
        assert len(native.requests) == sent and pusher.push.await_args.args[0].text == PRIVATE_REPLY
        assert "220045110045" not in repr(persist.call_args_list) + capsys.readouterr().out + caplog.text

        await say("Put Marigold88 in the password field")
        runtime.sensitive_turn.clear()
        await say("send as is")
        assert "Marigold88" in native.requests[-1][1]["messages"][-1]["content"]
        assert runtime.foreground_requests.current is not request
        assert is_sensitive() or typed, "the reply stays out of the transcript"
        assert "Marigold88" not in repr(persist.call_args_list)
    finally:
        await service.cleanup()


async def test_a_password_learned_from_a_tool_does_not_break_the_turn(setup):
    """The second tool result names a word the first message already held."""
    import copy
    native = subscription.Native(tool=True)
    service = setup(native)
    ctx = subscription.context()
    ctx.get_messages()[-1]["content"] = "What is copperkettle?"
    token = current_sensitive_turn.set(SensitiveTurn())
    try:
        await service._process_context(ctx)
        assistant = copy.deepcopy(service._pending_assistant)
        for call in assistant["tool_calls"]:
            call.pop("mortimer_parent_id"), call.pop("mortimer_task_id")
        ctx.add_message(assistant)
        ctx.add_message({"role": "tool", "tool_call_id": "fixture-call",
                         "content": "the wifi password is copperkettle"})
        await service._process_context(ctx)
        assert len(native.requests) == 2
        assert "copperkettle" not in native.requests[1][1]["messages"][-1]["content"]
    finally:
        current_sensitive_turn.reset(token)


@pytest.mark.parametrize("said", ["close my account 330078120099", "am I overdrawn on account 330078120099"])
async def test_the_model_call_withholds_an_account_request_whole(setup, said):
    """The second check, just before the call, for a turn that skipped the first."""
    native = subscription.Native()
    service = setup(native)
    ctx = subscription.context()
    ctx.get_messages()[-1]["content"] = said
    token = current_sensitive_turn.set(SensitiveTurn())
    try:
        await service._process_context(ctx)
        assert said.split()[0] + " " + said.split()[1] not in repr(native.requests[0][1]["messages"])
        assert "330078120099" not in repr(native.requests)
    finally:
        current_sensitive_turn.reset(token)
