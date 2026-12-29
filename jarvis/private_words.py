"""Mask private words on this Mac before a model request (WS-01, CX-50).

Larry, 2026-12-29: "let's roll with the masking, with my approval when unsure",
"included anything that looks like an account number as well", and "if I
specifically identify a number as something other than an account number then
it would ok to send".

Three answers for one user turn (`review_turn`):

* clear match  -> the value is replaced and the rest of the turn goes;
* unsure       -> the turn is held until Larry says to send it;
* neither      -> the turn goes unchanged.

`mask_message` is the second line: it runs on every message of an outgoing
model request, where nobody can be asked, so an unsure value is masked there.

Only patterns decide. Nothing here logs, stores on disk or transmits. The
values a session has masked or released are kept in memory, in the session's
own `PrivateWords`, and go away with it. `unsure_spans` is the one place where
a later on-device judge could be added; it must never overrule a clear match.

Stdlib only, like jarvis/sensitive.py, whose kill switch
(JARVIS_SENSITIVE_GUARD_ENABLED) also turns this off.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from jarvis.sensitive import (
    ACCOUNT_DETAIL_PLACEHOLDER, SPOKEN_CREDENTIAL_PLACEHOLDER, _CREDENTIAL_RES, _SSN_RE,
    _luhn_ok, detect_financial, detect_personal_account, find_spoken_credential_spans,
    guard_enabled, spoken_guard_enabled,
)

SECRET, ACCOUNT, NUMBER = "secret", "account", "number"
_PLACEHOLDERS = {SECRET: SPOKEN_CREDENTIAL_PLACEHOLDER, ACCOUNT: ACCOUNT_DETAIL_PLACEHOLDER,
                 NUMBER: ACCOUNT_DETAIL_PLACEHOLDER}
#: A digit run this long looks like an account number with nothing beside it.
#: 7 is above zip codes, PIN codes and years; bank account numbers run 6-17.
BARE_MIN_DIGITS = 7
BARE_MAX_DIGITS = 19
#: Unsure values are masked only in messages this short. Longer ones are
#: documents, where "token" beside a model name is ordinary text.
UNSURE_MAX_CHARS = 2_000
_STORE_LIMIT = 400


class PrivateWords:
    """One session's masked and released values. Memory only."""

    __slots__ = ("masked", "released", "held")

    def __init__(self) -> None:
        self.masked: dict[str, str] = {}   # normalized value -> kind
        self.released: set[str] = set()
        self.held: str | None = None       # a turn waiting for Larry's answer

    def remember(self, value: str, kind: str) -> None:
        key = _key(value)
        if len(key) < 4 or key in self.released:
            return
        if self.masked.get(key, NUMBER) == NUMBER:
            self.masked[key] = kind
        while len(self.masked) > _STORE_LIMIT:
            self.masked.pop(next(iter(self.masked)))

    def release(self, value: str) -> None:
        key = _key(value)
        self.masked.pop(key, None)
        self.released.add(key)


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    kind: str


@dataclass(frozen=True)
class TurnReview:
    """action: send (use `text`), ask (hold it) or drop (Larry said no)."""

    action: str
    text: str
    masked: bool = False


# --------------------------------------------------------------------------
# Numbers
# --------------------------------------------------------------------------

_DIGIT_WORDS = {w: str(i) for i, w in enumerate(
    "zero one two three four five six seven eight nine".split())} | {"oh": "0", "o": "0"}
_TEENS = {w: str(i + 10) for i, w in enumerate(
    "ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: str(i + 2) for i, w in enumerate(
    "twenty thirty forty fifty sixty seventy eighty ninety".split())}
_SPOKEN_WORD = "|".join([*(w for w in _DIGIT_WORDS if w != "o"), *_TEENS, *_TENS, "double", "triple"])
_SPOKEN_RUN = re.compile(
    rf"(?i)\b(?:{_SPOKEN_WORD}|\d+)(?:[\s,-]+(?:{_SPOKEN_WORD}|o|\d+)\b)+")
_DIGIT_RUN = re.compile(r"(?<![\w.,$€£/#-])(?<!\d:)\d+(?:[ -]\d+)*(?![\w/])(?![.,:]\d)")
_URL = re.compile(r"(?i)\b(?:https?://|www\.)\S+")

_DATE = re.compile(r"(?:(?:19|20)\d\d-\d\d?-\d\d?|\d\d?-\d\d?-(?:19|20)?\d\d"
                   r"|(?:19|20)\d\d(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))$")
_PHONE = re.compile(r"(?:1[ -])?\d{3}[ -]\d{3}[ -]\d{4}$|\d{3}-\d{4}$")
_ZIP4 = re.compile(r"\d{5}-\d{4}$")
_UNIT = re.compile(
    r"(?i)\s*(?:%|(?:tokens?|people|users?|rows?|records?|items?|views?|bytes|kb|mb|gb|lines?|"
    r"characters?|chars|dollars?|bucks|ms|milliseconds?|seconds?|minutes?|hours?|days?|years?|"
    r"miles?|feet|steps?|files?|times|calls?|requests?)\b)")

#: Naming a number as one of these is not an exception (Larry agreed, 12-29).
_PRIVATE_LABEL = re.compile(
    r"(?i)^(?:accounts?|acct|bank|banking|routing|aba|iban|swift|card|cards|debit|credit|visa|"
    r"mastercard|amex|checking|savings|brokerage|loan|mortgage|member|membership|customer|"
    r"policy|pin|pins|login|log-?in|password|passcode|passphrase|username|user|access|security|"
    r"verification|social|ssn|tax|license|licence|passport|credential|credentials|secret|"
    r"recovery|backup|unlock|entry|door|gate|alarm|safe)(?:['’]s)?$")
