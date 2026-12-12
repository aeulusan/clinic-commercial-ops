# Clinic Commercial Ops Agent

**A scheduled cloud AI agent that compiles a nightly executive brief on a medical clinic's *commercial* operations — sales activity, lead flow with ad attribution, response-SLA compliance, and online reputation — delivered by email with zero laptop dependency, using a single-agent ReAct-style tool loop and a deterministic delivery relay.**

**Scope:** commercial/revenue operations only. The system touches no medical records,
no clinical systems, and no treatment data — it reads CRM sales records and public web
sources. That boundary is deliberate and enforced by what the agent is connected to,
not just by instruction.

Sanitized showcase of a production system: identical architecture and code, with every
credential, identifier, and business figure replaced by placeholders or fictional data.

---

## 1. Executive summary & business problem

A clinic owner managing remotely needs one answer every evening: *what happened today,
and what is slipping?* The raw signals exist but are scattered — CRM records, WhatsApp
and Instagram messages logged as free-text notes (in Turkish), a lead-status
funnel at the contact level, patient forums, review sites. Before this system, assembling that picture
meant manual CRM spelunking or not knowing. (This problem domain is what the industry
calls revenue operations, or RevOps; this repo says "commercial ops" because it's
plainer.)

**Why deterministic code alone fails here:** half the signal is semi-structured text
requiring judgment — classifying a Turkish DM as a price inquiry versus a complication
worry, deciding whether a lead was "actually worked" from note fragments, spotting a
reputational mention in a forum thread. **Why a single LLM call fails:** the data
spans 8–12 dependent queries whose follow-ups depend on earlier results (cohort
re-checks, pagination, source failures), plus live web access. The fit is an agent
with scripted goals and flexible execution, bounded by hard guardrails.

**Impact (operator-measured, first weeks in production):** ~4–5 owner-hours/week of
manual CRM review eliminated. Worst-case lead response time cut from ~24 h to ~5 h —
overnight inquiries are now flagged by name the same evening instead of surfacing
whenever someone checked. Untouched leads dropped from ~10/week to 0 after cohort
flagging began. Second-order effect: the sales team knows the nightly brief names
names, which changed behavior before any process change was asked for.

## 2. Architecture & execution flow

```mermaid
flowchart LR
    CRON["Scheduler<br/>cron 0 19 * * * UTC<br/>= 22:00 clinic time, no DST drift"] --> SBX

    subgraph SBX["Ephemeral sandbox (≈90 s lifetime)"]
        AGENT["AI agent<br/>prompt = full system spec<br/>(prompts/daily-brief.template.md)"]
    end

    AGENT -- "MCP connector<br/>(platform-held auth)" --> CRM[("CRM<br/>contacts · deals ·<br/>calls · notes · tasks")]
    AGENT -- "egress allowlist" --> FORUM["Patient forum<br/>(server-rendered HTML)"]
    AGENT -- "built-in tool" --> WS["Web search"]

    AGENT -- "GET /brief/lead-activity<br/>(reply ground truth)" --> RELAY
    AGENT -- "POST /send-brief<br/>X-Brief-Token (weak secret)" --> RELAY["Delivery + activity relay<br/>src/relay/main.py<br/>FastAPI, always-on PaaS"]
    RELAY -- "refresh→access token" --> OAUTH["Google OAuth"]
    RELAY -- "messages.send<br/>(send-only scope)" --> INBOX["Fixed recipients<br/>(env, never request)"]

    AGENT -. "on send failure:<br/>retry ×1, then" .-> PUSH["Mobile push<br/>to account owner"]
```

**Step-by-step, one nightly run:**

1. **Fire & boot** — cron fires at 19:00 UTC; the platform allocates a clean sandbox.
   No state survives between runs; the prompt in
   [`prompts/daily-brief.template.md`](prompts/daily-brief.template.md) carries the
   entire job: tool constraints, query recipes, report format, delivery steps.
