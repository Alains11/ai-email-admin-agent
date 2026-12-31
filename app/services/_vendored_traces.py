# Vendored fallback copy. Delete once loop-core is published and depended on.
"""The Loop trace contract: structured JSONL traces shared across repos.

Every trace is a single JSON object (one per line in a ``.jsonl`` file)
with exactly these fields:

- ``trace_id``:  ``str``, uuid4 hex (32 lowercase hex characters)
- ``repo``:      ``str``, non-empty, e.g. ``"ai-email-admin-agent"``
- ``pillar``:    ``"operate"`` | ``"verify"`` | ``"govern"``
- ``event``:     ``str``, non-empty dotted name, e.g. ``"agent.request.completed"``
- ``severity``:  ``"debug"`` | ``"info"`` | ``"warning"`` | ``"error"`` |
  ``"critical"`` (default ``"info"``)
- ``payload``:   ``dict`` (default ``{}``), JSON-serializable
- ``timestamp``: ``str``, ISO-8601 UTC ending in ``Z``

This repo is the *operate* pillar; the same contract is emitted by the
verify/govern repos so traces can be joined across The Loop.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Union

PILLARS = ("operate", "verify", "govern")
SEVERITIES = ("debug", "info", "warning", "error", "critical")
TRACE_FIELDS = (
    "trace_id",
    "repo",
    "pillar",
    "event",
    "severity",
    "payload",
    "timestamp",
)
DEFAULT_TRACE_PATH = "traces.jsonl"
TRACE_PATH_ENV = "LOOP_TRACE_PATH"

_TRACE_ID_RE = re.compile(r"^[0-9a-fA-F]{32}$")
_EVENT_RE = re.compile(r"^[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)+$")

PathLike = Union[str, "os.PathLike[str]"]


def _format_timestamp(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _validate_timestamp(value: Any) -> None:
    if not isinstance(value, str) or not value.endswith("Z"):
        raise ValueError(
            f"timestamp must be an ISO-8601 UTC string ending in 'Z', got {value!r}"
        )
    try:
        datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"timestamp is not valid ISO-8601: {value!r}") from exc


def validate_trace(trace: Any) -> dict[str, Any]:
    """Validate ``trace`` against the contract; return it unchanged.

    Raises ``TypeError``/``ValueError`` on any violation: not a dict,
    missing/extra fields, malformed ``trace_id``/``timestamp``, empty
    ``repo``/``event``, non-dotted ``event``, unknown ``pillar`` or
    ``severity``, or a non-dict / non-JSON-serializable ``payload``.
    """
    if not isinstance(trace, dict):
        raise TypeError(f"trace must be a dict, got {type(trace).__name__}")
    keys = set(trace)
    expected = set(TRACE_FIELDS)
    if keys != expected:
        missing = sorted(expected - keys)
        extra = sorted(keys - expected)
        raise ValueError(
            f"trace fields must be exactly {list(TRACE_FIELDS)}; "
            f"missing={missing}, extra={extra}"
        )
    if not isinstance(trace["trace_id"], str) or not _TRACE_ID_RE.match(
        trace["trace_id"]
    ):
        raise ValueError(
            f"trace_id must be a uuid4 hex string, got {trace['trace_id']!r}"
        )
    for field in ("repo", "event"):
        value = trace[field]
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} must be a non-empty string, got {value!r}")
    if not _EVENT_RE.match(trace["event"]):
        raise ValueError(
            f"event must be a dotted name like 'agent.request.completed', "
            f"got {trace['event']!r}"
        )
    if trace["pillar"] not in PILLARS:
        raise ValueError(f"pillar must be one of {PILLARS}, got {trace['pillar']!r}")
    if trace["severity"] not in SEVERITIES:
        raise ValueError(
            f"severity must be one of {SEVERITIES}, got {trace['severity']!r}"
        )
    if not isinstance(trace["payload"], dict):
        raise TypeError(
            f"payload must be a dict, got {type(trace['payload']).__name__}"
        )
    try:
        json.dumps(trace["payload"])
    except (TypeError, ValueError) as exc:
        raise ValueError(f"payload must be JSON-serializable: {exc}") from exc
    _validate_timestamp(trace["timestamp"])
    return trace


def make_trace(
    repo: str,
    pillar: str,
    event: str,
    severity: str = "info",
    payload: dict[str, Any] | None = None,
    trace_id: str | None = None,
    timestamp: str | datetime | None = None,
) -> dict[str, Any]:
    """Build (and validate) a trace dict with exactly the contract fields."""
    if timestamp is None:
        timestamp_str = _format_timestamp(datetime.now(UTC))
    elif isinstance(timestamp, datetime):
        timestamp_str = _format_timestamp(timestamp)
    else:
        timestamp_str = timestamp
    trace = {
        "trace_id": uuid.uuid4().hex
        if trace_id is None
        else trace_id.lower()
        if isinstance(trace_id, str)
        else trace_id,
        "repo": repo,
        "pillar": pillar,
        "event": event,
        "severity": severity,
        "payload": {} if payload is None else payload,
        "timestamp": timestamp_str,
    }
    return validate_trace(trace)


def emit_trace(path: PathLike, trace: dict[str, Any]) -> dict[str, Any]:
    """Validate ``trace`` and append it as one JSON line to ``path``.

    Parent directories are created as needed. Returns the trace.
    """
    validate_trace(trace)
    target = Path(path)
    if target.parent != Path(""):
        target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(trace) + "\n")
    return trace


def safe_emit_trace(path: PathLike, trace: dict[str, Any]) -> bool:
    """Like :func:`emit_trace` but never raises; returns success.

    For action paths where tracing must not break the underlying flow.
    """
    try:
        emit_trace(path, trace)
    except Exception:  # noqa: BLE001 - tracing must never break the flow
        return False
    return True


def read_traces(path: PathLike) -> list[dict[str, Any]]:
    """Read and validate all traces from a JSONL file.

    A missing file reads as an empty list. Blank lines are skipped;
    a malformed or contract-violating line raises ``ValueError``
    naming the line number.
    """
    target = Path(path)
    if not target.exists():
        return []
    traces: list[dict[str, Any]] = []
    for lineno, line in enumerate(
        target.read_text(encoding="utf-8").splitlines(), start=1
    ):
        if not line.strip():
            continue
        try:
            traces.append(validate_trace(json.loads(line)))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"invalid trace at {target}:{lineno}: {exc}") from exc
    return traces


def trace_path_from_env() -> str:
    """Trace destination: ``$LOOP_TRACE_PATH`` or ``traces.jsonl``."""
    return os.getenv(TRACE_PATH_ENV) or DEFAULT_TRACE_PATH
