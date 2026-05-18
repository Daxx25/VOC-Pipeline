# Customer Insights Pipeline · Implementation Plan

*Laurel AI Operations & Strategy take-home · Problem: product intelligence from Gong + support*

## What I built and what I cut

The brief asks for three things: a working prototype that extracts themes/sentiment/pain/feature requests from a transcript, the prompts driving it, and an implementation plan covering MVP scope, validation, and source-type adaptation. The dashboard is optional.

**What's in this submission:** a Python pipeline (~700 lines) that ingests Gong and Intercom mock data, runs an LLM extraction with strict JSON schema, validates every extraction with a quote-grounding check, persists to SQLite, canonicalizes themes across conversations, detects emerging/established/fading status with a 14-day rolling window, fires alerts on emerging patterns and critical pains, and generates a weekly markdown brief for product leadership. An optional React dashboard reads the pipeline output for investigation. The prototype runs end-to-end without an API key (uses hand-crafted fixtures); flip one env var and it calls Claude or Groq.

**What I deliberately did not build:**

- A CRM / account-context enrichment layer (synthetic ARR, renewal date, CSM owner). Powerful, but out of brief — would have crossed from "extraction pipeline" into "revenue ops platform."
- Decision synthesis that drafts Jira tickets and CSM outreach per signal. Same reason.
- Persona-routed Slack digests with approve/defer/reject workflow. Same.
- The dashboard as the primary surface. It's an investigation tool, not where insights are discovered.
- A real n8n flow demo. Showing this would be valuable but adds days. I name where each tool slots in (architecture diagram) without faking the integration.

All of these are listed in "What I'd build next" at the end of this doc. They're all good ideas. They aren't what was asked for.

## 1. Working prototype — what it does

The pipeline runs as one command (`python pipeline/pipeline.py`) and produces four artifacts:

```
outputs/
├── insights.db                # SQLite store with extractions + review queue
├── dashboard_payload.json     # what the optional dashboard reads
├── alerts.jsonl               # one alert per line (Slack-block compatible)
└── weekly_brief_*.md          # executive brief in Markdown
```

A second command (`python pipeline/watcher.py`) runs the same pipeline continuously: polls `mock_data/` every 10 seconds (in production: webhook receiver), processes only new conversations incrementally, refreshes the dashboard payload and brief, and fires alerts when new emerging patterns or critical pains arrive. This is what makes the system satisfy "on an ongoing basis" rather than just batch.