_NOT_A_LABEL = frozenset("""the a an my our your his her their this that these those it its whole
full long short following right correct wrong new old same other another first second last next
is was are and or but with for to of on in at by from use called some any what which number
numbers digits code id real actual private secret own one see enter type dial""".split())
#: Nouns that name a number without the word "number" beside them.
_PLAIN_LABEL = re.compile(
    r"(?i)^(?:order|phone|cell|mobile|telephone|fax|call|text|tracking|track|ticket|case|invoice|"
    r"build|pr|issue|commit|version|line|page|port|flight|confirmation|reference|part|serial|"
    r"model|zip|zipcode|extension|ext|receipt|reservation|booking|isbn|sku|upc|barcode|job|run|"
    r"claim|request|permit|vin|population|timestamp|epoch|size|count|total|timeout)$")
_LABEL_BEFORE = re.compile(
    r"((?:[A-Za-z][\w'’-]*\s+){0,3}[A-Za-z][\w'’-]*)\s*"
    r"(?:(?:is|was|as|to|of)\b|['’]s\b|[:=#]|\s)*\s*$")
_LABEL_AFTER = re.compile(
    r"(?i)^[\s,.;—–-]*(?:(?:and|which)\s+)?(?:(?:that|this|it)\s*(?:['’]s|\s+is|\s+was)|is|was|as)\s+"
    r"(?:(?:the|a|an|my|our|your|just|only)\s+)*((?:[A-Za-z][\w'’-]*\s*){1,4})")
_NOT_ACCOUNT = re.compile(
    r"(?i)\b(?:not|isn['’]?t|wasn['’]?t)\s+(?:an?|my|the|our)?\s*(?:bank\s+)?account(?:\s+number)?\b")
_CODE_LABELS = frozenset(("zip", "area", "postal", "country", "error", "status", "exit", "product", "bar", "qr"))
_KIND_WORDS = frozenset(("number", "numbers", "no", "num", "id", "code"))


def _spoken_digits(text: str) -> str:
    out: list[str] = []
    repeat = 1
    tens = ""
    for word in re.findall(r"[A-Za-z]+|\d+", text.lower()):
        if word in ("double", "triple"):
            repeat = 2 if word == "double" else 3
            continue
        if word in _TENS:
            if tens:
                out.append(tens + "0")
            tens = _TENS[word]
            continue
        value = _DIGIT_WORDS.get(word) or _TEENS.get(word) or (word if word.isdigit() else "")
        if tens:
            # "forty two" is 42; "forty eleven" is 40 then 11.
            if len(value) == 1 and value != "0":
                value = tens + value
            else:
                out.append(tens + "0")
            tens = ""
        out.append(value * repeat)
        repeat = 1
    if tens:
        out.append(tens + "0")
    return "".join(out)


def _key(value: str) -> str:
    """One key for a value however it is written: 4-7-2-9, 4729, four seven two nine."""
    value = value.strip().strip(".,;:!?\"'“”‘’").casefold()
    if re.fullmatch(r"[\d\s-]+", value):
        return re.sub(r"\D", "", value)
    if re.fullmatch(rf"(?i)(?:(?:{_SPOKEN_WORD}|o|\d+)[\s,-]*)+", value):
        return _spoken_digits(value)
    return " ".join(value.split())


def _numbers(text: str) -> list[tuple[int, int, str, bool]]:
    """(start, end, digits, looks like an account number) for each number."""
    urls = [m.span() for m in _URL.finditer(text)]
    found = []
    for m in _DIGIT_RUN.finditer(text):
        if any(a <= m.start() < b for a, b in urls):
            continue
        raw = m.group(0)
        groups = re.split(r"[ -]", raw)
        digits = "".join(groups)
        ordinary = bool(_DATE.match(raw) or _PHONE.match(raw) or _ZIP4.match(raw)
                        or _UNIT.match(text, m.end()))
        if len(groups) > 1 and not ordinary:
            sizes = {len(g) for g in groups}
            years = all(re.fullmatch(r"(?:19|20)\d\d", g) for g in groups)
            # Separate small numbers ("10 20 30 40") are a list, not one number.
            ordinary = years or not (" " not in raw or sizes == {1} or min(sizes) >= 3 or (min(sizes) == 1 and len(groups) > 5))
        # 5000000 is a quantity; account numbers do not end in five zeros.
        ordinary = ordinary or bool(re.fullmatch(r"[1-9]\d{0,3}0{5,}", raw))
        found.append((m.start(), m.end(), digits, not ordinary
                      and BARE_MIN_DIGITS <= len(digits) <= BARE_MAX_DIGITS))
    for m in _SPOKEN_RUN.finditer(text):
        if not re.search(r"[A-Za-z]", m.group(0)):
            continue
        digits = _spoken_digits(m.group(0))
        words = len(re.findall(r"\w+", m.group(0)))
        looks = (words >= 4 and BARE_MIN_DIGITS <= len(digits) <= BARE_MAX_DIGITS
                 and not _UNIT.match(text, m.end()))
        found = [f for f in found if not (m.start() <= f[0] < m.end())]
        found.append((m.start(), m.end(), digits, looks))
    return sorted(found)


