"""Create the SimpleAuthManager password file without logging the password."""

import json
import os
import secrets
from pathlib import Path
from tempfile import NamedTemporaryFile


def create_password_file(password_file: Path) -> None:
    """Publish a complete password file without replacing another initializer's file."""
    temporary_path = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=password_file.parent, delete=False
        ) as temporary:
            temporary_path = Path(temporary.name)
            json.dump({"admin": secrets.token_urlsafe(32)}, temporary)
        try:
            os.link(temporary_path, password_file)
        except FileExistsError:
            pass
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def main() -> None:
    password_file = Path(os.environ["AIRFLOW__CORE__SIMPLE_AUTH_MANAGER_PASSWORDS_FILE"])
    if not password_file.exists():
        create_password_file(password_file)

    # A missing admin entry would make SimpleAuthManager generate and log a password.
    with password_file.open(encoding="utf-8") as file:
        passwords = json.load(file)
    if (
        not isinstance(passwords, dict)
        or not isinstance(passwords.get("admin"), str)
        or not passwords["admin"]
    ):
        raise ValueError("The existing Airflow password file does not contain an admin password.")


if __name__ == "__main__":
    main()
