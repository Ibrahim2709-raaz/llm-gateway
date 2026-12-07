import base64

import pytest

from app.core.config import Settings
from app.security.secrets import SecretCipher, SecretEncryptionError


def _key(byte: int) -> str:
    return base64.urlsafe_b64encode(bytes([byte]) * 32).decode("ascii")


def test_secret_cipher_encrypts_with_context_and_rotates_key_versions() -> None:
    old = SecretCipher({"v1": bytes([1]) * 32}, active_version="v1")
    encrypted = old.encrypt("provider-secret", context="org:provider")
    rotated_cipher = SecretCipher(
        {"v1": bytes([1]) * 32, "v2": bytes([2]) * 32}, active_version="v2"
    )

    assert "provider-secret" not in encrypted.ciphertext
    assert rotated_cipher.decrypt(encrypted.ciphertext, context="org:provider") == "provider-secret"
    rotated = rotated_cipher.rotate(encrypted.ciphertext, context="org:provider")
    assert rotated.key_version == "v2"
    assert rotated_cipher.decrypt(rotated.ciphertext, context="org:provider") == "provider-secret"


def test_secret_cipher_rejects_wrong_context_and_unknown_key_version() -> None:
    cipher = SecretCipher({"v1": bytes([1]) * 32}, active_version="v1")
    encrypted = cipher.encrypt("secret", context="correct")

    with pytest.raises(SecretEncryptionError):
        cipher.decrypt(encrypted.ciphertext, context="wrong")
    with pytest.raises(SecretEncryptionError):
        cipher.decrypt(encrypted.ciphertext.replace("v1.", "v2.", 1), context="correct")


def test_secret_cipher_builds_versioned_key_ring_from_settings() -> None:
    settings = Settings(
        _env_file=None,
        secret_encryption_keys=f"v1:{_key(1)},v2:{_key(2)}",
        secret_encryption_active_version="v2",
    )

    cipher = SecretCipher.from_settings(settings)

    assert cipher.encrypt("secret", context="test").key_version == "v2"


def test_secret_cipher_rejects_invalid_key_configuration() -> None:
    with pytest.raises(SecretEncryptionError):
        SecretCipher({"v1": b"short"}, active_version="v1")
    with pytest.raises(SecretEncryptionError):
        SecretCipher.from_settings(
            Settings(
                _env_file=None,
                secret_encryption_keys=f"v1:{_key(1)}",
                secret_encryption_active_version="missing",
            )
        )
