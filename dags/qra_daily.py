"""Daily qra pipeline for SPY and QQQ: ingest -> check -> report, and check -> export-parquet -> sync-s3.

The DAG runs at 22:00 UTC on weekdays, one to two hours after the 16:00 ET close (21:00 UTC in winter,
20:00 UTC in summer), which gives Yahoo time to publish the final daily bar. ingest re-downloads the
last 10 days and upserts them, so a missed or failed run, a deleted row or a vendor correction is
repaired by the next run. check is not retried: its failures are deterministic, so a retry would fail
the same way and only delay the alert. Nothing downstream runs until check passes, so bad data reaches
neither the report nor S3. Every date comes from the run's logical date (ds).

export-parquet and sync-s3 have no date window: they publish the whole table as it is now. The lake is
written inside the container, not to the repository's ./lake, so an incomplete database shows up as
missing year files and --max-delete 0 refuses the sync. A year file that only lost rows means no
delete; --refuse-shrink refuses that sync.
"""

from datetime import timedelta

import pendulum
from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

QRA = "/opt/qra-venv/bin/qra"
TICKERS = "--tickers SPY QQQ"
CURRENT_DAY = "{{ ds }}"
NEXT_DAY = "{{ macros.ds_add(ds, 1) }}"  # qra ingest --end is exclusive
LOOKBACK_START = "{{ macros.ds_add(ds, -10) }}"
REPORT_START = "{{ macros.ds_add(ds, -365) }}"
LAKE_PATH = "/opt/airflow/lake/daily_market_prices"  # inside the container, rebuilt by every export

with DAG(
    dag_id="qra_daily",
    schedule="0 22 * * 1-5",
    start_date=pendulum.datetime(2026, 12, 1, tz="UTC"),
    catchup=False,
    max_active_runs=1,
    default_args={
        "retries": 2,
        "retry_delay": timedelta(minutes=5),
        "execution_timeout": timedelta(minutes=10),  # a stuck task would block every later run
    },
    tags=["qra"],
) as dag:
    fetch = BashOperator(
        task_id="ingest",
        bash_command=f"{QRA} ingest {TICKERS} --start {LOOKBACK_START} --end {NEXT_DAY}",
    )
    validate = BashOperator(
        task_id="check",
        bash_command=f"{QRA} check {TICKERS} --start {LOOKBACK_START} --end {CURRENT_DAY} --max-age-days 3",
        retries=0,
    )
    publish = BashOperator(
        task_id="report",
        bash_command=(
            f"{QRA} report {TICKERS} --weights 0.5 0.5 --benchmark SPY "
            f"--start {REPORT_START} --end {CURRENT_DAY}"
        ),
    )
    export_parquet = BashOperator(
        task_id="export-parquet",
        bash_command=f"{QRA} export-parquet --out {LAKE_PATH}",
    )
    sync_s3 = BashOperator(
        task_id="sync-s3",
        # BashOperator marks the task as skipped when the command exits with 99
        bash_command=f"""
    set -e
    if [ -z "$QRA_S3_BUCKET" ]; then
        echo "QRA_S3_BUCKET not set, skipping"
        exit 99
    fi
    {QRA} sync-s3 --src {LAKE_PATH} --bucket "$QRA_S3_BUCKET" --max-delete 0 --refuse-shrink
    """,
    )

    fetch >> validate >> [publish, export_parquet]
    export_parquet >> sync_s3
