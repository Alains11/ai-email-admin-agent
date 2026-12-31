# Vendored fallback copy. Delete once loop-core is published and depended on.
"""Registry-driven model selection for The Loop (operate pillar).

The model this agent runs is chosen from the model registry produced by
the govern pillar (ai-model-retrain-pipeline), so a newly promoted model
is picked up without a code or config change here:

- ``LOOP_REGISTRY_URL``: base URL of the registry service; the active
  model is fetched from ``GET {url}/api/registry/active`` (a URL already
  ending in that path is used as-is).
- ``LOOP_REGISTRY_FILE``: path to a JSON file with the same payload,
  for local/offline use.

Only gate-passed / promoted models are eligible. Registry payload
shapes are intentionally flexible (the registry schema is still
settling), so all of these are understood:

- ``{"model": "gemma3:4b", "status": "promoted"}`` (also ``name`` /
  ``model_name`` / ``id`` / ``ollama_model`` for the name, ``state`` /
  ``stage`` for the status, boolean ``gate_passed`` / ``promoted``)
- ``{"active": {...entry...}}`` or ``{"active_model": "gemma3:4b"}``
- ``{"models": [...entries...]}`` (also ``entries`` / ``registry`` /
  ``data``), or a bare list of entries

A single-object payload (top-level entry, or under ``active``) is the
registry's own active selection, so it is accepted unless it carries an
explicitly disqualifying status (e.g. ``candidate``, ``rejected``).
Entries in a list must carry positive evidence of having passed the
gate: an eligible status (``promoted``, ``gate_passed``, ``passed``,
``approved``, ``active``, ``production``, ``live``) or a true
``gate_passed``/``promoted`` flag. Among eligible entries, promoted
beats merely gate-passed, then the latest promotion/update timestamp.

Any failure — no registry configured, unreachable URL, unreadable or
malformed file, no eligible model — falls back to the current default:
``$OLLAMA_MODEL`` or ``gemma3:4b``. Selection never raises.
"""

from __future__ import annotations

import json
import os
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

REGISTRY_URL_ENV = "LOOP_REGISTRY_URL"
REGISTRY_FILE_ENV = "LOOP_REGISTRY_FILE"
REGISTRY_ACTIVE_PATH = "/api/registry/active"
DEFAULT_MODEL = "gemma3:4b"
DEFAULT_TIMEOUT_SECONDS = 5.0

_NAME_KEYS = ("model", "model_name", "name", "ollama_model", "id")
_STATUS_KEYS = ("status", "state", "stage")
_FLAG_KEYS = ("gate_passed", "promoted", "passed_gate", "is_promoted", "is_active")
_TIMESTAMP_KEYS = ("promoted_at", "updated_at", "created_at", "timestamp")
_LIST_KEYS = ("models", "entries", "registry", "data", "items")

# Higher rank wins when several entries are eligible.
_ELIGIBLE_STATUSES = {
    "promoted": 3,
    "production": 3,
    "prod": 3,
    "live": 3,
    "active": 2,
    "gate_passed": 2,
    "gate-passed": 2,
    "passed": 2,
    "approved": 2,
}
_DISQUALIFYING_STATUSES = {
    "candidate",
    "draft",
    "training",
    "evaluating",
    "pending",
    "failed",
    "gate_failed",
    "gate-failed",
    "rejected",
    "archived",
    "deprecated",
    "retired",
    "inactive",
}


def _entry_name(entry: dict[str, Any]) -> str | None:
    for key in _NAME_KEYS:
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _entry_status(entry: dict[str, Any]) -> str | None:
    for key in _STATUS_KEYS:
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip().lower()
    return None


def _entry_gate_flag(entry: dict[str, Any]) -> bool | None:
    """True/False if the entry carries an explicit gate/promotion flag."""
    for key in _FLAG_KEYS:
        value = entry.get(key)
        if isinstance(value, bool):
            return value
    for key in ("gate", "gates"):
        nested = entry.get(key)
        if isinstance(nested, dict):
            for flag in ("passed", "gate_passed", "promoted"):
                value = nested.get(flag)
                if isinstance(value, bool):
                    return value
    return None


