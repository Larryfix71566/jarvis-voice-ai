"""The wire shapes the native roadmap routing depends on (WS-17).

The app's result pane sends a roadmap result to the interactive RoadmapView
when the payload has no layout, or a layout holding only the composer's
header and the roadmap block (``DisplayPayload.isInteractiveRoadmap`` in
``Display/WorkspaceResultPane.swift``).  These tests pin both shapes the
composer can emit for a roadmap, so a change here cannot silently send the
roadmap to the plain composed list.
"""
from __future__ import annotations

from jarvis.bot.compose import AnswerComposer
from jarvis.bot.compose_schema import MAX_DISPLAY_MESSAGE_BYTES, compact_size, validate_envelope


def roadmap_payload(detail_bytes: int) -> dict:
    snapshot = {
        "schema": "mortimer.roadmap.v1",
        "provenance": {"path": "ROADMAP.md", "repository_id": "d" * 64, "revision": "a" * 40,
                       "sha256": "b" * 64, "read_at": "2026-12-07T00:00:00+00:00",
                       "dirty": False, "source_kind": "local_checkout"},
        "cards": [{"id": "WS-01", "title": "WS-01 — Interface", "status": "landed", "lifecycle": "landed",
                   "owner": "claude", "fields": {"Owner": "claude"}, "details": "x" * detail_bytes,
                   "checklist": []}],
        "logs": [], "issues": [],
    }
    return {"kind": "markdown", "title": "Project roadmap", "body": "", "images": [], "basemap_images": [],
            "links": [], "agent": "Developer", "run_id": "r1", "ts": 100.0, "surface": "window",
            "tool": "repo_read_file", "roadmap": snapshot, "roadmap_timezone": "America/New_York"}


def compose(payload: dict) -> dict:
    composer = AnswerComposer(is_sensitive=lambda: False, now=lambda: 50.0,
                              new_id=lambda: "00000000-0000-4000-8000-000000000001")
    return composer.compose(payload, request_id="q1")[-1]


def test_small_roadmap_keeps_its_field_and_gets_a_roadmap_only_layout():
    out = compose(roadmap_payload(2_000))
    assert validate_envelope(out) == []
    assert out["roadmap"]["schema"] == "mortimer.roadmap.v1"
    assert out["layout"]["template"] == "roadmap"
    # Exactly what the app treats as "roadmap only": a header and the roadmap.
    assert [block["type"] for block in out["layout"]["blocks"]] == ["header", "roadmap"]


def test_roadmap_too_large_to_carry_twice_falls_back_without_a_layout():
    # The snapshot rides in the legacy field and again in the layout block.
    # Once that pair passes the display ceiling the composer keeps the answer
    # identity and the legacy fields and attaches no layout; this is the shape
    # the real ROADMAP.md produces today.
    payload = roadmap_payload(MAX_DISPLAY_MESSAGE_BYTES // 2 + 4_096)
    assert compact_size(payload) < MAX_DISPLAY_MESSAGE_BYTES
    out = compose(payload)
    assert validate_envelope(out) == []
    assert "layout" not in out
    assert out["answer_id"] and out["answer_revision"] >= 1
    assert out["roadmap"]["cards"][0]["id"] == "WS-01"
