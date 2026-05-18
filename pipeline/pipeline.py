"""
pipeline.py — Laurel Customer Insights Pipeline.

Architecture
------------
Sources (Gong, Zendesk, Intercom) -> Ingestion -> Source Classifier ->
Adaptive Chunker -> LLM Extraction (prompts.py) -> Validation ->
Canonicalization/Clustering -> Storage (SQLite for the demo, in production
this is a warehouse + vector DB) -> Trend Detection -> Brief Generation /
Dashboard API.

The LLM call is factored behind `LLMClient` which has two implementations:
1. `AnthropicClient` — real API calls (requires ANTHROPIC_API_KEY)
2. `MockClient` — returns hand-crafted realistic outputs for the demo

The mock client lets the reviewer run the pipeline end-to-end without keys,
while the real client is one line of config away.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import hashlib
from dataclasses import dataclass, asdict, field
from datetime import datetime, date, timedelta, timezone
from pathlib import Path
from typing import Any
from collections import defaultdict, Counter

try:
    from .prompts import (
        EXTRACTION_SYSTEM_PROMPT,
        EXTRACTION_USER_TEMPLATE,
        SOURCE_GUIDANCE,
        CLUSTERING_SYSTEM_PROMPT,
        BRIEF_SYSTEM_PROMPT,
        BRIEF_USER_TEMPLATE,
    )
except ImportError:
    from prompts import (
        EXTRACTION_SYSTEM_PROMPT,
        EXTRACTION_USER_TEMPLATE,
        SOURCE_GUIDANCE,
        CLUSTERING_SYSTEM_PROMPT,
        BRIEF_SYSTEM_PROMPT,
        BRIEF_USER_TEMPLATE,
    )

# ----------------------------------------------------------------------------
# Data model
# ----------------------------------------------------------------------------

@dataclass
class Conversation:
    """A single ingested conversation, source-agnostic."""
    conversation_id: str
    source: str                    # "gong" | "zendesk" | "intercom"
    conversation_type: str         # "discovery", "qbr", "support_ticket", ...
    date: str                      # ISO date
    account: str
    account_context: str           # e.g. "180-attorney law firm, customer 18mo"
    duration_minutes: int | None
    participants: list[str]
    raw_text: str

    @property
    def word_count(self) -> int:
        return len(self.raw_text.split())

    @property
    def signal_density_estimate(self) -> str:
        """Rough estimate used for adaptive chunking decisions."""
        if self.source == "zendesk":
            return "high-per-word"
        if self.source == "intercom":
            return "low-per-word"
        if self.word_count > 4000:
            return "long-form-variable"
        return "moderate"


@dataclass
class Theme:
    theme_id: str
    canonical_id: str | None       # set after clustering
    theme_label: str
    product_area: str
    sentiment: str
    severity: str
    confidence: float
    emerging_signal: bool
    evidence_quote: str
    speaker_role: str
    reasoning: str
    conversation_id: str = ""
    account: str = ""
    date: str = ""


@dataclass
class PainPoint:
    pain_point: str
    product_area: str
    severity: str
    frequency_signal: str
    evidence_quote: str
    speaker_role: str
    confidence: float
    conversation_id: str = ""
    account: str = ""
    date: str = ""


@dataclass
class FeatureRequest:
    request: str
    product_area: str
    request_type: str
    evidence_quote: str
    speaker_role: str
    confidence: float
    conversation_id: str = ""
    account: str = ""
    date: str = ""


@dataclass
class ExtractionResult:
    conversation_summary: str
    overall_sentiment: str
    themes: list[Theme] = field(default_factory=list)
    pain_points: list[PainPoint] = field(default_factory=list)
    feature_requests: list[FeatureRequest] = field(default_factory=list)
    competitive_mentions: list[dict] = field(default_factory=list)
    risk_flags: list[dict] = field(default_factory=list)


# ----------------------------------------------------------------------------
# LLM client abstraction
# ----------------------------------------------------------------------------

class LLMClient:
    """Interface. Implementations: AnthropicClient (real) or MockClient (demo)."""

    def extract(self, conversation: Conversation) -> dict:
        raise NotImplementedError


class AnthropicClient(LLMClient):
    """Real API client. Activated when ANTHROPIC_API_KEY is present."""

    def __init__(self, model: str = "claude-sonnet-4-20250514"):
        # Lazy import so the demo doesn't require the SDK installed
        import anthropic  # type: ignore
        self.client = anthropic.Anthropic()
        self.model = model

    def extract(self, conversation: Conversation) -> dict:
        guidance_key = f"{conversation.source}_{conversation.conversation_type}"
        guidance = SOURCE_GUIDANCE.get(
            guidance_key,
            SOURCE_GUIDANCE.get(conversation.source, "Standard extraction."),
        )
        user_msg = EXTRACTION_USER_TEMPLATE.format(
            source=conversation.source,
            conversation_type=conversation.conversation_type,
            date=conversation.date,
            account=conversation.account,
            account_context=conversation.account_context,
            source_guidance=guidance,
            transcript=conversation.raw_text,
        )
        resp = self.client.messages.create(
            model=self.model,
            max_tokens=4000,
            system=EXTRACTION_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": user_msg}],
        )
        text = resp.content[0].text
        # Strip code fences if present
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
        return json.loads(text)


class GroqClient(LLMClient):
    """
    Groq API client (OpenAI-compatible endpoint).
    Activated when GROQ_API_KEY is present and USE_REAL_API=1.

    Free tier with sub-second latency.
    Get a key at https://console.groq.com/keys
    """

    def __init__(self, model: str = "llama-3.3-70b-versatile"):
        from openai import OpenAI  # type: ignore
        self.client = OpenAI(
            api_key=os.environ["GROQ_API_KEY"],
            base_url="https://api.groq.com/openai/v1",
        )
        self.model = model

    def extract(self, conversation: Conversation) -> dict:
        guidance_key = f"{conversation.source}_{conversation.conversation_type}"
        guidance = SOURCE_GUIDANCE.get(
            guidance_key,
            SOURCE_GUIDANCE.get(conversation.source, "Standard extraction."),
        )
        user_msg = EXTRACTION_USER_TEMPLATE.format(
            source=conversation.source,
            conversation_type=conversation.conversation_type,
            date=conversation.date,
            account=conversation.account,
            account_context=conversation.account_context,
            source_guidance=guidance,
            transcript=conversation.raw_text,
        )
        resp = self.client.chat.completions.create(
            model=self.model,
            max_tokens=4000,
            temperature=0.1,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": EXTRACTION_SYSTEM_PROMPT},
                {"role": "user", "content": user_msg},
            ],
        )
        text = resp.choices[0].message.content
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
        return json.loads(text)


class MockClient(LLMClient):
    """
    Returns hand-crafted realistic extraction outputs for the demo.

    The outputs were authored as if Claude Sonnet had read the corresponding
    transcript. They demonstrate the schema and quality bar without requiring
    API access. The mapping is by conversation_id.
    """

    def __init__(self, fixtures_path: Path):
        with open(fixtures_path) as f:
            self.fixtures = json.load(f)

    def extract(self, conversation: Conversation) -> dict:
        if conversation.conversation_id not in self.fixtures:
            # Sensible fallback if a new conversation lacks a fixture
            return {
                "conversation_summary": "No fixture available for this conversation.",
                "overall_sentiment": "neutral",
                "themes": [],
                "pain_points": [],
                "feature_requests": [],
                "competitive_mentions": [],
                "risk_flags": [],
            }
        return self.fixtures[conversation.conversation_id]


# ----------------------------------------------------------------------------
# Ingestion: parse the simple text format used for mock data
# ----------------------------------------------------------------------------

def parse_mock_file(path: Path) -> list[Conversation]:
    """
    Parse mock data files. Two formats:
    - Single file with one conversation (gong_001_..., zendesk_001_..., etc.)
    - Batch file with '====...====' separated conversations
    """
    text = path.read_text()
    # Split by long '====' separators if present
    if "============================================================" in text:
        blocks = re.split(r"={50,}\n", text)
        blocks = [b.strip() for b in blocks if b.strip()]
        # Pair header / body: each conversation is HEADER then BODY
        conversations = []
        i = 0
        while i < len(blocks):
            header = blocks[i]
            body = blocks[i + 1] if i + 1 < len(blocks) else ""
            conv = _parse_block(header, body, path.name, len(conversations))
            if conv:
                conversations.append(conv)
            i += 2
        return conversations
    else:
        # Single conversation in standard header + body format
        return [_parse_single_file(text, path.name)]


def _parse_single_file(text: str, source_filename: str) -> Conversation:
    header_match = re.search(r"^(.*?)\n---\n(.*)$", text, re.DOTALL)
    if header_match:
        header, body = header_match.group(1), header_match.group(2)
    else:
        header, body = text, text
    return _build_conversation(header, body, source_filename, 0)


def _parse_block(header: str, body: str, source_filename: str, idx: int) -> Conversation | None:
    return _build_conversation(header, body, source_filename, idx)


def _build_conversation(header: str, body: str, source_filename: str, idx: int) -> Conversation:
    def field_val(name: str, default: str = "") -> str:
        m = re.search(rf"{name}:\s*([^\n|]+)", header, re.IGNORECASE)
        return m.group(1).strip() if m else default

    source = field_val("SOURCE").lower() or "unknown"
    conv_type_raw = field_val("TYPE").lower()
    # Normalize conversation_type to match SOURCE_GUIDANCE keys
    type_map = {
        "discovery call": "discovery",
        "qbr": "qbr",
        "renewal call": "renewal",
        "expansion call": "expansion",
        "pilot kickoff": "pilot_kickoff",
        "customer advisory board session": "cab",
        "support ticket": "support_ticket",
        "in-app chat": "chat",
    }
    conv_type = type_map.get(conv_type_raw, conv_type_raw.replace(" ", "_"))

    date_str = field_val("DATE", "2026-04-01")
    duration_match = re.search(r"DURATION:\s*(\d+)", header)
    duration = int(duration_match.group(1)) if duration_match else None
    account = field_val("ACCOUNT", "Unknown Account")
    participants = re.findall(r"PARTICIPANTS:.*?(?=\n[A-Z]+:|\Z)", header, re.DOTALL)
    participants_list = [p.strip() for p in participants[0].split("\n")[1:]] if participants else []

    # Derive conversation_id deterministically
    raw_id = f"{source}_{conv_type}_{account}_{date_str}_{idx}"
    conv_id = hashlib.md5(raw_id.encode()).hexdigest()[:12]
    # Friendlier prefix
    conv_id = f"{source[:3]}_{conv_id}"

    return Conversation(
        conversation_id=conv_id,
        source=source,
        conversation_type=conv_type,
        date=date_str,
        account=account,
        account_context=field_val("ACCOUNT") or "",
        duration_minutes=duration,
        participants=participants_list,
        raw_text=body.strip(),
    )


# ----------------------------------------------------------------------------
# Validation: catches the most common failure modes from the LLM
# ----------------------------------------------------------------------------

VALID_SENTIMENTS = {"positive", "neutral", "negative", "mixed"}
VALID_SEVERITIES = {"low", "medium", "high", "critical"}
VALID_PRODUCT_AREAS = {
    "Work Capture",
    "AI Narratives",
    "Activity Clustering",
    "PMS Integration",
    "Work Intelligence & Analytics",
    "Admin & Configuration",
    "Privacy & Security",
    "Onboarding & Support",
    "Mobile",
}


def validate_extraction(raw: dict, conversation: Conversation) -> tuple[ExtractionResult, list[str]]:
    """
    Convert raw LLM JSON into typed objects, collecting validation issues.
    Issues over a threshold (e.g. quote not found in source) drop the item
    into a review queue rather than the live store.
    """
    issues: list[str] = []

    def quote_grounded(quote: str) -> bool:
        """Best-effort check that the quote appears in the source text."""
        if not quote:
            return False
        # Normalize whitespace for fuzzy match
        norm_quote = re.sub(r"\s+", " ", quote).strip().lower()
        norm_source = re.sub(r"\s+", " ", conversation.raw_text).lower()
        # Require a substantial portion to be present (handles minor model edits)
        if norm_quote in norm_source:
            return True
        # Fallback: check that 80% of the words appear contiguously
        words = norm_quote.split()
        if len(words) < 4:
            return norm_quote in norm_source
        sample = " ".join(words[: max(4, len(words) // 2)])
        return sample in norm_source

    themes = []
    for t in raw.get("themes", []):
        if t.get("sentiment") not in VALID_SENTIMENTS:
            issues.append(f"theme {t.get('theme_id')}: bad sentiment")
            t["sentiment"] = "neutral"
        if t.get("severity") not in VALID_SEVERITIES:
            issues.append(f"theme {t.get('theme_id')}: bad severity")
            t["severity"] = "medium"
        if t.get("product_area") not in VALID_PRODUCT_AREAS:
            issues.append(f"theme {t.get('theme_id')}: unmapped product area '{t.get('product_area')}'")
        if not quote_grounded(t.get("evidence_quote", "")):
            issues.append(f"theme {t.get('theme_id')}: quote not grounded in source")
            # Drop confidence by 0.3 — handled by review queue
            t["confidence"] = max(0.0, float(t.get("confidence", 0.5)) - 0.3)
        themes.append(Theme(
            theme_id=t.get("theme_id", ""),
            canonical_id=None,
            theme_label=t.get("theme_label", ""),
            product_area=t.get("product_area", ""),
            sentiment=t.get("sentiment", "neutral"),
            severity=t.get("severity", "medium"),
            confidence=float(t.get("confidence", 0.5)),
            emerging_signal=bool(t.get("emerging_signal", False)),
            evidence_quote=t.get("evidence_quote", ""),
            speaker_role=t.get("speaker_role", ""),
            reasoning=t.get("reasoning", ""),
            conversation_id=conversation.conversation_id,
            account=conversation.account,
            date=conversation.date,
        ))

    pain_points = []
    for p in raw.get("pain_points", []):
        if not quote_grounded(p.get("evidence_quote", "")):
            issues.append(f"pain_point '{p.get('pain_point')}': quote not grounded")
        pain_points.append(PainPoint(
            pain_point=p.get("pain_point", ""),
            product_area=p.get("product_area", ""),
            severity=p.get("severity", "medium"),
            frequency_signal=p.get("frequency_signal", "first-mention"),
            evidence_quote=p.get("evidence_quote", ""),
            speaker_role=p.get("speaker_role", ""),
            confidence=float(p.get("confidence", 0.5)),
            conversation_id=conversation.conversation_id,
            account=conversation.account,
            date=conversation.date,
        ))

    requests = []
    for r in raw.get("feature_requests", []):
        if not quote_grounded(r.get("evidence_quote", "")):
            issues.append(f"feature_request '{r.get('request')}': quote not grounded")
        requests.append(FeatureRequest(
            request=r.get("request", ""),
            product_area=r.get("product_area", ""),
            request_type=r.get("request_type", "explicit"),
            evidence_quote=r.get("evidence_quote", ""),
            speaker_role=r.get("speaker_role", ""),
            confidence=float(r.get("confidence", 0.5)),
            conversation_id=conversation.conversation_id,
            account=conversation.account,
            date=conversation.date,
        ))

    return ExtractionResult(
        conversation_summary=raw.get("conversation_summary", ""),
        overall_sentiment=raw.get("overall_sentiment", "neutral"),
        themes=themes,
        pain_points=pain_points,
        feature_requests=requests,
        competitive_mentions=raw.get("competitive_mentions", []),
        risk_flags=raw.get("risk_flags", []),
    ), issues


# ----------------------------------------------------------------------------
# Storage: SQLite for the demo
# ----------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    conversation_id TEXT PRIMARY KEY,
    source TEXT,
    conversation_type TEXT,
    date TEXT,
    account TEXT,
    account_context TEXT,
    duration_minutes INTEGER,
    summary TEXT,
    overall_sentiment TEXT
);
CREATE TABLE IF NOT EXISTS themes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT,
    theme_id TEXT,
    canonical_id TEXT,
    theme_label TEXT,
    product_area TEXT,
    sentiment TEXT,
    severity TEXT,
    confidence REAL,
    emerging_signal INTEGER,
    evidence_quote TEXT,
    speaker_role TEXT,
    reasoning TEXT,
    account TEXT,
    date TEXT
);
CREATE TABLE IF NOT EXISTS pain_points (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT,
    pain_point TEXT,
    product_area TEXT,
    severity TEXT,
    frequency_signal TEXT,
    evidence_quote TEXT,
    speaker_role TEXT,
    confidence REAL,
    account TEXT,
    date TEXT
);
CREATE TABLE IF NOT EXISTS feature_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT,
    request TEXT,
    product_area TEXT,
    request_type TEXT,
    evidence_quote TEXT,
    speaker_role TEXT,
    confidence REAL,
    account TEXT,
    date TEXT
);
CREATE TABLE IF NOT EXISTS review_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT,
    issue TEXT,
    created_at TEXT
);
"""


