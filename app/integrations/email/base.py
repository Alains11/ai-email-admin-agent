from abc import ABC, abstractmethod
from pydantic import BaseModel

class EmailMessage(BaseModel):
    id: str
    subject: str
    sender: str
    body: str
    date: str
    labels: list[str] = []

class EmailProvider(ABC):
    @abstractmethod
    async def authenticate(self):
        """Handle authentication for the provider."""
        pass

    @abstractmethod
    async def fetch_emails(self, query: str | None = None, limit: int = 10) -> list[EmailMessage]:
        """Fetch emails based on a query."""
        pass

    @abstractmethod
    async def send_email(self, to: str, subject: str, body: str):
        """Send an email."""
        pass

    @abstractmethod
    async def draft_email(self, to: str, subject: str, body: str) -> str:
        """Create a draft email and return the draft ID."""
        pass

    @abstractmethod
    async def update_label(self, email_id: str, label: str, action: str = "add"):
        """Add or remove a label from an email."""
        pass
