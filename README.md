# Quant Strategy Validation & Risk Analytics

A small, reproducible pipeline that loads daily ETF prices into PostgreSQL, checks data quality, and produces a benchmark-vs-portfolio performance table. A read-only Parquet copy is queried locally with DuckDB and mirrored to S3 for Athena. Every metric is covered by hand-checkable unit tests.

```
Yahoo Finance ──ingest──▶ PostgreSQL (daily_market_prices) ──check──▶ quality report
                                   │
                                   ├──report──▶ price panel ─▶ portfolio returns ─▶ metrics table
                                   │
                                   └──export-parquet──▶ Parquet (partitioned by year) ──▶ DuckDB queries
                                                        │
                                                        └──sync-s3──▶ S3 ──▶ Athena (SQL)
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

$env:AWS_PROFILE = "<profile>"                       # credentials stay in ~/.aws; the code never sees a key
qra sync-s3 --src lake/daily_market_prices --bucket <bucket> --dry-run   # print the plan first
qra sync-s3 --src lake/daily_market_prices --bucket <bucket>
```

PostgreSQL is the source of truth: it enforces keys and constraints and takes the upserts. The Parquet copy under `lake/` is read-only and is not committed. Each export replaces only the year partitions it writes, so re-running it does not duplicate rows. File names are fixed and the same data produces byte-identical files, so `sync-s3` uploads only the years whose content changed.

## Tests

Two kinds of tests:

- **Offline unit tests** need no database. They cover the metrics (also cross-checked against `empyrical-reloaded`), portfolio construction, data-quality checks, the pandera quote schema, reconciliation, the ingest and CLI layer, the packaged `schema.sql`, and the Parquet export. The Parquet tests check the read-back, the year partitions, idempotency, and that exporting the same data twice gives the same file names and byte-identical files, and compare the DuckDB coverage query with pandas. The S3 sync tests (`tests/test_s3sync.py`) run against moto's in-memory S3, so they need no network or credentials. They cover the upload/delete plan, re-uploading a file whose content changed but whose size did not, forward-slash keys on Windows, idempotency, removing a stray file under the prefix while leaving other prefixes alone, the empty-directory guard, `--dry-run`, pagination (by counting requests) and the `sync-s3` command. The Athena queries in `sql/athena/` run unchanged on DuckDB against a small lake (`tests/test_athena_sql.py`): coverage must find a duplicated row, and freshness must flag a ticker whose last day is ten days old.
- **Database tests** (`tests/test_security_master.py`) cover the security master and point-in-time ticker lookups (FB → META), plus the foreign-key and `CHECK` constraints. They are skipped unless `QRA_DB_TESTS=1`. Each test runs in one transaction that is rolled back, so the database is left unchanged.

Run the database tests locally against the Docker Compose database (port 5433, user `user`):

```powershell
$env:PGPASSWORD = "<your password>"   # must match the password the Docker volume was first created with
docker compose up -d db
$env:PGPORT = "5433"
$env:PGUSER = "user"
$env:QRA_DB_TESTS = "1"
pytest -q                            # expected: 78 passed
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

## S3 mirror and Athena

`qra sync-s3` mirrors the Parquet lake to `s3://<bucket>/<prefix>/`, like `aws s3 sync --delete`. Files that are new or whose content changed (the local MD5 differs from the S3 ETag) are uploaded, and objects under the prefix that no longer exist locally are deleted. Objects outside the prefix are never touched.

- **Why content, not size.** Changing one price can leave a Parquet file exactly as long as before, so a size comparison would skip a real change and Athena would keep returning the old value. A regression test rewrites a file with different bytes of the same length and checks that it is uploaded.
- **Only changed years are uploaded.** Export file names are fixed (`year=YYYY/part-0.parquet`), and the same data produces byte-identical files, so syncing a re-export of unchanged data does nothing. A dividend is different: `adj_close` is back-adjusted, so every year's file changes and all of them are uploaded.
- **Why delete.** File names are fixed now, but S3 can still hold files that no longer exist locally: files left from an earlier naming scheme, or a year that is no longer exported (for example after a later start date). A leftover file in a current partition would make Athena count its rows twice, and a dropped year would stay in query results.
- **Guardrails.** The command refuses to run (exit code 1) when the source directory holds no Parquet files, because mirroring an empty directory would delete the whole prefix. `--dry-run` prints the plan without changing anything. Uploads run before deletes.
- **Credentials.** They come from the environment (`AWS_PROFILE`), so no key appears in the code or on the command line.