On the 18-conversation mock corpus, the pipeline extracts 40 themes, 14 pain points, 16 feature requests, identifies 6 emerging trend clusters spanning multiple accounts, and fires 6 alerts. One extraction was caught by the quote-grounding validator (an LLM-cited quote that didn't appear verbatim in the source) and routed to the review queue rather than published.

### Example extraction (one conversation, schema-bound)

From the Voss Adler support ticket (Apr 13, urgent: 3E sync broken at month-end close), the pipeline returns:

```json
{
  "conversation_summary": "URGENT - 3E sync broken since 5 AM; 80 timekeepers can't post the day before month-end close. Root cause: credential rotation not monitored. Third sync issue in 12 months.",
  "overall_sentiment": "negative",
  "themes": [
    {
      "theme_id": "credential-rotation-monitoring-gap",
      "theme_label": "Laurel not monitoring customer credential rotation schedules",
      "product_area": "PMS Integration",
      "sentiment": "negative",
      "severity": "critical",
      "confidence": 0.96,
      "emerging_signal": true,
      "evidence_quote": "This is frustrating - we sent the rotation calendar to your team in February. Someone should have caught this.",
      "speaker_role": "IT Director"
    },
    { ... }
  ],
  "pain_points": [ ... ],
  "feature_requests": [ ... ],
  "risk_flags": [
    {
      "flag": "churn_risk",
      "rationale": "Three sync incidents in 12 months; partners questioning vendor",
      "evidence_quote": "Our partners are starting to ask whether we should look at alternatives."
    }
  ]
}
```

Every extracted item carries a verbatim quote from the source (the "receipt"). The validator confirms the quote actually appears in the transcript before publishing.

## 2. Prompts — what's in them and why

Three prompts in `pipeline/prompts.py`. Each does one job:

**1. Extraction prompt.** Single-pass: returns themes, pain points, feature requests, competitive mentions, risk flags, all with verbatim quotes, in one JSON object. I deliberately did not split these into separate prompts even though they're logically distinct — they share context (whether a feature mention is positive or negative depends on the same surrounding text that classifies the theme). Splitting them would force the model to re-read the conversation, increase cost, and create classification drift between calls. Single-pass with a strict schema and source-grounded receipts is the right shape.

**2. Clustering prompt.** Run nightly. Takes new theme IDs plus the current canonical taxonomy and decides whether each new theme merges into an existing canonical cluster or extends the taxonomy. I built it as a separate prompt because canonicalization is an aggregation step, not a per-conversation step — running it in extraction would be wasted tokens and inconsistent across conversations.

**3. Brief prompt.** Run weekly. Synthesizes the past week's data into an executive brief. The hard rule: every number in the brief must come from the data block injected into the prompt; the model never generates statistics. This is the most failure-prone use of LLMs in this kind of pipeline (PMs lose trust the first time the brief says "30 customers complained" when only 3 did), so I forced the model into a purely narrative role and gave it the numbers pre-computed.

**Design principles that show up in all three:**

- **Schema by construction.** Every prompt ends with an explicit JSON schema and `response_format={"type": "json_object"}` at the API layer. Free-form output is unparseable beyond a demo.
- **Source-grounded extraction.** The extraction prompt forbids inventing quotes and requires 1-3 sentence verbatim spans. A deterministic validator then checks the quote appears in the transcript. Ungrounded → review queue.
- **Calibrated uncertainty.** Confidence (0-1) and `emerging_signal` (bool) are part of every theme. They drive routing (auto-publish ≥0.7, review queue otherwise) and trend status (emerging signals need lower thresholds than established patterns to fire alerts).
- **Adaptive via context block, not per-source prompts.** A `SOURCE_GUIDANCE` dict maps each conversation type (Gong discovery, Gong QBR, Zendesk ticket, Intercom chat) to a 2-3 sentence guidance block injected into the user message. Same schema everywhere; the guidance primes the model on what density of signal to expect.

## 3. Implementation plan

### MVP scope — what ships first

**Phase 1 (week 1-4): product team only.** Ingestion from Gong + Intercom (via webhook through n8n). Extraction with quote grounding + review queue. Nightly canonicalization against a hand-curated taxonomy of ~30 clusters spanning Laurel's nine product surface areas (Work Capture, AI Narratives, PMS Integration, etc.). Trend detection with a 14-day window. Weekly brief posted to a private Slack channel. Dashboard available but not the primary surface.

The PM's job in this phase is to validate the system, not consume it. Friday cluster-review sessions: PM picks 20 random extractions, codes them correct/partial/wrong. This calibrates the prompt, surfaces taxonomy gaps, and establishes the precision baseline. The dashboard's review queue tab is the interface for this — approve/edit/reject per extraction.

**Phase 2 (weeks 5-12): CSMs.** Account-level filtered views in the dashboard. CSM gets digest in their own Slack channel ahead of QBRs and renewals. Risk flags fire in `#csm-alerts` as soon as they're detected.

**Phase 3 (quarter 2): broader rollout.** Discovery-stage objections feed into competitive intel for sales. Validated emerging patterns become draft Linear tickets that the PM reviews before they ship — this is when the system starts driving outcomes, not just surfacing them.

**Phase 4 (quarter 3+): customer-facing loop.** "We heard you said X in March, here's the update" surfacing in customer success communications. Only possible after two quarters of internal trust.

**Explicit cuts from MVP:**

- Real-time alerting on individual conversations (batch-only first; one customer's tantrum is not a trend).
- Auto-routing tickets to Linear (manual PM triage first; let the system earn the right to auto-action).
- Audio diarization / ASR (use Gong's existing transcripts).
- Vector-based canonicalization (hand-curated taxonomy first; embeddings later when there are enough themes to justify the operational cost).
- Customer-facing surfacing (earn trust internally for two quarters before going external).

### How to validate output quality with PMs before trusting it

Four layers, in order of importance:

1. **Quote grounding (deterministic).** Every cited quote must appear verbatim in the source transcript. Failures route to the review queue and don't publish. This catches fabricated quotes — the single most damaging failure mode for PM trust — at near-zero cost. On the demo run, this caught 1 ungrounded quote out of 70 extractions.

2. **Confidence routing.** Self-reported confidence ≥0.7 auto-publishes; below that hits the review queue. Self-reported confidence is imperfect but better than nothing, and the aggregate trend over time (rising mean confidence after a prompt change is suspicious) gives an early drift signal.

3. **Weekly PM dual-coding.** Friday session: PM samples 20 random recent extractions (stratified by product area), codes each correct/partial/wrong, drops corrections into the review queue. This is the precision metric. The first three weeks of dual-coding are what calibrate the prompt and tighten the taxonomy. After that, sample shrinks to 10/week as confidence builds.

4. **Golden set regression.** A held-out set of ~50 extractions hand-labeled at launch. Every prompt change is checked against the golden set before shipping. Precision on the golden set can only go up, never down. This is what stops a well-intentioned prompt tweak from quietly breaking last quarter's behavior.

I don't claim a precision number because I haven't measured one — the first 30 days of operation is when you actually learn what it is. What I do claim is that the system has the right *shape* for that measurement to happen and improve over time.

### How the pipeline adapts to source types

A 47-minute Gong discovery call and a 4-message Intercom chat are very different inputs. Three things the pipeline does differently:

**1. Different `SOURCE_GUIDANCE` blocks** injected into the user message:
- Gong discovery: "Long sales call. Expect 5-10 themes. Sales rep statements are not customer pain points."
- Zendesk ticket: "Signal density HIGH per word. Extract the specific issue and any 'I wish I could' implicit requests."
- Intercom chat: "Short. Lower density per word but the user is often the actual end-user persona — extract positive themes too."
- Gong renewal: "Sentiment here is disproportionately important — this is the moment of truth."

Same prompt, same schema, different context.

**2. Different chunking strategy.** Long Gong calls (>4000 words) are split with overlapping windows so themes spanning chunks aren't lost; tickets and chats are passed whole.

**3. Different expected output volume.** A discovery call legitimately produces 6-10 themes; a chat usually produces 1-2. The prompt explicitly tells the model not to pad to look thorough.

**Edge cases the pipeline handles:**
- Multi-customer conversations (Customer Advisory Board calls): the prompt instructs the model to attribute themes to the speaker's firm type rather than a single account.
- Anonymous chats (privacy concerns from associates): handled the same way as named conversations; the validator doesn't require account attribution to be exact.
- Resolution-status changes: a ticket can flip from "open + negative" to "resolved + positive" within a week. The canonicalization step links the resolution back to the original theme, so the trend status moves from "established negative" to "fading" rather than counting twice.

**Edge cases the pipeline does not handle well, and why I'm okay with that for MVP:**
- Sarcasm and irony (rare in B2B SaaS conversations, expensive to detect, low value).
- Cross-language transcripts (no Laurel customers currently in non-English markets; revisit when expanding to APAC).
- Speaker diarization errors from Gong (we trust Gong's diarization upstream; if a speaker label is wrong, the speaker-role attribution will be wrong, but the substance of the extraction is unaffected).

## 4. Failure modes I've thought about

**LLM cost at scale.** A 47-minute Gong call is ~10K tokens. A thousand of those a month is non-trivial. Mitigations: batch processing off-peak; truncate older customer conversations once signal is mature; use Haiku/Sonnet for high-volume extraction and reserve Opus for the weekly brief.

**Prompt drift on model updates.** Provider model updates silently change extraction behavior. Mitigations: pin a specific model version in production; gate model upgrades on golden set regression.

**Biased samples.** Gong-recorded calls skew toward sales conversations. The daily-use voice of associates and paralegals (who matter most for a passive-capture product) is under-represented. Mitigation: weight Intercom + Zendesk more heavily in aggregates; commission targeted user interviews to fill the gap.

**False confidence on small numbers.** "3 accounts mentioned X" looks more solid than it is when those 3 are out of 5 in the window. Mitigation: surface denominators in the dashboard ("3 of 12 active conversations"); require ≥2 accounts before an emerging alert fires.

**Acting on a single conversation.** The system can identify a single angry customer; treating that as a trend is the failure mode. Mitigation: the canonicalization + trend step exists specifically to prevent this. The weekly brief leads with patterns, not individual events. Individual events get a risk flag, not a trend declaration.

**Privacy.** Customer conversations contain matter names, party names, financial figures. Mitigation: regex + entity-recognition scrub during ingestion before LLM extraction; hashed account identifiers in the store with the mapping table separately access-controlled. Aligns naturally with Laurel's BYOK posture.

## 5. Why this fits Laurel's tool stack

The architecture diagram shows the production version of this slotted into Laurel's existing tools:

- **Sources:** Gong (already in use), Intercom (already in use), Salesforce for CRM enrichment (already in use).
- **Orchestration:** n8n for the webhook receiver and scheduled jobs. Replaces directory polling in the prototype with one or two visual workflows.
- **LLM:** Claude API. Via Dust if the team wants the prompts version-controlled and visible to non-engineers.
- **Storage:** Notion DB for the review queue (PMs already live there) + Postgres for the aggregated store.
- **Delivery:** Slack channels for alerts and the weekly brief. Notion for the archived brief. Linear for downstream auto-drafted tickets in phase 3.
- **Dashboard:** Lovable or Vercel-hosted Vite app reading from the same data layer.

Almost no new procurement. The prototype is a small layer of Python that owns the extraction prompts, the validation logic, and the trend computation. Everything around it is tools Laurel already pays for.

## 6. What I'd build next, if hired

1. **Account-context enrichment.** Join Salesforce ARR, renewal date, tier, and CSM owner to every extraction so signals can be ranked by business impact, not just count. "Voss Adler is unhappy" becomes "$340K at risk, renewing in 90 days." I built and then scoped out a draft of this; the right place for it is phase 2.

2. **Decision synthesis.** Turn validated emerging patterns into draft Linear tickets, draft CSM outreach messages, and draft executive memo bullets — with the supporting quotes embedded and a one-click approve/defer/reject workflow. This is what converts insight into action. Also scoped out; lives in phase 3.

3. **Persona-routed Slack digests.** Product team gets emerging trends and feature requests. CSM lead gets accounts at risk this week. Engineering EM gets integration patterns. Each digest is the same data shaped for a different job.

4. **Outcome attribution.** Tag every shipped feature with the themes it addresses. Six months later, measure whether sentiment on those themes dropped, whether mentions decreased, whether the flagged accounts retained. The pipeline becomes its own feedback loop for product investment decisions.

These are the four things I'd push for in my first quarter. They build on what's here; none requires re-doing the foundation.

---

*Source code: ~700 lines of Python + a small React dashboard. Runs end-to-end in demo mode without an API key. Architecture diagram: `docs/architecture.html`. Working prototype: `python pipeline/pipeline.py`.*
