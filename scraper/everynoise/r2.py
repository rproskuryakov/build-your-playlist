"""Raw pages in Cloudflare R2 (S3-compatible), gzip-compressed.

Credentials come from the environment (the repo-root `.env`, loaded in settings.py):
R2_ENDPOINT, R2_BUCKET_NAME, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY.
"""

import gzip
import os

import boto3


class R2Store:
    def __init__(self, client, bucket: str):
        self.s3, self.bucket = client, bucket

    @classmethod
    def from_env(cls) -> "R2Store":
        client = boto3.client(
            "s3",
            endpoint_url=os.environ["R2_ENDPOINT"],
            aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
            aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
            region_name="auto",
        )
        return cls(client, os.environ["R2_BUCKET_NAME"])

    def keys(self, prefix: str) -> set[str]:
        out = set()
        for page in self.s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=prefix):
            out.update(o["Key"] for o in page.get("Contents", []))
        return out

    def put_bytes(self, key: str, body: bytes, content_type: str, **metadata: str | None) -> int:
        """Store `body` gzipped under `key`; returns the stored size in bytes."""
        data = gzip.compress(body, compresslevel=9)
        self.s3.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
            Metadata={k: v for k, v in metadata.items() if v is not None},
        )
        return len(data)

    def put_html(self, key: str, body: bytes, **metadata: str | None) -> int:
        return self.put_bytes(key, body, "text/html; charset=utf-8", **metadata)

    def put_gzipped_file(self, key: str, path, content_type: str) -> None:
        """Upload a file that is already gzipped (for outputs too big to build in memory)."""
        self.s3.upload_file(str(path), self.bucket, key, ExtraArgs={"ContentType": content_type})

    def get(self, key: str) -> tuple[bytes, dict[str, str]]:
        """The decompressed body stored under `key`, and its metadata."""
        obj = self.s3.get_object(Bucket=self.bucket, Key=key)
        return gzip.decompress(obj["Body"].read()), obj.get("Metadata", {})

    def get_bytes(self, key: str) -> bytes:
        """The decompressed body stored under `key`."""
        return gzip.decompress(self.s3.get_object(Bucket=self.bucket, Key=key)["Body"].read())
