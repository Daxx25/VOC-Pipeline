"""
alerts.py — Proactive flagging of emerging patterns.

The requirement says we must "flag emerging patterns before they become
widespread." The pipeline already computes emerging/established/stable/fading
status per canonical theme. This module turns those state changes into
notifications.

Alert types
-----------
1. NEW_EMERGING: a canonical theme just crossed from stable/unknown → emerging.
   This is the "before they become widespread" signal — we caught it at first
   bloom across multiple accounts.

2. CRITICAL_PAIN: a newly-arrived pain point with severity=critical. Bypasses
   the trend system because one critical issue from one account (e.g. month-end
   close at risk) is already actionable.

3. CHURN_RISK: any conversation whose extraction returned a risk_flag of type
   churn_risk or escalation. Goes to CSM, not just product.

Delivery
--------
For the demo, alerts are written to outputs/alerts.jsonl (append-only log) and
printed to stdout. In production, swap _emit() for a Slack webhook, PagerDuty
incident, or email API. The shape of the alert payload is already
Slack-block-compatible.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


@dataclass
class Alert:
    alert_id: str           # deterministic — same alert won't fire twice
    type: str               # NEW_EMERGING | CRITICAL_PAIN | CHURN_RISK
    severity: str           # info | warning | critical
    title: str
    body: str
    canonical_id: str | None
    product_area: str | None
    accounts: list[str]
    quote: str
    quote_attribution: str
    created_at: str

    def to_slack_blocks(self) -> dict:
        """Production-ready Slack message format."""
        emoji = {"info": "🔔", "warning": "⚠️", "critical": "🚨"}.get(self.severity, "📋")
        return {
            "blocks": [
                {"type": "header", "text": {"type": "plain_text",
                    "text": f"{emoji} {self.title}"}},
                {"type": "section", "fields": [
                    {"type": "mrkdwn", "text": f"*Product area*\n{self.product_area or '—'}"},
                    {"type": "mrkdwn", "text": f"*Accounts*\n{', '.join(self.accounts) or '—'}"},
                ]},
                {"type": "section", "text": {"type": "mrkdwn", "text": self.body}},
                {"type": "context", "elements": [{"type": "mrkdwn",
                    "text": f"_{self.quote}_ — {self.quote_attribution}"}]},
            ]
        }


def _emit(alert: Alert, alerts_log_path: Path):
    """Write to JSONL log + print. In production: POST to Slack webhook."""
    alerts_log_path.parent.mkdir(parents=True, exist_ok=True)
    with open(alerts_log_path, "a") as f:
        f.write(json.dumps(asdict(alert)) + "\n")
    icon = {"info": "🔔", "warning": "⚠️", "critical": "🚨"}.get(alert.severity, "📋")
    print(f"  {icon} ALERT [{alert.type}] {alert.title}")
    print(f"       {alert.body}")
    if alert.accounts:
        print(f"       accounts: {', '.join(alert.accounts)}")


def _already_fired(alert_id: str, alerts_log_path: Path) -> bool:
    """Idempotency check: don't re-fire the same alert across runs."""
    if not alerts_log_path.exists():
        return False
    with open(alerts_log_path) as f:
        for line in f:
            try:
                if json.loads(line)["alert_id"] == alert_id:
                    return True
            except (json.JSONDecodeError, KeyError):
                continue
    return False


