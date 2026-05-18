# Customer Insights Pipeline

Take-home submission for the **Laurel AI Operations & Strategy** role.
Problem chosen: product intelligence from Gong recordings + support interactions.

## What this is

A working prototype that ingests Gong transcripts and Intercom/Zendesk support threads, extracts themes / pain points / feature requests / sentiment with an LLM, validates every extraction against the source (quote-grounding), tracks emerging vs. established patterns over a 14-day rolling window, and delivers actionable output to product leadership — alerts to Slack and a weekly Markdown brief.

The prototype runs end-to-end without an API key (uses hand-crafted extraction fixtures). Flip one env var to call Claude or Groq instead.

## The three brief deliverables

| Deliverable | Where it lives |
|---|---|
| **Working prototype** | `pipeline/pipeline.py` — run with `python pipeline/pipeline.py` |
| **Prompts + rationale** | `pipeline/prompts.py` — three prompts, design principles documented in the module docstring |
| **Implementation plan** | `docs/implementation-plan.md` — MVP scope, validation methodology, source-type adaptation, edge cases |
| *Optional* dashboard | `dashboard/` — React + Vite app, 5 tabs for investigation |
| Architecture diagram | `docs/architecture.html` — labeled with Laurel's tool stack |

## Quickstart

```bash
# Run the pipeline once. Produces dashboard payload, alerts, and the weekly brief.
python pipeline/pipeline.py

# Continuous mode: watcher polls mock_data/ and processes new arrivals incrementally.
python pipeline/watcher.py
# Drop a new .txt file in mock_data/ while it runs to see it picked up.

# Optional dashboard
cd dashboard && npm install && npm run dev
# → http://localhost:5173

# (Optional) Run with real LLM calls via Groq (free tier)
cp .env.example .env  # paste your GROQ_API_KEY
USE_REAL_API=1 python pipeline/pipeline.py
```

## What's in the box

- `pipeline/pipeline.py` — ingestion, LLM extraction, validation (quote grounding), SQLite store, canonicalization, trend detection, dashboard payload
- `pipeline/prompts.py` — extraction, clustering, and brief prompts with design rationale
- `pipeline/alerts.py` — NEW_EMERGING / CRITICAL_PAIN / CHURN_RISK alerts (idempotent, Slack-block-compatible)
- `pipeline/brief.py` — generates the weekly executive brief (Markdown, computed metrics injected as deterministic facts)
- `pipeline/watcher.py` — continuous mode (polls; replaced by webhook receiver in production)
- `mock_data/` — 18 mock Gong/Zendesk/Intercom conversations naming real Laurel surfaces (Aderant/3E sync, AI narratives, OCG rules, mobile capture, work intelligence analytics, BYOK privacy)
- `dashboard/` — optional React + Vite dashboard
- `docs/architecture.html` — system diagram with Laurel's tool stack at each node
- `docs/implementation-plan.md` — the written deliverable

## Demo run output

On 18 mock conversations the pipeline produces:

- **40** extracted themes, **14** pain points, **16** feature requests, **1** review-queue item (quote-grounding catch)
- **6** emerging trend clusters spanning multiple accounts (privacy-capture optics, 3E sync reliability, OCG narrative styles, mobile capture gap, partner adoption backlog, narrative-quality)
- **6** alerts fired (3 emerging, 2 critical pains, 1 churn risk)
- **1** weekly Markdown brief with computed metrics and 2-3 specific recommendations

## Scoping decisions made

The brief asks for a prototype, prompts, and an implementation plan. The dashboard is optional. I deliberately kept the build tight and documented what I cut and why in `docs/implementation-plan.md` (section: "What I built and what I cut").

Things I chose not to build, with reasoning in the doc: account-context (CRM) enrichment layer, decision synthesis that drafts Linear tickets, persona-routed Slack digests, a full n8n workflow demo. All are in the "what I'd build next" section as Phase 2/3 work.
