"""Tests for calendar wiring, safety gating, and graceful degradation."""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.api.models.chat import ChatRequest
from app.api.routes import chat as chat_routes
from app.integrations.calendar.base import CalendarEvent, CalendarProvider
from app.integrations.email.base import EmailProvider
from app.services.email_agent import AIService

START = "2026-12-14T15:00:00+00:00"
END = "2026-12-14T16:00:00+00:00"


def make_email_provider():
    provider = MagicMock(spec=EmailProvider)
    provider.authenticate = AsyncMock()
    provider.fetch_emails = AsyncMock(return_value=[])
    provider.draft_email = AsyncMock(return_value="draft_123")
    provider.update_label = AsyncMock()
    return provider


def make_calendar_provider():
    provider = MagicMock(spec=CalendarProvider)
    provider.authenticate = AsyncMock()
    provider.list_events = AsyncMock(
        return_value=[
            CalendarEvent(
                id="event_1",
                summary="Planning",
                start_time=datetime(2026, 12, 14, 15, tzinfo=timezone.utc),
                end_time=datetime(2026, 12, 14, 16, tzinfo=timezone.utc),
            )
        ]
    )
    provider.create_event = AsyncMock(return_value="event_2")
    provider.delete_event = AsyncMock()
    return provider


def make_service(calendar_provider=None, calendar_writes_enabled=None):
    llm = MagicMock()
    llm.bind_tools.return_value = MagicMock()
    return AIService(
        email_provider=make_email_provider(),
        calendar_provider=calendar_provider,
        llm=llm,
        calendar_writes_enabled=calendar_writes_enabled,
    )


@pytest.mark.asyncio
async def test_agent_lists_events_when_calendar_configured():
    calendar = make_calendar_provider()
    service = make_service(calendar_provider=calendar)

    result = await service.tool_list_calendar_events_impl(START, END)

    calendar.list_events.assert_awaited_once()
    assert "Planning" in result


@pytest.mark.asyncio
async def test_calendar_tools_report_unconfigured_without_provider():
    service = make_service(calendar_provider=None, calendar_writes_enabled=True)

    assert (
        await service.tool_list_calendar_events_impl(START, END)
        == "Calendar provider not configured."
    )
    assert (
        await service.tool_create_calendar_event_impl("Planning", START, END)
        == "Calendar provider not configured."
    )


@pytest.mark.asyncio
async def test_create_event_blocked_when_writes_disabled(monkeypatch):
    monkeypatch.delenv("ENABLE_CALENDAR_WRITES", raising=False)
    calendar = make_calendar_provider()
    service = make_service(calendar_provider=calendar)

    result = await service.tool_create_calendar_event_impl("Planning", START, END)

    assert "Calendar writes are disabled" in result
    assert "ENABLE_CALENDAR_WRITES=true" in result
    calendar.create_event.assert_not_awaited()


@pytest.mark.asyncio
async def test_create_event_allowed_when_writes_enabled(monkeypatch):
    monkeypatch.setenv("ENABLE_CALENDAR_WRITES", "true")
    calendar = make_calendar_provider()
    service = make_service(calendar_provider=calendar)

    result = await service.tool_create_calendar_event_impl("Planning", START, END)

    calendar.create_event.assert_awaited_once()
    event = calendar.create_event.await_args.args[0]
    assert event.summary == "Planning"
    assert "event_2" in result


@pytest.mark.asyncio
async def test_get_calendar_provider_none_when_unconfigured(monkeypatch):
    monkeypatch.delenv("GOOGLE_CALENDAR_CREDENTIALS_PATH", raising=False)
    monkeypatch.delenv("GMAIL_CREDENTIALS_PATH", raising=False)
    request = ChatRequest(message="hi", provider="outlook")

    assert await chat_routes.get_calendar_provider(request) is None


@pytest.mark.asyncio
async def test_get_calendar_provider_none_when_file_missing(monkeypatch, tmp_path):
    monkeypatch.setenv(
        "GOOGLE_CALENDAR_CREDENTIALS_PATH", str(tmp_path / "missing.json")
    )
    monkeypatch.delenv("GMAIL_CREDENTIALS_PATH", raising=False)
    request = ChatRequest(message="hi", provider="gmail")

    assert await chat_routes.get_calendar_provider(request) is None


@pytest.mark.asyncio
async def test_get_calendar_provider_none_when_auth_fails(monkeypatch, tmp_path):
    token = tmp_path / "token.json"
    token.write_text("{}")
    monkeypatch.setenv("GOOGLE_CALENDAR_CREDENTIALS_PATH", str(token))
    failing = MagicMock()
    failing.authenticate = AsyncMock(side_effect=RuntimeError("bad token"))
    monkeypatch.setattr(
        chat_routes, "GoogleCalendarProvider", MagicMock(return_value=failing)
    )
    request = ChatRequest(message="hi", provider="gmail")

    assert await chat_routes.get_calendar_provider(request) is None


@pytest.mark.asyncio
async def test_chat_route_passes_calendar_provider_to_agent(monkeypatch):
    email_provider = make_email_provider()
    calendar = make_calendar_provider()
    captured = {}

    class FakeService:
        def __init__(self, provider, calendar_provider=None, session_id="default"):
            captured["provider"] = provider
            captured["calendar_provider"] = calendar_provider
            captured["session_id"] = session_id

        async def process_request(self, message, history):
            return "ok"

    monkeypatch.setattr(chat_routes, "get_provider", lambda request: email_provider)
    monkeypatch.setattr(
        chat_routes,
        "get_calendar_provider",
        AsyncMock(return_value=calendar),
    )
    monkeypatch.setattr(chat_routes, "AIService", FakeService)

    response = await chat_routes.chat(
        ChatRequest(message="hi", provider="gmail", session_id="s1")
    )

    assert response.response == "ok"
    assert captured["provider"] is email_provider
    assert captured["calendar_provider"] is calendar
    assert captured["session_id"] == "s1"
