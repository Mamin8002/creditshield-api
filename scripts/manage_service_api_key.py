"""Protected operator CLI for issuing, rotating and revoking service API keys."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from creditshield.adapters.persistence.credentials import (
    issue_api_key,
    revoke_api_key,
    rotate_api_key,
)
from creditshield.adapters.persistence.models import ServiceAPIKey
from creditshield.adapters.persistence.scope import ServiceIdentity


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    issue = commands.add_parser("issue", help="issue a new one-time service token")
    issue.add_argument("--organization-id", required=True, type=UUID)
    issue.add_argument("--integration-id", required=True, type=UUID)
    issue.add_argument("--environment", required=True, choices=("test", "production"))
    issue.add_argument("--permissions", required=True, help="comma-separated permission names")
    issue.add_argument("--expires-in-days", type=int)

    rotate = commands.add_parser(
        "rotate",
        help="stage a replacement; the old token stays valid until separately revoked",
        description=(
            "Create one replacement token while keeping the source token valid. Deploy and "
            "verify the replacement, then run revoke for the source credential ID."
        ),
    )
    rotate.add_argument("--credential-id", required=True, type=UUID)
    rotate.add_argument("--expires-in-days", type=int)

    revoke = commands.add_parser(
        "revoke", help="revoke a token after its replacement has been deployed"
    )
    revoke.add_argument("--credential-id", required=True, type=UUID)
    return parser


def _expiry(days: int | None) -> datetime | None:
    if days is None:
        return None
    if days < 1 or days > 3650:
        raise ValueError("--expires-in-days must be between 1 and 3650")
    return datetime.now(UTC) + timedelta(days=days)


def _required_environment() -> tuple[str, str]:
    database_url = os.getenv("CREDITSHIELD_MIGRATION_DATABASE_URL", "")
    pepper = os.getenv("CREDITSHIELD_API_KEY_PEPPER", "")
    if not database_url:
        raise ValueError("CREDITSHIELD_MIGRATION_DATABASE_URL is required")
    if not database_url.startswith("postgresql+psycopg://"):
        raise ValueError("CREDITSHIELD_MIGRATION_DATABASE_URL must use postgresql+psycopg")
    if len(pepper) < 32:
        raise ValueError("CREDITSHIELD_API_KEY_PEPPER must contain at least 32 characters")
    return database_url, pepper


def _identity(credential: ServiceAPIKey) -> ServiceIdentity:
    return ServiceIdentity(
        organization_id=credential.organization_id,
        integration_id=credential.integration_id,
        credential_id=credential.id,
        environment=credential.environment,
        permissions=frozenset(credential.permissions),
    )


def _validate_pepper_for_environment(environment: str, pepper: str) -> None:
    if len(pepper) < 32:
        raise ValueError("CREDITSHIELD_API_KEY_PEPPER must contain at least 32 characters")
    if environment == "production" and pepper.startswith("local-"):
        raise ValueError("production service keys cannot use a local development pepper")


async def _run_command(
    args: argparse.Namespace, database_url: str, pepper: str
) -> dict[str, object]:
    if args.command == "issue":
        _validate_pepper_for_environment(args.environment, pepper)
    engine = create_async_engine(database_url, pool_pre_ping=True)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions() as session, session.begin():
            await session.execute(text("SET LOCAL ROLE creditshield_migrator"))
            if args.command == "issue":
                permissions = {item.strip() for item in args.permissions.split(",") if item.strip()}
                issued = await issue_api_key(
                    session,
                    organization_id=args.organization_id,
                    integration_id=args.integration_id,
                    permissions=permissions,
                    environment=args.environment,
                    pepper=pepper,
                    expires_at=_expiry(args.expires_in_days),
                )
                return {
                    "credential_id": str(issued.credential_id),
                    "environment": args.environment,
                    "permissions": sorted(permissions),
                    "expires_at": issued.expires_at.isoformat() if issued.expires_at else None,
                    "token": issued.token,
                }

            credential = await session.scalar(
                select(ServiceAPIKey)
                .where(ServiceAPIKey.id == args.credential_id)
                .with_for_update()
            )
            if credential is None:
                raise ValueError("service credential was not found")
            _validate_pepper_for_environment(credential.environment, pepper)
            identity = _identity(credential)
            if args.command == "rotate":
                rotated = await rotate_api_key(
                    session,
                    identity=identity,
                    credential_id=credential.id,
                    pepper=pepper,
                    expires_at=_expiry(args.expires_in_days),
                )
                replacement_record = await session.scalar(
                    select(ServiceAPIKey).where(ServiceAPIKey.id == rotated.credential_id)
                )
                if replacement_record is None:
                    raise RuntimeError("replacement credential was not persisted")
                return {
                    "credential_id": str(rotated.credential_id),
                    "rotated_from_id": str(credential.id),
                    "environment": credential.environment,
                    "permissions": sorted(replacement_record.permissions),
                    "expires_at": rotated.expires_at.isoformat() if rotated.expires_at else None,
                    "token": rotated.token,
                    "next_step": (
                        "Deploy and verify this token, then run revoke --credential-id "
                        f"{credential.id}"
                    ),
                }

            revoked = await revoke_api_key(session, identity=identity, credential_id=credential.id)
            return {"credential_id": str(credential.id), "revoked": revoked}
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        database_url, pepper = _required_environment()
        result = asyncio.run(_run_command(args, database_url, pepper))
    except (ValueError, PermissionError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except Exception:
        print(
            "error: service API-key operation failed; inspect protected operator logs",
            file=sys.stderr,
        )
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