def _label_ok(words: list[str]) -> bool:
    words = [w.strip("'’").lower() for w in words]
    while words and words[-1] in ("is", "was", "as", "to", "of", "at", "on"):
        words.pop()
    if any(_PRIVATE_LABEL.match(w) for w in words):
        return False
    if not words:
        return False
    if words[-1] == "code":
        return len(words) > 1 and words[-2] in _CODE_LABELS
    if words[-1] in _KIND_WORDS:
        return len(words) > 1 and words[-2] not in _NOT_A_LABEL and words[-2] not in _KIND_WORDS
    return bool(_PLAIN_LABEL.match(words[-1]))


def _labelled(text: str, start: int, end: int) -> bool:
    """True when these words name this number as something that isn't private."""
    before = re.split(r"[.,;!?\n]\s", text[:start])[-1]
    m = _LABEL_BEFORE.search(before)
    if m and _label_ok(m.group(1).split()):
        return True
    if (7 <= len(re.sub(r"\D", "", text[start:end])) <= 11 and not re.search(r"(?i)account|acct", before)
            and re.search(r"(?i)\b(?:call|text|dial|phone|ring|fax|message|reach)\b.{0,40}\b(?:at|on)\s+$", before)):
        return True
    after = text[end:end + 80]
    m = _LABEL_AFTER.match(after)
    if m:
        words = m.group(1).split()
        for n in range(1, len(words) + 1):
            if words[n - 1].lower() in _KIND_WORDS or _PLAIN_LABEL.match(words[n - 1]):
                if _label_ok(words[:n]) and not (
                        n < len(words) and words[n].lower() in _KIND_WORDS and not _label_ok(words[:n + 1])):
                    return True
        if _NOT_ACCOUNT.search(after):
            return True
    looks = [n for n in _numbers(text) if n[3]]
    return len(looks) == 1 and _NOT_ACCOUNT.search(text) is not None


# --------------------------------------------------------------------------
# Logins, passwords and codes said in ways jarvis.sensitive does not read
# --------------------------------------------------------------------------

_LOGIN = (r"(?:user\s?names?|user\s+id|log\s?-?in(?:\s+(?:name|id))?|sign[- ]?in\s+(?:name|id))")
_PASS = r"(?:pass\s?words?|passcode|pass\s?phrase|pin(?:\s+(?:number|code))?)"
_PHRASE = (r"(?:(?:security\s+(?:question\s+)?answer|security\s+question(?:['’]s)?\s+answer)|"
           r"(?:recovery|seed|backup)\s+(?:phrase|key|codes?|words)|"
           r"(?:answer\s+to\s+(?:my|the)\s+security\s+question))")
_CODE = (r"(?:(?:one[- ]time|verification|security|access|login|sign[- ]in|two[- ]factor|2fa|"
         r"authentication|auth|confirmation\s+text)\s+(?:code|pin|passcode))")
_TALK = (r"(?!(?:wrong|right|correct|not|too|the|a|an|broken|work\w*|expired|down|slow|required|"
         r"being|going|still|now|in|on|at|for|of|to|from|by|where|what|how|why|who|when|which|"
         r"that|this|there|here|due|needed|missing|failing|failed|fine|good|bad|ok|okay|page|"
         r"screen|flow|test|tests|button|form|and|or|but|also|just|really|never|always|under|my|"
         r"our|your|his|her|their|it|same|different|stored|saved|disabled|enabled|locked|blank|"
         r"empty|case|slow|ready|done|supposed|something|safe|secure|weak|strong|visible|hidden)\b)")
_VALUE = r"([^\s,;]+?)(?=[.,;!?]*(?:\s|$))"
_EXTRA = (
    re.compile(rf"(?i)\b{_LOGIN}\s*(?:is|was|=|:|['’]s)\s+(?:now\s+)?{_TALK}{_VALUE}"),
    re.compile(rf"(?i)\b(?:log|sign)\s+(?:me\s+)?in(?:to\s+[\w'’ -]{{1,30}}?)?\s+(?:as|with)\s+{_TALK}{_VALUE}"),
    re.compile(rf"(?i)\blog\s+me\s+in\b.{{0,60}}?\b(?:with|using|and)\s+{_TALK}(\S*\d\S*)"),
    re.compile(rf"(?i)\b{_PHRASE}\s*(?:is|was|are|=|:)\s+{_TALK}"
               r"([^.,;!?]+?)(?=\s+(?:and|but|so|can|please)\b|[.,;!?]|$)"),
    re.compile(rf"(?i)(?<![\w'’-])([\w@.!#$%&*+-]{{3,}})\s+(?:is|was)\s+(?:my|the|our)\s+(?:[\w'’-]+\s+){{0,2}}?"
               rf"(?:{_PASS}|{_LOGIN}|{_CODE})\b"),
    re.compile(rf"(?i)\b(?:use|try|enter|type|put\s+in)\s+{_TALK}(\S+)\s+(?:as|for)\s+(?:my|the|our)\s+"
               rf"(?:[\w'’-]+\s+){{0,2}}?(?:{_PASS}|{_LOGIN})\b"),
    re.compile(rf"(?i)\b{_CODE}\s*(?:is|was|=|:)?\s+(\d[\d -]{{2,}}\d)"),
    re.compile(r"(?i)(?<![\w.])(\d{4,8})\s+(?:is|was)\s+the\s+code\b"),
    re.compile(rf"(?i)\b{_PASS}\s*,[^,.;]{{1,40}},\s*(?:is|was)\s+{_TALK}{_VALUE}"),
    re.compile(rf"(?i)\b{_PASS}\s+(?:is|was)\s+(?:still\s+|the\s+word\s+|now\s+)+{_TALK}{_VALUE}"),
    re.compile(r"(?i)\b(?:it['’]?s|it\s+is)\s+([^,.;]{3,60}),\s*(?:that['’]?s|that\s+is)\s+(?:the|my)\s+"
               rf"(?:[\w'’-]+\s+){{0,2}}?(?:{_PASS}|{_LOGIN})\b"),
    re.compile(r"(?i)\b(?:cvv|cvc|cvv2|security\s+code(?:\s+on\s+the\s+back)?)\b\s*(?:is|was|=|:|,)?\s*(\d{3,4})\b"),
    re.compile(rf"(?i)\bmaiden\s+name\s*(?:is|was|=|:)\s+{_TALK}{_VALUE}"),
    re.compile(r"(?i)\b(?:account|acct)\b(?:[\s:#.,-]*\b(?:number|num|no|is)\b)*[\s:#.,-]*(\d+(?:[ -]\d+){1,4})(?![\w-])"),
    # Escaped quotes too: tool results often carry JSON inside JSON.
    re.compile(r"(?i)\\?[\"'](?:[\w-]*(?:password|passwd|passcode|passphrase|api[_-]?key)|pin|secret|"
               r"client[_-]?secret|access[_-]?token|refresh[_-]?token|user[_-]?name|login)"
               r"\\?[\"']\s*:\s*\\?[\"']((?:[^\"'\\]|\\[^\"'])+)"),
)
#: 'Not a value' answers for "X is my password".
_NOT_VALUE = frozenset("""this that it what which here where there who one the a an my your never
always everything nothing something same""".split())

