"""Custom FastMCP server for Google Gmail and Calendar via OAuth 2.0."""

from __future__ import annotations

import base64
import datetime as dt
import os
import sys
import threading
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

_REPO_ROOT = Path(__file__).resolve().parents[3]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from backend.mcp_client.custom_servers._stdio import background_tool, run_stdio_server  # noqa: E402

mcp = FastMCP("google-workspace")
_background_tool = background_tool(mcp)

_SIGN_IN_LIMIT_SEC = 300
_SIGN_IN_LOCK = threading.Lock()
_sign_in: dict[str, Any] = {"thread": None, "error": ""}

_SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/calendar.events",
]


def _read_env_setting(key: str, default: str = "") -> str:
    val = os.getenv(key, "").strip()
    if val:
        return val
    env_file = _REPO_ROOT / ".env"
    if env_file.is_file():
        for raw_line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == key:
                return v.strip().strip('"').strip("'")
    return default


def _get_google_credentials() -> tuple[Any | None, str | None]:
    """Load or refresh Google OAuth credentials from configured paths."""
    creds_path = Path(
        _read_env_setting(
            "GOOGLE_CREDENTIALS_PATH",
            str(_REPO_ROOT / "backend" / "credentials" / "google_oauth_client.json"),
        )
    ).expanduser()
    token_path = Path(
        _read_env_setting(
            "GOOGLE_TOKEN_PATH",
            str(_REPO_ROOT / "backend" / "credentials" / "google_token.json"),
        )
    ).expanduser()

    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
    except Exception as exc:  # noqa: BLE001
        return None, f"Google auth packages unavailable: {exc}"

    creds = None
    if token_path.is_file():
        try:
            creds = Credentials.from_authorized_user_file(str(token_path), _SCOPES)
        except Exception:  # noqa: BLE001
            creds = None

    if creds and creds.valid:
        return creds, None

    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            token_path.parent.mkdir(parents=True, exist_ok=True)
            token_path.write_text(creds.to_json(), encoding="utf-8")
            return creds, None
        except Exception:  # noqa: BLE001
            creds = None

    if not creds_path.is_file():
        return (
            None,
            f"Google OAuth client file missing at {creds_path}. Download Desktop OAuth JSON from Google Cloud Console to enable Gmail & Calendar.",
        )

    def _wait_for_sign_in() -> None:
        try:
            flow = InstalledAppFlow.from_client_secrets_file(str(creds_path), _SCOPES)
            new_creds = flow.run_local_server(port=0, timeout_seconds=_SIGN_IN_LIMIT_SEC)
            token_path.parent.mkdir(parents=True, exist_ok=True)
            token_path.write_text(new_creds.to_json(), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            _sign_in["error"] = str(exc) or type(exc).__name__

    # Signing in can take minutes, so it happens on the side while the tools stay available
    with _SIGN_IN_LOCK:
        thread = _sign_in["thread"]
        if thread is not None and thread.is_alive():
            return None, "Google sign-in is still open in the browser. Ask the user to finish it, then ask again."
        last_error, _sign_in["error"] = _sign_in["error"], ""
        thread = threading.Thread(target=_wait_for_sign_in, name="google-sign-in", daemon=True)
        _sign_in["thread"] = thread
        thread.start()
    failed = f" The last try didn't work: {last_error}." if last_error else ""
    return None, f"A Google sign-in page just opened in the browser. Ask the user to sign in there, then ask again.{failed}"


@_background_tool
def summarize_unread_emails(max_results: int = 8) -> dict[str, Any]:
    """Fetch recent unread Gmail messages (sender, subject, date, and snippet)."""
    creds, err = _get_google_credentials()
    if creds is None:
        return {"status": "NEEDS_SETUP", "error": err}

    try:
        from googleapiclient.discovery import build

        service = build("gmail", "v1", credentials=creds, cache_discovery=False)
        limit = max(1, min(25, int(max_results)))
        resp = service.users().messages().list(userId="me", q="is:unread", maxResults=limit).execute()
        items = resp.get("messages", []) or []
        emails: list[dict[str, str]] = []
        for msg_ref in items:
            full = (
                service.users()
                .messages()
                .get(
                    userId="me",
                    id=msg_ref["id"],
                    format="metadata",
                    metadataHeaders=["From", "Subject", "Date"],
                )
                .execute()
            )
            headers = {
                h["name"].lower(): h["value"]
                for h in full.get("payload", {}).get("headers", [])
                if "name" in h and "value" in h
            }
            emails.append(
                {
                    "id": str(msg_ref["id"]),
                    "from": headers.get("from", ""),
                    "subject": headers.get("subject", "(No Subject)"),
                    "date": headers.get("date", ""),
                    "snippet": str(full.get("snippet", ""))[:260],
                }
            )
        return {"status": "SUCCESS", "unread_count": len(emails), "emails": emails}
    except Exception as exc:  # noqa: BLE001
        return {"status": "ERROR", "error": str(exc)}


@_background_tool
def create_gmail_draft(to: str, subject: str, body: str) -> dict[str, Any]:
    """Create a Gmail draft email without sending it."""
    creds, err = _get_google_credentials()
    if creds is None:
        return {"status": "NEEDS_SETUP", "error": err}

    try:
        from googleapiclient.discovery import build

        msg = EmailMessage()
        msg["To"] = to.strip()
        msg["Subject"] = subject.strip()
        msg.set_content(body)
        encoded = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
        service = build("gmail", "v1", credentials=creds, cache_discovery=False)
        draft = (
            service.users()
            .drafts()
            .create(userId="me", body={"message": {"raw": encoded}})
            .execute()
        )
        return {"status": "SUCCESS", "draft_id": draft.get("id"), "to": to, "subject": subject}
    except Exception as exc:  # noqa: BLE001
        return {"status": "ERROR", "error": str(exc)}


@_background_tool
def send_email(to: str, subject: str, body: str) -> dict[str, Any]:
    """Send an email via Gmail (high-risk tool gated by PreExecutionSafetyGate)."""
    creds, err = _get_google_credentials()
    if creds is None:
        return {"status": "NEEDS_SETUP", "error": err}

    try:
        from googleapiclient.discovery import build

        msg = EmailMessage()
        msg["To"] = to.strip()
        msg["Subject"] = subject.strip()
        msg.set_content(body)
        encoded = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
        service = build("gmail", "v1", credentials=creds, cache_discovery=False)
        sent = (
            service.users()
            .messages()
            .send(userId="me", body={"raw": encoded})
            .execute()
        )
        return {"status": "SUCCESS", "message_id": sent.get("id"), "to": to, "subject": subject}
    except Exception as exc:  # noqa: BLE001
        return {"status": "ERROR", "error": str(exc)}


@_background_tool
def list_upcoming_calendar_events(max_results: int = 10, days_ahead: int = 7) -> dict[str, Any]:
    """List upcoming Google Calendar events for the next `days_ahead` days."""
    creds, err = _get_google_credentials()
    if creds is None:
        return {"status": "NEEDS_SETUP", "error": err}

    try:
        from googleapiclient.discovery import build

        now = dt.datetime.now(dt.timezone.utc)
        end = now + dt.timedelta(days=max(1, min(30, int(days_ahead))))
        service = build("calendar", "v3", credentials=creds, cache_discovery=False)
        events_res = (
            service.events()
            .list(
                calendarId="primary",
                timeMin=now.isoformat(),
                timeMax=end.isoformat(),
                maxResults=max(1, min(25, int(max_results))),
                singleEvents=True,
                orderBy="startTime",
            )
            .execute()
        )
        events = []
        for ev in events_res.get("items", []) or []:
            start = ev.get("start", {}).get("dateTime") or ev.get("start", {}).get("date", "")
            end_t = ev.get("end", {}).get("dateTime") or ev.get("end", {}).get("date", "")
            events.append(
                {
                    "id": ev.get("id"),
                    "summary": ev.get("summary", "(Untitled)"),
                    "start": start,
                    "end": end_t,
                    "location": ev.get("location", ""),
                }
            )
        return {"status": "SUCCESS", "count": len(events), "events": events}
    except Exception as exc:  # noqa: BLE001
        return {"status": "ERROR", "error": str(exc)}


@_background_tool
def create_calendar_event(
    summary: str,
    start_iso: str,
    end_iso: str,
    description: str = "",
) -> dict[str, Any]:
    """Create a Google Calendar event using ISO-8601 timestamps (e.g. 2026-11-20T15:00:00+02:00)."""
    creds, err = _get_google_credentials()
    if creds is None:
        return {"status": "NEEDS_SETUP", "error": err}

    try:
        from googleapiclient.discovery import build

        service = build("calendar", "v3", credentials=creds, cache_discovery=False)
        body = {
            "summary": summary.strip(),
            "description": description.strip(),
            "start": {"dateTime": start_iso.strip()},
            "end": {"dateTime": end_iso.strip()},
        }
        created = service.events().insert(calendarId="primary", body=body).execute()
        return {
            "status": "SUCCESS",
            "event_id": created.get("id"),
            "html_link": created.get("htmlLink"),
            "summary": created.get("summary"),
        }
    except Exception as exc:  # noqa: BLE001
        return {"status": "ERROR", "error": str(exc)}


def main() -> None:
    """Run the Google Workspace MCP server over stdio."""
    run_stdio_server(mcp)


if __name__ == "__main__":
    main()
