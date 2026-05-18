"""
brief.py — Generate the actionable executive brief for product leadership.

The requirement specifies "actionable reports for product leadership with
supporting quotes and data." The BRIEF_SYSTEM_PROMPT in prompts.py defines the
shape. This module:

1. Pulls deterministic facts (counts, percentages, top items) from the DB.
2. Constructs the data block — all numbers come from here, the LLM never
   generates statistics.
3. Calls the LLM to write narrative prose around those facts.
4. Writes a dated markdown file: outputs/weekly_brief_YYYY-MM-DD.md.

In demo mode (no API key) it generates a structured brief deterministically
from templates — still useful, just without the LLM polish. This ensures the
deliverable is always producible.
"""
from __future__ import annotations

import os
import json
import sqlite3
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path
from collections import Counter, defaultdict

try:
    from .prompts import BRIEF_SYSTEM_PROMPT, BRIEF_USER_TEMPLATE
except ImportError:
    from prompts import BRIEF_SYSTEM_PROMPT, BRIEF_USER_TEMPLATE


def compute_metrics_block(conn: sqlite3.Connection, payload: dict) -> str:
    """Deterministic facts for the LLM. The model is forbidden from inventing numbers."""
    totals = payload["totals"]
    trends = payload["trends"]
    emerging = [t for t in trends if t["status"] == "emerging"]
    fading = [t for t in trends if t["status"] == "fading"]

    # Sentiment by area
    area_lines = []
    for area in payload["product_area_breakdown"]:
        sents = area["sentiments"]
        neg_pct = (sents.get("negative", 0) / max(area["theme_count"], 1)) * 100
        area_lines.append(
            f"- {area['product_area']}: {area['theme_count']} themes, "
            f"{neg_pct:.0f}% negative"
        )

    return (
        f"Conversations processed: {totals['conversations']}\n"
        f"Themes extracted: {totals['themes']}\n"
        f"Pain points: {totals['pain_points']}\n"
        f"Feature requests: {totals['feature_requests']}\n"
        f"Items in review queue (pending PM validation): {totals['review_queue']}\n"
        f"Emerging trend clusters: {len(emerging)}\n"
        f"Fading clusters: {len(fading)}\n"
        f"\nSentiment by product area:\n" + "\n".join(area_lines)
    )


def compute_themes_block(payload: dict, max_themes: int = 8) -> str:
    """Top themes with their recent vs. prior counts (trend velocity)."""
    lines = []
    for t in payload["trends"][:max_themes]:
        lines.append(
            f"- [{t['status'].upper()}] {t['label']} ({t['product_area']}): "
            f"{t['recent_mentions']} recent / {t['prior_mentions']} prior · "
            f"{t['recent_account_count']} accounts"
        )
    return "\n".join(lines)


def compute_quotes_block(payload: dict, max_quotes: int = 6) -> str:
    """Supporting quotes for the brief — at most one per cluster."""
    lines = []
    for t in payload["trends"][:max_quotes]:
        if t.get("examples"):
            ex = t["examples"][0]
            lines.append(
                f"- \"{ex['quote']}\" — {ex.get('role', 'Customer')}, "
                f"{ex['account']} ({t['product_area']})"
            )
    return "\n".join(lines)


def compute_risk_block(payload: dict) -> str:
    """Critical pain points + any churn-risk-shaped signals."""
    lines = []
    for pp in payload["top_pain_points"]:
        if pp["severity"] in ("critical", "high"):
            ex = pp["examples"][0] if pp["examples"] else {}
            lines.append(
                f"- [{pp['severity'].upper()}] {pp['pain_point']} "
                f"({ex.get('account', '—')})"
            )
        if len(lines) >= 5:
            break
    return "\n".join(lines) if lines else "No critical-severity items this week."


