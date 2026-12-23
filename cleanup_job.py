"""Standalone daily cleanup job using the `schedule` library (or one-shot for cron).

Performs daily maintenance:
  1. Auto-lock expired doctor accounts (6-month validity elapsed, not deleted).
  2. Mark closed cases within 30 days of deletion as `pending_deletion` and log notice.
  3. Hard-delete expired reports + encrypted image/thumbnail/Grad-CAM files (log ID only).
  4. Hard-delete patients who requested early deletion after purging their files.
  5. Purge expired chat_logs and stale OTP records, keeping anonymised stats intact.
"""

from __future__ import annotations

import argparse
import json
import time

import schedule

from src.db.init_db import init_database
from src.services.lifecycle import run_daily_cleanup


def _run_once_and_print() -> dict[str, int]:
    summary = run_daily_cleanup()
    print(json.dumps(summary, indent=2))
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run daily retention cleanup and 6-month doctor expiry locking."
    )
    parser.add_argument(
        "--daemon",
        action="store_true",
        help="Keep running via `schedule` instead of exiting after one run.",
    )
    parser.add_argument(
        "--at",
        default="02:00",
        help="Daily HH:MM time (24h) when running with --daemon (default: 02:00).",
    )
    args = parser.parse_args()

    init_database()

    if not args.daemon:
        _run_once_and_print()
        return 0

    schedule.every().day.at(args.at).do(_run_once_and_print)
    print(f"Daily cleanup scheduler started (runs every day at {args.at}). Press Ctrl+C to stop.")
    try:
        while True:
            schedule.run_pending()
            time.sleep(30)
    except KeyboardInterrupt:
        print("Cleanup scheduler stopped.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