def _entry_rank(entry: dict[str, Any], *, require_evidence: bool) -> int | None:
    """Eligibility rank for an entry, or None if it must not be selected."""
    status = _entry_status(entry)
    flag = _entry_gate_flag(entry)
    if status in _DISQUALIFYING_STATUSES or flag is False:
        return None
    if status in _ELIGIBLE_STATUSES:
        return _ELIGIBLE_STATUSES[status]
    if flag is True:
        return 2
    if status is not None:
        # An unrecognized status is not evidence of passing the gate.
        return None
    # No status information at all: only acceptable for a payload that
    # is itself the registry's active selection, not a list entry.
    return None if require_evidence else 1


def _entry_timestamp(entry: dict[str, Any]) -> str:
    for key in _TIMESTAMP_KEYS:
        value = entry.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def _select_from_entries(
    entries: list[Any], *, require_evidence: bool
) -> str | None:
    best: tuple[int, str, str] | None = None
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        name = _entry_name(entry)
        if name is None:
            continue
        rank = _entry_rank(entry, require_evidence=require_evidence)
        if rank is None:
            continue
        candidate = (rank, _entry_timestamp(entry), name)
        if best is None or candidate[:2] > best[:2]:
            best = candidate
    return best[2] if best else None


def registry_model(payload: Any) -> str | None:
    """Extract the eligible (gate-passed/promoted) model from a payload.

    Pure parsing over the flexible shapes described in the module
    docstring; returns ``None`` when nothing eligible is present.
    """
    if isinstance(payload, list):
        return _select_from_entries(payload, require_evidence=True)
    if not isinstance(payload, dict):
        return None

    active = payload.get("active")
    if isinstance(active, dict):
        selected = _select_from_entries([active], require_evidence=False)
        if selected:
            return selected
    elif isinstance(active, str) and active.strip():
        return active.strip()
    active_model = payload.get("active_model")
    if isinstance(active_model, str) and active_model.strip():
        return active_model.strip()
    if isinstance(active_model, dict):
        selected = _select_from_entries([active_model], require_evidence=False)
        if selected:
            return selected

    for key in _LIST_KEYS:
        entries = payload.get(key)
        if isinstance(entries, list):
            selected = _select_from_entries(entries, require_evidence=True)
            if selected:
                return selected

    # Top-level single entry: the registry's active selection.
    return _select_from_entries([payload], require_evidence=False)


def registry_active_url(base_url: str) -> str:
    """Full ``/api/registry/active`` URL for a configured base URL."""
    url = base_url.strip().rstrip("/")
    if url.endswith(REGISTRY_ACTIVE_PATH):
        return url
    return url + REGISTRY_ACTIVE_PATH


def _fetch_json(url: str, timeout: float) -> Any:
    """GET ``url`` and parse JSON. Seam for tests; may raise."""
    request = urllib.request.Request(
        url, headers={"Accept": "application/json"}
    )
    # The registry is a local/internal service; env proxies must not
    # intercept (or break) the lookup.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def select_model(
    default: str | None = None,
    *,
    registry_url: str | None = None,
    registry_file: str | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    fetch_json: Callable[[str, float], Any] | None = None,
) -> str:
    """Return the registry's gate-passed/promoted model, or the fallback.

    Tries ``LOOP_REGISTRY_URL`` first, then ``LOOP_REGISTRY_FILE``
    (explicit arguments override the environment), and finally falls
    back to ``default``, else ``$OLLAMA_MODEL``, else ``gemma3:4b`` —
    the pre-registry behavior. Never raises.
    """
    fallback = default or os.getenv("OLLAMA_MODEL") or DEFAULT_MODEL
    url = registry_url if registry_url is not None else os.getenv(REGISTRY_URL_ENV)
    file = (
        registry_file if registry_file is not None else os.getenv(REGISTRY_FILE_ENV)
    )

    if url:
        try:
            payload = (fetch_json or _fetch_json)(
                registry_active_url(url), timeout
            )
            selected = registry_model(payload)
            if selected:
                return selected
        except Exception:  # noqa: BLE001,S110 - registry must never break selection
            pass  # fall through to file / default

    if file:
        try:
            payload = json.loads(Path(file).read_text(encoding="utf-8"))
            selected = registry_model(payload)
            if selected:
                return selected
        except Exception:  # noqa: BLE001,S110 - registry must never break selection
            pass  # fall through to default

    return fallback
