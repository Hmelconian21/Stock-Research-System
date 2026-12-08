# S&P 500 Stock Research System

An automated equity-research pipeline that ranks the 500 companies in the S&P 500 on relative value against their GICS sector peers. It then checks the top 10 for earnings-quality red flags in their SEC filings and emails a summary three times every trading day.

![Sample output](assets/sample-output.png)

## What's in this repo

| Folder | What it does |
|---|---|
| [`combined_report/`](combined_report/) | **Start here.** The main pipeline: runs the screener, the filing checks and the news fetch, then writes the report and sends the email |
| [`screener/`](screener/) | Ranks every S&P 500 company against its sector peers on six valuation metrics |
| [`statement_analyzer/`](statement_analyzer/) | Checks SEC filings for earnings-quality red flags |
| [`backtest/`](backtest/) | Logs each day's top 10 and measures how they did against the S&P 500 |
| [`market-data/`](market-data/) | The S&P 500 constituent list: tickers, sectors and SEC IDs |
| [`assets/`](assets/) | Images used in this README |

## How it works

```mermaid
flowchart TD
    CRON["cron: 9:35, 12:30, 15:45 Mon-Fri"] --> LOAD
    CSV[("sp500_constituents.csv<br/>503 tickers · 11 GICS sectors · CIKs")] --> LOAD["Load constituents<br/>one share class per company, grouped by sector"]
    LOAD --> FETCH["Fetch fundamentals + price<br/>yfinance .info, 0.3s delay per request"]
    FETCH --> FILTER["Keep equities only<br/>skip tickers with no/negative EPS"]
    FILTER --> CLIP["Clip outlier metrics<br/>to sane bounds"]
    CLIP --> SCORE["Percentile rank within sector<br/>standard or bank/insurer model<br/>→ composite score 0-100"]
    SCORE --> RANK["Rank all scored stocks"]
    RANK --> TOP["Top 10"]
    TOP --> SEC["SEC EDGAR companyfacts API<br/>ticker → CIK → XBRL facts"]
    SEC --> FLAGS["3 earnings-quality checks<br/>year-over-year / trailing 12 months"]
    TOP --> NEWS["Per-ticker headlines<br/>yfinance → Yahoo RSS fallback,<br/>kept only if they name the company"]
    IDX["^GSPC · ^DJI · ^IXIC"] --> MKT["Market headlines<br/>de-duplicated"]
    FLAGS --> REPORT["combined_report.txt"]
    NEWS --> REPORT
    MKT --> REPORT
    REPORT --> EMAIL["Email alert<br/>Gmail SMTP over SSL"]
```

## Features

- **Full-index screening:** scores every company in the S&P 500 against its real GICS sector peers rather than a hand-picked peer list. The index has 503 tickers, but companies with two share classes (GOOGL/GOOG, FOXA/FOX, NWSA/NWS) are counted once, matched by SEC CIK, which leaves 500 companies. A recent full run scored 472 of them. The other 28 were skipped: 27 because their trailing EPS was negative or missing, and Berkshire Hathaway because its GAAP earnings swing with its investment portfolio.
- **Six weighted valuation metrics:**
  - PEG (25%)
  - EV/EBITDA (25%)
  - ROE (15%)
  - Revenue growth (15%)
  - FCF yield (10%)
  - Debt/equity (10%)

  Each metric is scored as the stock's percentile rank among its sector peers, and the weighted ranks combine into one composite score from 0 to 100.
- **Separate model for banks and insurers:** 42 banks, insurers, brokers and lenders are scored on P/B (30%), ROE (35%), PEG (15%) and revenue growth (20%) instead, ranked only against each other. They're picked by GICS sub-industry, and the report tags them `[bank/insurer model]`.
- **SEC filing red-flag checks** on the top 10, using XBRL data from EDGAR's `companyfacts` API rather than PDF scraping:
  - Receivables growing 15+ percentage points faster than revenue, year over year
  - Operating cash flow below 0.7× net income over the trailing twelve months
  - A gross-margin swing of 5+ percentage points versus the same quarter a year earlier
