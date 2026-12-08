"""
Pick Backtest
-------------
Measures how the screener's logged top-10 picks (picks_history.csv, written
by pick_log.py) actually performed against the S&P 500, using SPY as the
benchmark.

How a pick is measured:
  - Each trading day is one "cohort": the top 10 from that day's first run.
    The pipeline runs three times a day, so later runs the same day are
    ignored rather than counting the same picks three times.
  - Entry is the closing price on the pick date, for the stocks and for SPY
    alike. The screener runs in the morning, so buying at that day's close
    is something you could actually have done.
  - Each cohort is an equal-weighted portfolio of its picks, held for
    1, 3, 6 and 12 months (21/63/126/252 trading days), plus "to date".
    A horizon is only reported once enough time has passed.
  - Prices are adjusted for splits and dividends, so returns are total returns.

Run:     python3 backtest/backtest.py
Outputs: prints to terminal, writes backtest_results.txt, and saves
         backtest_chart.png if matplotlib is installed.

Price source: Tiingo when TIINGO_API_KEY is set (official API, free key at
tiingo.com), otherwise yfinance. All price fetching goes through
get_close_prices(), so changing the source never touches the math.
"""

import csv
import os
import sys
import time
from datetime import datetime, timedelta

import pandas as pd
import requests

HERE = os.path.dirname(os.path.abspath(__file__))
HISTORY_FILE = os.path.join(HERE, "picks_history.csv")
RESULTS_FILE = os.path.join(HERE, "backtest_results.txt")
CHART_FILE = os.path.join(HERE, "backtest_chart.png")

BENCHMARK = "SPY"
HORIZONS = {"1M": 21, "3M": 63, "6M": 126, "12M": 252}  # trading days
TIINGO_API_KEY = os.environ.get("TIINGO_API_KEY")
TIINGO_DELAY_SECONDS = 0.5  # one request per ticker; stay well inside the free tier's rate limit


# ---------------------------------------------------------------------------
# PRICES
# ---------------------------------------------------------------------------


def _tiingo_closes(ticker, start):
    resp = requests.get(
        f"https://api.tiingo.com/tiingo/daily/{ticker}/prices",
        params={"startDate": start.strftime("%Y-%m-%d")},
        headers={"Authorization": f"Token {TIINGO_API_KEY}", "Content-Type": "application/json"},
        timeout=20,
    )
    resp.raise_for_status()
    rows = resp.json()
    if not rows:
        return None
    s = pd.Series({pd.Timestamp(r["date"][:10]): r["adjClose"] for r in rows}, name=ticker)
    return s.sort_index()


def _yfinance_closes(tickers, start):
    import yfinance as yf
    data = yf.download(tickers, start=start.strftime("%Y-%m-%d"), auto_adjust=True,
                       progress=False, threads=True)
    closes = data["Close"]
    if isinstance(closes, pd.Series):  # a single ticker comes back as a Series
        closes = closes.to_frame(tickers[0])
    closes.index = pd.to_datetime(closes.index).tz_localize(None).normalize()
    return closes


def get_close_prices(tickers, start):
    """Daily split- and dividend-adjusted closes, one column per ticker,
    indexed by trading date. Tickers with no data are left out."""
    if TIINGO_API_KEY:
        print(f"Fetching prices from Tiingo for {len(tickers)} tickers...")
        series = []
        for t in tickers:
            try:
                s = _tiingo_closes(t, start)
                if s is not None:
                    series.append(s)
            except Exception as e:
                print(f"  [warning] Tiingo had no prices for {t}: {e}")
            time.sleep(TIINGO_DELAY_SECONDS)
        closes = pd.concat(series, axis=1) if series else pd.DataFrame()
    else:
        print(f"Fetching prices from yfinance for {len(tickers)} tickers "
              "(set TIINGO_API_KEY to use Tiingo instead)...")
        closes = _yfinance_closes(tickers, start)
    return closes.dropna(axis=1, how="all").sort_index()


# ---------------------------------------------------------------------------
# PICKS
# ---------------------------------------------------------------------------


