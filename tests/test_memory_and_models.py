"""Unit tests for conversation memory and email models.

Run: python -m pytest tests/ -q
"""
from app.integrations.email.base import EmailMessage
from app.services.conversation_memory import MemoryService


def test_memory_round_trip(tmp_path):
    svc = MemoryService(db_path=str(tmp_path / "memory.db"))
    svc.save_message("s1", "user", "hello")
    svc.save_message("s1", "assistant", "hi there")
    svc.save_message("s2", "user", "other session")
    history = svc.get_history("s1")
    assert history == [
        {"role": "user", "content": "hello"},
        {"role": "assistant", "content": "hi there"},
    ]


def test_memory_history_limit(tmp_path):
    svc = MemoryService(db_path=str(tmp_path / "memory.db"))
    for i in range(5):
        svc.save_message("s1", "user", f"msg {i}")
    history = svc.get_history("s1", limit=2)
    assert [h["content"] for h in history] == ["msg 3", "msg 4"]


def test_preferences(tmp_path):
    svc = MemoryService(db_path=str(tmp_path / "memory.db"))
    assert svc.get_preference("tone") is None
    svc.set_preference("tone", "brief")
    assert svc.get_preference("tone") == "brief"
    svc.set_preference("tone", "detailed")
    assert svc.get_preference("tone") == "detailed"


def test_email_message_defaults():
    msg = EmailMessage(id="1", subject="Hi", sender="a@example.com",
                       body="body", date="2026-12-13")
    assert msg.labels == []
