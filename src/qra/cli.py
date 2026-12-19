"""Command-line entry point: ``qra <command> ...``"""

from __future__ import annotations

import argparse
import sys

import pandas as pd

from qra import __version__


def _weights(tickers: list[str], weights: list[float] | None) -> dict[str, float]:
    if weights is None:
        return {t: 1.0 / len(tickers) for t in tickers}
    if len(weights) != len(tickers):
        raise SystemExit("--weights must have one value per ticker")
    return dict(zip(tickers, weights))


def cmd_init_db(args: argparse.Namespace) -> int:
    from qra import db

    with db.connect() as conn:
        db.init_schema(conn)
    print("schema ready")
    return 0


def cmd_ingest(args: argparse.Namespace) -> int:
    from qra import db, ingest

    with db.connect() as conn:
        for t in args.tickers:
            rows = ingest.to_rows(ingest.fetch_history(t, args.start, args.end), t)
            n = db.upsert_quotes(conn, rows)
            print(f"{t}: upserted {n} rows")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    from qra import db, quality

    with db.connect() as conn:
        quotes = db.load_quotes(conn, args.tickers, args.start, args.end)
    issues = quality.run_all(quotes, args.tickers, args.end, args.max_age_days)
    print(f"checked {len(quotes)} rows for {args.tickers} {args.start}..{args.end}")
    for name, df in issues.items():
        print(f"\n[FAIL] {name}: {len(df)} row(s)\n{df.to_string(index=False)}")
    if not issues:
        print("all checks passed")
    return 1 if issues else 0


def cmd_report(args: argparse.Namespace) -> int:
    from qra import db, quality
    from qra.report import mean_return_ci_table, performance_table

    tickers = sorted(set(args.tickers) | {args.benchmark})
    with db.connect() as conn:
        quotes = db.load_quotes(conn, tickers, args.start, args.end)
    issues = quality.run_all(quotes, tickers)
    if issues:
        print(f"quality checks failed: {list(issues)}; run `qra check` for details", file=sys.stderr)
        return 1
    prices = db.price_panel(quotes)

    table = performance_table(
        prices, _weights(args.tickers, args.weights), args.benchmark, args.expected_days
    )
    a = table.attrs
    print(
        f"base {a['base_date']:%Y-%m-%d}; returns {a['start']:%Y-%m-%d}..{a['end']:%Y-%m-%d} ({a['days']} days)"
    )
    print(table.to_string(float_format="{:.2%}".format))
    if args.ci:
        ci_table = mean_return_ci_table(
            prices,
            _weights(args.tickers, args.weights),
            args.benchmark,
            block_len=args.block_len,
            n_boot=args.n_boot,
            level=args.level,
            seed=args.seed,
        )
        c = ci_table.attrs
        print(
            f"{c['level']:.0%} moving-block bootstrap CI of the annualized mean daily return "
            f"(L={c['block_len']}, B={c['n_boot']}, seed={c['seed']})"
        )
        print(ci_table.to_string(float_format="{:.2%}".format))
    if args.csv:
        table.to_csv(args.csv)
        print(f"saved {args.csv}")
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    """Hand-checkable example: price 100 -> 90 -> 99 gives -1% total, -10% drawdown."""
    from qra.metrics import performance_summary

    prices = pd.Series([100.0, 90.0, 99.0], index=pd.to_datetime(["2025-02-03", "2025-02-04", "2025-02-05"]))
    r = prices.pct_change(fill_method=None).iloc[1:]
    print(pd.Series(performance_summary(r, prices.index[0])).to_string(float_format="{:.2%}".format))
    return 0


def cmd_export_parquet(args: argparse.Namespace) -> int:
    from qra import db, lake

    with db.connect() as conn:
        quotes = db.load_all_quotes(conn)
    n = lake.export_parquet(quotes, args.out)
    print(f"exported {n} rows to {args.out}")
    return 0


