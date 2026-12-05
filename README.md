# Clinic Ops Agent — a nightly KPI brief, built on cloud AI agents

A production system I built and operate for a medical clinic: every evening at 22:00 local
time, a scheduled cloud AI agent gathers the day's business data from the CRM and the open
web, writes an executive KPI brief, and emails it to the owners — with zero dependence on
anyone's laptop being open.

This repo is a **sanitized showcase**: same architecture and code as production, with all
identifiers, credentials, and business data replaced by placeholders and environment
variables.

## What the nightly brief contains

| Section | Source |
|---|---|
| KPI table: new leads by channel + **ad attribution** (Meta CTWA / Google Ads / organic) | CRM contact properties written by a custom attribution pipeline |
| Sales activity per salesperson (calls, connect rate, follow-up notes) | CRM engagements |
| Deal movements per pipeline stage, wins/losses with amounts | CRM per-stage entry timestamps |
| **Yesterday's cohort follow-through** — did yesterday's leads get worked? Anyone still untouched is flagged by name and owner | CRM lead-status re-check |
| Inbound patient messages (WhatsApp/Instagram), unanswered ones flagged | Messaging-integration notes |
| Patient-forum and web mentions of the clinic | Direct fetch + web search |
| Key issues observed (evidence-based) + needs-attention actions | Synthesized by the agent |

## Architecture

```mermaid
flowchart LR
    CRON[Cloud scheduler<br/>daily cron, UTC] --> AGENT[Cloud AI agent<br/>sandboxed, ephemeral]
    AGENT -- MCP connector --> CRM[(CRM<br/>contacts, deals,<br/>calls, notes)]
    AGENT -- allowlisted egress --> FORUM[Patient forum<br/>server-rendered HTML]
    AGENT -- built-in tool --> WS[Web search]
    AGENT -- "POST /send-brief<br/>(bearer-style token)" --> RELAY[Relay service<br/>FastAPI on PaaS,<br/>always-on]
    RELAY -- "Gmail API<br/>(send-only OAuth)" --> INBOX[Owners' inboxes]
    AGENT -. fallback on send failure .-> PUSH[Mobile push<br/>notification]
```

Key components:

- **Cloud agent (scheduled "routine")** — fires on cron in an isolated sandbox. Its prompt
  is fully self-contained ([prompts/daily-brief.template.md](prompts/daily-brief.template.md)):
  tool constraints, data-gathering recipes, the exact report format, and delivery
  instructions, because each run starts with zero context.
- **Relay service** ([relay/](relay/)) — the sandbox cannot hold mail credentials, so the
  agent POSTs finished markdown to a tiny authenticated endpoint on an always-on PaaS
  instance, which renders HTML and sends via the Gmail API.
- **Helper scripts** ([scripts/](scripts/)) — stdlib-only Python for Search Console
  snapshots, Gmail sending, and conversation response-time (SLA) measurement.

## Design decisions worth asking me about

1. **Recipients are hard-coded server-side.** The relay ignores any recipient in the
   request. Even a leaked relay token can only send the brief to the two intended inboxes —
   the blast radius of the secret is "annoying," not "dangerous."
2. **Degraded delivery beats silent failure.** If the email send fails, the agent pushes a
   mobile notification with the digest the same evening and says *why* at the top. This is
   how a real incident surfaced (see [POSTMORTEM.md](POSTMORTEM.md)).
3. **The sandbox's egress allowlist is a feature, not an obstacle.** The cloud agent can
   only reach the CRM connector, web search, and two explicitly allowlisted hosts. Getting
   delivery working *within* that policy (rather than around it) shaped the relay design.
4. **Timezone correctness:** the business runs in a no-DST timezone (UTC+3), the operator
   lives in a DST one. A UTC cron (`0 19 * * *`) delivers at exactly 22:00 business-local
   time year-round; a laptop-local cron drifted and was retired.
5. **Attribution without ad-platform APIs.** Lead attribution reads CRM properties written
   at capture time by an upstream pipeline (gclid shorteners on landing pages, messaging
   webhook payload parsing for Meta click-to-WhatsApp ad IDs) — so the nightly brief can
   say "3 of today's leads came from paid ads and none were called" without touching the
   Meta or Google Ads APIs at report time.
6. **Cohort follow-through turns a snapshot into a funnel tracker.** Each brief re-checks
   the *previous* day's leads by current CRM status: anyone still in the initial status
   after 24h is a process failure, flagged with a name and an owner.

## Operational history

- Runs nightly since late Nov 2026; agent-side success rate 100% (every scheduled fire
  produced a complete brief, including through a week-long delivery outage).
- One production incident, diagnosed across three log layers and root-caused to OAuth app
  publishing status — full writeup in [POSTMORTEM.md](POSTMORTEM.md).

## Repo layout

```
prompts/daily-brief.template.md   # the agent's full nightly prompt (placeholders)
relay/main.py                     # FastAPI /send-brief endpoint + Gmail transport
relay/requirements.txt
scripts/gsc_snapshot.py           # Search Console daily clicks/queries (stdlib only)
scripts/send_report.py            # local Gmail-API sender (stdlib only)
scripts/conversations_snapshot.py # response-time / SLA measurement vs 1-hour standard
.env.example                      # every secret and identifier this system needs
```

All scripts are dependency-free standard-library Python by design: they run on a bare
PaaS instance or a laptop with no package installs, which removes a whole class of
"works on my machine" failures from a system nobody babysits.