2. **Gather (tool loop)** — 8–12 CRM calls via the MCP connector: SQL-style aggregates
   (calls per rep), record searches (note bodies, attribution properties), and a
   timestamp-window query re-fetching *yesterday's* lead cohort to check current
   status. One GET to the relay's read-only activity feed returns per-chat reply
   ground truth from the production system's own SLA store — the messaging webhook
   stream is the only place rep replies are visible, since CRM notes never record
   outbound messages (the sanitized relay in this repo includes the delivery path;
   the activity feed depends on the production SLA database). In parallel: a direct
   fetch of the patient forum's recent-posts pages (through the sandbox egress
   allowlist) and four web searches for clinic mentions.
3. **Synthesize** — leads classified by attribution properties (Meta click-to-WhatsApp
   ad ID → Meta; gclid/paid-search source → Google Ads); cohort members bucketed by a
   lead-status funnel map; automation tasks separated from human activity by title
   pattern; the brief written to a fixed 10-section format with evidence-backed
   "key issues."
4. **Deliver** — the agent POSTs `{subject, markdown}` to the relay with a shared-secret
   header. The relay authenticates (constant-time compare), validates, renders HTML,
   exchanges its stored refresh token for a 1-hour access token, and sends via the
   Gmail API to recipients fixed server-side.
5. **Degrade loudly** — on send failure: one retry, then a mobile push notification
   carrying the digest and an explicit FAILED label. The full brief also lands in the
   run transcript regardless. A failed data source never kills the report; it becomes
   a one-line note in its section.

## 3. Product & engineering trade-offs

| Decision | Alternative rejected | Why this design wins |
|---|---|---|
| **Prompt-as-system**: the agent side ships zero code; the versioned prompt is the spec | A LangGraph/custom orchestrator service running 24/7 | Nothing to host, patch, or monitor on the agent side; iteration is a prompt edit, reviewable like config. Cost follows usage (one short session/day) |
| **Credential split by blast radius**: agent holds a token that can only trigger the fixed email; the Gmail refresh token lives only in the relay's env store | Mail credentials available to the agent for direct sending | Prompts are config, not vaults — they are displayed and copied in dashboards. Worst case for a leaked agent token: unwanted KPI emails to two fixed addresses ([`test_recipients_cannot_be_overridden_by_request`](evals/test_relay.py)) |
| **Work within the sandbox egress allowlist** (two approved hosts) rather than around it | Proxying all traffic through a permissive gateway | The allowlist is a security control; the relay design satisfies delivery *inside* it. Every outbound host is enumerable in one place |
| **Stdlib-only operational scripts** ([`src/scripts/`](src/scripts/)) | Google/CRM SDK clients | Zero-install execution on bare PaaS or laptop; no dependency drift in code nobody babysits. The trade: ~30 lines of manual OAuth per script, paid once |
| **UTC cron for a no-DST business timezone** | Operator-local scheduling | The clinic runs UTC+3 year-round; the operator's timezone observes DST. `0 19 * * *` UTC lands at exactly 22:00 clinic time every day of the year — the operator-local version drifted an hour seasonally and was retired |

## 4. Guardrails, evals & production readiness

**Guardrails in the code and prompt (all verifiable in this repo):**

- **Read-only CRM mandate** stated first in the prompt; the delivery step is the only
  side effect the agent is instructed to perform.
- **Recipients immutable per request** — fixed in relay env, ignored in payloads
  (tested).
- **AuthN hardening** — constant-time token comparison; 503 when unconfigured; generic
  error bodies ([`src/relay/main.py`](src/relay/main.py)).
- **Input bounds** — empty-payload 422, 200 KB cap (413), subject truncation.
- **Untrusted-content escaping** — agent output is HTML-escaped before entering email
  (tested against script injection).
- **Failure transparency** — per-source failure notes; retry-then-push fallback;
  "never skip silently" is an explicit prompt instruction.
