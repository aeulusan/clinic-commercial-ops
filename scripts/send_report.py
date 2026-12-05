#!/usr/bin/env python3
"""Send a markdown report by email via the Gmail API. Stdlib only.

Usage: send_report.py <subject> <markdown-file>
Recipients are fixed via env (REPORT_RECIPIENTS, comma-separated) — never CLI args,
so a compromised caller cannot redirect the report.
Exit 2 with GMAIL_AUTH_EXPIRED when the refresh token is dead.
"""
import base64
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

TOKEN_PATH = os.environ.get("GMAIL_TOKEN_PATH",
                            os.path.expanduser("~/.gmail-send-token.json"))
SENDER = os.environ.get("REPORT_SENDER", "reports@example.com")
RECIPIENTS = [r.strip() for r in
              os.environ.get("REPORT_RECIPIENTS", "owner@example.com").split(",")]


def fail(msg, code=1):
    print(msg)
    sys.exit(code)


def get_access_token():
    try:
        tok = json.load(open(TOKEN_PATH))
    except FileNotFoundError:
        fail("GMAIL_AUTH_EXPIRED: token file missing", 2)
    data = urllib.parse.urlencode({
        "client_id": tok["client_id"],
        "client_secret": tok["client_secret"],
        "refresh_token": tok["refresh_token"],
        "grant_type": "refresh_token",
    }).encode()
    req = urllib.request.Request("https://oauth2.googleapis.com/token", data=data)
    try:
        return json.load(urllib.request.urlopen(req))["access_token"]
    except urllib.error.HTTPError as e:
        if "invalid_grant" in e.read().decode():
            fail("GMAIL_AUTH_EXPIRED: refresh token invalid; re-run OAuth flow", 2)
        fail("GMAIL_ERROR: token refresh failed", 1)


def main():
    if len(sys.argv) != 3:
        fail("usage: send_report.py <subject> <markdown-file>")
    subject, body_file = sys.argv[1], sys.argv[2]
    md = open(body_file, encoding="utf-8").read()

    msg = MIMEMultipart("alternative")
    msg["From"] = SENDER
    msg["To"] = ", ".join(RECIPIENTS)
    msg["Subject"] = subject
    msg.attach(MIMEText(md, "plain", "utf-8"))

    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
    at = get_access_token()
    req = urllib.request.Request(
        "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
        data=json.dumps({"raw": raw}).encode(),
        headers={"Authorization": "Bearer " + at,
                 "Content-Type": "application/json"})
    try:
        resp = json.load(urllib.request.urlopen(req))
        print("SENT id=" + resp.get("id", "?"))
    except urllib.error.HTTPError as e:
        fail("GMAIL_ERROR: send failed: HTTP %d" % e.code, 1)


if __name__ == "__main__":
    main()
