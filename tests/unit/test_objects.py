import io
import stat

import pytest

from app.infra.objects import LocalObjectStore, ObjectNotFound, S3ObjectStore


def test_local_object_store_is_private_and_safe(tmp_path):
    root = tmp_path / "objects"
    store = LocalObjectStore(root)
    store.put("opaque/doc.bin", b"ciphertext")

    path = root / "opaque" / "doc.bin"
    assert store.get("opaque/doc.bin") == b"ciphertext"
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert store.health()
    store.delete("opaque/doc.bin")
    store.delete("opaque/doc.bin")
    with pytest.raises(ObjectNotFound):
        store.get("opaque/doc.bin")


@pytest.mark.parametrize("key", ["../secret", "/absolute", "a/../b", "bad\\path", ""])
def test_object_stores_reject_unsafe_keys(tmp_path, key):
    store = LocalObjectStore(tmp_path / "objects")
    with pytest.raises(ValueError):
        store.put(key, b"data")


class FakeS3:
    def __init__(self):
        self.calls = []
        self.data = b"ciphertext"

    def put_object(self, **kwargs):
        self.calls.append(("put", kwargs))

    def get_object(self, **kwargs):
        self.calls.append(("get", kwargs))
        return {"Body": io.BytesIO(self.data)}

    def delete_object(self, **kwargs):
        self.calls.append(("delete", kwargs))

    def head_bucket(self, **kwargs):
        self.calls.append(("head", kwargs))


def test_s3_adapter_uses_configured_private_bucket_operations():
    client = FakeS3()
    store = S3ObjectStore(
        endpoint_url="http://internal:8333",
        bucket="private-docs",
        access_key="access",
        secret_key="secret",
        client=client,
    )

    store.put("opaque/key", b"ciphertext")
    assert store.get("opaque/key") == b"ciphertext"
    store.delete("opaque/key")
    assert store.health()
    assert [call[0] for call in client.calls] == ["put", "get", "delete", "head"]
    assert client.calls[0][1]["Bucket"] == "private-docs"