_TAIL = re.compile(
    r"(?i)^\s*,?\s*(?:(?:and\s+)?then\s+(?:a|an|the)\s+[\w-]+|no\s+wait\b[^.;!?]*|(?:capital|lower\s?case|upper\s?case|dash|"
    r"underscore|dot|hyphen|exclamation(?:\s+point)?|space|hash|at\s+sign)\b[^.;!?]*)")
_CORRECTION = re.compile(r"(?i)[,.;]?\s*(?:no\s+wait|i\s+mean|actually|sorry|make\s+that)\b[\s,]*([^\s,.;!?]+)")

_CUE = re.compile(
    rf"(?i)\b(?:{_PASS}|{_LOGIN}|{_PHRASE}|{_CODE}|credentials?|seed\s+words?|"
    r"(?:api|secret|private|license)\s+key|(?:access|auth|bearer)\s+token|"
    r"(?:access|door|gate|alarm|garage|entry|lockbox|safe)\s+code|"
    r"social(?:\s+security)?|ssn|tax\s+id|member\s+(?:id|number)|passport|"
    r"driver['’]?s\s+licen[sc]e|security\s+question|combination|combo|cvv|cvc|"
    r"(?:my|her|his|our)\s+licen[sc]e|(?:api|access|auth|bearer|secret)[\s_-]*tokens?|"
    r"(?:key|secret|pass)\s+(?:phrase|word)|wi-?\s?fi|router|keypad|padlock|maiden\s+name)\b"
    r"|\blog\s+me\s+in\b|\bsecret\s+(?:word|code)\b|\bcode\b.{0,20}\btext(?:ed)?\b|\btext(?:ed)?\b.{0,20}\bcode\b"
    r"|\b(?:sent|gave|got|emailed|messaged)\b.{0,20}\bcode\b"
    r"|\b(?:opens?|unlocks?|disarms?)\s+(?:the|my|our)\s+(?:[\w'’-]+\s+)?(?:garage|door|gate|safe|house|alarm|lock|"
    r"phone|laptop|computer|locker|car|shed|office)\b")
#: A cue followed by plain words: "the key phrase to unlock it is purple otter".
_SOFT = (re.compile(
    r"(?i)\b(?:(?:key|secret|pass)\s+(?:phrase|word)|(?:password|passcode|pin|security)\s+hint|"
    r"(?:my|our|the)\s+(?:[\w'’-]+\s+)?(?:wi-?\s?fi|router))\b[^.!?;]{0,60}?(?:\b(?:is|are|it['’]?s)|:|=)\s+"
    rf"{_TALK}([^.,;!?]+)"),
    re.compile(rf"(?i)\b(?:{_LOGIN}|{_PASS})\s+(?:for|on|over|at|to|in|with)\b[^.!?;]{{0,40}}?\b(?:is|was)\s+"
               rf"(?:still\s+|now\s+)?{_TALK}([^,;]+)"),
    re.compile(r"(?i)\b(?:user\s?name|pass\s?phrase|seed\s+words?)\s+"
               rf"(?!(?:field|box|policy|rules?|list|reset|change|manager|length)\b){_TALK}([^,;.]+)$"),
    re.compile(rf"(?i)\b(?:{_PASS})\b[^.!?;]{{0,20}}?\b(?:starts?|begins?|ends?)\s+with\s+([^;]+)"),
    re.compile(rf"(?i)\b(?:my|our|the)\s+(?:[\w'’-]+\s+){{0,2}}?{_LOGIN}\s*,\s*{_TALK}([^\s,;.!?]+)\s*(?:[,.!?]|$)"),
    re.compile(rf"(?i)\b(?:enter|type|use)\s+{_TALK}(\S+)\s+(?:when|where|if|at|on|in|into)\b[^.!?;]{{0,40}}?"
               rf"\b(?:{_PASS}|log\s?-?in|sign[- ]in)\b"),
    re.compile(r"(?i)([^,;.]+),?\s*(?:that['’]?s|that\s+is|is)\s+(?:the|my)\s+(?:security|secret)\s+(?:answer|word)\b"),
)
#: Common places with a login. A list like this is never complete.
_SERVICE = (r"(?:bank|paypal|venmo|netflix|hulu|hbo|disney|amazon|gmail|google|apple|icloud|yahoo|"
            r"outlook|microsoft|facebook|instagram|spotify|chase|email|router|wi-?\s?fi)")
