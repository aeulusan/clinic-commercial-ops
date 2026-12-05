#!/usr/bin/env python3
"""Search Console daily snapshot. Stdlib only — no google-api-python-client.

Refreshes an OAuth token and queries the Search Analytics API with urllib, so it
runs anywhere Python runs. Prints JSON: last available days of clicks/impressions
(GSC data lags 1-2 days), top queries and countries for the latest day.
Exit 2 with GSC_AUTH_EXPIRED when the refresh token is dead — callers report that
as one line instead of failing the whole report.
"""
import datetime
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

TOKEN_PATH = os.environ.get("GSC_TOKEN_PATH", os.path.expanduser("~/.gsc-token.json"))
PROPERTY = os.environ.get("GSC_PROPERTY", "sc-domain:example.com")


def fail(msg, code=1):
    print(msg)
    sys.exit(code)


def get_access_token():
    try:
        tok = json.load(open(TOKEN_PATH))
    except FileNotFoundError:
        fail("GSC_AUTH_EXPIRED: token file missing; run the OAuth flow", 2)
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
        body = e.read().decode()
        if "invalid_grant" in body:
            fail("GSC_AUTH_EXPIRED: refresh token invalid; re-run the OAuth flow", 2)
        fail("GSC_ERROR: token refresh failed: " + body[:300], 1)


def query(access_token, body):
    url = ("https://searchconsole.googleapis.com/webmasters/v3/sites/"
           + urllib.parse.quote(PROPERTY, safe="") + "/searchAnalytics/query")
    req = urllib.request.Request(
        url, data=json.dumps(body).encode(),
        headers={"Authorization": "Bearer " + access_token,
                 "Content-Type": "application/json"})
    try:
        return json.load(urllib.request.urlopen(req))
    except urllib.error.HTTPError as e:
        fail("GSC_ERROR: query failed: " + e.read().decode()[:300], 1)


def main():
    at = get_access_token()
    today = datetime.date.today()
    start = (today - datetime.timedelta(days=5)).isoformat()
    end = (today - datetime.timedelta(days=1)).isoformat()

    by_date = query(at, {"startDate": start, "endDate": end,
                         "dimensions": ["date"], "rowLimit": 10})
    rows = by_date.get("rows", [])
    if not rows:
        print(json.dumps({"property": PROPERTY, "days": [],
                          "note": "no data in window (GSC lags 1-2 days)"}))
        return
    latest = rows[-1]["keys"][0]
    top_queries = query(at, {"startDate": latest, "endDate": latest,
                             "dimensions": ["query"], "rowLimit": 10})
    top_countries = query(at, {"startDate": latest, "endDate": latest,
                               "dimensions": ["country"], "rowLimit": 5})
    print(json.dumps({
        "property": PROPERTY,
        "days": [{"date": r["keys"][0], "clicks": r.get("clicks", 0),
                  "impressions": r.get("impressions", 0),
                  "position": round(r.get("position", 0), 1)} for r in rows],
        "latest_day": latest,
        "top_queries": [{"query": r["keys"][0], "clicks": r.get("clicks", 0)}
                        for r in top_queries.get("rows", [])],
        "top_countries": [{"country": r["keys"][0], "clicks": r.get("clicks", 0)}
                          for r in top_countries.get("rows", [])],
    }, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
