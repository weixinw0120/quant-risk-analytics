# Quant Strategy Validation & Risk Analytics

A small, reproducible pipeline that loads daily ETF prices into PostgreSQL, checks data quality, and produces a benchmark-vs-portfolio performance table. A read-only Parquet copy is queried locally with DuckDB and mirrored to S3 for Athena. An Airflow DAG runs the whole pipeline every weekday. Every metric is covered by hand-checkable unit tests.

```
Yahoo Finance ──ingest──▶ PostgreSQL (daily_market_prices) ──check──▶ quality report
                                   │
                                   ├──report──▶ price panel ─▶ portfolio returns ─▶ metrics table (+ bootstrap CI table)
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
           --start 2025-09-15 --end 2025-12-31 --expected-days 75 --ci
qra export-parquet --out lake/daily_market_prices                   # full snapshot; safe to re-run
python -c "from qra.lake import coverage; print(coverage('lake/daily_market_prices', 2024))"

$env:AWS_PROFILE = "<profile>"                       # credentials stay in ~/.aws; the code never sees a key
qra sync-s3 --src lake/daily_market_prices --bucket <bucket> --dry-run   # print the plan first
qra sync-s3 --src lake/daily_market_prices --bucket <bucket>
```

The `Dockerfile` has two stages:

```powershell
docker build --target runtime -t qra:runtime .    # qra and its runtime dependencies only
docker run --rm qra:runtime qra demo
docker build --target test -t qra:test .          # runtime + dev tools, tests/ and sql/
docker run --rm qra:test                          # the offline test suite, inside the container
```

Released images are on the GitHub Container Registry, and pulling them needs no login:

```powershell
docker pull ghcr.io/weixinw0120/quant-risk-analytics:1.0.0       # or :latest
docker run --rm ghcr.io/weixinw0120/quant-risk-analytics:1.0.0 qra --version
docker run --rm ghcr.io/weixinw0120/quant-risk-analytics:1.0.0 qra demo
```

PostgreSQL is the source of truth: it enforces keys and constraints and takes the upserts. The Parquet copy under `lake/` is read-only and is not committed. Each export replaces only the year partitions it writes, so re-running it does not duplicate rows. File names are fixed and the same data produces byte-identical files, so `sync-s3` uploads only the years whose content changed.

## Daily schedule (Airflow)

`dags/qra_daily.py` runs at 22:00 UTC on weekdays for SPY and QQQ:

```
ingest ──▶ check ──┬──▶ report
                   └──▶ export-parquet ──▶ sync-s3
```

It runs on Airflow 3.4.1 (`airflow standalone`) in the `airflow` Compose service, built from `Dockerfile.airflow`.

```powershell
docker compose build airflow
docker compose up -d db airflow                                      # airflow starts once db is healthy
docker compose exec airflow airflow dags list-import-errors          # expect "No data found"
docker compose exec airflow airflow tasks render qra_daily ingest 2026-12-14   # the rendered command
docker compose exec airflow airflow dags test qra_daily 2026-12-11   # one run in the foreground
```

**First run with S3.** Set `AWS_PROFILE` and `QRA_S3_BUCKET` in `.env` (without a bucket, `sync-s3` is skipped). A new database is empty, so load the full history and look at the plan before the DAG writes to S3:

```powershell
docker compose exec airflow /opt/qra-venv/bin/qra init-db
docker compose exec airflow /opt/qra-venv/bin/qra ingest --tickers SPY QQQ --start 2010-01-01 --end <tomorrow>
docker compose exec airflow /opt/qra-venv/bin/qra export-parquet --out /tmp/full
docker compose exec airflow /opt/qra-venv/bin/qra sync-s3 --src /tmp/full --bucket <bucket> --dry-run   # expect 0 deletes
```

The UI is at http://localhost:8080 (user `admin`). The generated password stays in the container: `docker compose exec airflow cat /opt/airflow/simple_auth_manager_passwords.json.generated`. New DAGs start paused, so unpause `qra_daily` in the UI before the scheduler will run it.