#: Shapes that raise the question with no cue word at all.
_NO_CUE = (
    # Letters, digits and a symbol run together: "Otter!41".
    re.compile(r"(?<![\w/.@-])((?=\S{0,64}\d)(?=\S{0,64}[A-Za-z])[A-Za-z0-9_]{1,64}[!@#$%^&*][A-Za-z0-9!@#$%^&*_]{0,64})(?=[.,;:?]*(?:\s|$))"),
    re.compile(r"(?i)\b(?:door|gate|garage|alarm|keypad|safe|locker|lockbox)\s+(?:is|was)\s+(\d{3,8})\b"),
    re.compile(r"(?i)(?<!zip )(?<!area )(?<!error )(?<!status )(?<!exit )\bcode\s+(?:is\s+|to\s+)?(\d{3,8})\b"),
    # The next five name no secret, only a place one usually goes, so they ask.
    re.compile(r"(?i)\b(?:door|gate|garage|alarm|keypad|safe|locker|lockbox)\s+(?:is|was)\s+"
               rf"((?:(?:{'|'.join(w for w in _DIGIT_WORDS if w != 'o')})\b[\s,-]*){{3,8}})"),
    re.compile(r"(?i)\b(?:one|mine|ours|hers|his|theirs|it)\s+(?:is|was)\s+(?:now\s+)?([a-z]{4,}\d{1,4})(?![\w.-])"),
    re.compile(r"(?i)\bchanged\s+(?:it|mine|that\s+one)\s+((?:from\s+\S+\s+)?to\s+[a-z]{4,}\d{1,4})(?![\w.-])"),
    re.compile(rf"(?i),\s*(?!(?:maybe|about|around|under|over|then|only|just|almost|exactly)\b)([a-z]{{4,}}\s+(?:{_SPOKEN_WORD})(?:\s+(?:{_SPOKEN_WORD}))*)\s*,[^.!?;]{{0,30}}"
               r"\b(?:site|website|login|account|portal|app)\b"),
    re.compile(rf"(?i)\bfor\s+(?:my\s+|the\s+)?{_SERVICE}\s+(?:i|we)\s+use\s+{_TALK}([^.,;!?]+)"),
    re.compile(rf"(?i)\b(?:{_PASS})\s+(?:is|was)\s+(?:my|the|our)\s+[^.,;!?]{{0,40}}?\bname\s*,\s*([^\s,.;!?]+)"),
    re.compile(rf"(?i)^\s*(?:(?:my|our|the)\s+)?{_SERVICE}\s+{_LOGIN}\s+"
               rf"(?!(?:bug|issue|redesign|error|problem|failure|info|details|form|help)\b){_TALK}([^\s,.;!?]+)[.!?]*\s*$"),
    re.compile(r"(?i)\bauthenticator\b[^.!?;]*?(\d{3}\s?\d{3})\b"),
)
_LETTERS = r"(?:[a-z](?![\w'’])|" + "|".join(_DIGIT_WORDS) + r"|\d|capital|dash|dot|underscore)"
_SUSPECT = re.compile(
    rf"(?i)(?<![\w/.-])(?=[\w@!#$%&*-]*\d)(?=[\w@!#$%&*-]*[a-z])[\w@!#$%&*-]{{5,}}"
    r"|\b\d{1,2}\s+(?:left|right|then|to\s+the)\b[\w\s,]*\d"
    rf"|(?<![\w.$/-])\d(?:[ -]?\d){{3,}}(?![\w/])(?!\.\d)"
    rf"|\b(?:{_SPOKEN_WORD})(?:[\s,-]+(?:{_SPOKEN_WORD}|o)\b){{2,}}"
    rf"|\b{_LETTERS}(?:[\s,-]+{_LETTERS}){{3,}}"
    r"|(?<![\w.+-])[\w.+-]+@[\w-]+\.\w+")
_YEAR_OR_DATE = re.compile(r"(?:19|20)\d\d$|(?:19|20)\d\d-\d\d?-\d\d?$")


def _covered(start: int, end: int, spans: list[Span]) -> bool:
    return any(s.start < end and start < s.end for s in spans)


def _add(spans: list[Span], start: int, end: int, kind: str) -> None:
    if end > start:
        spans.append(Span(start, end, kind))


def _merge(spans: list[Span]) -> list[Span]:
    out: list[Span] = []
    rank = {NUMBER: 0, ACCOUNT: 1, SECRET: 2}
    for s in sorted(spans, key=lambda s: (s.start, -s.end)):
        if out and s.start < out[-1].end:
            last = out[-1]
            kind = max(last.kind, s.kind, key=rank.__getitem__)
            out[-1] = Span(last.start, max(last.end, s.end), kind)
        else:
            out.append(s)
    return out


