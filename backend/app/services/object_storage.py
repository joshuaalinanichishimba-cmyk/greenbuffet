"""Private object storage adapter for uploads; local development stays on disk.

Callers must enforce their existing document permissions before reading.
Object keys are relative document paths, not public URLs.
"""
import os
from functools import lru_cache
from pathlib import PurePosixPath

def enabled():
    return os.environ.get("UPLOAD_STORAGE", "local").lower() == "s3"

def key_for(relative):
    p = PurePosixPath(relative)
    if not relative or p.is_absolute() or ".." in p.parts or "\\" in relative:
        raise ValueError("Invalid upload path")
    return "uploads/" + str(p)

@lru_cache(maxsize=1)
def _client():
    import boto3
    from botocore.config import Config
    endpoint = os.environ["UPLOAD_S3_ENDPOINT"]
    if not endpoint.startswith("https://"):
        raise ValueError("Object storage requires HTTPS")
    return boto3.client("s3", endpoint_url=endpoint, region_name="auto",
                        aws_access_key_id=os.environ["UPLOAD_S3_ACCESS_KEY"],
                        aws_secret_access_key=os.environ["UPLOAD_S3_SECRET_KEY"],
                        config=Config(signature_version="s3v4", connect_timeout=5,
                                      read_timeout=20, retries={"max_attempts": 2}))

def put(relative, content, media_type):
    _client().put_object(Bucket=os.environ["UPLOAD_S3_BUCKET"], Key=key_for(relative),
                         Body=content, ContentType=media_type)

def get(relative):
    from botocore.exceptions import ClientError
    try:
        result = _client().get_object(Bucket=os.environ["UPLOAD_S3_BUCKET"], Key=key_for(relative))
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in ("NoSuchKey", "404", "NotFound"):
            return None
        raise
    stream = result["Body"]
    try:
        return stream.read(8 * 1024 * 1024 + 1)
    finally:
        stream.close()

def delete(relative):
    _client().delete_object(Bucket=os.environ["UPLOAD_S3_BUCKET"], Key=key_for(relative))
