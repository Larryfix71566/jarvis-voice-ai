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


def get(path="/tune", method="GET", **headers):
    async def go():
        async with TestClient(TestServer(ms.make_app(NoVoices()))) as client:
            reply = await client.request(method, path, headers=headers)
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


def navigation(site="cross-site", mode="navigate", dest="document", **more):
    return {"Sec-Fetch-Site": site, "Sec-Fetch-Mode": mode, "Sec-Fetch-Dest": dest, **more}


def test_a_link_on_another_site_opens_the_page():
    for site in ("cross-site", "same-site"):
        assert get(**navigation(site))[0] == 200
        assert get(method="HEAD", **navigation(site))[0] == 200


def test_nothing_else_from_another_site_is_served():
    refused = [
        dict(headers=navigation(dest="iframe")), dict(headers=navigation(dest="frame")),
        dict(headers=navigation(dest="embed")), dict(headers=navigation(mode="no-cors")),
        dict(headers={"Sec-Fetch-Site": "cross-site"}),
        dict(headers={"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate"}),
        dict(headers={"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Dest": "document"}),
        dict(headers=navigation(Host="evil.example")),
        dict(headers=navigation(Origin="https://evil.example")),
        dict(headers=navigation(), method="POST"),
        *(dict(headers=navigation(), path=path)
          for path in ("/tune/", "/tune/state", "/health", "/voices")),
    ]
    for case in refused:
        status, _, body = get(case.get("path", "/tune"), case.get("method", "GET"), **case["headers"])
        assert status == 403 and "<html" not in body, case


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


def test_the_service_says_which_settings_need_the_new_helper():
    for kind in (tuning.KOKORO, tuning.DESIGNED, tuning.ISOLATION):
        needing = {c.id for c in tuning.controls_for(kind) if c.as_json()["needs_helper"]}
        assert needing == (set(tuning.HELPER_IDS) if kind == tuning.ISOLATION else set())
    assert "c.needs_helper" in SCRIPT and "HELPER_IDS" not in SCRIPT


def test_page_shows_the_warnings_the_service_sends():
    assert "[service.warning, info.warning]" in SCRIPT
    assert "if (worked) loadState();" in SCRIPT  # a save clears a settled one


def test_a_voice_that_failed_to_load_is_retried_only_when_asked():
    """Previews do not reload it, so the page's play button has to ask."""
    assert "if (info.state !== 'ready' && info.state !== 'loading') warm();" in SCRIPT
    assert "couldn’t start. Press play to try again" in SCRIPT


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
            "integer", "advanced", "needs_helper"} <= sent


def test_every_refusal_the_service_can_send_is_worded():
    for state in ms._PREVIEW_REFUSALS:
        assert f"problem.state === '{state}'" in SCRIPT
