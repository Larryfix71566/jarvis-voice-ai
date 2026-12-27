"""WS-27 Option 2 delivery: the request, the private card and the sidecar image."""
import hashlib
import json
from datetime import date, datetime, timedelta, timezone
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from jarvis.bitcoin import delivery as D
from jarvis.bitcoin.chart import SIZE
from jarvis.bitcoin.daily import METHOD

LAST = date(2026, 12, 26)  # Fixes at midnight UTC on the 27th.
ON_TIME = datetime(2026, 12, 27, 9, 30, tzinfo=timezone.utc)
ADDRESS = "http://127.0.0.1:7861/api/graph/bitcoin/image.png"


def write_snapshot(folder, *, last=LAST, days=260, **manifest):
    labels = [last - timedelta(days=days - 1 - i) for i in range(days)]
    raw = "label,usd\n" + "".join(f"{day},{40000 + i}\n" for i, day in enumerate(labels))
    (folder / "snapshot.csv").write_text(raw)
    (folder / "manifest.json").write_text(json.dumps({
        "sha256": hashlib.sha256(raw.encode()).hexdigest(), "method": METHOD, "metric": "PriceUSD",
        "fixing": "following-utc-midnight", "provider": "synthetic", "license": "synthetic",
        "asset": "btc", "sources": ["synthetic"], "acquired_utc": "2027-06-01T00:00:00+00:00",
        "rows": days, "first_label": str(labels[0]), "last_label": str(last), **manifest}))


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.delenv("JARVIS_ADMIN_URL", raising=False)
    monkeypatch.setenv(D.ENV, str(tmp_path))
    monkeypatch.setattr(D, "_utc_now", lambda: ON_TIME)
    write_snapshot(tmp_path)
    return tmp_path


@pytest.mark.parametrize("said", [
    "Show me the Bitcoin chart.", "show the BTC chart", "Bitcoin chart", "Bitcoin daily close?",
    "Hey Mortimer, can you pull up the latest Bitcoin price chart, please?",
    "What's the Bitcoin daily close?", "How’s the bitcoin recovery rule?", "Open my Bitcoin research card",
    "I want to see Bitcoin's daily chart", "Mortimer please show me today's bitcoin chart",
])
def test_requests(said):
    assert D.is_request(said)


@pytest.mark.parametrize("said", [
    "What's the price of Bitcoin right now?", "What's Bitcoin at?", "Should I buy Bitcoin?",
    "Bitcoin", "Any Bitcoin news?", "Show me the Bitcoin chart and email it to Erin",
    "Don't show me the Bitcoin chart", "Show me the Ethereum chart", "Show me the chart",
    "Research Bitcoin mining companies", "How's my BTC card?", "Remind me to check the Bitcoin chart",
    "Why is the Bitcoin chart wrong?", "", None, 7, "show me the bitcoin chart " * 9,
])
def test_everything_else_stays_with_the_model(said):
    assert not D.is_request(said)


@pytest.mark.parametrize("value", [None, "", "  ", "relative/folder", "~/bitcoin"])
def test_off_unless_an_absolute_folder_is_set(monkeypatch, value):
    monkeypatch.delenv(D.ENV, raising=False)
    if value is not None:
        monkeypatch.setenv(D.ENV, value)
    assert D.snapshot_dir() is None
    assert D.chart_png() is None


class Sender:
    def __init__(self, error=None):
        self.sent, self.error = [], error

    async def __call__(self, payload):
        if self.error:
            raise self.error
        self.sent.append(payload)


async def ask(send, text="Show me the Bitcoin chart", eligible=True):
    return await D.answer(text, eligible=lambda: eligible, send=send)


async def test_the_card_is_private_and_carries_every_figure_as_text(folder):
    send = Sender()
    assert await ask(send) == D.SHOWN
    [card] = send.sent
    assert (card["kind"], card["tool"], card["data_policy"]) == ("image", "bitcoin_chart", "local_only")
    assert card["images"] == [ADDRESS] and card["basemap_images"] == [] and card["links"] == []
    assert "layout" not in card and "blocks" not in card
    assert "Close $40,259.00" in card["body"] and "2026-12-27 00:00 UTC" in card["body"]
    assert not card["body"].startswith("No fresh call")


async def test_spoken_lines_hold_no_figures(folder):
    for line in (D.SHOWN, D.STALE, D.UNAVAILABLE, D.NOT_HERE, D.NOT_SENT):
        assert not any(c.isdigit() or c == "$" for c in line)


