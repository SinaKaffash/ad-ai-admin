"""Cryptographic adapters for passwords, opaque sessions, and audit identifiers."""

import hashlib
import hmac
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from argon2.low_level import Type


class Argon2idPasswordVerifier:
    def __init__(self) -> None:
        self._hasher = PasswordHasher(
            time_cost=3,
            memory_cost=65_536,
            parallelism=4,
            hash_len=32,
            salt_len=16,
            type=Type.ID,
        )

    def hash(self, password: str) -> str:
        return self._hasher.hash(password)

    def verify(self, password_hash: str, password: str) -> bool:
        try:
            return self._hasher.verify(password_hash, password)
        except (InvalidHashError, VerificationError, VerifyMismatchError):
            return False


class HmacTokenProtector:
    def __init__(self, key: str) -> None:
        if len(key.encode()) < 32:
            raise ValueError("HMAC keys must contain at least 32 bytes")
        self._key = key.encode()

    def issue(self) -> str:
        return secrets.token_urlsafe(32)

    def digest(self, token: str) -> str:
        return hmac.new(self._key, token.encode(), hashlib.sha256).hexdigest()

    def equals_digest(self, token: str, digest: str) -> bool:
        return hmac.compare_digest(self.digest(token), digest)


class AuditIdentifierHasher(HmacTokenProtector):
    pass


def validate_password(password: str) -> None:
    if len(password) < 12:
        raise ValueError("Password must be at least 12 characters long")
    if len(password) > 128:
        raise ValueError("Password must be at most 128 characters long")
