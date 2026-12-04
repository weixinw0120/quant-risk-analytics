# Quant Strategy Validation & Risk Analytics

A small, reproducible pipeline that loads daily ETF prices into PostgreSQL, checks data quality, and produces a benchmark-vs-portfolio performance table. Every metric is covered by hand-checkable unit tests.

```
Yahoo Finance ──ingest──▶ PostgreSQL (daily_market_prices) ──check──▶ quality report
                                   │
                                   ├──report──▶ price panel ─▶ portfolio returns ─▶ metrics table
                                   │
                                   └──export-parquet──▶ Parquet (partitioned by year) ──▶ DuckDB queries
```

## Quick start

Requires Python ≥ 3.11 and a reachable PostgreSQL. Connection settings come from the standard libpq variables. The defaults are `localhost:5432`, database `quant_lab`, and user `postgres`. The password comes from `PGPASSWORD` or a pgpass file, never from the code.

```powershell
pip install -e ".[dev]"
pytest -q                      # database tests are skipped unless QRA_DB_TESTS=1 (see Tests)
qra demo                       # 100 -> 90 -> 99: cumulative -1.00%, max drawdown -10.00%

$env:PGPASSWORD = "<your password>"
qra init-db
qra ingest --tickers SPY QQQ --start 2025-01-01 --end 2026-01-01   # end is exclusive; safe to re-run
qra check  --tickers SPY QQQ --start 2025-01-01 --end 2025-12-31   # exit code 1 on any failure
qra report --tickers SPY QQQ --weights 0.5 0.5 --benchmark SPY `
           --start 2025-09-15 --end 2025-12-31 --expected-days 75
qra export-parquet --out lake/daily_market_prices                   # full snapshot; safe to re-run
python -c "from qra.lake import coverage; print(coverage('lake/daily_market_prices', 2024))"
```

PostgreSQL is the source of truth: it enforces keys and constraints and takes the upserts. The Parquet copy under `lake/` is read-only and is not committed. Each export replaces only the year partitions it writes, so re-running it does not duplicate rows.

## Tests

Two kinds of tests:

- **Offline unit tests** need no database. They cover the metrics (also cross-checked against `empyrical-reloaded`), portfolio construction, data-quality checks, the pandera quote schema, reconciliation, the ingest and CLI layer, the packaged `schema.sql`, and the Parquet export. The Parquet tests check the read-back, the year partitions and idempotency, and compare the DuckDB coverage query with pandas.
- **Database tests** (`tests/test_security_master.py`) cover the security master and point-in-time ticker lookups (FB → META), plus the foreign-key and `CHECK` constraints. They are skipped unless `QRA_DB_TESTS=1`. Each test runs in one transaction that is rolled back, so the database is left unchanged.

Run the database tests locally against the Docker Compose database (port 5433, user `user`):

```powershell
$env:PGPASSWORD = "<your password>"   # must match the password the Docker volume was first created with
docker compose up -d db
$env:PGPORT = "5433"
$env:PGUSER = "user"
$env:QRA_DB_TESTS = "1"
pytest -q                            # expected: 60 passed
```

CI (GitHub Actions) starts a `postgres:16` service container and runs every test, including the database tests, on Python 3.12 and 3.13.

## Methodology

| Item | Convention |
|---|---|
| Price | `adj_close` (split and dividend adjusted). Raw OHLC is used only for range checks, because the two are on different bases. |
| Window | The first price date is the **base date** with NAV = 1. Returns start on the next trading day. |
| Returns | Close-to-close simple returns, in decimals. |
| Daily rebalance | Weights reset to target at every close. The portfolio return is the weighted average of that day's asset returns. |
| Buy and hold | Weights are set at the base close and then drift with prices. |
| Volatility | Sample standard deviation (ddof = 1) × √252. |
| Max drawdown | Minimum of NAV / running peak − 1. The base-date NAV is included, so a first-day loss counts. |
| Costs, risk-free rate | Both zero in this version. |

## Data-quality checks (`qra check`)

| Check | Catches |
|---|---|
| `duplicate_keys` | Two rows for the same (date, ticker). Example: two SPY rows on one day, which still passes a naive `COUNT(*) = 2` per date. |
| `missing_values` | Nulls in price or volume columns. |
| `invalid_ohlc` | Non-positive prices, negative volume, or low/high that do not bracket open/close. |
| `incomplete_dates` | Dates where some requested tickers have a row and others do not. |

**Known limitation:** a trading day that is missing for *every* ticker is invisible to these checks. `report --expected-days` guards a fixed window against that. A proper fix needs an exchange calendar (planned).

## Results (local data)

Window: base 2025-09-15, 75 return days from 2025-09-16 to 2025-12-31. All quality checks passed.

| Strategy | Cumulative return | Annualized vol | Max drawdown |
|---|---:|---:|---:|
| SPY | 3.77% | 11.88% | −5.07% |
| 50% SPY / 50% QQQ, daily rebalance | 3.94% | 14.19% | −6.48% |
| 50% SPY / 50% QQQ, buy and hold | 3.92% | 14.21% | −6.50% |

**Verification.**
- The SPY and daily-rebalance rows match the earlier v0.1 script run on the same data, figure by figure.
- The buy-and-hold cumulative return matches a separate calculation from start and end prices: $100 grows to $103.924866.

Buy and hold is slightly more volatile here. QQQ outperformed over the window, so its weight drifted above 50%, and QQQ is the more volatile asset.

Regenerate the table with the `qra report` command above.

## Layout

```
src/qra/
  metrics.py    NAV, cumulative return, annualized volatility, max drawdown
  portfolio.py  simple returns, daily-rebalance and buy-and-hold portfolios
  quality.py    data-quality checks on long-format quotes
  schema.py     pandera schema for quotes; returns the failing rows and checks
  reconcile.py  trade reconciliation: per-key row-count differences, source vs report
  db.py         connection, schema, idempotent upsert, loaders, security master and ticker history
  ingest.py     Yahoo Finance download -> DB rows
  lake.py       Parquet export partitioned by year; DuckDB coverage query
  report.py     performance table
  cli.py        `qra` command
  schema.sql    daily_market_prices, security_master, ticker_history (keys and constraints)
tests/          pytest suite; test_security_master.py needs PostgreSQL (see Tests)
```

## Roadmap

- [x] Trade reconciliation by ID: row counts, source vs report
- [ ] Trade reconciliation: amounts
- [x] Cross-check metrics against `empyrical-reloaded`
- [ ] Exchange-calendar coverage check
- [x] Docker Compose (PostgreSQL + app) for one-command reproduction
- [ ] Block-bootstrap confidence interval for the mean daily excess return