async def test_a_missed_close_says_so_from_midnight(folder, monkeypatch):
    monkeypatch.setattr(D, "_utc_now", lambda: datetime(2026, 12, 27, 23, 59, 59, tzinfo=timezone.utc))
    assert await ask(Sender()) == D.SHOWN
    monkeypatch.setattr(D, "_utc_now", lambda: datetime(2026, 12, 28, tzinfo=timezone.utc))
    send = Sender()
    assert await ask(send) == D.STALE
    assert send.sent[0]["body"].startswith("No fresh call. Wait for a fresh verified daily close.")
    assert send.sent[0]["images"] == [ADDRESS]


async def test_rows_after_now_are_not_shown(folder):
    write_snapshot(folder, last=LAST + timedelta(days=3))
    send = Sender()
    assert await ask(send) == D.SHOWN
    assert "As of 2026-12-27 00:00 UTC" in send.sent[0]["body"]


def break_checksum(folder):
    (folder / "snapshot.csv").write_text((folder / "snapshot.csv").read_text() + "2026-12-27,1\n")


@pytest.mark.parametrize("damage", [
    break_checksum,
    lambda f: (f / "snapshot.csv").unlink(),
    lambda f: (f / "manifest.json").unlink(),
    lambda f: (f / "manifest.json").write_text("{"),
    lambda f: write_snapshot(f, asset="eth"),
])
async def test_an_unverified_snapshot_shows_no_price(folder, damage, caplog):
    damage(folder)
    send = Sender()
    assert await ask(send) == D.UNAVAILABLE
    assert send.sent[0]["kind"] == "markdown" and send.sent[0]["images"] == []
    assert send.sent[0]["body"] == "No fresh call. No verified Bitcoin daily close is available."
    assert D.chart_png() is None
    assert str(folder) not in caplog.text


@pytest.mark.parametrize("name,limit", [("snapshot.csv", "MAX_SNAPSHOT_BYTES"),
                                        ("manifest.json", "MAX_MANIFEST_BYTES")])
async def test_an_oversized_file_is_not_read(folder, monkeypatch, name, limit):
    monkeypatch.setattr(D, limit, (folder / name).stat().st_size - 1)
    assert await ask(Sender()) == D.UNAVAILABLE


async def test_refused_away_from_the_mac(folder):
    send = Sender()
    assert await ask(send, eligible=False) == D.NOT_HERE
    assert send.sent == []


async def test_a_card_that_was_not_sent_is_not_claimed(folder):
    assert await ask(Sender(RuntimeError("socket closed"))) == D.NOT_SENT


async def test_other_turns_and_the_switch_off_pass_through(folder, monkeypatch):
    send = Sender()
    assert await ask(send, "What's the weather?") is None
    monkeypatch.delenv(D.ENV)
    assert await ask(send) is None
    assert send.sent == []


async def test_an_admin_address_off_this_mac_leaves_only_text(folder, monkeypatch):
    monkeypatch.setenv("JARVIS_ADMIN_URL", "https://admin.example.org")
    send = Sender()
    assert await ask(send) == D.SHOWN
    assert send.sent[0]["images"] == [] and "Close $40,259.00" in send.sent[0]["body"]


@pytest.fixture
def sidecar():
    from jarvis.admin.server import app
    return TestClient(app)


def test_the_sidecar_draws_the_same_snapshot(folder, sidecar):
    got = sidecar.get("/api/graph/bitcoin/image.png", params={"w": 1200, "h": 800})
    assert got.status_code == 200 and got.headers["content-type"] == "image/png"
    assert got.headers["cache-control"] == "no-store"
    assert Image.open(BytesIO(got.content)).size == SIZE


def test_the_sidecar_answers_404_when_there_is_nothing_to_draw(folder, sidecar, monkeypatch):
    assert sidecar.get("/api/graph/bitcoin/image.svg").status_code == 404
    break_checksum(folder)
    assert sidecar.get("/api/graph/bitcoin/image.png").status_code == 404
    monkeypatch.delenv(D.ENV)
    assert sidecar.get("/api/graph/bitcoin/image.png").status_code == 404


def test_the_app_matches_the_same_tool_and_path():
    """The Mac shows this image only on an exact match, so the two must agree."""
    from pathlib import Path
    swift = (Path(__file__).resolve().parents[2] / "macos/MortimerHost/Sources/MortimerHost/Display"
             / "DisplayContentView.swift").read_text()
    assert f'static let tool = "{D.TOOL}"' in swift and f'static let path = "{D.IMAGE_PATH}"' in swift