| Task | Window (ds = the run's logical date, UTC) | Retries |
|---|---|---|
| `ingest` | ds − 10 days to ds (`--end` is ds + 1 because it is exclusive) | 2, 5 minutes apart |
| `check` | ds − 10 days to ds, inclusive; newest row at most 3 days before ds | none |
| `report` | ds − 365 days to ds | 2, 5 minutes apart |
| `export-parquet` | the whole table | 2, 5 minutes apart |
| `sync-s3` | the whole lake, `--max-delete 0 --refuse-shrink` | 2, 5 minutes apart |

- **Safe to re-run.** `ingest` upserts on (trade_date, ticker), and every date comes from the logical date through templates, never from the clock. `export-parquet` and `sync-s3` publish the table as it is now, so re-running them with unchanged data uploads nothing.
- **10-day lookback.** A missed or failed run, a deleted row or a vendor correction is repaired by the next run.
- **check is not retried.** Its failures are deterministic: a retry would fail the same way and only delay the alert. When it fails, `report`, `export-parquet` and `sync-s3` are marked `upstream_failed`, so bad data reaches neither the report nor S3.
- **Freshness limit of 3 days.** On a Monday holiday the newest row is Friday's, 3 calendar days old. A lower limit would fail on every long weekend.
- **Why the lake is not the repository's `./lake`.** The DAG exports to a directory inside the container. If the database is incomplete, whole year files are missing there, the plan contains deletes, and `--max-delete 0` refuses it. Exporting an incomplete database over a complete lake would only shrink one year file. That plan has no deletes, so `--refuse-shrink` covers it: a year file with fewer rows than its copy in S3 is refused.
- **AWS credentials.** `~/.aws` is mounted read-only, and `AWS_PROFILE` picks the profile. No key is in the image, the Compose file or the repository. This is for a local machine; on AWS the task should use an IAM role with temporary credentials.
- **10-minute timeout on every task.** A task that hangs never fails, and with one run at a time it would block every later day.
- **Timing.** 22:00 UTC is 17:00 EST or 18:00 EDT, one to two hours after the 16:00 ET close. 21:00 UTC would be the close itself in winter.
- **One run at a time** (`max_active_runs=1`). Each task is idempotent, but a backfill would otherwise run several dates at once, and overlapping runs would download the same window in parallel.
- **Isolation.** qra is installed in its own virtualenv (`/opt/qra-venv`), so its dependencies cannot conflict with Airflow's pinned ones. The container runs as the unprivileged `airflow` user.

**Verification (2026-12-14).**
- `dags test qra_daily 2026-12-11`: all three tasks succeeded. The report covered 251 days (base 2025-12-11): SPY 3.44% cumulative, 15.40% volatility, −11.46% max drawdown; 50/50 daily rebalance 3.31%, 19.43%, −15.76%.
- Self-healing: after one QQQ row (2026-12-09) was deleted, `check` alone failed (`incomplete_dates`, 17 rows). The full DAG then re-ingested the window, and `check` passed with 18 rows.
- Bad data: an extra SPY row on a Saturday (2026-12-05) made `check` fail. `report` was `upstream_failed`. `ingest` cannot remove the row, because an upsert never deletes.
- A run with a logical date before `start_date` (2025-12-31) creates no task instances and is marked success.

**Verification (2026-12-16), with S3.**
- Incomplete database (rows from 2025-12-01 only): the dry run planned 2 uploads and 15 deletes, which `--max-delete 0` refuses.
- After loading 2010-01-01 onwards, `dags test qra_daily 2026-12-15` uploaded 17 files and deleted 0. A second run uploaded 0 and deleted 0.
- All 17 files changed although no price did. Yahoo's `adj_close` differs slightly from one download to the next: against the previous export, 6,592 of 8,520 rows differed, by at most one part in a million, and every other column was identical. A daily run reloads only 10 days, so it normally changes only the current year's file.
- Athena returned 8,528 rows, no duplicates, 240 trading days per ticker in 2026, and 2026-12-15 as the latest date for both tickers.
- Without a bucket, `sync-s3` is skipped and the run still succeeds.
- Bad vendor data: that evening Yahoo returned NaN as the 2026-12-16 close. `ingest` failed with `SPY: NaN in a required column on 2026-12-16`, nothing downstream ran, and S3 did not change.

**Known limitations:**
- If Yahoo has not published the day by 22:00 UTC, every task succeeds and the report ends at the previous trading day. The freshness check only fails when the newest row is more than 3 days old. Catching a single missing day needs an exchange calendar.
- Yahoo sometimes returns NaN for the latest close (seen on 2026-12-14 and 2026-12-16). `ingest` then fails after two retries, and the next day's 10-day window loads the missing day.
- `--refuse-shrink` only catches a year file that lost rows. A file with the same number of rows but wrong prices still passes: among values, `ingest` rejects only NaN, and the DAG's `check` looks only at the 10-day window.
- `export-parquet` and `sync-s3` share a directory, which works because all tasks run in one container. With tasks on separate workers, the lake would need shared storage.
- A refused sync is retried twice although the result cannot change, which delays the alert by 10 minutes. The retries are kept because most S3 failures are temporary.
- During testing, `export-parquet` hung once while writing the year partitions, without an error. 400 more runs of the same command did not reproduce it. The task timeout ends such a run, and the retry rewrites the partitions.

## Tests

Two kinds of tests:

- **Offline unit tests** need no database. They cover the metrics (also cross-checked against `empyrical-reloaded`), portfolio construction, data-quality checks, the pandera quote schema, reconciliation, the ingest and CLI layer (including `qra --version`), the packaged `schema.sql`, and the Parquet export. The Parquet tests check the read-back, the year partitions, idempotency, and that exporting the same data twice gives the same file names and byte-identical files, and compare the DuckDB coverage query with pandas. The S3 sync tests (`tests/test_s3sync.py`) run against moto's in-memory S3, so they need no network or credentials. They cover the upload/delete plan, re-uploading a file whose content changed but whose size did not, forward-slash keys on Windows, idempotency, removing a stray file under the prefix while leaving other prefixes alone, the empty-directory guard, `--dry-run`, pagination (by counting requests) and the `sync-s3` command. The row-count guard tests write real Parquet files: a shrunk file is refused and the ETags in S3 stay the same, a grown file and a new year both pass, the guard is off by default, and the command exits with 1 and prints both counts. The Athena queries in `sql/athena/` run unchanged on DuckDB against a small lake (`tests/test_athena_sql.py`): coverage must find a duplicated row, and freshness must flag a ticker whose last day is ten days old. The bootstrap tests (`tests/test_bootstrap.py`) check the resampled positions (shape, range, contiguous blocks, the last start reachable), the cases with only one possible answer (block length equal to the sample size, a constant series), shift and scale equivariance, reproducibility for a given seed, a wider interval at a higher level, the default block length and input validation. Each test was seen failing on a deliberately broken implementation. `tests/test_report.py` checks the strategy rows (order, and each label against its return series), the CI table (the same rows as the performance table, the ×252 annualization, the recorded block length) and the new `report` arguments.
- **Database tests** (`tests/test_security_master.py`) cover the security master and point-in-time ticker lookups (FB → META), plus the foreign-key and `CHECK` constraints. They are skipped unless `QRA_DB_TESTS=1`. Each test runs in one transaction that is rolled back, so the database is left unchanged.

Run the database tests locally against the Docker Compose database (port 5433, user `user`):

```powershell
$env:PGPASSWORD = "<your password>"   # must match the password the Docker volume was first created with
docker compose up -d db
$env:PGPORT = "5433"
$env:PGUSER = "user"
$env:QRA_DB_TESTS = "1"
pytest -q                            # expected: 118 passed
```

CI (`.github/workflows/ci.yml`, GitHub Actions) has three jobs:

- `test` starts a `postgres:16` service container and runs every test, including the database tests, on Python 3.12 and 3.13.
- `image` builds the `test` stage and runs the offline suite inside the container, on every push.
- `publish` runs only for version tags such as `v1.0.0`, after the other two. It builds the `runtime` stage, stops if the tag does not match `qra --version`, and pushes the image to the GitHub Container Registry under the version number and `latest`.

### Releases

To release, change `__version__` in `src/qra/__init__.py`, push, wait for CI, then push the tag `v<version>`. `__init__.py` is the only place the version is written; `pyproject.toml` reads it from there.

- **The image is tested on every push, not only at release time.** Before v0.13.0 nothing built the image in CI, and the image built from the repository failed 4 tests because `sql/` was not copied into it. The same tests passed locally and in the `test` job, so the problem would have shown up only at release time.
- **The tag must match the package version.** If the version is not bumped, a tag such as `v0.14.0` stops `publish` before it logs in to the registry, so nothing is pushed.
- **A released version is never pushed again.** A fix gets a new patch version (0.13.1, not a second 0.13.0). Anyone who already pulled the old image keeps it, so one version number must always mean one image.

**Verification (2026-12-20).** After the `v0.13.0` tag, all three jobs succeeded. Logged out of ghcr.io, `docker pull ghcr.io/weixinw0120/quant-risk-analytics:0.13.0` worked, `qra --version` printed `qra 0.13.0`, and `qra demo` ended with a cumulative return of −1.00%, annualized volatility of 224.50% and a max drawdown of −10.00%.

**Limitations.**
- `publish` builds the `runtime` stage again instead of pushing the image that `image` tested. Both come from the same commit, but the base image `python:3.13-slim` and the dependency versions are resolved at build time, so the two can differ. Pushing the tested image by digest would close this gap.
- Dependencies are not pinned; there is no lock file.
- The image is built for linux/amd64 only, and the `qra` image runs as root.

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
| Mean-return CI (`--ci`) | Daily mean × 252, with a 95% moving-block bootstrap percentile interval. Defaults: L = ceil(days^(1/3)), B = 2000, seed = 0. |

## Data-quality checks (`qra check`)

| Check | Catches |
|---|---|
| `duplicate_keys` | Two rows for the same (date, ticker). Example: two SPY rows on one day, which still passes a naive `COUNT(*) = 2` per date. |
| `missing_values` | Nulls in price or volume columns. |
| `invalid_ohlc` | Non-positive prices, negative volume, or low/high that do not bracket open/close. |
| `incomplete_dates` | Dates where some requested tickers have a row and others do not. |
| `stale_tickers` | Only with `--max-age-days N`: tickers whose newest row is more than N calendar days before `--end`, or that have no rows. |

`qra ingest` also rejects a download with NaN in a required column and names the ticker and the dates. The database alone would not catch all of them: PostgreSQL treats NaN as larger than any number, so a NaN `high` or `adj_close` passes the constraints.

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

### Confidence interval for the mean return (`--ci`)

`qra report ... --ci` prints a second table: for each strategy, the annualized mean daily return (daily mean × 252) and its 95% moving-block bootstrap percentile interval. Daily returns show short-term autocorrelation and volatility clustering, so the bootstrap resamples blocks of consecutive days instead of single days (`src/qra/bootstrap.py`). The block length defaults to ceil(days^(1/3)). The output prints the level, the block length L, the number of resamples B and the seed, and the same arguments reproduce the interval exactly. `--block-len`, `--n-boot`, `--level` and `--seed` override the defaults.

Annualized mean daily return, with the 95% interval in parentheses (B = 2000, seed = 0):

| Strategy | 75 days, 2025-09-16 to 2025-12-31 (L = 5) | 4,023 days, 2010-01-05 to 2025-12-31 (L = 16) |
|---|---:|---:|
| SPY | 13.14% (−24.45%, 54.74%) | 14.53% (7.46%, 22.12%) |
| 50% SPY / 50% QQQ, daily rebalance | 13.99% (−30.95%, 64.13%) | 16.86% (9.30%, 25.10%) |
| 50% SPY / 50% QQQ, buy and hold | 13.94% (−31.07%, 64.09%) | 17.18% (9.47%, 25.63%) |

The first column comes from the Quick start command. The second comes from `qra report --tickers SPY QQQ --weights 0.5 0.5 --benchmark SPY --start 2010-01-01 --end 2025-12-31 --ci`.

- **What 75 days can and cannot show.** Every interval contains zero and is 80–95 percentage points wide. The window cannot tell whether the expected return is positive or negative, so the 13–14% means are mostly noise.
- **The long window.** All three intervals exclude zero, so over 2010–2025 the mean daily return was positive with high confidence.
- **Comparing strategies.** Overlapping intervals do not show that the portfolio and SPY performed alike. That question needs an interval for the daily return difference, resampled with the same blocks for both series. This is not implemented yet.

**Verification.**
- Running the long-window command again printed identical output. With `--seed 1`, SPY's bounds moved by about 0.3 percentage points, to (7.16%, 21.85%), which is the size of the resampling noise at B = 2000.
- An earlier standalone script with the same L and B gave SPY 14.53% (6.84%, 21.63%). The point estimate is identical, and the bounds differ by about 0.5 percentage points, the same order as the change from `--seed 1`.

**Known limitations:**
- Percentile intervals tend to be too narrow in small samples, so the 75-day intervals still understate the uncertainty.
- L = ceil(days^(1/3)) is a rule of thumb, not a data-driven choice.
- The figure is the arithmetic mean daily return × 252. It is not the cumulative return in the table above, and it is not the compound annual growth rate (13.9% for SPY over 2010–2025).
- 2010–2025 was mostly a bull market. The interval describes this sample and says nothing about other market regimes.

## S3 mirror and Athena

`qra sync-s3` mirrors the Parquet lake to `s3://<bucket>/<prefix>/`, like `aws s3 sync --delete`. Files that are new or whose content changed (the local MD5 differs from the S3 ETag) are uploaded, and objects under the prefix that no longer exist locally are deleted. Objects outside the prefix are never touched.

- **Why content, not size.** Changing one price can leave a Parquet file exactly as long as before, so a size comparison would skip a real change and Athena would keep returning the old value. A regression test rewrites a file with different bytes of the same length and checks that it is uploaded.
- **Only changed years are uploaded.** Export file names are fixed (`year=YYYY/part-0.parquet`), and the same data produces byte-identical files, so syncing a re-export of unchanged data does nothing. A dividend is different: `adj_close` is back-adjusted, so every year's file changes and all of them are uploaded.
- **Why delete.** File names are fixed now, but S3 can still hold files that no longer exist locally: files left from an earlier naming scheme, or a year that is no longer exported (for example after a later start date). A leftover file in a current partition would make Athena count its rows twice, and a dropped year would stay in query results.
- **Guardrails.** The command refuses to run (exit code 1) when the source directory holds no Parquet files, because mirroring an empty directory would delete the whole prefix. `--max-delete N` refuses a plan with more than N deletes before anything changes. `--refuse-shrink` downloads each object that a changed file would overwrite, reads both row counts from the Parquet footers, and refuses the whole sync, again before anything changes, if any file has fewer rows. `--dry-run` prints the plan without changing anything. Uploads run before deletes.
- **Why compare with S3, not with a saved count.** The objects in S3 are what Athena reads, so they are the baseline. A row count saved at the last export would be a second record to keep in step, and a failed upload or a manual sync would leave it wrong. The cost is one download per changed file (each under 30 KB) and the `s3:GetObject` permission.
- **When a year should lose rows.** Removing a ticker or cleaning duplicate rows shrinks a year file on purpose. The program cannot tell that from an incomplete export, so a person decides: check the counts, then run `sync-s3` once without `--refuse-shrink`. The flag is off by default; the DAG turns it on.
- **Credentials.** They come from the environment (`AWS_PROFILE`), so no key appears in the code or on the command line.

**Verification (2026-12-09).** After a fresh export, the plan was 16 uploads and 16 deletes: all 16 year partitions got new file names. An immediate second run changed nothing. Athena, over an external table partitioned by `year`, returned 4,274 rows in total and 252 SPY trading days in 2024, the same as the local DuckDB coverage query.

**Verification (2026-12-10).** The first sync after switching to fixed file names uploaded the 17 `part-0.parquet` files (2010–2026) and deleted the 16 files with the old random names. After the comparison was switched from size to content, a fresh export of the same 8,520 rows followed by `sync-s3 --dry-run` against the real bucket planned 0 uploads and 0 deletes.

**Verification (2026-12-17), row-count guard.** A copy of the lake was synced to a separate prefix (`guard_test`) with `--max-delete 0 --refuse-shrink`: 17 files uploaded, 0 deleted. The copy's 2025 file was then cut to December only, from 500 rows to 44, which is what an incomplete export looks like. The same command was refused with `sync would shrink 1 file(s) (guard_test/year=2025/part-0.parquet: 500 -> 44 rows); nothing was changed`. The test prefix (17 objects) was deleted afterwards.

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
  s3sync.py     mirror the Parquet lake to an S3 prefix (sync --delete semantics; local MD5 vs ETag; row-count guard)
  bootstrap.py  moving-block bootstrap: resampled positions, CI of the mean daily return
  report.py     performance table and mean-return CI table
  cli.py        `qra` command
  schema.sql    daily_market_prices, security_master, ticker_history (keys and constraints)
tests/          pytest suite; test_security_master.py needs PostgreSQL (see Tests)
dags/
  qra_daily.py  Airflow DAG, weekdays 22:00 UTC: ingest -> check -> report, and check -> export-parquet -> sync-s3
Dockerfile      two stages: runtime (qra only) and test (adds dev tools, tests/ and sql/)
Dockerfile.airflow  Airflow 3.4.1 image with qra in its own virtualenv (/opt/qra-venv)
.github/workflows/ci.yml  test, image and publish jobs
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
- [x] Moving-block bootstrap confidence interval for the annualized mean return (`report --ci`)
- [ ] Bootstrap interval for the return difference, portfolio vs benchmark
- [x] Daily Airflow DAG in Docker Compose: ingest → check → report with a 10-day lookback
- [x] Reject NaN prices in ingest; freshness check; S3 delete limit
- [x] The DAG publishes the Parquet lake to S3 after `check` passes
- [x] Refuse to sync a year file with fewer rows than its copy in S3 (`sync-s3 --refuse-shrink`)
- [x] Build and test the Docker image in CI; publish it to GHCR on version tags
- [ ] Publish the tested image by digest instead of rebuilding it; pin dependencies
