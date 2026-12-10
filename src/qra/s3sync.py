"""Mirror a local lake directory to an S3 prefix, like ``aws s3 sync --delete``.

Files are compared by key and size: new or resized files are uploaded, and objects under the
prefix that no longer exist locally are deleted. Objects outside the prefix are never touched.
The caller passes in a boto3 S3 client; this module never reads or stores credentials.
"""

from pathlib import Path


def local_files(root: str | Path, prefix: str) -> dict[str, int]:
    """Map every *.parquet file under root to its S3 key and size in bytes.

    The key is ``prefix/<path relative to root>`` with forward slashes, also on Windows.
    """
    root = Path(root)
    file_path_size_dict = {}
    for f_path in root.rglob("*.parquet"):
        relative_path = f_path.relative_to(root).as_posix()
        key = prefix.rstrip("/") + "/" + relative_path
        file_path_size_dict[key] = f_path.stat().st_size
    return file_path_size_dict


def remote_files(client, bucket: str, prefix: str, page_size: int = 1000) -> dict[str, int]:
    """Map every object under ``prefix/`` in the bucket to its size in bytes.

    Follows pagination; page_size only exists so tests can force several pages.
    """
    object_size_dict = {}
    pages = client.get_paginator("list_objects_v2").paginate(
        Bucket=bucket,
        Prefix=prefix.rstrip("/") + "/",
        PaginationConfig={"PageSize": page_size},
    )
    for page in pages:
        for obj in page.get("Contents", []):
            object_size_dict[obj["Key"]] = obj["Size"]
    return object_size_dict


def plan_sync(local: dict[str, int], remote: dict[str, int]) -> tuple[list[str], list[str]]:
    """Return (to_upload, to_delete), both sorted.

    Upload keys that are missing remotely or whose size differs; delete remote keys that are
    missing locally. Pure function: touches neither the file system nor S3.
    """
    to_upload, to_delete = [], []
    for key, size in local.items():
        if key not in remote or size != remote[key]:
            to_upload.append(key)

    for key in remote:
        if key not in local:
            to_delete.append(key)
    return sorted(to_upload), sorted(to_delete)


def sync_dir(
    client, root: str | Path, bucket: str, prefix: str, dry_run: bool = False
) -> tuple[list[str], list[str]]:
    """Make s3://bucket/prefix/ match root and return the plan (to_upload, to_delete).

    Raises ValueError, without touching S3, if root holds no Parquet files: a wrong or empty
    path would otherwise delete everything under the prefix. With dry_run=True only the plan
    is returned. Uploads run before deletes.
    """
    root = Path(root)
    prefix = prefix.rstrip("/") + "/"
    local_files_dict = local_files(root, prefix)
    if not local_files_dict:
        raise ValueError(f"No Parquet files in {root}")
    remote_files_dict = remote_files(client, bucket, prefix)

    plan = plan_sync(local_files_dict, remote_files_dict)
    if dry_run:
        return plan

    to_upload, to_delete = plan
    for key in to_upload:
        local_path = str(root.joinpath(key.removeprefix(prefix)))
        client.upload_file(local_path, bucket, key)

    for key in to_delete:
        client.delete_object(Bucket=bucket, Key=key)

    return plan
