"""S3 mirror of the lake, against moto's in-memory S3: no network, no credentials, no cost."""

import io

import boto3
import pandas as pd
import pytest
from moto import mock_aws

from qra.cli import main
from qra.s3sync import (
    find_shrunk,
    local_files,
    parquet_rows,
    plan_sync,
    remote_files,
    sync_dir,
)


@pytest.fixture
def s3(monkeypatch):
    # Never fall back to a real profile: if anything escaped the mock, fake keys make it fail.
    for var in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket="test-bucket")
        yield client


@pytest.fixture
def create_local_files(tmp_path):
    years = [2023, 2024, 2025]
    for year in years:
        dir_path = tmp_path / "lake" / f"year={year}"
        dir_path.mkdir(parents=True, exist_ok=True)
        for i in range(5):
            file_path = dir_path / f"{i}.parquet"
            data = b"a" * (i * 10)
            file_path.write_bytes(data)
    return tmp_path / "lake"


def create_local_files_rows(tmp_path, years=None, n=10, file_name="test"):
    """Write one real Parquet file with n rows per year under tmp_path/lake and return the lake."""
    if years is None:
        years = [2025]
    for year in years:
        dir_path = tmp_path / "lake" / f"year={year}"
        dir_path.mkdir(parents=True, exist_ok=True)

        file_path = dir_path / f"{file_name}.parquet"
        pd.DataFrame({"x": range(n)}).to_parquet(file_path)
    return tmp_path / "lake"


def test_plan_sync_remote_empty():
    local = {"test1": "easdf", "test2": "easdef"}
    to_upload, to_delete = plan_sync(local, {})
    assert to_delete == []
    assert to_upload == sorted(local.keys())


def test_plan_sync_key_size_pair():
    local = {"test1": "easdf", "test2": "easdef", "test3": "easdfee"}
    remote = {"test1": "easdf", "test2": "easdfe", "test3": "easdfesd"}
    to_upload, to_delete = plan_sync(local, remote)
    assert to_upload == ["test2", "test3"]
    assert to_delete == []


def test_plan_sync_remote_extra_key():
    local = {"test1": "easdf", "test2": "easdfd", "test3": "easdfe"}
    remote = {"test1": "easdf", "test2": "easdfd", "test3": "easdfe", "test4": "easdf"}
    to_upload, to_delete = plan_sync(local, remote)
    assert to_upload == []
    assert to_delete == ["test4"]


def test_local_file_start_with_prefix(create_local_files):
    local = local_files(create_local_files, "daily_market_prices")
    assert len(local) == 15
    for k in local:
        assert k.startswith("daily_market_prices/")
        assert "\\" not in k
    local2 = local_files(create_local_files, "daily_market_prices/")
    assert local == local2


def test_after_sync_remote_equal_to_local(create_local_files, s3):
    sync_dir(s3, create_local_files, "test-bucket", "daily_market_prices")

    local = local_files(create_local_files, "daily_market_prices")
    remote = remote_files(s3, "test-bucket", "daily_market_prices")
    assert local == remote


def test_duplicate_sync_return_empty_plan(create_local_files, s3):
    sync_dir(s3, create_local_files, "test-bucket", "daily_market_prices")
    plan = sync_dir(s3, create_local_files, "test-bucket", "daily_market_prices")
    assert plan == ([], [])


def test_duplicate_file_in_remote(create_local_files, s3):
    s3.put_object(Bucket="test-bucket", Key="daily_market_prices/year=2024/dup-0.parquet", Body=b"aaa")
    s3.put_object(Bucket="test-bucket", Key="athena-results/q1.csv", Body=b"aaa")
    s3.put_object(Bucket="test-bucket", Key="daily_market_prices_old/year=2024/0.parquet", Body=b"aaa")
    _, to_delete = sync_dir(s3, create_local_files, "test-bucket", "daily_market_prices")
    assert len(to_delete) == 1 and to_delete[0] == "daily_market_prices/year=2024/dup-0.parquet"
    local = local_files(create_local_files, "daily_market_prices")
    remote = remote_files(s3, "test-bucket", "daily_market_prices")
    assert local == remote
    remote_athena_results = remote_files(s3, "test-bucket", "athena-results")
    remote_daily_old = remote_files(s3, "test-bucket", "daily_market_prices_old")
    assert list(remote_athena_results.keys()) == ["athena-results/q1.csv"]
    assert list(remote_daily_old.keys()) == ["daily_market_prices_old/year=2024/0.parquet"]


def test_empty_local(tmp_path, create_local_files, s3):
    _, _ = sync_dir(s3, create_local_files, "test-bucket", "daily_market_prices")
    remote = remote_files(s3, "test-bucket", "daily_market_prices")
    with pytest.raises(ValueError):
        nothing_dir = tmp_path / "empty"
        nothing_dir.mkdir(parents=True, exist_ok=True)
        _, _ = sync_dir(s3, nothing_dir, "test-bucket", "daily_market_prices")

    remote_2 = remote_files(s3, "test-bucket", "daily_market_prices")
    assert remote == remote_2


