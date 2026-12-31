"""The Loop wiring: registry model selection + action traces in AIService."""

import json
from unittest.mock import AsyncMock, MagicMock

import pytest

try:
    from langchain_core.messages import AIMessage

    from app.integrations.email.base import EmailMessage, EmailProvider
    from app.services.email_agent import AIService
except Exception as exc:  # noqa: BLE001 - pre-existing env issue: httpx proxy parsing
    pytest.skip(f"email agent imports unavailable: {exc}", allow_module_level=True)

from app.services.traces import read_traces


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    for name in ("LOOP_REGISTRY_URL", "LOOP_REGISTRY_FILE", "OLLAMA_MODEL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LOOP_TRACE_PATH", str(tmp_path / "traces.jsonl"))


@pytest.fixture
def mock_provider():
    provider = MagicMock(spec=EmailProvider)
    provider.fetch_emails = AsyncMock(
        return_value=[
            EmailMessage(
                id="1",
                subject="Test Email",
                sender="test@example.com",
                body="Hello world",
                date="2026-09-06",
            )
        ]
    )
    provider.draft_email = AsyncMock(return_value="draft_123")
    provider.update_label = AsyncMock()
    return provider


class FakeLLM:
    model = "fake-model"

    def bind_tools(self, tools):
        return self

    async def ainvoke(self, messages):
        return AIMessage(content="ok")


def test_registry_file_drives_model_selection(mock_provider, monkeypatch, tmp_path):
    registry = tmp_path / "registry.json"
    registry.write_text(
        json.dumps({"models": [{"model": "promoted:7b", "status": "promoted"}]}),
        encoding="utf-8",
    )
    monkeypatch.setenv("LOOP_REGISTRY_FILE", str(registry))
    service = AIService(email_provider=mock_provider)
    assert service.model_name == "promoted:7b"
    assert service.llm.model == "promoted:7b"


def test_model_selection_falls_back_to_current_default(mock_provider, monkeypatch):
    service = AIService(email_provider=mock_provider)
    assert service.model_name == "gemma3:4b"
    monkeypatch.setenv("OLLAMA_MODEL", "llama3:8b")
    service = AIService(email_provider=mock_provider)
    assert service.model_name == "llama3:8b"


@pytest.mark.asyncio
async def test_process_request_emits_action_traces(mock_provider, tmp_path):
    service = AIService(email_provider=mock_provider, llm=FakeLLM())
    assert await service.process_request("hello") == "ok"

    traces = read_traces(tmp_path / "traces.jsonl")
    assert [t["event"] for t in traces] == [
        "agent.request.started",
        "agent.request.completed",
    ]
    for trace in traces:
        assert trace["repo"] == "ai-email-admin-agent"
        assert trace["pillar"] == "operate"
        assert trace["severity"] == "info"
        assert trace["payload"]["model"] == "fake-model"
    # No message content leaks into traces.
    assert "hello" not in (tmp_path / "traces.jsonl").read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_tool_actions_emit_traces(mock_provider, tmp_path):
    service = AIService(email_provider=mock_provider, llm=FakeLLM())
    await service.tool_fetch_emails_impl()
    await service.tool_draft_reply_impl("1", "thanks")
    await service.tool_update_label_impl("1", "recruiter")

    traces = read_traces(tmp_path / "traces.jsonl")
    assert [t["event"] for t in traces] == [
        "email.fetch.completed",
        "email.draft_reply.created",
        "email.label.updated",
    ]
    assert traces[0]["payload"]["result_count"] == 1
    assert traces[1]["payload"]["draft_id"] == "draft_123"


@pytest.mark.asyncio
async def test_trace_failure_never_breaks_flow(mock_provider, monkeypatch, tmp_path):
    # Point traces at a directory: every emit fails, flow must not.
    monkeypatch.setenv("LOOP_TRACE_PATH", str(tmp_path))
    service = AIService(email_provider=mock_provider, llm=FakeLLM())
    assert await service.process_request("hello") == "ok"
    emails = await service.tool_fetch_emails_impl()
    assert emails[0]["subject"] == "Test Email"
