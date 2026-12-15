"""Daily qra pipeline for SPY and QQQ: ingest -> check -> report.

The DAG runs at 22:00 UTC on weekdays, one to two hours after the 16:00 ET close (21:00 UTC in winter,
20:00 UTC in summer), which gives Yahoo time to publish the final daily bar. ingest re-downloads the
last 10 days and upserts them, so a missed or failed run, a deleted row or a vendor correction is
repaired by the next run. check is not retried: its failures are deterministic, so a retry would fail
the same way and only delay the alert, and report runs only after check passes. Every date comes from
the run's logical date (ds), so re-running a day gives the same result.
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

with DAG(
    dag_id="qra_daily",
    schedule="0 22 * * 1-5",
    start_date=pendulum.datetime(2026, 12, 1, tz="UTC"),
    catchup=False,
    max_active_runs=1,
    default_args={"retries": 2, "retry_delay": timedelta(minutes=5)},
    tags=["qra"],
) as dag:
    fetch = BashOperator(
        task_id="ingest",
        bash_command=f"{QRA} ingest {TICKERS} --start {LOOKBACK_START} --end {NEXT_DAY}",
    )
    validate = BashOperator(
        task_id="check",
        bash_command=f"{QRA} check {TICKERS} --start {LOOKBACK_START} --end {CURRENT_DAY}",
        retries=0,
    )
    publish = BashOperator(
        task_id="report",
        bash_command=(
            f"{QRA} report {TICKERS} --weights 0.5 0.5 --benchmark SPY "
            f"--start {REPORT_START} --end {CURRENT_DAY}"
        ),
    )

    fetch >> validate >> publish