def cmd_sync_s3(args: argparse.Namespace) -> int:
    import boto3

    from qra import s3sync

    client = boto3.client("s3")  # credentials and region come from the environment (AWS_PROFILE)
    try:
        to_upload, to_delete = s3sync.sync_dir(
            client, args.src, args.bucket, args.prefix, args.dry_run, args.max_delete, args.refuse_shrink
        )
    except ValueError as e:
        print(e, file=sys.stderr)
        return 1
    if args.dry_run:
        for k in to_upload:
            print(f"(dry run) upload: {k}")
        for k in to_delete:
            print(f"(dry run) delete: {k}")
        print(f"(dry run) would upload {len(to_upload)}, would delete {len(to_delete)}")
    else:
        for k in to_upload:
            print(f"upload: {k}")
        for k in to_delete:
            print(f"delete: {k}")
        print(f"uploaded {len(to_upload)}, deleted {len(to_delete)}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="qra", description="Quant strategy validation & risk analytics")
    p.add_argument("-V", "--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("init-db", help="create tables if missing").set_defaults(func=cmd_init_db)
    sub.add_parser("demo", help="offline hand-checkable example").set_defaults(func=cmd_demo)

    def window(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--tickers", nargs="+", required=True)
        sp.add_argument("--start", required=True, help="YYYY-MM-DD")
        sp.add_argument("--end", required=True, help="YYYY-MM-DD")

    sp = sub.add_parser("ingest", help="download from Yahoo Finance and upsert (end is exclusive)")
    window(sp)
    sp.set_defaults(func=cmd_ingest)

    sp = sub.add_parser("check", help="run data-quality checks; exit 1 on failure")
    window(sp)
    sp.add_argument(
        "--max-age-days",
        type=int,
        help="fail if a ticker's newest row is more than this many calendar days before --end "
        "(default: not checked)",
    )
    sp.set_defaults(func=cmd_check)

    sp = sub.add_parser("report", help="benchmark vs portfolio performance table")
    window(sp)
    sp.add_argument("--weights", nargs="+", type=float, help="one per ticker; default equal weight")
    sp.add_argument("--benchmark", default="SPY")
    sp.add_argument(
        "--expected-days", type=int, help="fail if the window has a different number of return days"
    )
    sp.add_argument("--csv", help="also write the table to this CSV path")
    sp.add_argument(
        "--ci", action="store_true", help="also print a bootstrap CI of the annualized mean daily return"
    )
    sp.add_argument("--block-len", type=int, help="moving-block length (default: ceil(days ** (1/3)))")
    sp.add_argument("--n-boot", type=int, default=2000, help="bootstrap resamples (default: %(default)s)")
    sp.add_argument("--level", type=float, default=0.95, help="confidence level (default: %(default)s)")
    sp.add_argument("--seed", type=int, default=0, help="seed for the bootstrap (default: %(default)s)")
    sp.set_defaults(func=cmd_report)

    sp = sub.add_parser(
        "export-parquet", help="full snapshot of daily_market_prices to Parquet, partitioned by year"
    )
    sp.add_argument("--out", required=True, help="output directory, e.g. lake/daily_market_prices")
    sp.set_defaults(func=cmd_export_parquet)

    sp = sub.add_parser(
        "sync-s3", help="mirror a local Parquet lake to s3://bucket/prefix/ (like aws s3 sync --delete)"
    )
    sp.add_argument("--src", required=True, help="local lake directory, e.g. lake/daily_market_prices")
    sp.add_argument("--bucket", required=True, help="S3 bucket name")
    sp.add_argument(
        "--prefix", default="daily_market_prices", help="key prefix in the bucket (default: %(default)s)"
    )
    sp.add_argument("--dry-run", action="store_true", help="print the plan without uploading or deleting")
    sp.add_argument(
        "--max-delete",
        type=int,
        help="refuse to sync if it would delete more than this many objects (default: no limit)",
    )
    sp.add_argument(
        "--refuse-shrink",
        action="store_true",
        help="refuse to sync if a file would overwrite an S3 object that has more Parquet rows",
    )
    sp.set_defaults(func=cmd_sync_s3)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
