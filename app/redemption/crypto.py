from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken


class AccountPayloadCipher:
    """Encrypts delivered account JSON with a key derived from deployment secret."""

    def __init__(self, secret: str) -> None:
        if len(secret.encode("utf-8")) < 32:
            raise ValueError("DATA_ENCRYPTION_KEY must contain at least 32 UTF-8 bytes")
        key = base64.urlsafe_b64encode(hashlib.sha256(secret.encode("utf-8")).digest())
        self._fernet = Fernet(key)

    def encrypt(self, plaintext: bytes) -> bytes:
        return self._fernet.encrypt(plaintext)

    def decrypt(self, ciphertext: bytes) -> bytes:
        try:
            return self._fernet.decrypt(ciphertext)
        except InvalidToken as exc:
            raise ValueError("encrypted account payload is invalid") from exc
