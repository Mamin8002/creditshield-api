"""Protected operator CLI for issuing, rotating and revoking service API keys."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import json
import os
import secrets
import sys
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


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
    commands.add_parser(
        "check-access",
        help="verify the operator connection can assume the dedicated key-admin role",
    )
    return parser


def _expiry(days: int | None) -> datetime | None:
    if days is None:
        return None
    if days < 1 or days > 3650:
        raise ValueError("--expires-in-days must be between 1 and 3650")
    return datetime.now(UTC) + timedelta(days=days)


def _required_environment() -> tuple[str, str]:
    database_url = os.getenv("CREDITSHIELD_KEY_ADMIN_DATABASE_URL", "")
    pepper = os.getenv("CREDITSHIELD_API_KEY_PEPPER", "")
    if not database_url:
        raise ValueError("CREDITSHIELD_KEY_ADMIN_DATABASE_URL is required")
    if not database_url.startswith("postgresql+psycopg://"):
        raise ValueError("CREDITSHIELD_KEY_ADMIN_DATABASE_URL must use postgresql+psycopg")
    if make_url(database_url).username != "creditshield_key_admin_login":
        raise ValueError(
            "CREDITSHIELD_KEY_ADMIN_DATABASE_URL must use creditshield_key_admin_login"
        )
    if len(pepper) < 32:
        raise ValueError("CREDITSHIELD_API_KEY_PEPPER must contain at least 32 characters")
    return database_url, pepper


def _token_material(environment: str, pepper: str) -> tuple[str, str, bytes, bytes]:
    prefix = f"cs_{environment}_{secrets.token_hex(6)}"
    token = f"{prefix}_{secrets.token_urlsafe(32)}"
    verification_hash = hmac.new(pepper.encode(), token.encode("ascii"), hashlib.sha256).digest()
    token_digest = hashlib.sha256(token.encode("ascii")).digest()
    return prefix, token, verification_hash, token_digest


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
            await session.execute(text("SET LOCAL ROLE creditshield_key_admin"))
            if args.command == "check-access":
                database_role = await session.scalar(text("SELECT current_user"))
                if database_role != "creditshield_key_admin":
                    raise PermissionError("operator connection did not assume key-admin role")
                return {"database_role": database_role, "access": "ok"}
            if args.command == "issue":
                expires_at = _expiry(args.expires_in_days)
                permissions = {item.strip() for item in args.permissions.split(",") if item.strip()}
                prefix, token, verification_hash, token_digest = _token_material(
                    args.environment, pepper
                )
                credential_id = await session.scalar(
                    text("""SELECT creditshield.key_admin_issue(
                        :organization_id, :integration_id, :key_prefix,
                        :verification_hash, :token_digest, :environment,
                        CAST(:permissions AS jsonb), :expires_at, NULL
                    )"""),
                    {
                        "organization_id": args.organization_id,
                        "integration_id": args.integration_id,
                        "key_prefix": prefix,
                        "verification_hash": verification_hash,
                        "token_digest": token_digest,
                        "environment": args.environment,
                        "permissions": json.dumps(sorted(permissions)),
                        "expires_at": expires_at,
                    },
                )
                return {
                    "credential_id": str(credential_id),
                    "environment": args.environment,
                    "permissions": sorted(permissions),
                    "expires_at": expires_at.isoformat() if expires_at else None,
                    "token": token,
                }

            if args.command == "rotate":
                expires_at = _expiry(args.expires_in_days)
                # The database function locks the source, intersects current grants,
                # and performs insert + audit atomically under its definer owner.
                source = (
                    await session.execute(
                        text("SELECT creditshield.key_admin_credential_environment(:id)"),
                        {"id": args.credential_id},
                    )
                ).scalar_one_or_none()
                if source is None:
                    raise ValueError("service credential was not found")
                _validate_pepper_for_environment(source, pepper)
                prefix, token, verification_hash, token_digest = _token_material(source, pepper)
                row = (
                    (
                        await session.execute(
                            text("""SELECT * FROM creditshield.key_admin_rotate(
                            :credential_id, :key_prefix, :verification_hash,
                            :token_digest, :expires_at
                        )"""),
                            {
                                "credential_id": args.credential_id,
                                "key_prefix": prefix,
                                "verification_hash": verification_hash,
                                "token_digest": token_digest,
                                "expires_at": expires_at,
                            },
                        )
                    )
                    .mappings()
                    .one()
                )
                return {
                    "credential_id": str(row["credential_id"]),
                    "rotated_from_id": str(args.credential_id),
                    "environment": row["environment"],
                    "permissions": sorted(row["permissions"]),
                    "expires_at": row["expires_at"].isoformat() if row["expires_at"] else None,
                    "token": token,
                    "next_step": (
                        "Deploy and verify this token, then run revoke --credential-id "
                        f"{args.credential_id}"
                    ),
                }

            revoked = await session.scalar(
                text("SELECT creditshield.key_admin_revoke(:credential_id)"),
                {"credential_id": args.credential_id},
            )
            if not revoked:
                raise ValueError("service credential was not found")
            return {"credential_id": str(args.credential_id), "revoked": bool(revoked)}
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
