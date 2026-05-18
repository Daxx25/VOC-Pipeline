"""
watcher.py — Continuous (ongoing) processing mode.

The requirement specifies the pipeline must operate "on an ongoing basis, not
just batch." This module is the continuous loop.

Behavior
--------
- Polls mock_data/ every N seconds (default 10).
- For any new conversation file, runs the incremental pipeline:
  extract → validate → persist → canonicalize → recompute trends.
- After processing, runs alert checks:
  * NEW_EMERGING — a canonical theme just crossed into emerging status
  * CRITICAL_PAIN — newly-arrived critical-severity pain point
  * CHURN_RISK — newly-arrived theme that looks like a churn signal
- Regenerates the executive brief once per N minutes (default 60).
- Idempotent: re-runs do not duplicate work or alerts.

Run
---
    python pipeline/watcher.py
    # or
    POLL_INTERVAL=5 BRIEF_INTERVAL=300 python pipeline/watcher.py

To simulate a new conversation arriving while it runs: drop a new .txt file
into mock_data/ (any format the parser recognizes). The watcher will pick it
up within POLL_INTERVAL seconds, process it, and fire any alerts it triggers.

Production
----------
Replace the directory poller with a webhook receiver (Gong/Zendesk/Intercom
push events). Replace _emit() in alerts.py with a Slack webhook POST. Replace
generate_brief()'s file write with an email or Slack post. Everything else
stays.
"""
from __future__ import annotations

import os
import sys
import time
import signal
from pathlib import Path
from datetime import datetime, timezone

# Imports work whether run as module or script
try:
    from .pipeline import (
        run_pipeline, init_db, build_dashboard_payload, detect_trends,
        get_processed_ids, process_one_conversation, canonicalize_themes,
        parse_mock_file, MockClient, GroqClient, AnthropicClient, LLMClient,
    )
    from .alerts import run_alert_checks
    from .brief import generate_brief
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from pipeline import (
        run_pipeline, init_db, build_dashboard_payload, detect_trends,
        get_processed_ids, process_one_conversation, canonicalize_themes,
        parse_mock_file, MockClient, GroqClient, AnthropicClient, LLMClient,
    )
    from alerts import run_alert_checks
    from brief import generate_brief


def make_client(fixtures_path: Path, use_real_api: bool) -> LLMClient:
    if use_real_api and os.getenv("GROQ_API_KEY"):
        print("→ Using GroqClient (real API)")
        return GroqClient()
    if use_real_api and os.getenv("ANTHROPIC_API_KEY"):
        print("→ Using AnthropicClient (real API)")
        return AnthropicClient()
    print("→ Using MockClient (demo mode — drop files in mock_data/ to simulate new arrivals)")
    return MockClient(fixtures_path)


def scan_for_new(mock_data_dir: Path, seen_ids: set[str]) -> list:
    """Return Conversation objects for any file whose conversations aren't in seen_ids."""
    new_convs = []
    for path in sorted(mock_data_dir.glob("*.txt")):
        for conv in parse_mock_file(path):
            if conv.conversation_id not in seen_ids:
                new_convs.append(conv)
    return new_convs


def watch(
    mock_data_dir: Path,
    db_path: Path,
    dashboard_path: Path,
    fixtures_path: Path,
    alerts_log_path: Path,
    brief_dir: Path,
    poll_interval: int = 10,
    brief_interval: int = 3600,
    use_real_api: bool = False,
):
    """Main watcher loop. Stops on SIGINT (Ctrl-C)."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = init_db(db_path)
    client = make_client(fixtures_path, use_real_api)

    # Graceful shutdown
    running = {"flag": True}
    def stop(*_): running["flag"] = False
    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)

    print(f"\n👀 Watching {mock_data_dir} (poll every {poll_interval}s)")
    print(f"   Brief refreshes every {brief_interval}s")
    print(f"   Alerts → {alerts_log_path}")
    print(f"   Press Ctrl-C to stop.\n")

    last_brief_time = 0.0
    cycle = 0

    while running["flag"]:
        cycle += 1
        seen = get_processed_ids(conn)
        new_convs = scan_for_new(mock_data_dir, seen)

        if new_convs:
            print(f"\n[{datetime.now().strftime('%H:%M:%S')}] cycle {cycle}: "
                  f"{len(new_convs)} new conversation(s) detected")
            new_ids = []
            for conv in new_convs:
                try:
                    result, issues = process_one_conversation(conn, client, conv)
                    new_ids.append(conv.conversation_id)
                    print(f"  ✓ {conv.conversation_id} ({conv.source}/{conv.conversation_type}): "
                          f"{len(result.themes)} themes, {len(result.pain_points)} pains, "
                          f"{len(result.feature_requests)} requests"
                          + (f", {len(issues)} validation issues" if issues else ""))
                except Exception as e:
                    print(f"  ✗ Failed on {conv.conversation_id}: {e}")

            # Re-cluster and recompute trends after new data
            canonicalize_themes(conn)
            trends = detect_trends(conn)

            # Update dashboard payload
            payload = build_dashboard_payload(conn)
            import json
            with open(dashboard_path, "w") as f:
                json.dump(payload, f, indent=2, default=str)

            # Fire alerts
            alerts = run_alert_checks(conn, trends, new_ids, alerts_log_path)
            if not alerts:
                print(f"  (no new alerts)")
            else:
                print(f"  → {len(alerts)} alert(s) fired")

        # Periodic brief regeneration
        now = time.time()
        if now - last_brief_time > brief_interval:
            print(f"\n[{datetime.now().strftime('%H:%M:%S')}] Regenerating weekly brief...")
            payload = build_dashboard_payload(conn)
            generate_brief(conn, payload, brief_dir, use_llm=use_real_api)
            last_brief_time = now

        # Sleep with responsive interrupt
        for _ in range(poll_interval):
            if not running["flag"]:
                break
            time.sleep(1)

    print("\n👋 Watcher stopped.")


if __name__ == "__main__":
    base = Path(__file__).resolve().parent.parent
    (base / "outputs").mkdir(exist_ok=True)
    watch(
        mock_data_dir=base / "mock_data",
        db_path=base / "outputs" / "insights.db",
        dashboard_path=base / "outputs" / "dashboard_payload.json",
        fixtures_path=base / "pipeline" / "mock_extractions.json",
        alerts_log_path=base / "outputs" / "alerts.jsonl",
        brief_dir=base / "outputs",
        poll_interval=int(os.getenv("POLL_INTERVAL", "10")),
        brief_interval=int(os.getenv("BRIEF_INTERVAL", "3600")),
        use_real_api=os.getenv("USE_REAL_API") == "1",
    )
