#!/usr/bin/env python3
"""Response-time (SLA) snapshot over CRM conversation threads. Stdlib only.

Measures what dashboards usually can't: for every conversation active in the last
~36h, the delay between each inbound patient message and the first team reply —
and which threads currently end on an unanswered inbound message, with minutes
waiting. Compares against the business's 1-hour first-response standard.

Auth: a scoped service-key token (conversations read-only) in a local file.
Exit 2 with CONVERSATIONS_AUTH_FAILED when the key is rejected.
"""
import datetime
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

TOKEN_PATH = os.environ.get("CRM_CONV_TOKEN_PATH",
                            os.path.expanduser("~/.crm-conv-token"))
BASE = os.environ.get("CRM_CONV_API",
                      "https://api.hubapi.com/conversations/v3/conversations")
WINDOW_HOURS = 36
MAX_THREADS = 100
MAX_MSGS = 60


def token():
    try:
        return open(TOKEN_PATH).read().strip()
    except FileNotFoundError:
        print("CONVERSATIONS_AUTH_FAILED: token file missing")
        sys.exit(2)


def get(url, tok):
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + tok})
    try:
        return json.load(urllib.request.urlopen(req))
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            print("CONVERSATIONS_AUTH_FAILED: HTTP %d" % e.code)
            sys.exit(2)
        print("CONVERSATIONS_ERROR: HTTP %d" % e.code)
        sys.exit(1)


def parse_ts(s):
    return datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))


def main():
    tok = token()
    now = datetime.datetime.now(datetime.timezone.utc)
    after = (now - datetime.timedelta(hours=WINDOW_HOURS)).strftime("%Y-%m-%dT%H:%M:%SZ")

    threads, cursor = [], None
    while len(threads) < MAX_THREADS:
        q = {"limit": 50, "sort": "latestMessageTimestamp",
             "latestMessageTimestampAfter": after}
        if cursor:
            q["after"] = cursor
        page = get(BASE + "/threads?" + urllib.parse.urlencode(q), tok)
        threads += page.get("results", [])
        cursor = page.get("paging", {}).get("next", {}).get("after")
        if not cursor:
            break
    threads = threads[:MAX_THREADS]

    out_threads, response_minutes, unanswered = [], [], 0
    for t in threads:
        msgs = get(BASE + "/threads/%s/messages?limit=%d" % (t["id"], MAX_MSGS),
                   tok).get("results", [])
        msgs = [m for m in msgs if m.get("type") == "MESSAGE"]
        msgs.sort(key=lambda m: m.get("createdAt", ""))
        responses, pending_in = [], None
        for m in msgs:
            d = m.get("direction")
            ts = parse_ts(m["createdAt"])
            if d == "INCOMING":
                if pending_in is None:
                    pending_in = ts
            elif d == "OUTGOING" and pending_in is not None:
                responses.append(round((ts - pending_in).total_seconds() / 60, 1))
                pending_in = None
        rec = {
            "thread_id": t["id"],
            "status": t.get("status"),
            "inbound": sum(1 for m in msgs if m.get("direction") == "INCOMING"),
            "outbound": sum(1 for m in msgs if m.get("direction") == "OUTGOING"),
            "first_response_minutes": responses,
            "last_message_at": msgs[-1]["createdAt"] if msgs else None,
        }
        if pending_in is not None:
            rec["unanswered_minutes"] = round((now - pending_in).total_seconds() / 60)
            unanswered += 1
        response_minutes += responses
        out_threads.append(rec)

    response_minutes.sort()
    n = len(response_minutes)
    print(json.dumps({
        "window_start_utc": after,
        "threads_active": len(out_threads),
        "responses_measured": n,
        "median_response_minutes": response_minutes[n // 2] if n else None,
        "max_response_minutes": response_minutes[-1] if n else None,
        "over_60_min": sum(1 for r in response_minutes if r > 60),
        "currently_unanswered": unanswered,
        "threads": out_threads,
    }, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
