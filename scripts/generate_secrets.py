from __future__ import annotations

import getpass
import secrets


def main() -> None:
    password = getpass.getpass("Administrator password: ")
    confirmation = getpass.getpass("Confirm administrator password: ")
    if password != confirmation:
        raise SystemExit("Passwords do not match")
    if len(password) < 10:
        raise SystemExit("Password must contain at least 10 characters")

    print(f"DATA_ENCRYPTION_KEY={secrets.token_urlsafe(48)}")
    print(f"SESSION_SECRET={secrets.token_urlsafe(48)}")
    print(f"ADMIN_PASSWORD={password}")


if __name__ == "__main__":
    main()
