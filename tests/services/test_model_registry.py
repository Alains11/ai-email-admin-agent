"""Tests for registry-driven model selection (app/services/model_registry.py)."""

import json

import pytest

from app.services.model_registry import (
    registry_active_url,
    registry_model,
    select_model,
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("LOOP_REGISTRY_URL", "LOOP_REGISTRY_FILE", "OLLAMA_MODEL"):
        monkeypatch.delenv(name, raising=False)


def write_registry(tmp_path, payload):
    path = tmp_path / "registry.json"
    path.write_text(
        payload if isinstance(payload, str) else json.dumps(payload),
        encoding="utf-8",
    )
    return str(path)


# --- payload shapes -------------------------------------------------------


@pytest.mark.parametrize(
    "payload,expected",
    [
        ({"model": "m1", "status": "promoted"}, "m1"),
        ({"name": "m1", "state": "gate_passed"}, "m1"),
        ({"model_name": "m1", "gate_passed": True}, "m1"),
        ({"id": "m1", "promoted": True}, "m1"),
        ({"model": "m1", "gate": {"passed": True}}, "m1"),
        # Single-object payload = the registry's active selection.
        ({"model": "m1"}, "m1"),
        ({"active": {"model": "m1"}}, "m1"),
        ({"active": {"model": "m1", "status": "promoted"}}, "m1"),
        ({"active_model": "m1"}, "m1"),
        ({"active_model": {"name": "m1"}}, "m1"),
        ({"active": "m1"}, "m1"),
        # List shapes: only gate-passed/promoted entries are eligible.
        (
            {"models": [
                {"model": "cand", "status": "candidate"},
                {"model": "m1", "status": "promoted"},
            ]},
            "m1",
        ),
        (
            [{"model": "m1", "gate_passed": True}, {"model": "cand"}],
            "m1",
        ),
        (
            {"entries": [{"model": "m1", "status": "gate-passed"}]},
            "m1",
        ),
        # Promoted beats gate-passed; latest promotion wins ties.
        (
            {"models": [
                {"model": "gated", "status": "gate_passed"},
                {"model": "m1", "status": "promoted"},
            ]},
            "m1",
        ),
        (
            {"models": [
                {"model": "old", "status": "promoted",
                 "promoted_at": "2026-01-01T00:00:00Z"},
                {"model": "m1", "status": "promoted",
                 "promoted_at": "2026-12-01T00:00:00Z"},
            ]},
            "m1",
        ),
    ],
)
def test_registry_model_shapes(payload, expected):
    assert registry_model(payload) == expected


@pytest.mark.parametrize(
    "payload",
    [
        None,
        "m1",
        42,
        {},
        {"models": []},
        {"model": "m1", "status": "rejected"},
        {"model": "m1", "status": "candidate"},
        {"model": "m1", "gate_passed": False},
        {"active": {"model": "m1", "status": "failed"}},
        # List entries need positive gate evidence.
        {"models": [{"model": "m1"}, {"model": "m2", "status": "mystery"}]},
        {"models": [{"status": "promoted"}]},  # no name
    ],
)
def test_registry_model_nothing_eligible(payload):
    assert registry_model(payload) is None


# --- select_model: file ---------------------------------------------------


def test_select_from_file_env(monkeypatch, tmp_path):
    path = write_registry(
        tmp_path, {"models": [{"model": "reg-model", "status": "promoted"}]}
    )
    monkeypatch.setenv("LOOP_REGISTRY_FILE", path)
    assert select_model() == "reg-model"


def test_select_file_failures_fall_back(tmp_path):
    assert select_model(registry_file=str(tmp_path / "missing.json")) == "gemma3:4b"
    bad = write_registry(tmp_path, "{not json")
    assert select_model(registry_file=bad) == "gemma3:4b"
    ineligible = write_registry(
        tmp_path, {"models": [{"model": "cand", "status": "candidate"}]}
    )
    assert select_model(registry_file=ineligible) == "gemma3:4b"


# --- select_model: URL ----------------------------------------------------


def test_registry_active_url():
    assert registry_active_url("http://localhost:8000") == (
        "http://localhost:8000/api/registry/active"
    )
    assert registry_active_url("http://localhost:8000/") == (
        "http://localhost:8000/api/registry/active"
    )
    assert registry_active_url("http://localhost:8000/api/registry/active") == (
        "http://localhost:8000/api/registry/active"
    )


def test_select_from_url_env(monkeypatch):
    monkeypatch.setenv("LOOP_REGISTRY_URL", "http://registry.local:9000")
    seen = {}

    def fake_fetch(url, timeout):
        seen["url"] = url
        return {"model": "url-model", "status": "promoted"}

    assert select_model(fetch_json=fake_fetch) == "url-model"
    assert seen["url"] == "http://registry.local:9000/api/registry/active"


def test_url_failure_falls_back_to_file_then_default(tmp_path):
    def boom(url, timeout):
        raise OSError("unreachable")

    path = write_registry(tmp_path, {"model": "file-model", "status": "promoted"})
    assert (
        select_model(
            registry_url="http://registry.local",
            registry_file=path,
            fetch_json=boom,
        )
        == "file-model"
    )
    assert (
        select_model(registry_url="http://registry.local", fetch_json=boom)
        == "gemma3:4b"
    )


def test_url_ineligible_falls_back_to_file(tmp_path):
    path = write_registry(tmp_path, {"model": "file-model", "status": "promoted"})
    assert (
        select_model(
            registry_url="http://registry.local",
            registry_file=path,
            fetch_json=lambda url, timeout: {"model": "cand", "status": "candidate"},
        )
        == "file-model"
    )


# --- select_model: fallback default ---------------------------------------


def test_fallback_is_current_default(monkeypatch):
    assert select_model() == "gemma3:4b"
    monkeypatch.setenv("OLLAMA_MODEL", "llama3:8b")
    assert select_model() == "llama3:8b"
    assert select_model(default="explicit:1b") == "explicit:1b"