**Verification (2026-12-09).** After a fresh export, the plan was 16 uploads and 16 deletes: all 16 year partitions got new file names. An immediate second run changed nothing. Athena, over an external table partitioned by `year`, returned 4,274 rows in total and 252 SPY trading days in 2024, the same as the local DuckDB coverage query.

**Verification (2026-12-10).** The first sync after switching to fixed file names uploaded the 17 `part-0.parquet` files (2010–2026) and deleted the 16 files with the old random names. After the comparison was switched from size to content, a fresh export of the same 8,520 rows followed by `sync-s3 --dry-run` against the real bucket planned 0 uploads and 0 deletes.

**Known limitations:**
- The ETag equals the MD5 only for objects uploaded in a single part without SSE-KMS encryption. `upload_file` switches to multipart above 8 MB, so a larger file would be uploaded on every sync: the error goes toward extra uploads, never toward skipping a change. Every file is under 30 KB today.
- Each Parquet file records the pyarrow version that wrote it, so the first sync after a pyarrow upgrade uploads every file again.
- A query that runs while a sync is in progress can see some years already updated and others not yet. When file names change, it can also briefly see the old and the new file of a partition together.

**Athena SQL** (`sql/athena/`):

- `create_table.sql` defines the external table with partition projection. Athena computes the `year` partitions from a range and a location template, so a new year is queryable as soon as its files are in S3, with no `MSCK REPAIR TABLE` step to forget. Replace the two `YOUR_BUCKET` placeholders before running it.
- `coverage.sql` reports rows, distinct trading days, duplicate rows and the date range per ticker and year.
- `freshness.sql` reports the latest date per ticker and flags a ticker as stale after more than 4 calendar days.

The two queries also run in CI: `tests/test_athena_sql.py` executes the same SQL text on DuckDB, through a view that has the Athena table's name. The DDL runs only on Athena.

**Verification (2026-12-10).** After a full refresh (SPY and QQQ, 2010-01-04 to 2026-12-09, 8,520 rows), the earlier table, which had no projection and whose partitions had been registered with `MSCK REPAIR`, did not see the new `year=2026` directory: Athena counted 8,048 rows, and freshness reported the data as 344 days old. After the table was recreated from `create_table.sql`, with no repair step, Athena returned 8,520 rows and 34 ticker-years (236 days each in 2026, no duplicates), and freshness reported 2026-12-09 for both tickers (1 day, not stale). Both results match the local DuckDB queries.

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
  lake.py       Parquet export partitioned by year, fixed file names; DuckDB coverage query
  s3sync.py     mirror the Parquet lake to an S3 prefix (sync --delete semantics; local MD5 vs ETag)
  report.py     performance table
  cli.py        `qra` command
  schema.sql    daily_market_prices, security_master, ticker_history (keys and constraints)
tests/          pytest suite; test_security_master.py needs PostgreSQL (see Tests)
sql/athena/
  create_table.sql  Athena external table with partition projection (replace YOUR_BUCKET first)
  coverage.sql      rows, trading days, duplicates and date range per ticker and year
  freshness.sql     latest date per ticker; stale after more than 4 days
```

## Roadmap

- [x] Trade reconciliation by ID: row counts, source vs report
- [ ] Trade reconciliation: amounts
- [x] Cross-check metrics against `empyrical-reloaded`
- [ ] Exchange-calendar coverage check
- [x] Docker Compose (PostgreSQL + app) for one-command reproduction
- [x] Mirror the Parquet lake to S3 and query it with Athena
- [x] Fixed export file names and content-based sync: unchanged years are not uploaded again
- [ ] Block-bootstrap confidence interval for the mean daily excess return
