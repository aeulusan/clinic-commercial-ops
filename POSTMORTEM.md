# Postmortem: silent email delivery failure (7 days)

**Impact:** The nightly KPI brief stopped arriving by email for ~7 consecutive evenings.
No data was lost — every scheduled agent run completed and delivered a fallback push
notification — but the primary channel (email to two recipients) was down.

**Severity:** Low (fallback channel worked; reports remained readable in run history).
**Detection gap:** ~4 days between first failure and human attention — the real lesson.

## Timeline (all times business-local)

| Day | Event |
|---|---|
| D0 | Gmail send-only OAuth token minted; email delivery verified end-to-end |
| D+1, D+2 | Nightly briefs delivered normally |
| D+7 | Google silently revokes the refresh token. Nightly send returns 502; agent falls back to push notification labeled "email FAILED" |
| D+7…D+10 | Failures repeat nightly; push digests arrive and are read, but the FAILED prefix doesn't trigger action |
| D+11 | Owner reports "not receiving emails lately"; investigation starts |
| D+11 +40min | Root cause identified, fixed, delivery re-verified end-to-end |

## Investigation

Three log layers, outside-in:

1. **Scheduler run history** — had the agent fired? Yes: a run every night at 19:07 UTC,
   all completing. So generation was healthy; the failure was downstream.
2. **Relay service logs** — had the sends arrived? Yes, and each returned
   `502 "smtp send failed"`. The full traceback showed the real error one layer deeper:
   `HTTP 400` from `oauth2.googleapis.com/token` during the Gmail access-token refresh.
3. **Direct token test** — refreshing the same token locally returned
   `invalid_grant: Token has been expired or revoked`. Not a code bug; the credential
   itself was dead.

## Root cause

The Google Cloud OAuth app had **"Testing" publishing status**. Google's documented
policy: refresh tokens issued by external apps in Testing status **expire after 7 days**,
unconditionally. The token was minted on D0 and died on schedule on D+7.

Nothing malfunctioned. We had armed a designed self-destruct without realizing it.

## Fix

1. **Root cause:** completed the OAuth app's branding requirements (homepage, privacy
   policy URL, support email — deliberately *no* logo, since uploading one triggers
   Google's manual verification review) and **published the app to Production**.
   Production-status refresh tokens have no scheduled expiry.
2. **Re-mint:** one new consent covering both scopes the system uses (`gmail.send` +
   `webmasters.readonly`), written to both token stores; one env var updated on the
   relay host.
3. **Verify:** test send through the full pipeline → `200 {"ok": true}`, delivered.

## Remaining ways the credential can die (accepted risks)

- Account password change (Google revokes Gmail-scope tokens) → same-evening push says
  "email FAILED"; recovery is a known 2-minute re-consent.
- Manual revocation by the account owner.
- Six months of disuse — cannot occur; nightly use resets the clock.

## Lessons

1. **A fallback channel that works can still fail the human.** The push notification said
   "FAILED" every night and was skimmed as a digest. Degraded-mode output must look
   *different*, not just say different words — or better, page the operator through a
   separate channel.
2. **Credential lifetime is part of the architecture.** "It worked for two days" proves
   the happy path, not the credential's lifecycle. Now checked at setup time: publishing
   status, token expiry policy, and what *renews* the credential.
3. **Diagnose outside-in across ownership boundaries.** Scheduler (vendor cloud) → relay
   (own PaaS) → identity provider (Google). Each layer's logs either cleared it or
   pointed one layer deeper; total time from report to root cause was under 30 minutes.
