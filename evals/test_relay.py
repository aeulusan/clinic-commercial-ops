"""Relay evals: auth, payload validation, and markdown rendering.

These test the deterministic half of the system — the relay — which is where
a failure has user-visible consequences (wrong recipients, broken HTML,
unauthenticated sends). The agent half is evaluated operationally (see
README: Guardrails & Evals).

Run: pip install fastapi httpx pydantic-settings uvicorn pytest && pytest
"""
import importlib
import os
import sys

import pytest
from fastapi.testclient import TestClient

TOKEN = "test-token-for-evals-only"


@pytest.fixture()
def relay(monkeypatch):
    """Import the relay with a known test configuration."""
    for k, v in {
        "BRIEF_SEND_TOKEN": TOKEN,
        "BRIEF_RECIPIENTS": "owner@example.com,partner@example.com",
        "BRIEF_SENDER": "Daily Brief <ops@example.com>",
        "BRIEF_GMAIL_REFRESH_TOKEN": "dummy",  # transport configured; send is stubbed
    }.items():
        monkeypatch.setenv(k, v)
    sys.modules.pop("src.relay.main", None)
    mod = importlib.import_module("src.relay.main")
    return mod


@pytest.fixture()
def client(relay, monkeypatch):
    sent = []
    monkeypatch.setattr(relay, "_send", lambda s, m: sent.append((s, m)))
    c = TestClient(relay.app)
    c.sent = sent
    return c


# ── Authentication ──────────────────────────────────────────────────────────

def test_missing_token_rejected(client):
    r = client.post("/send-brief", json={"markdown": "# x"})
    assert r.status_code == 401
    assert client.sent == []


def test_wrong_token_rejected(client):
    r = client.post("/send-brief", json={"markdown": "# x"},
                    headers={"X-Brief-Token": "wrong"})
    assert r.status_code == 401
    assert client.sent == []


def test_unconfigured_relay_refuses(monkeypatch):
    monkeypatch.setenv("BRIEF_SEND_TOKEN", "")
    sys.modules.pop("src.relay.main", None)
    mod = importlib.import_module("src.relay.main")
    r = TestClient(mod.app).post("/send-brief", json={"markdown": "# x"},
                                 headers={"X-Brief-Token": ""})
    assert r.status_code == 503


# ── Payload validation ──────────────────────────────────────────────────────

def test_empty_markdown_rejected(client):
    r = client.post("/send-brief", json={"markdown": "  "},
                    headers={"X-Brief-Token": TOKEN})
    assert r.status_code == 422


def test_oversize_markdown_rejected(client):
    r = client.post("/send-brief", json={"markdown": "x" * 200_001},
                    headers={"X-Brief-Token": TOKEN})
    assert r.status_code == 413


def test_valid_payload_sends(client):
    r = client.post("/send-brief",
                    json={"subject": "Brief", "markdown": "# ok"},
                    headers={"X-Brief-Token": TOKEN})
    assert r.status_code == 200 and r.json()["ok"] is True
    assert len(client.sent) == 1


def test_recipients_cannot_be_overridden_by_request(client, relay):
    """Core security property: recipients come from server env, never payload."""
    client.post("/send-brief",
                json={"subject": "s", "markdown": "# x",
                      "to": "attacker@evil.example"},
                headers={"X-Brief-Token": TOKEN})
    msg = relay._build_message("s", "# x")
    assert "attacker" not in msg["To"]
    assert msg["To"] == "owner@example.com, partner@example.com"


# ── Markdown rendering ──────────────────────────────────────────────────────

def test_render_heading_bold_link(relay):
    html = relay._md_to_html("# Title\n**bold** [site](https://example.com)")
    assert "<h2>Title</h2>" in html
    assert "<b>bold</b>" in html
    assert '<a href="https://example.com">site</a>' in html


def test_render_table(relay):
    html = relay._md_to_html("| KPI | Today |\n|---|---|\n| Leads | 21 |")
    assert "<table" in html and "<td>Leads</td>" in html
    assert "---" not in html  # separator row consumed


def test_render_list_closes(relay):
    html = relay._md_to_html("- a\n- b\n\nafter")
    assert html.count("<li>") == 2 and "</ul>" in html


def test_render_escapes_html(relay):
    """Agent output is untrusted input to the email: script tags must not survive."""
    html = relay._md_to_html('<script>alert(1)</script>')
    assert "<script>" not in html
    assert "&lt;script&gt;" in html