def generate_deterministic_brief(payload: dict, metrics: str, themes: str,
                                  quotes: str, risks: str, date_range: str) -> str:
    """Fallback brief when no LLM is available. Structured, factual, no polish."""
    emerging = [t for t in payload["trends"] if t["status"] == "emerging"]
    top_emerging = emerging[0] if emerging else None
    established = [t for t in payload["trends"] if t["status"] == "established"]
    # Prefer established status; else use a stable/fading trend that isn't the emerging one
    if established:
        top_established = established[0]
    else:
        fallback = [t for t in payload["trends"]
                    if not top_emerging or t.get("canonical_id") != top_emerging.get("canonical_id")]
        # Prefer high-account-count among fallbacks (more durable patterns)
        fallback.sort(key=lambda t: -t.get("total_account_count", 0))
        top_established = fallback[0] if fallback else None

    headline = (
        f"{len(emerging)} emerging trend cluster{'s' if len(emerging) != 1 else ''} "
        f"surfaced this period across {payload['totals']['conversations']} conversations."
    )

    sections = [f"# Weekly Insights Brief\n\n*{date_range}*\n\n## Headline\n\n{headline}\n"]

    if top_emerging:
        ex = top_emerging["examples"][0] if top_emerging.get("examples") else {}
        sections.append(
            f"## Top emerging signal\n\n"
            f"**{top_emerging['label']}** ({top_emerging['product_area']}) — "
            f"{top_emerging['recent_mentions']} mentions across "
            f"{top_emerging['recent_account_count']} accounts in the last 14 days, "
            f"versus {top_emerging['prior_mentions']} in the prior window. "
            f"This is the kind of signal worth investigating before it becomes a "
            f"Q-end roadmap fire drill.\n\n"
            f"> *\"{ex.get('quote', '—')}\"* — {ex.get('role', 'Customer')}, {ex.get('account', '—')}\n\n"
            f"**What this implies:** allocate a discovery cycle to "
            f"{top_emerging['product_area']} this week.\n"
        )

    if top_established:
        ex = top_established["examples"][0] if top_established.get("examples") else {}
        sections.append(
            f"## Top established pattern\n\n"
            f"**{top_established['label']}** ({top_established['product_area']}) — "
            f"{top_established['recent_mentions']} mentions across "
            f"{top_established['recent_account_count']} accounts, with "
            f"{top_established['total_account_count']} unique accounts citing it overall.\n\n"
            f"> *\"{ex.get('quote', '—')}\"* — {ex.get('role', 'Customer')}, {ex.get('account', '—')}\n\n"
            f"**What this implies:** confirms our roadmap thesis. If unfunded, fund it.\n"
        )

    sections.append(f"## Sentiment shifts by product area\n\n{metrics}\n")
    sections.append(f"## Notable risk flags\n\n{risks}\n")

    # Recommendations
    recs = []
    if emerging:
        recs.append(
            f"1. **Schedule a discovery cycle on {emerging[0]['product_area']}.** "
            f"The {emerging[0]['recent_account_count']}-account spread in 14 days is a strong-enough signal to act."
        )
    if any(p["severity"] == "critical" for p in payload["top_pain_points"]):
        crit = next(p for p in payload["top_pain_points"] if p["severity"] == "critical")
        recs.append(
            f"2. **Critical pain in {crit['product_area']}** needs immediate triage. "
            f"Loop CSM and integrations team on the affected account."
        )
    recs.append(
        f"3. **Clear the review queue** ({payload['totals']['review_queue']} items) "
        f"in this week's product/CSM sync. Validating these surfaces prompt failures and refines the taxonomy."
    )
    sections.append("## Recommendations\n\n" + "\n\n".join(recs) + "\n")

    sections.append(
        f"\n---\n\n"
        f"*Generated from {payload['totals']['conversations']} conversations · "
        f"{payload['totals']['themes']} extracted themes · "
        f"{payload['totals']['review_queue']} pending review.*\n"
    )
    return "\n".join(sections)


def generate_llm_brief(metrics: str, themes: str, quotes: str, risks: str, date_range: str) -> str | None:
    """Call the LLM to generate a polished brief. Returns None if no API key."""
    user_msg = BRIEF_USER_TEMPLATE.format(
        date_range=date_range,
        n_conversations="(see metrics block)",
        metrics_block=metrics,
        themes_block=themes,
        quotes_block=quotes,
        risk_block=risks,
    )

    # Prefer Groq (free tier), fall back to Anthropic
    if os.getenv("GROQ_API_KEY"):
        try:
            from openai import OpenAI  # type: ignore
            client = OpenAI(
                api_key=os.environ["GROQ_API_KEY"],
                base_url="https://api.groq.com/openai/v1",
            )
            resp = client.chat.completions.create(
                model="llama-3.3-70b-versatile",
                max_tokens=2500,
                temperature=0.3,
                messages=[
                    {"role": "system", "content": BRIEF_SYSTEM_PROMPT},
                    {"role": "user", "content": user_msg},
                ],
            )
            return resp.choices[0].message.content
        except Exception as e:
            print(f"  ⚠ Groq brief generation failed ({e}); falling back to deterministic brief.")
            return None
    if os.getenv("ANTHROPIC_API_KEY"):
        try:
            import anthropic  # type: ignore
            client = anthropic.Anthropic()
            resp = client.messages.create(
                model="claude-sonnet-4-20250514",
                max_tokens=2500,
                system=BRIEF_SYSTEM_PROMPT,
                messages=[{"role": "user", "content": user_msg}],
            )
            return resp.content[0].text
        except Exception as e:
            print(f"  ⚠ Anthropic brief generation failed ({e}); falling back to deterministic brief.")
            return None
    return None


def generate_brief(
    conn: sqlite3.Connection,
    payload: dict,
    output_dir: Path,
    use_llm: bool = False,
) -> Path:
    """Generate the weekly brief and write it to outputs/weekly_brief_<date>.md."""
    today = datetime.now(timezone.utc).date()
    week_start = today - timedelta(days=7)
    date_range = f"{week_start.isoformat()} → {today.isoformat()}"

    metrics = compute_metrics_block(conn, payload)
    themes = compute_themes_block(payload)
    quotes = compute_quotes_block(payload)
    risks = compute_risk_block(payload)

    brief_md: str | None = None
    if use_llm:
        brief_md = generate_llm_brief(metrics, themes, quotes, risks, date_range)
    if brief_md is None:
        brief_md = generate_deterministic_brief(payload, metrics, themes, quotes, risks, date_range)

    output_dir.mkdir(parents=True, exist_ok=True)
    out_path = output_dir / f"weekly_brief_{today.isoformat()}.md"
    out_path.write_text(brief_md)
    print(f"  📄 Wrote weekly brief: {out_path}")
    return out_path