- **News context:** up to three headlines for each top-10 stock, kept only if they mention its ticker or company name, plus up to five de-duplicated market headlines drawn from the S&P 500, Dow, and Nasdaq index feeds.
- **Gas spread (screener only):** European (TTF) minus US (Henry Hub) natural gas in USD/MMBtu, with its change over 90 days. It measures US nitrogen-fertilizer producers' cost advantage and also prints under CF's entry.
- **Email alert after every run:** lists the top 10 tickers with their scores and names which red-flag checks fired for which stocks. The full report is saved to `combined_report.txt`.
- **Pick tracking and backtest:** every full run logs its top 10 to `backtest/picks_history.csv`, and `backtest/backtest.py` measures how those picks did against SPY at 1, 3, 6 and 12 months. It also checks whether the SEC red flags actually pointed at the weaker picks. See [Backtesting the picks](#backtesting-the-picks).
- **Growth variant:** `growth_screener.py` applies a hard ≥10% revenue-growth filter before ranking. It reuses the same scoring code.

## Challenges I solved

- **Capped bad yfinance data so one outlier can't distort a whole sector.** yfinance sometimes returns extreme values, such as ROE in the thousands of percent or debt/equity above 50,000%. These come from negative equity or one-off accounting events. When stocks were scored against their sector average, one bad data point could distort the score of every peer in that sector. I added per-metric bounds (`METRIC_CLIP`) that cap each value before it enters any average or score. The sector averages shown in the report use the clipped values, while each stock's raw value still appears, marked `[clipped for scoring]`.
- **Stopped quarterly SEC figures from being compared against annual ones.** The same XBRL tag holds both quarterly (10-Q, ~90 days) and annual (10-K, ~365 days) values. Comparing the two most recent entries by end date could pair a quarter against a full year. One result was NVDA showing −62% revenue "growth." I filtered income-statement and cash-flow facts down to entries whose duration is within 20 days of the latest entry's, so a quarter is only compared with another quarter.
- **Fixed false red flags on seasonal businesses by comparing each quarter with the same quarter a year earlier.** Matching period lengths still compared each company's two most recent quarters, so a seasonal business got flagged for its normal calendar. Deckers (UGG boots) showed revenue "falling 47.9%" because its spring quarter was compared with the holiday quarter. Its cash flow looked weak too, because retailers build inventory before the holidays. Worse, receivables were checked on different dates from the revenue they were compared against. The checks now compare the latest quarter with the same quarter a year earlier, with receivables taken on those exact dates, and compare cash flow with net income over trailing twelve months, rebuilt as last fiscal year + this year-to-date − last year's same year-to-date, since companies only report cash flow year-to-date. Each note now says which periods it compared. On six seasonal retailers, this cleared the false flags for Deckers and Ulta and surfaced a real one for Lululemon: receivables up 22.9% year over year while revenue fell 4.3%. Showing the compared dates also exposed a worse bug: when a company stopped using an XBRL tag, the old checks silently compared years that didn't match. CF Industries' cash-flow check divided 2026 cash flow by 2012 net income, and Expedia's gross margin used 2026 revenue with 2019 costs. The code now takes each figure from whichever tag has the newest filings, adds the tags these companies switched to, and returns "insufficient data" with the date instead of comparing anything more than about a year older than the company's latest filing. Best Buy stopped tagging quarterly revenue altogether, so its revenue is rebuilt from gross profit plus cost of goods sold.
- **Made the pipeline survive inconsistent SEC tags, shifting yfinance fields and a broken news feed.** Companies report the same concept under different XBRL tags. Revenue alone has three common tags (`Revenues`, `RevenueFromContractWithCustomerExcludingAssessedTax`, `SalesRevenueNet`), so each check tries a list of tags in order. When `GrossProfit` isn't reported, gross profit is derived from revenue minus COGS. On the yfinance side, the code falls back between `trailingPegRatio`/`pegRatio` and `currentPrice`/`regularMarketPrice`, handles two different news formats, falls back to Yahoo's RSS headline feed after yfinance's news endpoint started returning 404s, and waits 0.3s between requests to stay under Yahoo's rate limits during a 500-ticker scan.
- **Switched to percentile ranks after a near-zero sector average produced a score of 643.8.** I originally scored each metric as a percentage difference from its sector average. When a sector's average was near zero, as FCF yield often is, one stock showed "+6,505.9% vs sector" on FCF yield and a composite score of 643.8, swamping every other metric. I switched to percentile rank within each sector: the share of sector peers a stock beats on each metric, with ties counted as half. Every metric score is now bounded between 0 and 100, so one outlier can't dominate the ranking. I chose rank over a z-score because a z-score divides by the sector's standard deviation, which has the same problem when values are tightly bunched.
- **Counted each company once, even when it trades under two share classes.** GOOG and GOOGL are the same company, but the two classes trade at slightly different prices, so yfinance gave them slightly different valuation ratios. In small peer groups they ended up ranked against each other: in one test run, GOOG scored 80 and GOOGL scored 20. Share classes have the same SEC CIK, so I now keep one ticker per CIK. The 503 index listings resolve to 500 companies automatically, with no hardcoded list to maintain.
- **Built a separate scoring model for banks and insurers, whose debt is the business itself.** EV/EBITDA, FCF yield and debt/equity treat debt and cash flows as signs of leverage or spare cash, but for banks and insurers they're the business itself: deposits, insurance float, client balances. yfinance often had no EV/EBITDA or FCF for banks at all, so they were effectively ranked on the few metrics left, against payment networks and exchanges. I gave the 42 banks, insurers, brokers and lenders their own model, chosen by GICS sub-industry plus the three custody banks GICS files with asset managers. It scores P/B, ROE, PEG and revenue growth, and ranks each metric only against peers on the same model, because payment networks' ROE runs 5–20× a bank's. Scores stay on the 0–100 scale under both models. Banks with low P/B rose (USB went from #437 to #302), while HIG fell from #3 to #51, because its rank had leaned on a one-off 0.12 PEG. To check that the change didn't touch anyone else, I scored the standard-model companies with the old code on the same data and got identical results. Berkshire Hathaway is excluded and listed with its reason: since 2018, GAAP has counted its unrealized investment gains as earnings, which distorts its ROE, PEG and even yfinance's revenue figure, and yfinance's P/B for it is off by about 1,500×.

## Backtesting the picks

Ranking stocks is only useful if the top-ranked ones go on to beat the market, so the pipeline keeps score on itself.

**Why it logs picks instead of replaying the past.** yfinance only gives today's fundamentals. Running the screener "as of" an old date would score past stocks with numbers nobody had at the time. That's look-ahead bias, and it makes a backtest look better than reality. Instead, `combined_report.py` saves each run's top 10, with that day's price and any red flags, to `backtest/picks_history.csv`. Every result therefore uses only information that existed on the pick date. The log is seeded with the October 7, 2026 run.

**How returns are measured.** Each trading day's first run is one cohort. Later runs the same day are skipped so the same picks aren't counted three times. Each cohort is an equal-weighted portfolio bought at the pick date's close and compared with SPY over 1, 3, 6 and 12 months, using split- and dividend-adjusted prices. Horizons only appear once enough time has passed. The report also splits picks into red-flagged and clean, which tests whether the SEC checks point at the weaker stocks.

The `price` column in `picks_history.csv` is the raw price on the pick date and isn't adjusted for later splits. For example, SNDK's October 7 entry of $1,722.40 predates its 8-for-1 split on November 20, 2026. Returns are calculated from adjusted prices fetched at run time, not from that column, so a split doesn't distort the results.

```bash
python3 backtest/backtest.py    # → backtest/backtest_results.txt and backtest_chart.png
```

![Growth of $1 in the screener's equal-weight top 10 vs. SPY, by trading days after the pick date](backtest/backtest_chart.png)

*Covers the October 7, 2026 picks so far.*

Prices come from [Tiingo](https://www.tiingo.com)'s official API when `TIINGO_API_KEY` is set, and from yfinance otherwise. Both go through one function, so switching sources doesn't touch the math.

**Limits.** With only a handful of cohorts the sample is small, and cohorts a few days apart hold mostly the same stocks. The results become meaningful after several months of daily logging. Trading costs and taxes aren't included.

## Tech stack

- **Python 3:** `requests`, `yfinance`, `pandas`, `matplotlib` (backtest chart), and the standard library (`csv`, `smtplib`, `email`)
- **Data sources:** Yahoo Finance via `yfinance` for prices and ratios, Tiingo (optional) for backtest prices, Yahoo's RSS feed for headlines, and the SEC EDGAR XBRL API for filed financial statements
- **Scheduling:** `cron`, plus `caffeinate` to keep the Mac awake during market hours
- **Alerts:** Gmail SMTP over SSL, with credentials read from environment variables

## Run it

### Setup

```bash
git clone https://github.com/Hmelconian21/Stock-Research-System.git
cd Stock-Research-System
pip install -r requirements.txt

cp .env.example .env   # then fill in your values
```

`.env` holds the credentials. It's gitignored.

| Variable | Required? | Purpose |
|---|---|---|
| `SEC_USER_AGENT_EMAIL` | Yes, for SEC checks | SEC's fair-access policy requires a contact email in the request header |
| `GMAIL_ADDRESS` | For email alerts | The Gmail account that sends the alert |
| `GMAIL_APP_PASSWORD` | For email alerts | A 16-character [Gmail App Password](https://support.google.com/accounts/answer/185833), not your normal password |
| `NOTIFY_EMAIL` | Optional | Where alerts go. Defaults to `GMAIL_ADDRESS` |
| `TIINGO_API_KEY` | Optional | Price source for the backtest (free key at tiingo.com). Without it, the backtest uses yfinance |

The scripts read these with `os.environ`, so load `.env` into your shell first:

```bash
set -a; . ./.env; set +a

cd combined_report
python3 combined_report.py --test   # quick smoke run: 2 tickers per sector
python3 combined_report.py          # full S&P 500 scan, ~10-20 minutes
```

If the Gmail variables aren't set, the run still completes. It just skips the email. Each module also runs on its own:

```bash
python3 screener/screener.py                       # full ranked list → screener_results.txt
python3 statement_analyzer/statement_analyzer.py NVDA   # red-flag checks for one ticker
python3 combined_report/growth_screener.py --test  # growth-filtered ranking
python3 backtest/backtest.py                       # how logged picks did vs. SPY
```

### Scheduling with cron

The pipeline runs three times each weekday: shortly after the open, at midday, and before the close. Edit your crontab with `crontab -e`:

```cron
PATH=/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin

# Keep the Mac awake from 9:25 for 6.5 hours, covering the trading day
25 9 * * 1-5 /usr/bin/caffeinate -u -t 23400

# Run the pipeline at 9:35, 12:30 and 15:45
35 9  * * 1-5 cd /path/to/stock-research-system && set -a && . ./.env && set +a && cd combined_report && python3 combined_report.py >> run_log.txt 2>&1
30 12 * * 1-5 cd /path/to/stock-research-system && set -a && . ./.env && set +a && cd combined_report && python3 combined_report.py >> run_log.txt 2>&1
45 15 * * 1-5 cd /path/to/stock-research-system && set -a && . ./.env && set +a && cd combined_report && python3 combined_report.py >> run_log.txt 2>&1
```

Cron doesn't load your shell profile, which is why each line sources `.env` itself. Times use the machine's local time zone. Output from each run is appended to `combined_report/run_log.txt`, which is gitignored.

## Sample output

Full sample outputs are in `combined_report/combined_report.txt`, `screener/screener_results.txt`, and `statement_analyzer/statement_analysis_*.txt`.

*Personal research tool. Not investment advice.*
