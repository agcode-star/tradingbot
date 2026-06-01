"""
Daily EOD runner — executes all steps in sequence.

Usage:
    python daily_runner.py            # today
    python daily_runner.py 2026-05-14 # specific date
"""
import logging
import sys
import time
from pathlib import Path

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
LOGGER = logging.getLogger(__name__)


def _run_step(step_name: str, fn, *args):
    print(f"\n{'=' * 70}")
    print(f"STEP: {step_name}")
    print("=" * 70)
    start = time.time()
    try:
        fn(*args)
        elapsed = round(time.time() - start, 2)
        print(f"\n✔ {step_name} completed in {elapsed}s")
        return True
    except Exception as exc:
        LOGGER.exception(f"{step_name} failed: {exc}")
        print(f"\n✘ {step_name} FAILED: {exc}")
        return False


def run_daily(trade_date=None):
    from eod_trade_result import run_eod_analysis
    from multiday_tracker import run_multiday_tracker
    from market_context import run_market_context
    from scanner import run_market_scan
    from signal_tracker import save_scan_results

    date_label = trade_date or "today"
    print(f"\n{'=' * 70}")
    print(f"DAILY RUNNER — {date_label}")
    print(f"{'=' * 70}")

    steps = [
        ("EOD Trade Result",   run_eod_analysis,     trade_date),
        ("Multiday Tracker",   run_multiday_tracker, trade_date),
        ("Market Context",     run_market_context,   trade_date),
    ]

    failed = []
    for name, fn, arg in steps:
        success = _run_step(name, fn, arg)
        if not success:
            failed.append(name)

    # Scanner does not take a date argument
    print(f"\n{'=' * 70}")
    print("STEP: Market Scanner")
    print("=" * 70)
    start = time.time()
    try:
        results = run_market_scan(show_wait=False)
        save_scan_results(results)
        elapsed = round(time.time() - start, 2)
        print(f"\n✔ Market Scanner completed in {elapsed}s")
    except Exception as exc:
        LOGGER.exception(f"Market Scanner failed: {exc}")
        print(f"\n✘ Market Scanner FAILED: {exc}")
        failed.append("Market Scanner")

    # Final summary
    print(f"\n{'=' * 70}")
    print("DAILY RUNNER SUMMARY")
    print("=" * 70)
    all_steps = ["EOD Trade Result", "Multiday Tracker", "Market Context", "Market Scanner"]
    for step in all_steps:
        status = "✘ FAILED" if step in failed else "✔ OK"
        print(f"  {status:<12} {step}")
    print("=" * 70)

    if failed:
        print(f"\n{len(failed)} step(s) failed — check logs above.")
    else:
        print("\nAll steps completed successfully.")


if __name__ == "__main__":
    date_arg = sys.argv[1] if len(sys.argv) > 1 else None
    run_daily(date_arg)
