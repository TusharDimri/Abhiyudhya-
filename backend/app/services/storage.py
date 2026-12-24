"""S3 / MinIO pre-signed URL helper - spec Part 6.5.

Browsers upload/download directly to object storage; files never stream through
Flask. Works against MinIO locally (S3_ENDPOINT_URL set) and real S3 in prod.
"""
import uuid

import boto3
from botocore.config import Config as BotoConfig
from flask import current_app


def _client():
    cfg = current_app.config
    # Pre-signed URLs are opened by the browser, so they must be signed for the
    # address the browser can reach. Locally that is localhost:9000, not the
    # in-Docker hostname `minio` the API itself would use.
    return boto3.client(
        "s3",
        endpoint_url=cfg.get("S3_PUBLIC_ENDPOINT_URL") or cfg.get("S3_ENDPOINT_URL"),
        region_name=cfg.get("S3_REGION"),
        aws_access_key_id=cfg.get("S3_ACCESS_KEY"),
        aws_secret_access_key=cfg.get("S3_SECRET_KEY"),
        config=BotoConfig(signature_version="s3v4"),
    )


def presign_upload(filename, content_type):
    cfg = current_app.config
    key = f"uploads/{uuid.uuid4().hex}/{filename}"
    url = _client().generate_presigned_url(
        "put_object",
        Params={"Bucket": cfg["S3_BUCKET"], "Key": key, "ContentType": content_type},
        ExpiresIn=cfg["S3_PRESIGN_EXPIRY"],
    )
    return {"upload_url": url, "key": key, "public_path": key}


def presign_download(key):
    """A link to open a stored file. A photo in a format not every browser
    shows (a phone's HEIC) is sent as its JPEG copy (services/photos.py)."""
    cfg = current_app.config
    return _client().generate_presigned_url(
        "get_object",
        Params={"Bucket": cfg["S3_BUCKET"], "Key": _viewable(key)},
        ExpiresIn=cfg["S3_PRESIGN_EXPIRY"],
    )


def _viewable(key):
    try:
        from app.services.photos import viewable_key
    except ImportError:  # an image built before Pillow was added: the file as it is
        return key
    return viewable_key(key)


# ---- the API's own reads and writes (a photo's JPEG copy). These go to the
# address the API reaches storage at - `minio` inside Docker locally, unlike
# the browser's links above; AWS S3 in production either way.
def _server_client():
    cfg = current_app.config
    return boto3.client(
        "s3",
        endpoint_url=cfg.get("S3_ENDPOINT_URL"),
        region_name=cfg.get("S3_REGION"),
        aws_access_key_id=cfg.get("S3_ACCESS_KEY"),
        aws_secret_access_key=cfg.get("S3_SECRET_KEY"),
        config=BotoConfig(signature_version="s3v4"),
    )


def read(key):
    return _server_client().get_object(Bucket=current_app.config["S3_BUCKET"], Key=key)["Body"].read()


def write(key, data, content_type):
    _server_client().put_object(Bucket=current_app.config["S3_BUCKET"], Key=key, Body=data, ContentType=content_type)


def exists(key):
    """Whether a file is stored. (Without permission to list the bucket S3
    answers 403 rather than 404 for a missing one - both mean "not there".)"""
    from botocore.exceptions import ClientError
    try:
        _server_client().head_object(Bucket=current_app.config["S3_BUCKET"], Key=key)
        return True
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in ("404", "403", "NoSuchKey", "NotFound"):
            return False
        raise