def test_dry_run(create_local_files, s3):
    s3.put_object(Bucket="test-bucket", Key="daily_market_prices/year=2024/dup-0.parquet", Body=b"aaa")

    to_upload, to_delete = sync_dir(
        s3, create_local_files, "test-bucket", "daily_market_prices", dry_run=True
    )
    assert len(to_upload) == 15 and to_delete[0] == "daily_market_prices/year=2024/dup-0.parquet"
    remote = remote_files(s3, "test-bucket", "daily_market_prices")
    assert list(remote.keys()) == ["daily_market_prices/year=2024/dup-0.parquet"]


def test_page(s3):
    for i in range(5):
        s3.put_object(Bucket="test-bucket", Key=f"daily_market_prices/year=2024/dup-{i}.parquet", Body=b"aaa")

    count = []

    def on_call(**kwargs):
        count.append(1)

    s3.meta.events.register("before-call.s3.ListObjectsV2", on_call)
    remote = remote_files(s3, "test-bucket", "daily_market_prices", page_size=2)

    assert sorted(remote.keys()) == [f"daily_market_prices/year=2024/dup-{i}.parquet" for i in range(5)]
    assert len(count) == 3


def test_cli_s3_sync_dry_run(s3, create_local_files, capsys):
    cmd_line = [
        "sync-s3",
        "--src",
        str(create_local_files),
        "--bucket",
        "test-bucket",
        "--prefix",
        "daily_market_prices",
        "--dry-run",
    ]
    return_code = main(cmd_line)
    assert return_code == 0
    captured = capsys.readouterr()

    assert captured.out.count("(dry run) upload:") == 15
    assert "(dry run) would upload 15, would delete 0" in captured.out
    remote = remote_files(s3, "test-bucket", "daily_market_prices")
    assert not remote


def test_cli_s3_sync_empty_dir(tmp_path, s3, capsys, create_local_files):
    _, _ = sync_dir(s3, create_local_files, "test-bucket", "daily_market_prices")
    remote = remote_files(s3, "test-bucket", "daily_market_prices")
    nothing_dir = tmp_path / "empty"
    nothing_dir.mkdir(parents=True, exist_ok=True)
    cmd_line = [
        "sync-s3",
        "--src",
        str(nothing_dir),
        "--bucket",
        "test-bucket",
        "--prefix",
        "daily_market_prices",
    ]
    return_code = main(cmd_line)
    assert return_code == 1
    remote2 = remote_files(s3, "test-bucket", "daily_market_prices")
    assert remote == remote2

    captured = capsys.readouterr()
    assert str(nothing_dir) in captured.err


def test_s3_sync_different_content_same_size(tmp_path, s3, create_local_files):
    _, _ = sync_dir(s3, create_local_files, "test-bucket", "daily_market_prices")
    file_path = create_local_files / f"year={2024}" / "1.parquet"
    key = "daily_market_prices" + "/" + "year=2024" + "/" + "1.parquet"
    data = b"b" * (1 * 10)
    file_path.write_bytes(data)
    to_upload, _ = sync_dir(s3, create_local_files, "test-bucket", "daily_market_prices")
    assert s3.get_object(Bucket="test-bucket", Key=key)["Body"].read() == b"b" * (1 * 10)
    assert to_upload == ["daily_market_prices/year=2024/1.parquet"]


def test_s3_sync_exceed_max_delete(s3, create_local_files):
    _, _ = sync_dir(s3, create_local_files, "test-bucket", "daily_market_prices")
    for f_path in create_local_files.rglob("*.parquet"):
        f_path.unlink()
    file_path = create_local_files / f"year={2024}" / "1.parquet"
    data = b"a" * (1 * 10)
    file_path.write_bytes(data)
    remote = remote_files(s3, "test-bucket", "daily_market_prices")
    with pytest.raises(ValueError):
        _, _ = sync_dir(s3, create_local_files, "test-bucket", "daily_market_prices", max_delete=2)

    remote2 = remote_files(s3, "test-bucket", "daily_market_prices")
    assert remote == remote2


def test_s3_sync_within_max_delete(s3, create_local_files):
    _, _ = sync_dir(s3, create_local_files, "test-bucket", "daily_market_prices")
    for f_path in create_local_files.rglob("*.parquet"):
        f_path.unlink()
    file_path = create_local_files / f"year={2024}" / "1.parquet"
    data = b"b" * (1 * 10)
    file_path.write_bytes(data)
    _, _ = sync_dir(
        s3, create_local_files, "test-bucket", "daily_market_prices", dry_run=False, max_delete=1000
    )
    local = local_files(create_local_files, "daily_market_prices")
    remote = remote_files(s3, "test-bucket", "daily_market_prices")
    assert local == remote