def _financial_spans(text: str) -> list[Span]:
    spans: list[Span] = []
    work = text
    while (match := detect_financial(work)) is not None and match.kind != "balance":
        a, b = match.span
        _add(spans, a, b, ACCOUNT)
        work = work[:a] + "\x00" * (b - a) + work[b:]   # same length keeps offsets
    return spans


_ID_FIELD = re.compile(r"\\?[\"']([\w-]+)\\?[\"']\s*:\s*\[?\s*\\?[\"']?$")
_ID_NAME = re.compile(
    r"(?i)(?:^|[_-])(?:id|ids|ts|time|timestamp|at|epoch|date|count|size|bytes|chars|tokens|ms|"
    r"port|pid|sequence|seq|version|build|run|sha|offset|limit|total|width|height|lat|lon)$|"
    r"[a-z](?:Id|Ms|At|Count|Time|Bytes)$")
_PRIVATE_FIELD = re.compile(r"(?i)account|acct|card|routing|member|customer|bank|iban|ssn|tax|user")


def _bookkeeping(text: str, start: int) -> bool:
    """True for a tool's own id, time or count field: masking it breaks the next call."""
    m = _ID_FIELD.search(text[max(0, start - 80):start])
    return bool(m and _ID_NAME.search(m.group(1)) and not _PRIVATE_FIELD.search(m.group(1)))


def _repeat_spans(text: str, store: PrivateWords | None) -> list[Span]:
    if store is None or not store.masked:
        return []
    spans = []
    lowered = text.casefold()
    if len(lowered) != len(text):   # casefold changed offsets; lower() rarely does
        lowered = text.lower()
    same = len(lowered) == len(text)
    for value, kind in store.masked.items():
        if value.isdigit() or not same:
            continue
        for m in re.finditer(rf"(?<!\w){re.escape(value)}(?!\w)", lowered):
            _add(spans, m.start(), m.end(), kind)
    for start, end, digits, _ in _numbers(text):
        if digits in store.masked:
            _add(spans, start, end, store.masked[digits])
    return spans


def clear_spans(text: str, store: PrivateWords | None = None, *, pending: bool = False,
                own_words: bool = False) -> tuple[list[Span], list[Span], list[str]]:
    """(clear, unsure, released values) for `text`.

    `own_words` is True only for what Larry said or typed himself: a label in
    an email, a note or a model's own text cannot release a number.
    """
    clear: list[Span] = []
    for pattern in (_SSN_RE, *_CREDENTIAL_RES):
        for m in pattern.finditer(text):
            if "[secret" in m.group(0) or "[account" in m.group(0):
                continue   # "password: [secret kept ...": already masked
            _add(clear, m.start(), m.end(), ACCOUNT if pattern is _SSN_RE else SECRET)
    clear += _financial_spans(text)
    if spoken_guard_enabled():
        for a, b in find_spoken_credential_spans(text, pending=pending):
            _add(clear, a, b, SECRET)
        for pattern in _EXTRA:
            for m in pattern.finditer(text):
                if m.group(1).strip().lower() not in _NOT_VALUE and "[" not in m.group(1):
                    _add(clear, m.start(1), m.end(1), SECRET)
        # "hunter two capital B", "hunter2, no wait, hunter3"
        for s in [s for s in clear if s.kind == SECRET]:
            for pattern in (_TAIL, _CORRECTION):
                m = pattern.match(text[s.end:])
                if m:
                    _add(clear, s.start, s.end + m.end(), SECRET)
    clear += _repeat_spans(text, store)

    unsure: list[Span] = []
    released: list[str] = []
    credentials = [s for s in clear if s.kind == SECRET]
    kept = [s for s in clear if s.kind != NUMBER]
    for start, end, digits, looks in _numbers(text):
        if _covered(start, end, credentials):
            continue
        if store is not None and digits in store.released:
            kept = [s for s in kept if not (s.start < end and start < s.end)]
            continue
        labelled = own_words and _labelled(text, start, end)
        card = 13 <= len(digits) <= 19 and _luhn_ok(digits)
        known = store.masked.get(digits) if store is not None else None
        if labelled and (card or known in (SECRET, ACCOUNT)):
            # Agreed with Larry: a valid card number gets a question first.
            kept = [s for s in kept if not (s.start < end and start < s.end)]
            _add(unsure, start, end, ACCOUNT)
        elif labelled:
            if not _covered(start, end, kept):
                released.append(text[start:end])
        elif looks and not _covered(start, end, kept) and not (
                not own_words and _bookkeeping(text, start)):
            _add(kept, start, end, NUMBER)
    clear = _merge(kept)
    if spoken_guard_enabled():
        unsure += unsure_spans(text, clear + unsure, store, own_words=own_words, released=released)
    return clear, _merge(unsure), released