def check_emerging_trends(
    conn: sqlite3.Connection,
    trends: dict[str, dict],
    alerts_log_path: Path,
) -> list[Alert]:
    """Fire NEW_EMERGING alerts for canonical themes newly in emerging status."""
    fired: list[Alert] = []
    cur = conn.cursor()

    for canonical_id, t in trends.items():
        if t["status"] != "emerging":
            continue
        # Require multi-account spread to qualify (otherwise it's one customer)
        if t["recent_account_count"] < 2:
            continue

        alert_id = f"emerging::{canonical_id}"
        if _already_fired(alert_id, alerts_log_path):
            continue

        # Pull supporting quote from one of the examples (highest severity first)
        examples = t.get("examples", [])
        if not examples:
            continue
        ex = examples[0]

        accounts = sorted({e["account"] for e in examples})
        body = (
            f"{t['recent_mentions']} mentions across {t['recent_account_count']} "
            f"accounts in the last 14 days · {t['prior_mentions']} in the prior 14. "
            f"Sentiment distribution: "
            + ", ".join(f"{k}={v}" for k, v in t["sentiment_distribution"].items())
            + ". Recommend investigation before this becomes a Q-end roadmap fire drill."
        )

        alert = Alert(
            alert_id=alert_id,
            type="NEW_EMERGING",
            severity="warning",
            title=f"Emerging signal: {t['label']}",
            body=body,
            canonical_id=canonical_id,
            product_area=t["product_area"],
            accounts=accounts,
            quote=ex["quote"],
            quote_attribution=f"{ex.get('role', 'Customer')}, {ex['account']}",
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        _emit(alert, alerts_log_path)
        fired.append(alert)

    return fired


def check_critical_pains(
    conn: sqlite3.Connection,
    new_conversation_ids: list[str],
    alerts_log_path: Path,
) -> list[Alert]:
    """Fire CRITICAL_PAIN alerts for newly-arrived critical-severity pain points."""
    fired: list[Alert] = []
    if not new_conversation_ids:
        return fired
    cur = conn.cursor()
    placeholders = ",".join("?" * len(new_conversation_ids))
    rows = cur.execute(
        f"""SELECT conversation_id, pain_point, product_area, severity,
                   evidence_quote, speaker_role, account
            FROM pain_points
            WHERE severity = 'critical' AND conversation_id IN ({placeholders})""",
        new_conversation_ids,
    ).fetchall()
    for conv_id, pain, area, sev, quote, role, account in rows:
        alert_id = f"critical_pain::{conv_id}::{pain[:40]}"
        if _already_fired(alert_id, alerts_log_path):
            continue
        alert = Alert(
            alert_id=alert_id,
            type="CRITICAL_PAIN",
            severity="critical",
            title=f"Critical: {pain[:80]}",
            body=f"Critical-severity pain point on {account}. Recommend immediate CSM engagement and product triage.",
            canonical_id=None,
            product_area=area,
            accounts=[account],
            quote=quote,
            quote_attribution=f"{role}, {account}",
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        _emit(alert, alerts_log_path)
        fired.append(alert)
    return fired


def check_churn_risks(
    conn: sqlite3.Connection,
    new_conversation_ids: list[str],
    alerts_log_path: Path,
) -> list[Alert]:
    """Fire CHURN_RISK alerts based on the conversations table's risk_flags.

    Note: risk_flags are persisted on the themes/pain_points via reasoning fields
    in the demo; in production we'd have a dedicated risk_flags table. For now
    we infer churn risk from critical severity + negative sentiment on PMS
    Integration or AI Narratives areas in support tickets.
    """
    fired: list[Alert] = []
    if not new_conversation_ids:
        return fired
    cur = conn.cursor()
    placeholders = ",".join("?" * len(new_conversation_ids))
    rows = cur.execute(
        f"""SELECT t.conversation_id, t.theme_label, t.product_area, t.evidence_quote,
                   t.speaker_role, t.account, c.source, c.conversation_type
            FROM themes t
            JOIN conversations c ON c.conversation_id = t.conversation_id
            WHERE t.severity = 'critical' AND t.sentiment = 'negative'
              AND t.conversation_id IN ({placeholders})""",
        new_conversation_ids,
    ).fetchall()
    # Dedupe to one alert per conversation (multiple critical themes in one
    # conversation should not produce N alerts)
    seen_convs: set[str] = set()
    for conv_id, label, area, quote, role, account, source, ctype in rows:
        if conv_id in seen_convs:
            continue
        seen_convs.add(conv_id)
        alert_id = f"churn_risk::{conv_id}"
        if _already_fired(alert_id, alerts_log_path):
            continue
        alert = Alert(
            alert_id=alert_id,
            type="CHURN_RISK",
            severity="critical",
            title=f"Possible churn risk: {account}",
            body=(
                f"Critical negative signal in {area} from a {source} {ctype}. "
                "Route to CSM for immediate follow-up. Suggest reviewing the "
                "full conversation transcript before outreach."
            ),
            canonical_id=None,
            product_area=area,
            accounts=[account],
            quote=quote,
            quote_attribution=f"{role}, {account}",
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        _emit(alert, alerts_log_path)
        fired.append(alert)
    return fired


def run_alert_checks(
    conn: sqlite3.Connection,
    trends: dict,
    new_conversation_ids: list[str],
    alerts_log_path: Path,
) -> list[Alert]:
    """Run all alert checks in one pass. Returns all alerts fired."""
    all_alerts: list[Alert] = []
    all_alerts.extend(check_emerging_trends(conn, trends, alerts_log_path))
    all_alerts.extend(check_critical_pains(conn, new_conversation_ids, alerts_log_path))
    all_alerts.extend(check_churn_risks(conn, new_conversation_ids, alerts_log_path))
    return all_alerts
