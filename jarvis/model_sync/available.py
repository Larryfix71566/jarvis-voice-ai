"""Claude models the daily check tested and Mortimer may use by voice.

Larry, 2026-12-24: "We do a daily model feature check that should update what
Mortimer knows as active and available models". The check found and tested
Opus 5.6 on 2026-12-22, but nothing made it available: a proposal replaces a
pin, and the voice menu read only config/model_profiles.yaml.

The daily run writes `data/status/available_models.json` (ignored by git).
`jarvis.model_routing` adds those models beside the registered profiles, so
"switch to Opus 5.6" finds them. Limits, on purpose:

- Available is not selected. Nothing changes the model Mortimer runs on, a
  workload's pin or the council's members (the council reads the registry).
- A name in the file grants nothing else. The model runs on the same Claude
  subscription endpoint as the registered Claude models, and the voice route
  still refuses it without a capability receipt for the exact tool menu.
- Only exact Opus, Sonnet and Fable ids. Never an alias, never Haiku (the
  2026-09-01 model floor).

`MORTIMER_MODEL_SYNC_AVAILABLE=0` ignores the file.
"""
from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SWITCH = "MORTIMER_MODEL_SYNC_AVAILABLE"
AVAILABLE_PATH = Path(__file__).resolve().parents[2] / "data" / "status" / "available_models.json"
MAX_MODELS = 20
MAX_BYTES = 64_000
_MODEL_ID = re.compile(r"claude-(opus|sonnet|fable)-(\d{1,2})(?:-(\d{1,2}))?\Z")
TESTED_STEP = "subscription_probe"


def is_available_id(model: Any) -> bool:
    return type(model) is str and _MODEL_ID.match(model) is not None


def tested_models(state: dict[str, Any]) -> list[dict[str, str]]:
    """Every model that has answered on the subscription, remembered in
    ``state["available"]``. A later failure does not remove one: the probe
    also fails on a passing network or runtime error, and dropping the model
    Larry chose would leave his next voice session without a route."""
    seen = state.setdefault("available", {})
    for entry in (state.get("candidates") or {}).values():
        cert = entry.get("certification") if isinstance(entry, dict) else None
        if not isinstance(cert, dict) or not is_available_id(cert.get("model")):
            continue
        if any(isinstance(step, dict) and step.get("name") == TESTED_STEP and step.get("ok") is True
               for step in cert.get("steps") or []):
            seen[cert["model"]] = max(str(cert.get("certified_at") or ""), seen.get(cert["model"], ""))
    return [{"model": model, "tested_at": seen[model]}
            for model in sorted(seen) if is_available_id(model)][:MAX_MODELS]


def load(path: Path | None = None) -> list[str]:
    """Exact model ids from the file. Never raises; a bad file adds nothing."""
    if os.environ.get(SWITCH, "1").strip() == "0":
        return []
    path = path or AVAILABLE_PATH
    try:
        if not path.is_file() or path.is_symlink() or path.stat().st_size > MAX_BYTES:
            return []
        rows = json.loads(path.read_text(encoding="utf-8"))["models"]
        return list(dict.fromkeys(row["model"] for row in rows[:MAX_MODELS] if is_available_id(row["model"])))
    except Exception as exc:  # noqa: BLE001 - an optional file must never break routing
        logger.warning("available_models_unreadable error=%s", type(exc).__name__)
        return []


def add_available(registry: dict[str, Any], models: list[str] | None = None) -> dict[str, Any]:
    """The registry plus a profile per available model it does not have. Each
    copies the newest registered profile of its family, so endpoint, tier and
    capabilities come from config and only the exact id is new."""
    profiles = registry.get("profiles") or {}
    known = {str(profile.get("model") or "") for profile in profiles.values()}
    added: dict[str, dict[str, Any]] = {}
    for model in load() if models is None else models:
        match = _MODEL_ID.match(model)
        if match is None or model in known or model in profiles:
            continue
        siblings = []
        for profile in profiles.values():
            other = _MODEL_ID.match(str(profile.get("model") or ""))
            if other is not None and other[1] == match[1]:
                siblings.append((tuple(int(part or 0) for part in other.groups()[1:]), profile))
        if not siblings:
            continue
        added[model] = {**max(siblings, key=lambda item: item[0])[1], "name": model, "model": model,
                        "identity": f"anthropic/{model}", "discovered": True,
                        "label": f"{model} — tested by the daily model check"}
    return {**registry, "profiles": {**profiles, **added}} if added else registry