def unsure_spans(text: str, known: list[Span], store: PrivateWords | None, *,
                 own_words: bool, released: list[str]) -> list[Span]:
    """Value-like text in a sentence about a login, password or code.

    The one slot for a later on-device judge: it may clear or confirm these
    spans, and never sees or changes a clear match.
    """
    spans: list[Span] = []
    free = {_key(v) for v in released} | (store.released if store is not None else set())
    for part in re.finditer(r"[^\n]+?(?:[.!?;](?=\s|$)|\n|$)", text):
        sentence = part.group(0)
        for pattern in _NO_CUE:
            for m in pattern.finditer(sentence):
                a, b = part.start() + m.start(1), part.start() + m.end(1)
                if not (_covered(a, b, known) or _key(text[a:b]) in free
                        or (own_words and text[a].isdigit() and _labelled(text, a, b))):
                    _add(spans, a, b, SECRET)
        if not _CUE.search(sentence):
            continue
        for m in _SUSPECT.finditer(sentence):
            a, b = part.start() + m.start(), part.start() + m.end()
            value = m.group(0)
            if (_covered(a, b, known) or _key(value) in free or _YEAR_OR_DATE.match(value)
                    or value.startswith(("[", "http"))):
                continue
            if own_words and re.fullmatch(r"[\d -]+|[0-9a-f]{7,40}", value) and _labelled(text, a, b):
                continue
            if not own_words and _bookkeeping(text, a):
                continue
            _add(spans, a, b, SECRET)
        for m in (m for pattern in _SOFT for m in pattern.finditer(sentence)):
            a, b = part.start() + m.start(1), part.start() + m.end(1)
            if not _covered(a, b, known) and _key(text[a:b]) not in free and text[a] != "[":
                _add(spans, a, b, SECRET)
    return spans


def _apply(text: str, spans: list[Span], store: PrivateWords | None) -> str:
    out, last = [], 0
    for s in _merge(spans):
        if store is not None:
            store.remember(text[s.start:s.end], s.kind)
        out += [text[last:s.start], _PLACEHOLDERS[s.kind]]
        last = s.end
    return "".join(out) + text[last:]


# --------------------------------------------------------------------------
# One user turn
# --------------------------------------------------------------------------

ASK_REPLY = ("I held that back because part of it may be a password, login or account number. "
             "Say “send as is”, “mask it”, or “don’t send”.")
DROPPED_REPLY = "Okay, I didn’t send it."

# Whole-turn answers only. A bare "yes" is not one: it could be the answer to
# a different question that is also waiting.
_HIDDEN = rf"(?:{re.escape(SPOKEN_CREDENTIAL_PLACEHOLDER)}|{re.escape(ACCOUNT_DETAIL_PLACEHOLDER)})"
_MASKED = re.compile(_HIDDEN)
_NUMBER_HIDDEN = re.compile(re.escape(ACCOUNT_DETAIL_PLACEHOLDER))
_ASSIGNED = re.compile(rf"\s*[:=]\s*{_HIDDEN}")
_GIVEN = re.compile(
    r"(?i)\b(?:my|our)\s+(?:[\w'’-]+\s+){0,4}?(?:numbers?|ssn|iban|account|savings|checking|card|social)\s*"
    rf"(?:is|are|was|=|:|['’]s)\s*{_HIDDEN}")
_ACCOUNT_NOUN = re.compile(
    r"(?i)\b(?:accounts?|acct|cards?|visa|mastercard|amex|routing|iban|checking|savings|social|ssn|"
    r"ira|401\s?k|brokerage|mortgage|loan)\b")
#: The same without words that are often not about money ("library card").
_MONEY_ACCOUNT = re.compile(
    r"(?i)\b(?:accounts?|acct|visa|mastercard|amex|(?:credit|debit|bank)\s+cards?|checking|savings|"
    r"ira|401\s?k|brokerage|mortgage|loan)\b")
_NOTE = re.compile(
    r"(?i)^\W*(?:(?:please|mortimer|hey|can\s+you|could\s+you)\b[\s,]*)*"
    r"(?:remind\s+me|remember|make\s+a\s+note|note|write\s+down|save|add)\b")
_MONEY_QUESTION = re.compile(
    r"(?i)\b(?:balances?|statements?|transactions?|activity|pay|paid|payments?|pay\s?checks?|deposit(?:s|ed)?|"
    r"withdraw(?:n|als?)?|spen[dt]|spending|owe[ds]?|worth|how\s+much|transfer(?:s|red)?)\b|\$\s?\d")
_LEAD = r"^\W*(?:(?:yes|yeah|yep|ok|okay|sure|no|please|mortimer|just)\b[\s,.]*)*"
_SEND = re.compile(_LEAD + r"(?:send\s+(?:it|that)(?:\s+as\s+(?:it\s+)?is|\s+anyway)?|send\s+as\s+(?:it\s+)?is|"
                   r"(?:it['’]s|that['’]s)\s+(?:okay|ok|fine)\s+to\s+send)(?:\s+please)?\W*$", re.I)
_MASK = re.compile(_LEAD + r"(?:mask|hide|cover)\s+(?:it|that)(?:\s+and\s+send(?:\s+it)?)?(?:\s+please)?\W*$", re.I)
_DROP = re.compile(_LEAD + r"(?:(?:don['’]?t|do\s+not)\s+send(?:\s+(?:it|that))?|cancel(?:\s+(?:it|that))?|"
                   r"never\s*mind|forget\s+it)\W*$", re.I)


