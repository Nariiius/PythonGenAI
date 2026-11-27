"""Private object storage adapters for encrypted document payloads."""

from __future__ import annotations

import os
import tempfile
from contextlib import suppress
from pathlib import Path, PurePosixPath
from threading import Lock
from time import monotonic
from typing import Protocol

from botocore.config import Config
from botocore.exceptions import ClientError


class ObjectNotFound(FileNotFoundError):
    """An opaque object key does not exist."""


class ObjectStore(Protocol):
    def put(self, key: str, data: bytes) -> None: ...

    def get(self, key: str) -> bytes: ...

    def delete(self, key: str) -> None: ...

    def health(self) -> bool: ...


class ObjectReadiness:
    """Cache one bounded adapter probe across concurrent readiness checks."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._store: ObjectStore | None = None
        self._expires_at = 0.0
        self._healthy = False

    def check(self, store: ObjectStore) -> bool:
        with self._lock:
            if self._store is store and monotonic() < self._expires_at:
                return self._healthy
            try:
                self._healthy = store.health()
            except Exception:
                self._healthy = False
            self._store = store
            self._expires_at = monotonic() + 1.0
            return self._healthy


def _validate_key(key: str) -> PurePosixPath:
    path = PurePosixPath(key)
    if not key or path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise ValueError("object key must be a safe relative path")
    if "\\" in key or "\x00" in key:
        raise ValueError("object key contains an invalid character")
    return path


class LocalObjectStore:
    """Atomic file-backed store with private directory and object permissions."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.root, 0o700)

    def _path(self, key: str) -> Path:
        return self.root.joinpath(*_validate_key(key).parts)

    def put(self, key: str, data: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        descriptor, temporary = tempfile.mkstemp(prefix=".upload-", dir=path.parent)
        try:
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        except BaseException:
            with suppress(FileNotFoundError):
                os.unlink(temporary)
            raise

    def get(self, key: str) -> bytes:
        try:
            return self._path(key).read_bytes()
        except FileNotFoundError as exc:
            raise ObjectNotFound("object not found") from exc

    def delete(self, key: str) -> None:
        try:
            self._path(key).unlink()
        except FileNotFoundError:
            return

    def health(self) -> bool:
        return self.root.is_dir() and os.access(self.root, os.R_OK | os.W_OK)


class S3ObjectStore:
    """S3-compatible adapter configured for an internal SeaweedFS endpoint."""

    def __init__(
        self,
        *,
        endpoint_url: str,
        bucket: str,
        access_key: str,
        secret_key: str,
        region: str = "us-east-1",
        timeout_seconds: int = 3,
        client=None,
    ) -> None:
        if not bucket or "/" in bucket:
            raise ValueError("bucket must be a plain bucket name")
        self.bucket = bucket
        if client is None:
            import boto3

            credentials = {
                "endpoint_url": endpoint_url,
                "aws_access_key_id": access_key,
                "aws_secret_access_key": secret_key,
                "region_name": region,
            }
            config = Config(
                connect_timeout=timeout_seconds,
                read_timeout=timeout_seconds,
                retries={"max_attempts": 1, "mode": "standard"},
                s3={"addressing_style": "path"},
            )
            client = boto3.client("s3", **credentials, config=config)
            probe_config = config.merge(
                Config(
                    connect_timeout=0.5,
                    read_timeout=0.5,
                    retries={"total_max_attempts": 1, "mode": "standard"},
                )
            )
            self._probe_client = boto3.client("s3", **credentials, config=probe_config)
        else:
            self._probe_client = client
        self.client = client

    def put(self, key: str, data: bytes) -> None:
        _validate_key(key)
        self.client.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=data,
            ContentType="application/octet-stream",
        )

    def get(self, key: str) -> bytes:
        _validate_key(key)
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            if exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") == 404:
                raise ObjectNotFound("object not found") from exc
            raise
        body = response["Body"]
        try:
            return body.read()
        finally:
            body.close()

    def delete(self, key: str) -> None:
        _validate_key(key)
        self.client.delete_object(Bucket=self.bucket, Key=key)

    def health(self) -> bool:
        try:
            self._probe_client.head_bucket(Bucket=self.bucket)
        except Exception:
            return False
        return True