def load_cohorts():
    """{pick date: [pick rows]} keeping only the first run of each day."""
    if not os.path.exists(HISTORY_FILE):
        sys.exit(f"No picks logged yet ({HISTORY_FILE} not found). Run combined_report.py, "
                 "or seed from a saved report with pick_log.py --seed.")
    runs = {}
    with open(HISTORY_FILE) as f:
        for r in csv.DictReader(f):
            runs.setdefault(r["run_time"], []).append(r)
    cohorts = {}
    for run_time in sorted(runs):
        day = pd.Timestamp(run_time[:10])
        cohorts.setdefault(day, runs[run_time])  # first run of the day wins
    return cohorts


# ---------------------------------------------------------------------------
# RETURNS
# ---------------------------------------------------------------------------


def entry_index(closes, day):
    """Position of the first trading day on or after the pick date."""
    pos = closes.index.searchsorted(day)
    return pos if pos < len(closes.index) else None


def cohort_returns(closes, picks, day):
    """Per-horizon results for one cohort: equal-weight portfolio return,
    SPY return, and how many picks beat SPY."""
    start = entry_index(closes, day)
    if start is None:
        return {}, []
    tickers = [p["ticker"] for p in picks]
    missing = [t for t in tickers if t not in closes.columns or pd.isna(closes[t].iloc[start])]
    held = [t for t in tickers if t not in missing]

    horizons = dict(HORIZONS)
    horizons["To date"] = len(closes.index) - 1 - start
    results = {}
    for name, days in horizons.items():
        end = start + days
        if days <= 0 or end >= len(closes.index):
            continue  # not enough time has passed yet
        bench = closes[BENCHMARK].iloc[end] / closes[BENCHMARK].iloc[start] - 1
        stock_rets = {}
        for t in held:
            exit_price = closes[t].iloc[:end + 1].dropna().iloc[-1]  # last price if it stopped trading
            stock_rets[t] = exit_price / closes[t].iloc[start] - 1
        if not stock_rets:
            continue
        results[name] = {
            "days": days,
            "end_date": closes.index[end],
            "portfolio": sum(stock_rets.values()) / len(stock_rets),
            "benchmark": bench,
            "beat": sum(1 for v in stock_rets.values() if v > bench),
            "count": len(stock_rets),
            "by_ticker": stock_rets,
        }
    return results, missing


# ---------------------------------------------------------------------------
# REPORT
# ---------------------------------------------------------------------------


def pct(x):
    return f"{x * 100:+.1f}%"


def build_report(cohorts, all_results, missing_by_day):
    lines = ["=" * 78, "SCREENER PICK BACKTEST: TOP-10 PICKS VS. S&P 500 (SPY)", "=" * 78,
             f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M')}",
             f"Price source: {'Tiingo' if TIINGO_API_KEY else 'yfinance'}",
             f"Cohorts: {len(cohorts)} pick dates, "
             f"{min(cohorts).date()} to {max(cohorts).date()}", ""]

    lines.append("--- SUMMARY (average across cohorts, equal-weight top 10) ---")
    lines.append(f"  {'Horizon':<9}{'Cohorts':>8}{'Picks':>10}{'SPY':>10}{'Excess':>10}{'Beat SPY':>11}")
    for name in list(HORIZONS) + ["To date"]:
        rows = [res[name] for res in all_results.values() if name in res]
        if not rows:
            lines.append(f"  {name:<9}{0:>8}   (not enough time has passed yet)")
            continue
        port = sum(r["portfolio"] for r in rows) / len(rows)
        bench = sum(r["benchmark"] for r in rows) / len(rows)
        won = sum(1 for r in rows if r["portfolio"] > r["benchmark"])
        lines.append(f"  {name:<9}{len(rows):>8}{pct(port):>10}{pct(bench):>10}"
                     f"{pct(port - bench):>10}{f'{won}/{len(rows)}':>11}")
    lines.append("  (Beat SPY = cohorts whose top 10 out-returned SPY over that horizon)")

    # Did the SEC red flags warn about the right stocks? Compare flagged and
    # clean picks on the longest horizon each cohort has reached.
    flagged, clean = [], []
    for day, res in all_results.items():
        if not res:
            continue
        longest = res[max(res, key=lambda k: res[k]["days"])]
        flags = {p["ticker"]: bool(p["red_flags"]) for p in cohorts[day]}
        for t, ret in longest["by_ticker"].items():
            (flagged if flags.get(t) else clean).append(ret - longest["benchmark"])
    lines.append("\n--- RED-FLAG CHECK (each pick vs. SPY, longest horizon reached) ---")
    for label, vals in (("Picks with 1+ SEC red flag", flagged), ("Picks with no red flags", clean)):
        if vals:
            lines.append(f"  {label:<28} {len(vals):>3} picks  avg excess {pct(sum(vals) / len(vals))}")
        else:
            lines.append(f"  {label:<28}   0 picks")

    lines.append("\n--- BY COHORT ---")
    for day in sorted(all_results):
        res = all_results[day]
        lines.append(f"\n{day.date()}  top 10: {', '.join(p['ticker'] for p in cohorts[day])}")
        if missing_by_day.get(day):
            lines.append(f"  no price data, left out: {', '.join(missing_by_day[day])}")
        if not res:
            lines.append("  (no trading days since this pick yet)")
            continue
        for name, r in res.items():
            lines.append(f"  {name:<8} to {r['end_date'].date()}:  picks {pct(r['portfolio'])}  "
                         f"SPY {pct(r['benchmark'])}  excess {pct(r['portfolio'] - r['benchmark'])}  "
                         f"({r['beat']}/{r['count']} beat SPY)")
        latest = res[max(res, key=lambda k: res[k]["days"])]
        best = sorted(latest["by_ticker"].items(), key=lambda kv: kv[1], reverse=True)
        lines.append("  per stock (to date): " + ", ".join(f"{t} {pct(v)}" for t, v in best))

    lines.append("\n--- CAVEATS ---")
    lines.append("  - Few cohorts means a small sample; one or two big movers can swing the averages.")
    lines.append("  - Cohorts a few days apart hold mostly the same stocks, so they aren't independent results.")
    lines.append("  - No trading costs or taxes. Not investment advice.")
    lines.append("")
    return "\n".join(lines)


