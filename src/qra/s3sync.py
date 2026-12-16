"""Mirror a local lake directory to an S3 prefix, like ``aws s3 sync --delete``.

Files are compared by key and content: the MD5 of each local file against the object's ETag.
New or changed files are uploaded, and objects under the prefix that no longer exist locally
are deleted. Objects outside the prefix are never touched. Sizes are not enough: changing one
price can leave a Parquet file exactly as long as before.

The ETag equals the MD5 of the content only for objects uploaded in a single part without
SSE-KMS. ``upload_file`` switches to multipart above 8 MB, and the ETag then ends in
``-<number of parts>``. Such objects never match, so they are uploaded again on every sync:
the error goes toward extra uploads, never toward skipping a changed file.

Mirroring deletes, so an unattended job should pass ``max_delete`` to ``sync_dir``: a plan with
more deletes than that is refused before anything in S3 changes.

The caller passes in a boto3 S3 client; this module never reads or stores credentials.
"""

import hashlib
from pathlib import Path


def local_files(root: str | Path, prefix: str) -> dict[str, str]:
    """Map every *.parquet file under root to its S3 key and the hex MD5 of its content.

    The key is ``prefix/<path relative to root>`` with forward slashes, also on Windows.
    """
    root = Path(root)
    file_path_md5_dict = {}
    for f_path in root.rglob("*.parquet"):
        relative_path = f_path.relative_to(root).as_posix()
        key = prefix.rstrip("/") + "/" + relative_path
        with open(f_path, "rb") as f:
            file_path_md5_dict[key] = hashlib.file_digest(f, "md5").hexdigest()
    return file_path_md5_dict


def remote_files(client, bucket: str, prefix: str, page_size: int = 1000) -> dict[str, str]:
    """Map every object under ``prefix/`` in the bucket to its ETag, without the double quotes.

    S3 returns the ETag wrapped in double quotes; stripped, it can be compared with the MD5
    from local_files (see the module docstring for when the two differ). Follows pagination;
    page_size only exists so tests can force several pages.
    """
    object_etag_dict = {}
    pages = client.get_paginator("list_objects_v2").paginate(
        Bucket=bucket,
        Prefix=prefix.rstrip("/") + "/",
        PaginationConfig={"PageSize": page_size},
    )
    for page in pages:
        for obj in page.get("Contents", []):
            object_etag_dict[obj["Key"]] = obj["ETag"].strip('"')
    return object_etag_dict


def plan_sync(local: dict[str, str], remote: dict[str, str]) -> tuple[list[str], list[str]]:
    """Return (to_upload, to_delete), both sorted.

    Both maps go from key to content hash (local MD5, remote ETag). Upload keys that are
    missing remotely or whose hash differs; delete remote keys that are missing locally.
    Pure function: touches neither the file system nor S3.
    """
    to_upload, to_delete = [], []
    for key, digest in local.items():
        if key not in remote or digest != remote[key]:
            to_upload.append(key)

    for key in remote:
        if key not in local:
            to_delete.append(key)
    return sorted(to_upload), sorted(to_delete)


def sync_dir(
    client, root: str | Path, bucket: str, prefix: str, dry_run: bool = False, max_delete=None
) -> tuple[list[str], list[str]]:
    """Make s3://bucket/prefix/ match root and return the plan (to_upload, to_delete).

    Raises ValueError, without touching S3, if root holds no Parquet files: a wrong or empty
    path would otherwise delete everything under the prefix. Also raises ValueError, before any
    upload or delete, if the plan deletes more than max_delete objects: an incomplete local lake
    must not erase history in S3. max_delete=0 forbids deletes; None means no limit.

    With dry_run=True only the plan is returned, whatever its size. Uploads run before deletes.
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
    if max_delete is not None and len(plan[1]) > max_delete:
        raise ValueError(
            f"sync would delete {len(plan[1])} object(s), but max_delete is {max_delete}; nothing was changed"
        )
    to_upload, to_delete = plan
    for key in to_upload:
        local_path = str(root.joinpath(key.removeprefix(prefix)))
        client.upload_file(local_path, bucket, key)

    for key in to_delete:
        client.delete_object(Bucket=bucket, Key=key)

    return plan
