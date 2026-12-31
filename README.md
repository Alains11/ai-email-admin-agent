# AI Email Admin Agent

A local-first AI assistant for email and calendar workflows that **drafts replies for your review instead of sending them** — across Gmail, Outlook, and Yahoo, behind one provider interface.

Most email agents optimize for autonomy. This one optimizes for trust: the agent can read, search, label, and draft, but sending is disabled by design, the system prompt forbids inventing inbox or calendar results, and the model runs locally via [Ollama](https://ollama.com) so mailbox content never leaves your machine for inference. If the local model is offline, a deterministic fallback still handles essential requests (fetch inbox, draft a reply) instead of failing outright.

Built with FastAPI, LangGraph tool-calling, and SQLite conversation memory.

## Features

- **Draft-only replies** — the agent creates drafts (`draft_reply` tool); there is no send tool exposed to the model, and the system prompt says so explicitly.
- **Three email providers, one interface** — Gmail (Google API + OAuth), Outlook (Microsoft Graph + MSAL device flow), and Yahoo (IMAP/SMTP with an app password) all implement the same async `EmailProvider` abstraction: authenticate, fetch, draft, label.
- **Google Calendar integration** — the HTTP chat route wires a `GoogleCalendarProvider` into the agent when Google credentials are configured, so `list_calendar_events` works over the API. Creating events is gated behind `ENABLE_CALENDAR_WRITES` (default `false`); there is no delete tool. If calendar credentials are missing or authentication fails, email features keep working and the calendar tools report "Calendar provider not configured."
- **Local LLM via Ollama** — LangGraph state graph with tool calling; model is configurable (`OLLAMA_MODEL`, default `gemma3:4b`), temperature 0 for predictable behavior.
- **Offline fallback** — when the model is unreachable, regex-based handling still fetches your inbox and drafts replies, and tells you plainly when it can't help.
- **Persistent conversation memory** — per-session chat history and user preferences in SQLite (`agent_memory.db`), so context survives restarts.
- **Optional proactive worker** — a background monitor (off by default) that polls Gmail every 5 minutes and asks the agent whether new mail needs a draft reply or a calendar event. Lifecycle-managed by FastAPI with clean shutdown.
- **Two ways in** — a FastAPI HTTP API (`/api/v1/chat`, `/api/v1/status`) and an interactive terminal client (`scripts/chat_cli.py`).
- **Request timeouts** — middleware caps requests at 30 seconds with a clean 504 instead of hanging.

## Architecture

```mermaid
flowchart TD
    CLI["Terminal client<br/>scripts/chat_cli.py"] --> API
    Client["HTTP client"] --> API["FastAPI app<br/>app/main.py + app/api/"]
    API --> Agent["AIService (LangGraph)<br/>app/services/email_agent.py"]
    Agent --> Tools["Tools: fetch_emails · draft_reply<br/>update_label · calendar events"]
    Tools --> Email["EmailProvider interface"]
    Email --> Gmail["Gmail<br/>Google API"]
    Email --> Outlook["Outlook<br/>Microsoft Graph"]
    Email --> Yahoo["Yahoo<br/>IMAP / SMTP"]
    Tools --> Calendar["CalendarProvider interface<br/>(Google Calendar impl.)"]
    Agent --> Memory[("SQLite memory<br/>chat history + preferences")]
    Agent --> Ollama["Ollama (local LLM)<br/>default gemma3:4b"]
    Worker["Proactive inbox worker<br/>(optional, Gmail)"] --> Agent
```

The layering is deliberate: routes only translate HTTP to service calls, the agent only talks to provider interfaces, and each provider owns its own auth and transport quirks (OAuth tokens, MSAL device flow, IMAP folders). Adding a fourth mailbox means writing one adapter, not touching the agent.

## Quickstart

### Prerequisites

- Python 3.12+ (CI runs 3.12–3.14)
- [Ollama](https://ollama.com) running locally with the configured model pulled:

  ```bash
  ollama pull gemma3:4b   # or set OLLAMA_MODEL to a model you have
  ```

- Credentials for at least one provider (see Configuration below)

### Install

```bash
git clone https://github.com/Alains11/ai-email-admin-agent.git
cd ai-email-admin-agent
pip install -e ".[dev]"        # or: pip install -r requirements.txt
cp .env.example .env           # then fill in your provider settings
```

### Provider setup

**Gmail** — create an OAuth client in Google Cloud Console, save the client secrets as `credentials.json` in the repo root, then bootstrap a token:

```bash
python scripts/google_oauth.py   # writes token.json (gmail.modify + calendar.events scopes)
```

Point `GMAIL_CREDENTIALS_PATH` at the resulting authorized-user file (`token.json`). The same token file is reused for Google Calendar; set `GOOGLE_CALENDAR_CREDENTIALS_PATH` only if you keep a separate calendar token. Existing users: re-run `python scripts/google_oauth.py` (deleting the old `token.json` first) so the token includes the `calendar.events` scope — older tokens minted with only `gmail.modify` cannot call the Calendar API.

**Outlook** — register an app in Microsoft Entra ID with delegated `Mail.ReadWrite` permission, then set `OUTLOOK_CLIENT_ID` and `OUTLOOK_TENANT_ID`. First run uses the MSAL device flow and prints a code to enter in your browser.

**Yahoo** — generate an app password in Yahoo account security, then set `YAHOO_USER` and `YAHOO_PASSWORD`. (Yahoo has no Gmail-style labels; the label tool reports that instead of pretending.)

Credentials can also be passed per-request in the API payload, which takes precedence over environment variables.

### Run

```bash
uvicorn app.main:app --reload     # API on http://127.0.0.1:8000
python scripts/chat_cli.py        # interactive terminal client (separate shell)
```

### Example API request

```bash
curl -X POST http://127.0.0.1:8000/api/v1/chat \
  -H "Content-Type: application/json" \
  -d '{
    "message": "Show me my latest emails and draft a reply to the most urgent one",
    "provider": "gmail",
    "session_id": "default"
  }'
```

```json
{ "response": "Inbox emails:\n- ..." }
```

`provider` is one of `gmail`, `outlook`, `yahoo`. Optional fields: `credentials` (per-request overrides), `session_id` (memory partition), and `history` (prior turns). `GET /api/v1/status` returns a health check.

## Configuration

All configuration is via environment variables (loaded from `.env` by `python-dotenv`). See [`.env.example`](.env.example) for a copy-paste starting point.

| Variable | Default | Purpose |
| --- | --- | --- |
| `OLLAMA_MODEL` | `gemma3:4b` | Local Ollama model used by the agent |
| `ENABLE_PROACTIVE_WORKER` | `false` | Set to `true` to start the background Gmail inbox monitor |
| `GMAIL_CREDENTIALS_PATH` | `credentials.json` (API) / `token.json` (worker) | Path to the Google authorized-user token file; also used for Calendar unless overridden below |
| `GOOGLE_CALENDAR_CREDENTIALS_PATH` | _(falls back to `GMAIL_CREDENTIALS_PATH`)_ | Optional separate Google authorized-user token file for Calendar |
| `ENABLE_CALENDAR_WRITES` | `false` | Set to `true` to let the agent create calendar events; listing events works either way |
| `OUTLOOK_CLIENT_ID` | _(empty)_ | Microsoft Entra app (client) ID for Outlook |
| `OUTLOOK_TENANT_ID` | _(empty)_ | Microsoft Entra tenant ID for Outlook |
| `YAHOO_USER` | _(empty)_ | Yahoo email address |
| `YAHOO_PASSWORD` | _(empty)_ | Yahoo app password (not your account password) |

`.env`, `credentials.json`, `token.json`, and `agent_memory.db` are all git-ignored — secrets and mailbox-derived data stay local.

## Safety and design decisions

- **Calendar writes are opt-in.** Listing events is read-only and available once Google credentials are configured, but creating an event requires `ENABLE_CALENDAR_WRITES=true`. With writes disabled (the default), the create tool explains that instead of writing, and no delete tool is exposed to the model.
- **Draft-only, always.** The provider interface includes `send_email`, but the agent is never given a send tool. Every reply lands in Drafts for a human to review and send. This is the core product decision: an assistant that can misread tone shouldn't be able to hit send.
- **No invented results.** The system prompt requires tool use for inbox/calendar facts and forbids fabricating them; after a tool result, the agent answers directly and briefly.
- **Local-first inference.** The LLM runs on your machine via Ollama. Email content is sent to your provider's API (unavoidable) but not to a third-party model API.
- **Graceful degradation.** If Ollama is down, deterministic fallback logic handles fetch/draft requests and says so honestly rather than hallucinating a response.
- **No API authentication — by design, for now.** This is a single-user local tool; the API assumes it runs on localhost for its owner. Don't expose it to a network without adding auth first (the open `POST /worker/stop` endpoint is the obvious example of why).
- **Least-privilege CI.** The GitHub Actions workflow runs with `permissions: contents: read`.

## Development

```bash
pip install -e ".[dev]"
pre-commit install              # trailing-whitespace, YAML, large-file, ruff (E9/F)
python -m pytest tests/ -q      # agent service + memory/model tests
```

GitHub Actions runs the pre-commit hooks, the full test suite, and an app-import check on every push and pull request. Dependencies are declared in `pyproject.toml` with compatible-release bounds; `requirements.txt` is a shim that installs the same thing.

## Project layout

```text
app/
  main.py                    FastAPI entry point, lifespan, timeout middleware
  api/
    routes/chat.py           POST /chat, GET /status, provider selection
    models/chat.py           Pydantic request/response models
  integrations/
    email/                   Gmail, Outlook, Yahoo adapters + base interface
    calendar/                Google Calendar adapter + base interface
  services/
    email_agent.py           LangGraph agent, tools, offline fallback
    conversation_memory.py   SQLite chat history + preferences
  workers/
    inbox_monitor.py         Optional proactive inbox monitor
scripts/
  chat_cli.py                Interactive terminal client
  google_oauth.py            Google OAuth token bootstrap
tests/
  services/test_email_agent.py
  test_calendar_wiring.py
  test_memory_and_models.py
```

## License

MIT — see [LICENSE](LICENSE).