def save_chart(closes, cohorts):
    """Growth of $1: average path of the equal-weight top 10 vs. SPY,
    lined up by trading days since each pick date."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        print("(matplotlib not installed -- skipping chart)")
        return
    pick_paths, spy_paths = [], []
    for day, picks in cohorts.items():
        start = entry_index(closes, day)
        if start is None:
            continue
        held = [p["ticker"] for p in picks if p["ticker"] in closes.columns
                and not pd.isna(closes[p["ticker"]].iloc[start])]
        if not held:
            continue
        window = closes.iloc[start:]
        growth = window[held].ffill() / window[held].iloc[0]
        pick_paths.append(growth.mean(axis=1).reset_index(drop=True))
        spy_paths.append((window[BENCHMARK] / window[BENCHMARK].iloc[0]).reset_index(drop=True))
    if not pick_paths:
        return
    picks_avg = pd.concat(pick_paths, axis=1).mean(axis=1)
    spy_avg = pd.concat(spy_paths, axis=1).mean(axis=1)

    fig, ax = plt.subplots(figsize=(9, 4.5))
    ax.plot(picks_avg.index, picks_avg.values, label="Screener top 10 (equal weight)", color="#1f5fa8", lw=2)
    ax.plot(spy_avg.index, spy_avg.values, label="S&P 500 (SPY)", color="#8a8a8a", lw=2)
    ax.axhline(1, color="#cccccc", lw=0.8)
    ax.set_xlabel("Trading days after pick date")
    ax.set_ylabel("Growth of $1")
    ax.set_title(f"Screener picks vs. SPY, averaged over {len(pick_paths)} pick date(s)")
    ax.legend(frameon=False)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    fig.tight_layout()
    fig.savefig(CHART_FILE, dpi=150)
    print(f"Saved chart to {CHART_FILE}")


def main():
    cohorts = load_cohorts()
    tickers = sorted({p["ticker"] for picks in cohorts.values() for p in picks} | {BENCHMARK})
    start = min(cohorts) - timedelta(days=7)
    closes = get_close_prices(tickers, start)
    if BENCHMARK not in closes.columns:
        sys.exit(f"Couldn't get {BENCHMARK} prices, so there's nothing to compare against.")

    all_results, missing_by_day = {}, {}
    for day, picks in cohorts.items():
        all_results[day], missing_by_day[day] = cohort_returns(closes, picks, day)

    report = build_report(cohorts, all_results, missing_by_day)
    print("\n" + report)
    with open(RESULTS_FILE, "w") as f:
        f.write(report)
    print(f"Saved to {RESULTS_FILE}")
    save_chart(closes, cohorts)


if __name__ == "__main__":
    main()