def test_cli_s3_sync_refuses_too_many_deletes(s3, create_local_files, capsys):
    _, _ = sync_dir(s3, create_local_files, "test-bucket", "daily_market_prices")
    for f_path in create_local_files.rglob("*.parquet"):
        f_path.unlink()
    file_path = create_local_files / f"year={2024}" / "1.parquet"
    data = b"a" * (1 * 10)
    file_path.write_bytes(data)
    remote = remote_files(s3, "test-bucket", "daily_market_prices")
    cmd_line = [
        "sync-s3",
        "--src",
        str(create_local_files),
        "--bucket",
        "test-bucket",
        "--prefix",
        "daily_market_prices",
        "--max-delete",
        "0",
    ]

    return_code = main(cmd_line)
    assert return_code == 1
    remote2 = remote_files(s3, "test-bucket", "daily_market_prices")
    assert remote == remote2

    captured = capsys.readouterr()
    assert "nothing was changed" in captured.err


@pytest.mark.parametrize(
    ("local_rows", "remote_rows"), ([[2, 3], [10, 10]], [[5], [5]], [[6], [3]], [[5], [0]])
)
def test_find_shrunk(local_rows, remote_rows):
    local = {}
    remote = {}
    for i, lc in enumerate(local_rows):
        local[f"test{i}"] = lc
    for i, rc in enumerate(remote_rows):
        remote[f"test{i}"] = rc

    res = find_shrunk(local, remote)
    if len(local_rows) == 2:
        assert len(res) == 2

        assert res == [("test0", remote_rows[0], local_rows[0]), ("test1", remote_rows[1], local_rows[1])]
    elif local_rows[0] < remote_rows[0]:
        assert len(res) == 1
        assert res[0] == ("test0", remote_rows[0], local_rows[0])
    else:
        assert res == []


def test_parquet_rows_from_path_and_bytesio(tmp_path):
    lake = create_local_files_rows(tmp_path, n=100)
    assert parquet_rows(lake / "year=2025" / "test.parquet") == 100
    buf = io.BytesIO()
    pd.DataFrame({"x": range(200)}).to_parquet(buf)
    assert parquet_rows(buf) == 200


def test_refuse_shrink_leaves_s3_unchanged(tmp_path, s3):
    f_path = create_local_files_rows(tmp_path, n=3)
    _, _ = sync_dir(s3, f_path, "test-bucket", "daily_market_prices")
    remote1 = remote_files(s3, "test-bucket", "daily_market_prices")
    f_path2 = create_local_files_rows(tmp_path, n=2)

    with pytest.raises(ValueError):
        _, _ = sync_dir(s3, f_path2, "test-bucket", "daily_market_prices", refuse_shrink=True)

    remote2 = remote_files(s3, "test-bucket", "daily_market_prices")
    assert remote1 == remote2
    assert len(remote1) == 1


def test_refuse_shrink_allows_growth_and_new_year(tmp_path, s3):
    f_path = create_local_files_rows(tmp_path, n=3)
    _, _ = sync_dir(s3, f_path, "test-bucket", "daily_market_prices")

    f_path2 = create_local_files_rows(tmp_path, n=6, years=[2025, 2026])
    to_upload, _ = sync_dir(s3, f_path2, "test-bucket", "daily_market_prices", refuse_shrink=True)
    assert len(to_upload) == 2
    assert to_upload == [
        "daily_market_prices/year=2025/test.parquet",
        "daily_market_prices/year=2026/test.parquet",
    ]


def test_shrink_is_uploaded_when_guard_is_off(tmp_path, s3):
    f_path = create_local_files_rows(tmp_path, n=3)
    _, _ = sync_dir(s3, f_path, "test-bucket", "daily_market_prices")

    f_path2 = create_local_files_rows(tmp_path, n=2)

    to_upload, _ = sync_dir(s3, f_path2, "test-bucket", "daily_market_prices")

    assert len(to_upload) == 1
    assert to_upload == ["daily_market_prices/year=2025/test.parquet"]


def test_cli_refuse_shrink_exits_1(s3, tmp_path, capsys):
    f_path = create_local_files_rows(tmp_path, n=3)
    _, _ = sync_dir(s3, f_path, "test-bucket", "daily_market_prices")

    f_path2 = create_local_files_rows(tmp_path, n=2)

    cmd_line = [
        "sync-s3",
        "--src",
        str(f_path2),
        "--bucket",
        "test-bucket",
        "--prefix",
        "daily_market_prices",
        "--max-delete",
        "0",
        "--refuse-shrink",
    ]

    return_code = main(cmd_line)
    assert return_code == 1

    captured = capsys.readouterr()
    assert "daily_market_prices/year=2025/test.parquet" in captured.err
    assert "3 -> 2" in captured.err