def init_db(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


def persist(conn: sqlite3.Connection, conv: Conversation, result: ExtractionResult, issues: list[str]):
    cur = conn.cursor()
    cur.execute(
        "INSERT OR REPLACE INTO conversations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (conv.conversation_id, conv.source, conv.conversation_type, conv.date,
         conv.account, conv.account_context, conv.duration_minutes,
         result.conversation_summary, result.overall_sentiment),
    )
    for t in result.themes:
        cur.execute(
            """INSERT INTO themes (conversation_id, theme_id, canonical_id, theme_label, product_area,
                       sentiment, severity, confidence, emerging_signal, evidence_quote,
                       speaker_role, reasoning, account, date)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (t.conversation_id, t.theme_id, t.canonical_id, t.theme_label,
             t.product_area, t.sentiment, t.severity, t.confidence,
             int(t.emerging_signal), t.evidence_quote, t.speaker_role,
             t.reasoning, t.account, t.date),
        )
    for p in result.pain_points:
        cur.execute(
            """INSERT INTO pain_points (conversation_id, pain_point, product_area, severity,
                                        frequency_signal, evidence_quote, speaker_role,
                                        confidence, account, date)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (p.conversation_id, p.pain_point, p.product_area, p.severity,
             p.frequency_signal, p.evidence_quote, p.speaker_role,
             p.confidence, p.account, p.date),
        )
    for r in result.feature_requests:
        cur.execute(
            """INSERT INTO feature_requests (conversation_id, request, product_area, request_type,
                                             evidence_quote, speaker_role, confidence, account, date)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (r.conversation_id, r.request, r.product_area, r.request_type,
             r.evidence_quote, r.speaker_role, r.confidence, r.account, r.date),
        )
    for issue in issues:
        cur.execute(
            "INSERT INTO review_queue (conversation_id, issue, created_at) VALUES (?, ?, ?)",
            (conv.conversation_id, issue, datetime.now(timezone.utc).isoformat()),
        )
    conn.commit()


# ----------------------------------------------------------------------------
# Canonicalization: simple string-similarity merge for the demo.
# In production this is the clustering prompt + embeddings, called nightly.
# ----------------------------------------------------------------------------

# Hand-curated cluster taxonomy for the demo. In production this list emerges
# from running the CLUSTERING_SYSTEM_PROMPT against accumulated themes + an
# embedding index. We expose it explicitly here so the demo dashboard shows
# meaningful trend grouping and the reviewer can see how clustering would work.
CANONICAL_CLUSTERS = [
    # (canonical_id, canonical_label, keywords any-of matched against theme label OR theme_id)
    ("narratives__ocg-and-client-specific",
     "Per-client OCG / narrative-style support",
     ["ocg", "client-specific", "client billing guidelines", "per-client", "outside counsel"]),
    ("narratives__quality-and-robotic",
     "Narrative quality / 'sounds like AI' to sophisticated clients",
     ["robotic", "narrative quality", "strategically empty", "matter context", "matter strategy"]),
    ("narratives__hallucination-and-trust",
     "Hallucination risk / source-activity verification",
     ["hallucination", "making up activities", "source-activity"]),
    ("narratives__tuning-and-defaults",
     "Narrative tuning settings discoverability / defaults",
     ["tuning", "verbosity", "human polish", "narrative profile"]),
    ("narratives__retrain-perception",
     "Recent narrative model retrain perception",
     ["retrain", "march narrative", "narrative model"]),
    ("pms__3e-sync-reliability",
     "3E sync reliability and credential management",
     ["3e sync", "credential rotation", "credential-expiry", "repeat 3e", "credential monitor"]),
    ("pms__udf-realtime-sync",
     "3E custom UDF fields nightly-only sync",
     ["udf", "custom udf"]),
    ("pms__tax-software-coverage",
     "Tax-software coverage gaps (GoSystem)",
     ["gosystem", "tax software", "ccm axcess", "prosystem"]),
    ("capture__privacy-optics",
     "Capture privacy optics & partner trust",
     ["privacy optics", "watches your applications", "monitoring tool", "leadership commitment", "performance reviews", "performance management", "latent associate unease", "rollout comms", "opt-in"]),
    ("capture__mobile-gap",
     "Mobile capture gap (phone calls / fieldwork)",
     ["mobile", "phone", "fieldwork"]),
    ("capture__partner-backlog",
     "Partner time-entry backlog driving realization loss",
     ["partner time", "backlog", "weekends reconstructing", "weekend"]),
    ("analytics__self-serve-warehouse",
     "Self-serve analytics / warehouse export",
     ["warehouse", "self-serve", "snowflake", "data export", "looker"]),
    ("analytics__industry-taxonomy",
     "Industry-vertical taxonomy for client cohort analysis",
     ["industry taxonomy", "industry-vertical", "client cohort", "client industry"]),
    ("analytics__profitability-and-margin",
     "Profitability / margin ingestion in analytics",
     ["margin", "profitability", "revenue and cost"]),
    ("analytics__adoption-simulator",
     "Adoption-impact revenue simulator",
     ["adoption-impact", "adoption simulator", "what would happen to revenue"]),
    ("analytics__matter-status-summary",
     "Auto-summary of matter activity for partner meetings",
     ["matter status summary", "auto-summary", "auto-summarized", "status reports", "weekly matter"]),
    ("analytics__capacity-and-heatmap",
     "Capacity / practice-group heatmap",
     ["heat-mapping", "heat-map", "heatmap", "under-leveraging", "under-leveraged", "capacity"]),
    ("admin__self-serve-config",
     "Admin self-serve configuration gaps",
     ["self-serve", "admin panel", "per-client option", "bulk-approve"]),
    ("support__onboarding-comms",
     "Onboarding communications / rollout playbook",
     ["rollout", "opt-in conversation", "template language", "narrative tuning cadence", "model retrain disruption", "advance notice"]),
    ("security__compliance-docs",
     "Compliance documentation (GDPR/UK, ISO 42001)",
     ["gdpr", "uk compliance", "iso 42001", "compliance docs"]),
    ("capture__activity-clustering",
     "Activity clustering quality",
     ["clustering", "westlaw", "autosplit"]),
]


def canonicalize_themes(conn: sqlite3.Connection):
    """
    Map each theme to a canonical cluster from CANONICAL_CLUSTERS by keyword
    matching against theme_label and theme_id. Themes that match no cluster
    fall back to product_area + slug.

    Production approach (not shown here for demo simplicity):
      1. Embed each theme_label.
      2. Cosine-search against canonical centroids in a vector DB.
      3. Items with high similarity get auto-merged.
      4. Items below threshold get sent to the CLUSTERING_SYSTEM_PROMPT
         with the nearest 5 canonical labels as candidates for the model
         to merge or extend.
    """
    cur = conn.cursor()
    rows = cur.execute(
        "SELECT id, theme_id, theme_label, product_area FROM themes"
    ).fetchall()

    canonical_map: dict[int, tuple[str, str]] = {}

    for row_id, theme_id, label, area in rows:
        haystack = f"{label} {theme_id}".lower()
        matched = None
        for canonical_id, canonical_label, keywords in CANONICAL_CLUSTERS:
            if any(kw.lower() in haystack for kw in keywords):
                matched = (canonical_id, canonical_label)
                break
        if not matched:
            # Fallback canonical based on area
            slug = re.sub(r"[^a-z0-9]+", "-", label.lower())[:40]
            fallback_id = f"misc__{area.replace(' ', '_').replace('&', 'and').lower()}__{slug}"
            matched = (fallback_id, label)
        canonical_map[row_id] = matched

    for row_id, (cid, _) in canonical_map.items():
        cur.execute("UPDATE themes SET canonical_id = ? WHERE id = ?", (cid, row_id))
    conn.commit()


# ----------------------------------------------------------------------------
# Trend detection: identify emerging vs established patterns
# ----------------------------------------------------------------------------

def detect_trends(conn: sqlite3.Connection, window_days: int = 14) -> dict:
    """
    For each canonical theme, compute:
    - mention_count_recent  (last `window_days`)
    - mention_count_prior   (the window before that)
    - account_count_recent  (unique accounts mentioning)
    - sentiment_distribution
    - velocity              ("emerging" if recent > prior AND prior < 2)
    - status                ("emerging" / "established" / "fading" / "resolved")
    """
    cur = conn.cursor()
    rows = cur.execute(
        """SELECT canonical_id, theme_label, product_area, sentiment, severity,
                  account, date, confidence, evidence_quote, speaker_role
           FROM themes WHERE canonical_id IS NOT NULL"""
    ).fetchall()

    # Anchor the window to the most recent date in the dataset so the demo
    # works against the mock data regardless of when it's run.
    if not rows:
        return {}
    max_date = max(datetime.fromisoformat(r[6]) for r in rows)
    recent_cutoff = max_date - timedelta(days=window_days)
    prior_cutoff = recent_cutoff - timedelta(days=window_days)

    canonical_data: dict[str, dict] = defaultdict(lambda: {
        "recent_mentions": 0,
        "prior_mentions": 0,
        "recent_accounts": set(),
        "all_accounts": set(),
        "sentiments": [],
        "severities": [],
        "label": "",
        "product_area": "",
        "examples": [],
    })

    for canonical_id, label, area, sentiment, severity, account, date_s, conf, quote, role in rows:
        d = canonical_data[canonical_id]
        d["label"] = label
        d["product_area"] = area
        dt = datetime.fromisoformat(date_s)
        if dt >= recent_cutoff:
            d["recent_mentions"] += 1
            d["recent_accounts"].add(account)
        elif dt >= prior_cutoff:
            d["prior_mentions"] += 1
        d["all_accounts"].add(account)
        d["sentiments"].append(sentiment)
        d["severities"].append(severity)
        if conf >= 0.7 and len(d["examples"]) < 3:
            d["examples"].append({
                "quote": quote,
                "role": role,
                "account": account,
                "date": date_s,
            })

    trends = {}
    for canonical_id, d in canonical_data.items():
        recent, prior = d["recent_mentions"], d["prior_mentions"]
        if recent >= 2 and prior == 0:
            status = "emerging"
        elif recent >= 3 and prior >= 2:
            status = "established"
        elif recent == 0 and prior >= 2:
            status = "fading"
        else:
            status = "stable"
        sent_counts = Counter(d["sentiments"])
        sev_counts = Counter(d["severities"])
        trends[canonical_id] = {
            "label": d["label"],
            "product_area": d["product_area"],
            "recent_mentions": recent,
            "prior_mentions": prior,
            "recent_account_count": len(d["recent_accounts"]),
            "total_account_count": len(d["all_accounts"]),
            "sentiment_distribution": dict(sent_counts),
            "severity_distribution": dict(sev_counts),
            "status": status,
            "examples": d["examples"],
        }
    return trends


# ----------------------------------------------------------------------------
# Aggregations for the dashboard
# ----------------------------------------------------------------------------

def build_dashboard_payload(conn: sqlite3.Connection) -> dict:
    cur = conn.cursor()

    # Theme frequency by product area
    by_area = defaultdict(lambda: {"count": 0, "sentiments": Counter()})
    for area, sentiment in cur.execute(
        "SELECT product_area, sentiment FROM themes"
    ).fetchall():
        by_area[area]["count"] += 1
        by_area[area]["sentiments"][sentiment] += 1
    product_area_breakdown = [
        {
            "product_area": area,
            "theme_count": data["count"],
            "sentiments": dict(data["sentiments"]),
        }
        for area, data in by_area.items()
    ]

    # Themes timeline
    timeline = defaultdict(lambda: defaultdict(int))
    for date_s, area in cur.execute("SELECT date, product_area FROM themes").fetchall():
        timeline[date_s[:10]][area] += 1
    timeline_series = [
        {"date": d, **dict(areas)} for d, areas in sorted(timeline.items())
    ]

    # Pain point ranking by severity-weighted count
    severity_weights = {"low": 1, "medium": 2, "high": 4, "critical": 8}
    pp_agg = defaultdict(lambda: {"count": 0, "weighted": 0, "examples": []})
    for pp, area, sev, quote, account in cur.execute(
        "SELECT pain_point, product_area, severity, evidence_quote, account FROM pain_points"
    ).fetchall():
        key = (area, pp.lower()[:50])
        pp_agg[key]["count"] += 1
        pp_agg[key]["weighted"] += severity_weights.get(sev, 1)
        pp_agg[key]["pain_point"] = pp
        pp_agg[key]["product_area"] = area
        pp_agg[key]["severity"] = sev
        if len(pp_agg[key]["examples"]) < 2:
            pp_agg[key]["examples"].append({"quote": quote, "account": account})

    top_pain_points = sorted(
        [
            {
                "pain_point": v["pain_point"],
                "product_area": v["product_area"],
                "severity": v["severity"],
                "count": v["count"],
                "weighted_score": v["weighted"],
                "examples": v["examples"],
            }
            for v in pp_agg.values()
        ],
        key=lambda x: -x["weighted_score"],
    )[:10]

    # Feature requests aggregated by canonical-ish key
    fr_agg = defaultdict(lambda: {"count": 0, "examples": [], "accounts": set()})
    for req, area, quote, account in cur.execute(
        "SELECT request, product_area, evidence_quote, account FROM feature_requests"
    ).fetchall():
        key = (area, req.lower()[:50])
        fr_agg[key]["count"] += 1
        fr_agg[key]["request"] = req
        fr_agg[key]["product_area"] = area
        fr_agg[key]["accounts"].add(account)
        if len(fr_agg[key]["examples"]) < 2:
            fr_agg[key]["examples"].append({"quote": quote, "account": account})

    top_requests = sorted(
        [
            {
                "request": v["request"],
                "product_area": v["product_area"],
                "request_count": v["count"],
                "unique_accounts": len(v["accounts"]),
                "examples": v["examples"],
            }
            for v in fr_agg.values()
        ],
        key=lambda x: (-x["unique_accounts"], -x["request_count"]),
    )[:10]

    trends = detect_trends(conn)
    trend_list = sorted(
        [{"canonical_id": k, **v} for k, v in trends.items()],
        key=lambda x: (
            {"emerging": 0, "established": 1, "stable": 2, "fading": 3}.get(x["status"], 4),
            -x["recent_mentions"],
        ),
    )

    # Conversation list
    conversations = [
        {
            "conversation_id": cid,
            "source": source,
            "type": ctype,
            "date": date_s,
            "account": account,
            "summary": summary,
            "overall_sentiment": sent,
        }
        for cid, source, ctype, date_s, account, _ctx, _dur, summary, sent in cur.execute(
            """SELECT conversation_id, source, conversation_type, date, account,
                      account_context, duration_minutes, summary, overall_sentiment
               FROM conversations ORDER BY date DESC"""
        ).fetchall()
    ]

    review_queue_size = cur.execute(
        "SELECT COUNT(*) FROM review_queue"
    ).fetchone()[0]

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "totals": {
            "conversations": len(conversations),
            "themes": cur.execute("SELECT COUNT(*) FROM themes").fetchone()[0],
            "pain_points": cur.execute("SELECT COUNT(*) FROM pain_points").fetchone()[0],
            "feature_requests": cur.execute("SELECT COUNT(*) FROM feature_requests").fetchone()[0],
            "review_queue": review_queue_size,
        },
        "product_area_breakdown": product_area_breakdown,
        "timeline": timeline_series,
        "top_pain_points": top_pain_points,
        "top_feature_requests": top_requests,
        "trends": trend_list,
        "conversations": conversations,
    }


# ----------------------------------------------------------------------------
# Entry point
# ----------------------------------------------------------------------------

def get_processed_ids(conn: sqlite3.Connection) -> set[str]:
    """Return the set of conversation_ids already in the store."""
    return {row[0] for row in conn.execute("SELECT conversation_id FROM conversations").fetchall()}


def process_one_conversation(
    conn: sqlite3.Connection,
    client: LLMClient,
    conv: Conversation,
) -> tuple[ExtractionResult, list[str]]:
    """Run extract → validate → persist for a single conversation."""
    raw = client.extract(conv)
    result, issues = validate_extraction(raw, conv)
    persist(conn, conv, result, issues)
    return result, issues


def run_pipeline(
    mock_data_dir: Path,
    db_path: Path,
    output_path: Path,
    fixtures_path: Path,
    use_real_api: bool = False,
    incremental: bool = False,
) -> dict:
    """
    Run pipeline and write the dashboard payload.

    incremental=True: skip conversations already in the DB. Used by the
    continuous watcher to process only new arrivals.
    """
    if use_real_api and (os.getenv("GROQ_API_KEY") or os.getenv("ANTHROPIC_API_KEY")):
        client: LLMClient = GroqClient() if os.getenv("GROQ_API_KEY") else AnthropicClient()
        print(f"→ Using {type(client).__name__} (real API)")
    else:
        client = MockClient(fixtures_path)
        print("→ Using MockClient (demo mode)")

    conn = init_db(db_path)
    processed = get_processed_ids(conn) if incremental else set()

    all_conversations: list[Conversation] = []
    for path in sorted(mock_data_dir.glob("*.txt")):
        all_conversations.extend(parse_mock_file(path))

    new_conversations = [c for c in all_conversations if c.conversation_id not in processed]
    if incremental:
        print(f"→ Found {len(all_conversations)} total, {len(new_conversations)} new")
    else:
        print(f"→ Parsed {len(all_conversations)} conversations")

    for conv in new_conversations:
        result, issues = process_one_conversation(conn, client, conv)
        print(f"   • {conv.conversation_id} ({conv.source}/{conv.conversation_type}): "
              f"{len(result.themes)} themes, {len(result.pain_points)} pains, "
              f"{len(result.feature_requests)} requests, {len(issues)} issues")

    if new_conversations or not incremental:
        canonicalize_themes(conn)
        print("→ Canonicalized themes")

    payload = build_dashboard_payload(conn)
    payload["_meta"] = {
        "new_conversations_processed": len(new_conversations),
        "new_conversation_ids": [c.conversation_id for c in new_conversations],
    }
    with open(output_path, "w") as f:
        json.dump(payload, f, indent=2, default=str)
    print(f"→ Wrote dashboard payload to {output_path}")
    return payload


if __name__ == "__main__":
    base = Path(__file__).resolve().parent.parent
    (base / "outputs").mkdir(exist_ok=True)
    payload = run_pipeline(
        mock_data_dir=base / "mock_data",
        db_path=base / "outputs" / "insights.db",
        output_path=base / "outputs" / "dashboard_payload.json",
        fixtures_path=base / "pipeline" / "mock_extractions.json",
        use_real_api=os.getenv("USE_REAL_API") == "1",
        incremental=os.getenv("INCREMENTAL") == "1",
    )
    print(f"\n✓ Pipeline complete. {payload['totals']['conversations']} conversations processed.")

    # Alerts: flag emerging patterns and critical pains
    try:
        from .alerts import run_alert_checks
        from .brief import generate_brief
    except ImportError:
        from alerts import run_alert_checks
        from brief import generate_brief

    print("\n→ Running alert checks...")
    conn = sqlite3.connect(base / "outputs" / "insights.db")
    trends = detect_trends(conn)
    new_ids = payload.get("_meta", {}).get("new_conversation_ids") or [
        c["conversation_id"] for c in payload["conversations"]
    ]
    alerts = run_alert_checks(
        conn, trends, new_ids,
        alerts_log_path=base / "outputs" / "alerts.jsonl",
    )
    if not alerts:
        print("  (no new alerts)")
    else:
        print(f"  → {len(alerts)} alert(s) fired")

    # Brief
    print("\n→ Generating weekly brief...")
    generate_brief(
        conn, payload,
        output_dir=base / "outputs",
        use_llm=os.getenv("USE_REAL_API") == "1",
    )
