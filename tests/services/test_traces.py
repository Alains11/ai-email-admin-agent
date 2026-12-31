"""Tests for The Loop trace contract (app/services/traces.py)."""

import json
import re
from datetime import UTC, datetime

import pytest

from app.services.traces import (
    TRACE_FIELDS,
    emit_trace,
    make_trace,
    read_traces,
    safe_emit_trace,
    trace_path_from_env,
    validate_trace,
)

REPO = "ai-email-admin-agent"


def test_make_trace_defaults_and_exact_fields():
    trace = make_trace(REPO, "operate", "agent.request.completed")
    assert list(trace) == list(TRACE_FIELDS)
    assert re.fullmatch(r"[0-9a-f]{32}", trace["trace_id"])
    assert trace["repo"] == REPO
    assert trace["pillar"] == "operate"
    assert trace["event"] == "agent.request.completed"
    assert trace["severity"] == "info"
    assert trace["payload"] == {}
    assert trace["timestamp"].endswith("Z")
    # Round-trips through ISO-8601 parsing.
    datetime.fromisoformat(trace["timestamp"])


def test_make_trace_explicit_values():
    trace = make_trace(
        REPO,
        "verify",
        "gate.check.passed",
        severity="warning",
        payload={"score": 0.9},
        trace_id="A" * 32,
        timestamp=datetime(2026, 12, 30, 12, 0, tzinfo=UTC),
    )
    assert trace["trace_id"] == "a" * 32
    assert trace["severity"] == "warning"
    assert trace["payload"] == {"score": 0.9}
    assert trace["timestamp"] == "2026-12-30T12:00:00Z"


def test_make_trace_unique_ids():
    ids = {make_trace(REPO, "govern", "model.promoted")["trace_id"] for _ in range(50)}
    assert len(ids) == 50


@pytest.mark.parametrize("pillar", ["ops", "", "OPERATE", None, 1])
def test_invalid_pillar_rejected(pillar):
    with pytest.raises(ValueError):
        make_trace(REPO, pillar, "agent.request.completed")


@pytest.mark.parametrize("severity", ["warn", "", "INFO", None])
def test_invalid_severity_rejected(severity):
    with pytest.raises(ValueError):
        make_trace(REPO, "operate", "agent.request.completed", severity=severity)


@pytest.mark.parametrize("payload", [[], "x", 1, ("a",)])
def test_non_dict_payload_rejected(payload):
    with pytest.raises(TypeError):
        make_trace(REPO, "operate", "agent.request.completed", payload=payload)


def test_non_json_payload_rejected():
    with pytest.raises(ValueError):
        make_trace(
            REPO, "operate", "agent.request.completed", payload={"when": object()}
        )


@pytest.mark.parametrize("repo,event", [("", "a.b"), ("  ", "a.b"), (REPO, ""), (REPO, " ")])
def test_empty_repo_or_event_rejected(repo, event):
    with pytest.raises(ValueError):
        make_trace(repo, "operate", event)


@pytest.mark.parametrize("event", ["nodots", ".leading", "trailing.", "a..b", "a b.c"])
def test_non_dotted_event_rejected(event):
    with pytest.raises(ValueError):
        make_trace(REPO, "operate", event)


@pytest.mark.parametrize("trace_id", ["xyz", "a" * 31, "g" * 32, 123])
def test_invalid_trace_id_rejected(trace_id):
    with pytest.raises(ValueError):
        make_trace(REPO, "operate", "a.b", trace_id=trace_id)


@pytest.mark.parametrize(
    "timestamp", ["2026-12-30T12:00:00+00:00", "not-a-dateZ", "2026-12-30", 123]
)
def test_invalid_timestamp_rejected(timestamp):
    with pytest.raises(ValueError):
        make_trace(REPO, "operate", "a.b", timestamp=timestamp)


def test_validate_trace_missing_and_extra_fields():
    trace = make_trace(REPO, "operate", "a.b")
    assert validate_trace(trace) is trace
    with pytest.raises(ValueError):
        validate_trace({k: v for k, v in trace.items() if k != "payload"})
    with pytest.raises(ValueError):
        validate_trace({**trace, "extra": 1})
    with pytest.raises(TypeError):
        validate_trace(["not", "a", "dict"])


def test_emit_and_read_round_trip(tmp_path):
    path = tmp_path / "nested" / "traces.jsonl"
    first = make_trace(REPO, "operate", "agent.request.started", payload={"n": 1})
    second = make_trace(REPO, "operate", "agent.request.completed", severity="error")
    emit_trace(path, first)
    emit_trace(path, second)
    lines = path.read_text(encoding="utf-8").strip().splitlines()
    assert [json.loads(line) for line in lines] == [first, second]
    assert read_traces(path) == [first, second]


def test_emit_rejects_invalid_trace(tmp_path):
    with pytest.raises(ValueError):
        emit_trace(tmp_path / "t.jsonl", {"repo": REPO})
    assert not (tmp_path / "t.jsonl").exists()


def test_read_traces_missing_file_and_blank_lines(tmp_path):
    assert read_traces(tmp_path / "missing.jsonl") == []
    path = tmp_path / "t.jsonl"
    trace = make_trace(REPO, "operate", "a.b")
    path.write_text("\n" + json.dumps(trace) + "\n\n", encoding="utf-8")
    assert read_traces(path) == [trace]


def test_read_traces_invalid_line_raises(tmp_path):
    path = tmp_path / "t.jsonl"
    path.write_text('{"repo": "x"}\n', encoding="utf-8")
    with pytest.raises(ValueError, match=":1"):
        read_traces(path)


def test_safe_emit_never_raises(tmp_path):
    trace = make_trace(REPO, "operate", "a.b")
    assert safe_emit_trace(tmp_path / "t.jsonl", trace) is True
    # A directory as the target, and an invalid trace, both fail soft.
    assert safe_emit_trace(tmp_path, trace) is False
    assert safe_emit_trace(tmp_path / "t.jsonl", {"bad": True}) is False


def test_trace_path_from_env(monkeypatch, tmp_path):
    monkeypatch.delenv("LOOP_TRACE_PATH", raising=False)
    assert trace_path_from_env() == "traces.jsonl"
    monkeypatch.setenv("LOOP_TRACE_PATH", str(tmp_path / "custom.jsonl"))
    assert trace_path_from_env() == str(tmp_path / "custom.jsonl")
