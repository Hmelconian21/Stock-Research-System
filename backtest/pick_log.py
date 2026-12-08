"""
Pick Log
--------
Saves the top-ranked stocks from each combined_report.py run to
picks_history.csv, so backtest.py can later measure how they actually did.

Why a log instead of a classic backtest: yfinance only returns *today's*
fundamentals. Re-running the screener on old dates would score past stocks
with data nobody had at the time (look-ahead bias), which makes any backtest
look better than reality. Logging the picks as they're made means every
result in backtest.py uses only information that existed on the pick date.

combined_report.py calls log_picks() automatically after every full run
(test-mode runs are not logged). To backfill picks from saved reports:

    python3 backtest/pick_log.py --seed combined_report/combined_report.txt
"""

import csv
import os
import re
import sys
from datetime import datetime

HISTORY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "picks_history.csv")
FIELDS = ["run_time", "rank", "ticker", "score", "sector", "price", "red_flags"]


def _load_keys():
    """(run_time, ticker) pairs already logged, so re-seeding never duplicates."""
    if not os.path.exists(HISTORY_FILE):
        return set()
    with open(HISTORY_FILE) as f:
        return {(r["run_time"], r["ticker"]) for r in csv.DictReader(f)}


def _append(rows):
    existing = _load_keys()
    new_rows = [r for r in rows if (r["run_time"], r["ticker"]) not in existing]
    if not new_rows:
        return 0
    write_header = not os.path.exists(HISTORY_FILE)
    with open(HISTORY_FILE, "a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        if write_header:
            writer.writeheader()
        writer.writerows(new_rows)
    return len(new_rows)


def log_picks(top_results, run_time=None):
    """Append one run's top-ranked stocks. top_results is the list built in
    combined_report.py (each with ticker, score, sector, metrics, and
    statement_checks)."""
    run_time = (run_time or datetime.now()).strftime("%Y-%m-%d %H:%M")
    rows = []
    for rank, r in enumerate(top_results, start=1):
        checks = r.get("statement_checks") or {}
        fired = [name for name, result in checks.items() if result.get("flag")]
        rows.append({
            "run_time": run_time,
            "rank": rank,
            "ticker": r["ticker"],
            "score": r["score"],
            "sector": r["sector"],
            "price": r["metrics"].get("price"),
            "red_flags": "; ".join(fired),
        })
    return _append(rows)


# A ranked line in combined_report.txt looks like:
#   #1  MU  |  score: 89.1  |  Information Technology  |  $1078.80 (+3.18% today)
_PICK_LINE = re.compile(r"^#(\d+)\s+(\S+)\s+\|\s+score:\s+([\d.]+)\s+\|\s+(.+?)\s+\|\s+\$([\d.]+)")
_CHECK_LINE = re.compile(r"^\s{6}(.+?):\s+(FLAGGED|OK|N/A)\s*$")


def parse_report(path):
    """Rebuild a run's picks from a saved combined_report.txt."""
    with open(path) as f:
        lines = f.read().splitlines()

    run_time = None
    for line in lines:
        if line.startswith("Generated:"):
            run_time = line.split(":", 1)[1].strip()
            break
    if run_time is None:
        raise ValueError(f"{path}: no 'Generated:' line, can't tell when these picks were made")
    if any("[TEST MODE]" in line for line in lines[:3]):
        raise ValueError(f"{path}: this is a test-mode report, not a full run")

    rows, current = [], None
    for line in lines:
        m = _PICK_LINE.match(line)
        if m:
            rank, ticker, score, sector, price = m.groups()
            sector = sector.replace(" [bank/insurer model]", "")
            current = {"run_time": run_time, "rank": int(rank), "ticker": ticker,
                       "score": float(score), "sector": sector, "price": float(price), "flags": []}
            rows.append(current)
            continue
        c = _CHECK_LINE.match(line)
        if c and current is not None and c.group(2) == "FLAGGED":
            current["flags"].append(c.group(1))

    for r in rows:
        r["red_flags"] = "; ".join(r.pop("flags"))
    return rows


if __name__ == "__main__":
    if len(sys.argv) < 3 or sys.argv[1] != "--seed":
        print("usage: python3 backtest/pick_log.py --seed path/to/combined_report.txt [more reports...]")
        sys.exit(1)
    for path in sys.argv[2:]:
        added = _append(parse_report(path))
        print(f"{path}: added {added} picks to {HISTORY_FILE}")
