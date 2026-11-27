"""Create the configured private S3 bucket before the API starts."""

from __future__ import annotations

import time

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from app.config import Settings


def ensure_bucket(client, bucket: str, *, attempts: int = 30, delay_seconds: float = 2) -> None:
    for attempt in range(attempts):
        try:
            client.head_bucket(Bucket=bucket)
            return
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            if code in {"404", "NoSuchBucket", "NotFound"} or status == 404:
                try:
                    client.create_bucket(Bucket=bucket)
                    return
                except ClientError as create_error:
                    create_code = str(create_error.response.get("Error", {}).get("Code", ""))
                    if create_code == "BucketAlreadyOwnedByYou":
                        return
                    exc = create_error
            if attempt + 1 == attempts:
                raise RuntimeError("S3-compatible bucket did not become available") from exc
            time.sleep(delay_seconds)
    raise RuntimeError("S3-compatible bucket did not become available")


def main() -> None:
    settings = Settings()
    client = boto3.client(
        "s3",
        endpoint_url=settings.s3_endpoint,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key,
        region_name=settings.s3_region,
        config=Config(
            connect_timeout=2,
            read_timeout=2,
            retries={"max_attempts": 1, "mode": "standard"},
            s3={"addressing_style": "path"},
        ),
    )
    ensure_bucket(client, settings.s3_bucket)


if __name__ == "__main__":
    main()
