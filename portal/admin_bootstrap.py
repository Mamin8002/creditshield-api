from __future__ import annotations

import argparse
import getpass
import os
from pathlib import Path
from sqlalchemy.engine import make_url

from sqlalchemy import select

from portal.database import create_database_engine, create_session_factory, initialize_local_schema
from portal.models import PlatformAdmin
from portal.security import hash_password


def _load_database_config(env_file: str | None = None) -> str | None:
    """Load only the database URL from the deployment env file, without sourcing shell code.

    The deployed API is started by manage.sh, which sources
    /opt/creditshield/config/creditshield.env. A manually-run bootstrap command
    does not inherit that shell environment, so it could otherwise create an
    administrator in a different, relative SQLite database.
    """
    if os.environ.get("CREDITSHIELD_DATABASE_URL"):
        return "process environment"

    candidates: list[Path] = []
    if env_file:
        candidates.append(Path(env_file).expanduser())
    configured_path = os.environ.get("CREDITSHIELD_ENV_FILE")
    if configured_path:
        candidates.append(Path(configured_path).expanduser())
    candidates.append(Path("/opt/creditshield/config/creditshield.env"))

    for path in candidates:
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise SystemExit(f"Cannot read deployment environment file {path}: {exc}") from exc

        for line in lines:
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if stripped.startswith("export "):
                stripped = stripped[7:].lstrip()
            key, separator, value = stripped.partition("=")
            if not separator or key.strip() != "CREDITSHIELD_DATABASE_URL":
                continue
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
                value = value[1:-1]
            if not value:
                raise SystemExit(f"CREDITSHIELD_DATABASE_URL is empty in {path}")
            os.environ["CREDITSHIELD_DATABASE_URL"] = value
            return str(path)
    return None


def _describe_database_target() -> str:
    url = make_url(os.environ.get("CREDITSHIELD_DATABASE_URL", "sqlite:///./data/creditshield.db"))
    if url.get_backend_name() == "sqlite":
        database = url.database or "(in-memory)"
        if database != ":memory:" and not database.startswith("/"):
            database = str((Path.cwd() / database).resolve())
        return database
    return f"{url.get_backend_name()} database (connection details hidden)"


def main() -> int:
    parser = argparse.ArgumentParser(description="Create the first CreditShield platform administrator.")
    parser.add_argument("--email", required=True, help="Administrator email")
    parser.add_argument("--name", required=True, help="Administrator full name")
    parser.add_argument("--env-file", help="Deployment env file containing CREDITSHIELD_DATABASE_URL")
    args = parser.parse_args()
    email = args.email.strip().casefold()
    if len(email) > 320 or "@" not in email or "." not in email.rsplit("@", 1)[-1]:
        parser.error("--email must be a valid email address")
    if not args.name.strip():
        parser.error("--name cannot be empty")

    config_source = _load_database_config(args.env_file)
    print(f"Database target: {_describe_database_target()}")
    if config_source:
        print(f"Database configuration: {config_source}")

    password = getpass.getpass("Platform administrator password (14+ characters): ")
    confirmation = getpass.getpass("Repeat password: ")
    if len(password) < 14:
        parser.error("Password must contain at least 14 characters")
    if password != confirmation:
        parser.error("Passwords do not match")

    engine = create_database_engine()
    try:
        initialize_local_schema(engine)
        factory = create_session_factory(engine)
        with factory() as db:
            if db.scalar(select(PlatformAdmin.id).limit(1)) is not None:
                parser.error("A platform administrator already exists. Use the existing administrator to manage access.")
            if db.scalar(select(PlatformAdmin.id).where(PlatformAdmin.email == email)) is not None:
                parser.error("Administrator email already exists")
            admin = PlatformAdmin(email=email, full_name=args.name.strip(), password_hash=hash_password(password))
            db.add(admin)
            db.commit()
            print(f"Platform administrator created: {email}")
            print("Open /admin to sign in. The password is not stored in plain text.")
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
