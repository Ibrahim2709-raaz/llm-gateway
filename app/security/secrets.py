import base64
import hashlib
import os
from dataclasses import dataclass

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import Settings


class SecretEncryptionError(ValueError):
    """A ciphertext or encryption-key configuration is invalid."""


@dataclass(frozen=True, slots=True)
class EncryptedSecret:
    ciphertext: str
    key_version: str


class SecretCipher:
    """Versioned AES-GCM envelope encryption with caller-bound associated data."""

    def __init__(self, keys: dict[str, bytes], *, active_version: str) -> None:
        if active_version not in keys:
            raise SecretEncryptionError("The active secret-encryption key is not configured")
        if any(len(key) != 32 for key in keys.values()):
            raise SecretEncryptionError("Secret-encryption keys must decode to 32 bytes")
        self._keys = dict(keys)
        self.active_version = active_version

    @classmethod
    def from_settings(cls, settings: Settings) -> "SecretCipher":
        configured = (
            settings.secret_encryption_keys.get_secret_value()
            if settings.secret_encryption_keys is not None
            else ""
        )
        if configured.strip():
            keys = _parse_keys(configured)
            active_version = settings.secret_encryption_active_version
        else:
            # Development-only fallback keeps local setup simple. Production
            # validation requires an explicit independently managed key ring.
            version = "development"
            keys = {
                version: hashlib.sha256(
                    settings.gateway_api_key_pepper.get_secret_value().encode("utf-8")
                ).digest()
            }
            active_version = version
        return cls(keys, active_version=active_version)

    def encrypt(self, plaintext: str, *, context: str) -> EncryptedSecret:
        if not plaintext:
            raise SecretEncryptionError("A secret cannot be empty")
        nonce = os.urandom(12)
        ciphertext = AESGCM(self._keys[self.active_version]).encrypt(
            nonce,
            plaintext.encode("utf-8"),
            context.encode("utf-8"),
        )
        encoded = ".".join(
            (
                self.active_version,
                _b64encode(nonce),
                _b64encode(ciphertext),
            )
        )
        return EncryptedSecret(ciphertext=encoded, key_version=self.active_version)

    def decrypt(self, ciphertext: str, *, context: str) -> str:
        try:
            version, encoded_nonce, encoded_ciphertext = ciphertext.split(".", 2)
            key = self._keys[version]
            plaintext = AESGCM(key).decrypt(
                _b64decode(encoded_nonce),
                _b64decode(encoded_ciphertext),
                context.encode("utf-8"),
            )
            return plaintext.decode("utf-8")
        except (KeyError, ValueError, InvalidTag, UnicodeDecodeError) as exc:
            raise SecretEncryptionError("The encrypted secret cannot be decrypted") from exc

    def rotate(self, ciphertext: str, *, context: str) -> EncryptedSecret:
        return self.encrypt(self.decrypt(ciphertext, context=context), context=context)


def _parse_keys(value: str) -> dict[str, bytes]:
    keys: dict[str, bytes] = {}
    for item in value.split(","):
        version, separator, encoded = item.strip().partition(":")
        if not separator or not version or version in keys:
            raise SecretEncryptionError(
                "SECRET_ENCRYPTION_KEYS must contain unique version:base64 entries"
            )
        try:
            keys[version] = base64.urlsafe_b64decode(encoded.encode("ascii"))
        except (ValueError, UnicodeEncodeError) as exc:
            raise SecretEncryptionError("A secret-encryption key is not valid base64") from exc
    return keys


def _b64encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _b64decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
