"""Brief relay — the one endpoint a sandboxed cloud agent needs to send email.

Excerpted from a production FastAPI service (which also handles messaging webhooks
and CRM attribution). Design goals:

- Recipients are HARD-CODED server-side via env, never taken from the request:
  a leaked token can only send the brief to the intended inboxes.
- Constant-time token comparison; generic error bodies.
- Gmail API transport (send-only OAuth refresh token) with SMTP fallback.
- Markdown rendered to simple HTML server-side, so the caller ships plain text.
"""
from __future__ import annotations

import asyncio
import base64
import html as html_mod
import logging
import re
import secrets
import smtplib
from email.message import EmailMessage

import httpx
from fastapi import FastAPI, HTTPException, Request
from pydantic_settings import BaseSettings

log = logging.getLogger("relay")
app = FastAPI(title="Brief relay")


class Settings(BaseSettings):
    BRIEF_SEND_TOKEN: str = ""            # shared secret; callers send X-Brief-Token
    BRIEF_RECIPIENTS: str = ""            # comma-separated, fixed server-side
    BRIEF_SENDER: str = ""                # e.g. "Daily Brief <ops@example.com>"

    # Transport 1: Gmail API, send-only OAuth (preferred)
    BRIEF_GMAIL_CLIENT_ID: str = ""
    BRIEF_GMAIL_CLIENT_SECRET: str = ""
    BRIEF_GMAIL_REFRESH_TOKEN: str = ""

    # Transport 2: SMTP fallback
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASSWORD: str = ""


settings = Settings()


def _md_to_html(md: str) -> str:
    """Minimal markdown -> HTML: headings, bold, links, tables, lists."""
    out: list[str] = []
    in_list = in_table = False
    for line in md.splitlines():
        s = line.rstrip()
        if in_list and not s.lstrip().startswith(("-", "*")):
            out.append("</ul>")
            in_list = False
        if in_table and "|" not in s:
            out.append("</table>")
            in_table = False
        if not s:
            continue
        esc = html_mod.escape(s)
        esc = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", esc)
        esc = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r'<a href="\2">\1</a>', esc)
        if s.startswith("# "):
            out.append("<h2>" + esc[2:] + "</h2>")
        elif s.startswith("## "):
            out.append("<h3>" + esc[3:] + "</h3>")
        elif s.strip().startswith("|"):
            cells = [c.strip() for c in esc.strip().strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c) for c in cells):
                continue
            if not in_table:
                out.append('<table border="1" cellpadding="6" cellspacing="0" '
                           'style="border-collapse:collapse">')
                in_table = True
            out.append("<tr><td>" + "</td><td>".join(cells) + "</td></tr>")
        elif s.lstrip().startswith(("- ", "* ")):
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append("<li>" + esc.lstrip()[2:] + "</li>")
        else:
            out.append("<p>" + esc + "</p>")
    if in_list:
        out.append("</ul>")
    if in_table:
        out.append("</table>")
    return ('<div style="font-family:-apple-system,Segoe UI,Arial,sans-serif;'
            'max-width:720px;line-height:1.45">' + "\n".join(out) + "</div>")


def _build_message(subject: str, markdown: str) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.BRIEF_SENDER or settings.SMTP_USER
    msg["To"] = ", ".join(r.strip() for r in settings.BRIEF_RECIPIENTS.split(","))
    msg.set_content(markdown)
    msg.add_alternative(_md_to_html(markdown), subtype="html")
    return msg


def _send(subject: str, markdown: str) -> None:
    """Gmail API when configured, else SMTP."""
    msg = _build_message(subject, markdown)
    if settings.BRIEF_GMAIL_REFRESH_TOKEN:
        tok = httpx.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": settings.BRIEF_GMAIL_CLIENT_ID,
                "client_secret": settings.BRIEF_GMAIL_CLIENT_SECRET,
                "refresh_token": settings.BRIEF_GMAIL_REFRESH_TOKEN,
                "grant_type": "refresh_token",
            },
            timeout=20,
        )
        tok.raise_for_status()
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
        resp = httpx.post(
            "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
            json={"raw": raw},
            headers={"Authorization": "Bearer " + tok.json()["access_token"]},
            timeout=30,
        )
        resp.raise_for_status()
        return
    with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=20) as server:
        server.starttls()
        if settings.SMTP_USER:
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
        server.send_message(msg)


@app.post("/send-brief")
async def send_brief(req: Request):
    if not settings.BRIEF_SEND_TOKEN:
        raise HTTPException(503, "relay not configured")
    supplied = req.headers.get("x-brief-token", "")
    if not secrets.compare_digest(supplied, settings.BRIEF_SEND_TOKEN):
        raise HTTPException(401, "bad token")
    if not (settings.SMTP_HOST or settings.BRIEF_GMAIL_REFRESH_TOKEN):
        raise HTTPException(503, "no mail transport configured")
    try:
        payload = await req.json()
    except Exception:
        raise HTTPException(400, "invalid json")
    subject = str(payload.get("subject") or "Daily Brief")[:200]
    markdown = str(payload.get("markdown") or "")
    if not markdown.strip():
        raise HTTPException(422, "markdown required")
    if len(markdown) > 200_000:
        raise HTTPException(413, "markdown too large")
    try:
        await asyncio.to_thread(_send, subject, markdown)
    except Exception:
        log.exception("Brief email failed")
        raise HTTPException(502, "send failed")
    return {"ok": True}
