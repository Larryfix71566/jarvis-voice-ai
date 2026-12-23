"""The voice tuning page (GET /tune): how it is served, and what is in the file.

The page's behaviour needs a browser and is not covered here. What is covered is
what can break without anyone opening it: the headers, the refusal of other
sites, and the places where the page and tuning.py must agree.
"""
from __future__ import annotations

import asyncio
import importlib.util
import re
from html.parser import HTMLParser
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

SERVICE = Path(__file__).resolve().parents[2] / "services" / "mortimer-speech"
spec = importlib.util.spec_from_file_location("mortimer_speech_page_under_test",
                                              SERVICE / "mortimer_speech.py")
ms = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ms)
tuning = ms.tuning

PAGE = (SERVICE / "tune.html").read_text(encoding="utf-8")
SCRIPT = re.search(r"<script>(.*?)</script>", PAGE, re.DOTALL).group(1)


class NoVoices:
    name = "fake"

    def voices(self):
        return []


def get(path="/tune", **headers):
    async def go():
        async with TestClient(TestServer(ms.make_app(NoVoices()))) as client:
            reply = await client.get(path, headers=headers)
            return reply.status, reply.headers, await reply.text()
    return asyncio.run(go())


def js_list(name):
    return re.findall(r"'([^']+)'", re.search(rf"const {name} = \[(.*?)\];", SCRIPT).group(1))


# ------------------------------------------------------------- how it is served

def test_page_is_served_with_its_headers():
    status, headers, body = get(**{"Sec-Fetch-Site": "none"})
    assert status == 200 and body == PAGE
    assert headers["Content-Type"] == "text/html; charset=utf-8"
    assert headers["Cache-Control"] == "no-store"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["X-Frame-Options"] == "DENY"
    rules = dict(r.strip().split(" ", 1) for r in headers["Content-Security-Policy"].split(";"))
    assert rules == {
        "default-src": "'none'", "script-src": "'unsafe-inline'", "style-src": "'unsafe-inline'",
        "connect-src": "'self'", "frame-ancestors": "'none'", "base-uri": "'none'",
        "form-action": "'none'"}


def test_a_link_or_frame_on_another_site_is_refused():
    for site in ("cross-site", "same-site"):
        status, _, body = get(**{"Sec-Fetch-Site": site})
        assert status == 403 and "<html" not in body
    assert get(Host="evil.example")[0] == 403


# ---------------------------------------------------------------- what is in it

def test_page_is_self_contained():
    assert set(re.findall(r"https?://[^\s'\"<>)]+", PAGE)) <= {"http://www.w3.org/2000/svg"}
    assert not re.search(r"""(src|href|action)\s*=|url\(|@import|\bimport\b|sendBeacon|WebSocket|"""
                         r"""XMLHttpRequest|EventSource""", PAGE)
    assert set(re.findall(r"fetch\(([^,)]+)", SCRIPT)) == {
        "'/tune/state'", "'/tune/preview'", "'/tune/settings'", "'/warm'"}


def test_nothing_is_inserted_as_markup_or_run_as_code():
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\b|"
                         r"new Function|srcdoc|DOMParser|setTimeout\(\s*['\"`]", PAGE)


def test_every_id_the_script_uses_exists_once():
    seen: list[str] = []

    class Ids(HTMLParser):
        def handle_starttag(self, tag, attrs):
            seen.extend(v for k, v in attrs if k == "id")

    Ids().feed(PAGE)
    assert len(seen) == len(set(seen))
    used = set(re.findall(r"\$\('([\w-]+)'\)", SCRIPT))
    for stem in re.findall(r"\$\('([\w-]+-)' \+ lane\)", SCRIPT):
        used |= {stem + "now", stem + "yours"}
    assert used and used <= set(seen)


# ---------------------------------------------------- agreement with tuning.py

def test_sliders_are_drawn_from_the_state_not_listed_here():
    assert "info.controls.filter(c => !c.advanced)" in SCRIPT
    assert "info.controls.filter(c => c.advanced)" in SCRIPT
    # The two halves of the main view take everything: tone, and all the rest.
    assert "c.group === 'tone'" in SCRIPT and "c.group !== 'tone'" in SCRIPT
    for prop in ("min", "max", "step"):
        assert f"input.{prop} = c.{prop};" in SCRIPT
    # Ids named in the page only order, reword or disable; the rest are generic.
    known = {c.id for c in tuning.CONTROLS}
    named = {w for w in re.findall(r"\b[a-z]+(?:_[a-z]+)*\b", SCRIPT) if w in known and "_" in w}
    assert named == {"pitch_cents", "volume_db"}
    assert set(js_list("LEFT_FIRST")) <= {c.id for c in tuning.CONTROLS if c.group != "tone"}


def test_page_knows_which_settings_need_the_new_helper():
    assert js_list("HELPER_IDS") == list(tuning.HELPER_IDS)


def test_page_knows_mortimers_voice_list():
    menu = (SERVICE.parents[1] / "config" / "voices.yaml").read_text(encoding="utf-8")
    assert js_list("IN_USE") == re.findall(r'^\s+local_voice:\s*"([^"]+)"', menu, re.MULTILINE)


def test_every_unit_and_field_has_a_place():
    assert {c.unit for c in tuning.CONTROLS} <= {"cents", "dB", "x", "Hz", ""}
    for unit in ("cents", "dB", "x"):
        assert f"c.unit === '{unit}'" in SCRIPT
    assert "c.stage === 'model'" in SCRIPT and "model" in {c.stage for c in tuning.CONTROLS}
    sent = set(tuning.CONTROLS[0].as_json())
    assert {"id", "label", "group", "help", "unit", "min", "max", "step", "default", "stage",
            "integer", "advanced"} <= sent


def test_every_refusal_the_service_can_send_is_worded():
    for state in ms._PREVIEW_REFUSALS:
        assert f"problem.state === '{state}'" in SCRIPT
