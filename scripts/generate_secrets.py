from __future__ import annotations

import base64
import getpass
import hashlib
import secrets


PBKDF2_ITERATIONS = 600_000


def password_hash(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        PBKDF2_ITERATIONS,
    )
    encoded_salt = base64.urlsafe_b64encode(salt).decode("ascii").rstrip("=")
    encoded = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${encoded_salt}${encoded}"


def main() -> None:
    password = getpass.getpass("Administrator password: ")
    confirmation = getpass.getpass("Confirm administrator password: ")
    if password != confirmation:
        raise SystemExit("Passwords do not match")
    if len(password) < 10:
        raise SystemExit("Password must contain at least 10 characters")

    print(f"DATA_ENCRYPTION_KEY={secrets.token_urlsafe(48)}")
    print(f"SESSION_SECRET={secrets.token_urlsafe(48)}")
    print(f"ADMIN_PASSWORD_HASH={password_hash(password)}")


if __name__ == "__main__":
    main()
