"""Run the speech service's own Full Isolation tests under ``pytest tests/unit``.

``services/mortimer-speech/test_full_isolation.py`` sits beside the service, so
the CI command (``pytest tests/unit``) never collected it and the cases only ran
when someone named the file by hand. This module re-exports those tests and
fixtures; the cases themselves stay in the service directory, unchanged.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

pytest.importorskip("aiohttp")
pytest.importorskip("numpy")

_SERVICE_DIR = Path(__file__).resolve().parents[2] / "services" / "mortimer-speech"
if str(_SERVICE_DIR) not in sys.path:
    sys.path.insert(0, str(_SERVICE_DIR))  # the tests import `mortimer_speech` by name

pytest.register_assert_rewrite("test_full_isolation")

import test_full_isolation as _source  # noqa: E402
from test_full_isolation import *  # noqa: E402,F401,F403


def test_every_service_case_is_collected_here():
    """A case added to the service file must run in CI without editing this one."""
    cases = {name for name in vars(_source) if name.startswith("test_")}
    assert cases, "the service test file defines no tests"
    assert cases <= set(globals())
