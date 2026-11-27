import stat

import pytest

from app.infra.document_crypto import (
    DocumentCryptoError,
    decrypt_document,
    encrypt_document,
    load_or_create_key,
)


def test_document_cipher_hides_content_and_authenticates_metadata():
    key = bytes(range(32))
    content = b"private synthetic document text"
    encrypted = encrypt_document(key, content, owner_user_id="buyer-a", document_id="doc-a")

    assert encrypted.startswith(b"SGD1")
    assert content not in encrypted
    assert decrypt_document(
        key, encrypted, owner_user_id="buyer-a", document_id="doc-a"
    ) == content
    with pytest.raises(DocumentCryptoError):
        decrypt_document(key, encrypted, owner_user_id="buyer-b", document_id="doc-a")
    with pytest.raises(DocumentCryptoError):
        decrypt_document(key, encrypted, owner_user_id="buyer-a", document_id="doc-b")


def test_document_cipher_uses_a_fresh_nonce_and_detects_tampering():
    key = bytes(range(32))
    args = {"owner_user_id": "buyer-a", "document_id": "doc-a"}
    first = encrypt_document(key, b"same content", **args)
    second = encrypt_document(key, b"same content", **args)
    assert first != second
    tampered = first[:-1] + bytes([first[-1] ^ 1])
    with pytest.raises(DocumentCryptoError):
        decrypt_document(key, tampered, **args)
    with pytest.raises(DocumentCryptoError):
        decrypt_document(key, b"bad", **args)


def test_document_key_is_persistent_and_private(tmp_path):
    first = load_or_create_key(tmp_path)
    second = load_or_create_key(tmp_path)
    path = tmp_path / "document-key-v1.bin"
    assert first == second
    assert len(first) == 32
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_document_key_rejects_corrupt_file(tmp_path):
    (tmp_path / "document-key-v1.bin").write_bytes(b"short")
    with pytest.raises(DocumentCryptoError):
        load_or_create_key(tmp_path)