def review_turn(text: str, store: PrivateWords, *, pending: bool = False,
                answers: bool = True) -> TurnReview:
    """Decide one finished turn. `answers` False means this text cannot be the
    reply to a held turn (a tapped approval of something else)."""
    if not guard_enabled() or not isinstance(text, str) or not text:
        return TurnReview("send", text)
    if answers and store.held is not None:
        held, store.held = store.held, None
        if _DROP.match(text):
            return TurnReview("drop", "")
        if _SEND.match(text) or _MASK.match(text):
            clear, unsure, released = clear_spans(held, store, own_words=True)
            if _SEND.match(text):
                for s in unsure:
                    store.release(held[s.start:s.end])
                unsure = []
            for value in released:
                store.release(value)
            out = _apply(held, clear + unsure, store)
            return TurnReview("send", out, out != held)
    clear, unsure, released = clear_spans(text, store, pending=pending, own_words=True)
    if unsure:
        store.held = text
        return TurnReview("ask", "")
    for value in released:
        store.release(value)
    out = _apply(text, clear, store)
    return TurnReview("send", out, out != text)


def mask_for_policy(text: str, store: PrivateWords | None, *, pending: bool = False) -> str:
    """What `text` still asks once its values are gone.

    Hiding an account number must not let out a turn that was refused with it
    showing, however it is worded: "close my account 000123456789" says what
    it is about only through that number. So the check runs with the number in
    place, and only a turn that gives the number ("my account number is ...")
    or asks for a note or reminder is judged without it.
    """
    if not guard_enabled() or not isinstance(text, str) or not text:
        return text
    clear, unsure, _ = clear_spans(text, store, pending=pending, own_words=True)
    spans = clear + unsure
    if store is not None and store.released:
        # Larry already said these may go, so they decide nothing here.
        spans += [Span(a, b, NUMBER) for a, b, digits, _ in _numbers(text) if digits in store.released]
    hidden = _apply(text, spans, None)
    rest = _ASSIGNED.sub(" [private]", _GIVEN.sub("[private]", hidden))
    rest = re.sub(r"\s+([?.!,])", r"\1", _MASKED.sub("", rest))   # "password: [secret" reads as a value
    if not _NUMBER_HIDDEN.search(hidden):
        return rest
    shown = _apply(text, [span for span in spans if span.kind != ACCOUNT], None)
    if _GIVEN.search(hidden) or _NOTE.search(text):
        refuse = bool(_MONEY_QUESTION.search(rest)) or detect_personal_account(rest, follow_up=True)
    else:
        refuse = detect_personal_account(shown) or bool(
            _MONEY_ACCOUNT.search(hidden) and _MONEY_QUESTION.search(hidden))
    return "my account balance" if refuse else rest


def gives_account(text: str, store: PrivateWords | None = None) -> bool:
    """True when a turn gives an account, card or Social Security number:
    "how much is in it?" next is then about his money."""
    if not guard_enabled() or not isinstance(text, str) or not text:
        return False
    if not _NUMBER_HIDDEN.search(text):
        clear, unsure, _ = clear_spans(text, store, own_words=True)
        text = _apply(text, clear + unsure, None)
    return bool(_NUMBER_HIDDEN.search(text) and _ACCOUNT_NOUN.search(text))


def looks_private(text: str, store: PrivateWords | None = None, *, pending: bool = False) -> bool:
    """True when Larry's words hold a clear or possible private value. Changes nothing."""
    if not guard_enabled() or not isinstance(text, str) or not text:
        return False
    clear, unsure, _ = clear_spans(text, store, pending=pending, own_words=True)
    return bool(clear or unsure)


# --------------------------------------------------------------------------
# Every outgoing message
# --------------------------------------------------------------------------

#: Results that are source files or build output. Masking them would write the
#: placeholder back into the file. Secret files are read-denied at the source.
WORKSPACE_TOOLS = frozenset("""
file_read edit_propose session_validate session_submit session_decline
selfedit_start selfedit_status selfedit_read selfedit_write selfedit_finish selfedit_revert
selfedit_verify_appearance repo_read_file repo_list_files repo_search repo_write_file repo_commit_write
git_status git_log git_diff_summary prepare_commit commit prepare_push push list_actions
app_create app_write_file app_register app_list app_read app_build_start app_build_status app_build_submit
github_prs github_pr_checks skill_reference_read
""".split())


def session_words() -> PrivateWords | None:
    """This session's store, or None outside a voice session (the sidecar)."""
    from jarvis.bot.sensitive_turn import current_sensitive_turn
    return getattr(current_sensitive_turn.get(), "private_words", None)


def mask_message(role: str, content: Any, *, tool: str | None = None,
                 store: PrivateWords | None = None) -> Any:
    """`content` as it may leave the Mac. Non-text content is returned as is."""
    if not guard_enabled() or not isinstance(content, str) or not content:
        return content
    if role == "tool" and tool in WORKSPACE_TOOLS:
        return content
    if role in ("system", "developer", "assistant"):
        # Our own prompts and the model's own words: only what is already
        # known to be private.
        return _apply(content, _repeat_spans(content, store), None)
    clear, unsure, _ = clear_spans(content, store)
    if len(content) <= UNSURE_MAX_CHARS:
        clear = clear + unsure
    return _apply(content, clear, store)


def mask_messages(messages: Any) -> Any:
    """Copies of chat-completions `messages` with private words masked."""
    if not guard_enabled() or not isinstance(messages, list):
        return messages
    store, names, out = session_words(), {}, []
    for message in messages:
        if not isinstance(message, dict):
            out.append(message)
            continue
        for call in message.get("tool_calls") or ():
            if isinstance(call, dict):
                names[call.get("id")] = (call.get("function") or {}).get("name")
        content = message.get("content")
        cleaned = mask_message(str(message.get("role")), content,
                               tool=names.get(message.get("tool_call_id")), store=store)
        out.append(message if cleaned == content else {**message, "content": cleaned})
    return out
