from datetime import date, datetime, timedelta
from decimal import Decimal
from io import BytesIO

import pytest
from PIL import Image

from jarvis.bitcoin.card import build_card
from jarvis.bitcoin.chart import SIZE, render_png
from jarvis.bitcoin.daily import Close, replay
from jarvis.bot.compose_schema import sanitize_layout_urls, validate_layout

LOCAL = "http://127.0.0.1:7861/api/graph/bitcoin/image.png"


def states(prices):
    return replay(
        Close(date(2000, 1, 1) + timedelta(days=i), Decimal(p))
        for i, p in enumerate(prices)
    )


def current(rows):
    return build_card(rows, expected_fix_utc=rows[-1].close.fix)


def test_media_first_and_text_fallback_match_exactly():
    card = current(states([100] * 210 + [101]))
    image = card.result(authorized_image_url=LOCAL)
    fallback = card.result()
    assert image["kind"] == "image" and image["images"] == [LOCAL]
    assert fallback["kind"] == "markdown" and not fallback["images"]
    media, details = image["blocks"]
    assert media["type"] == "media"
    assert details == fallback["blocks"][0]
    assert details["text"] == image["body"] == fallback["body"]
    assert "200-day average" in media["a11y"] and "UTC" in media["a11y"]
    assert len(media["a11y"]) <= 300
    layout = {
        "version": 1, "revision": 1, "title": image["title"], "summary": card.a11y,
        "template": "bitcoin_research", "complete": True, "blocks": image["blocks"],
    }
    assert validate_layout(layout) == []
    assert sanitize_layout_urls(layout) == layout


@pytest.mark.parametrize("url", [
    "file:///tmp/bitcoin.png",
    "https://example.org/api/graph/btc/image.png",
    "http://127.0.0.1@outside.invalid:7861/api/graph/btc/image.png",
    "http://user@127.0.0.1:7861/api/graph/btc/image.png",
    LOCAL + "?token=never",
    LOCAL + "#fragment",
    LOCAL.replace("/bitcoin/", "/../"),
    LOCAL.replace("/bitcoin/", "/%2e%2e/"),
    LOCAL.replace(":7861", ":notaport"),
    LOCAL.replace(":7861", ""),
])
def test_asset_reference_refusal_keeps_text(url):
    card = current(states([100] * 211))
    assert card.result(authorized_image_url=url) == card.result()


def test_stale_or_unknown_freshness_never_repeats_the_stance():
    rows = states([100] * 200 + list(range(110, 117)))
    assert current(rows).body.startswith("Recovery rule met.")
    for expectation in (None, rows[-1].close.fix + timedelta(days=1)):
        card = build_card(rows, expected_fix_utc=expectation)
        assert card.body.startswith("No fresh call.")
        assert "As of" in card.body and "Close $116.00" in card.body
        assert "UTC" in card.a11y
    with pytest.raises(ValueError, match="UTC midnight"):
        build_card(rows, expected_fix_utc=datetime(2000, 1, 1))


def test_breakout_only_does_not_ask_to_clear_a_level_already_met():
    card = current(states([100] * 210 + [101]))
    first = card.body.splitlines()[0]
    assert "1 of 7 so far" in first and "strictly above" not in first


def test_seven_already_met_does_not_claim_eight_of_seven():
    rows = states([100] * 205 + [150] + [102] * 7)
    first = current(rows).body.splitlines()[0]
    assert "a close strictly above" in first and "of 7" not in first


def test_unavailable_and_historical_marker_summary():
    empty = build_card((), expected_fix_utc=None)
    assert render_png(empty) is None
    assert empty.result()["body"].startswith("No fresh call.")
    assert empty.result(authorized_image_url=LOCAL)["images"] == []
    card = current(states([100] * 200 + [45, 40, 40] + list(range(101, 108)) + [39]))
    assert "low retest" in card.body and "reversal" in card.body


def test_png_is_decodable_and_365_day_window_is_by_date(tmp_path):
    card = current(states([100] * 400 + list(range(101, 135))))
    assert len(card.points) == 365
    png = render_png(card)
    assert len(png) > 2000
    image = Image.open(BytesIO(png))
    image.load()
    assert image.format == "PNG" and image.size == SIZE
    assert len(image.getcolors(maxcolors=1_000_000)) > 16
    (tmp_path / "synthetic-bitcoin-card.png").write_bytes(png)