- **Known tool constraints pre-baked** into the prompt (which CRM tools work, which
  fail on scope) so runs don't burn calls rediscovering them.

**Evals present** ([`evals/`](evals/)): pytest suite covering the deterministic
delivery path — authentication, payload validation, recipient immutability, and
markdown-rendering correctness including HTML escaping (11 tests, all passing). Run
with `pytest` after the Quickstart install.

**Roadmap / next steps for production:**

- **Agent-output evals**: golden-day regression set — replay a frozen day of CRM
  fixtures through the prompt and score section completeness, KPI arithmetic, and
  flag precision/recall against hand-labeled truth.
- **Attribution reconciliation check**: weekly job comparing brief-reported ad-lead
  counts against ad-platform exports; alert on drift > 10%.
- **Dead-man's switch**: if no successful send is recorded by 23:00 clinic time,
  page the operator through a channel independent of both email and the agent
  platform (the postmortem's detection-gap lesson —
  [`docs/POSTMORTEM.md`](docs/POSTMORTEM.md)).
- **Token-lifecycle monitoring**: scheduled probe of the refresh-token exchange,
  alerting on `invalid_grant` before the nightly run hits it.

**Operational history:** nightly since late Nov 2026. Agent-side completion rate
100% across all scheduled fires, including through a 7-day delivery outage
(root-caused to OAuth app publishing status; full incident writeup with timeline and
lessons in [`docs/POSTMORTEM.md`](docs/POSTMORTEM.md)).

## 5. Quickstart & sample execution trace

```bash
git clone https://github.com/aeulusan/clinic-commercial-ops && cd clinic-commercial-ops
python3 -m venv .venv && source .venv/bin/activate
pip install fastapi httpx pydantic-settings uvicorn pytest

pytest                                   # relay evals
cp .env.example .env                     # fill in your values
uvicorn src.relay.main:app --port 8000   # run the relay locally
```

Exercise the relay (with `BRIEF_SEND_TOKEN` set and SMTP or Gmail vars configured):

```bash
curl -X POST localhost:8000/send-brief \
  -H "Content-Type: application/json" -H "X-Brief-Token: $BRIEF_SEND_TOKEN" \
  -d '{"subject":"Test brief","markdown":"# It works\n\n| KPI | Today |\n|---|---|\n| Leads | 14 |"}'
# → {"ok": true}
```

**Sample execution trace** — sanitized excerpt of a real nightly run's log shape
(names/figures fictional; full example output in
[`examples/sample-brief.md`](examples/sample-brief.md)):

```text
19:07:15  user      → [prompt: daily-brief, 6.1 KB]
19:07:19  tool_use  ToolSearch        {"query":"crm sql search"}        # loads CRM tools
19:07:23  tool_use  Bash              curl forum recent-posts p1,p2     # 200, 24 KB
19:07:31  tool_use  crm.search        CONTACT createdate>=D-1           # 14 new leads
19:07:33  tool_use  crm.search        CONTACT createdate BETWEEN D-2..D-1  # cohort: 12
19:07:34  tool_use  crm.search        NOTE  hs_createdate>=D-1          # 11 inbound msgs
19:07:36  tool_use  crm.sql           SELECT owner, COUNT(*) FROM CALL… # per-rep calls
19:07:37  tool_use  crm.search        DEAL  entered_won BETWEEN run-1..now  # wins, once
19:07:57  tool_use  web_search        ×4 clinic-mention queries         # 1 new thread
19:08:24  tool_use  Bash              POST relay /send-brief            # HTTP 200 {"ok":true}
19:08:49  result    success  turns=21  duration=91s
```

---

**Repo map:** [`prompts/`](prompts/) agent spec · [`src/relay/`](src/relay/) delivery
service · [`src/scripts/`](src/scripts/) stdlib operational tools ·
[`evals/`](evals/) tests · [`examples/`](examples/) fictional sample output ·
[`docs/POSTMORTEM.md`](docs/POSTMORTEM.md) incident writeup
