from __future__ import annotations

import argparse
import getpass
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select

from portal.database import create_database_engine, create_session_factory, initialize_local_schema
from portal.models import Organization, OrganizationMembership, PortalUser
from portal.security import hash_password


def main() -> int:
    parser = argparse.ArgumentParser(description="Create a CreditShield organization and first owner account.")
    parser.add_argument("--organization", required=True, help="Organization display name")
    parser.add_argument("--slug", required=True, help="Unique organization slug (a-z, 0-9 and hyphens)")
    parser.add_argument("--time-zone", default="UTC", help="IANA timezone, e.g. Europe/Vienna")
    parser.add_argument("--email", required=True, help="Initial owner email")
    parser.add_argument("--name", required=True, help="Initial owner full name")
    args = parser.parse_args()

    slug = args.slug.strip().lower()
    email = args.email.strip().casefold()
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,78}[a-z0-9])?", slug):
        parser.error("--slug must contain lowercase latin letters, digits and interior hyphens")
    if "@" not in email or len(email) > 320:
        parser.error("--email must be a valid email address")
    if not args.organization.strip() or not args.name.strip():
        parser.error("--organization and --name cannot be empty")
    try:
        ZoneInfo(args.time_zone)
    except ZoneInfoNotFoundError:
        parser.error("--time-zone must be a valid IANA timezone")

    password = getpass.getpass("Initial owner password (12+ characters): ")
    confirmation = getpass.getpass("Repeat password: ")
    if len(password) < 12:
        parser.error("Password must contain at least 12 characters")
    if password != confirmation:
        parser.error("Passwords do not match")

    engine = create_database_engine()
    try:
        initialize_local_schema(engine)
        factory = create_session_factory(engine)
        with factory() as db:
            if db.scalar(select(Organization).where(Organization.slug == slug)) is not None:
                parser.error("Organization slug already exists")
            if db.scalar(select(PortalUser).where(PortalUser.email == email)) is not None:
                parser.error("User email already exists")
            organization = Organization(
                slug=slug, display_name=args.organization.strip(), time_zone=args.time_zone,
            )
            user = PortalUser(
                email=email, full_name=args.name.strip(), password_hash=hash_password(password),
            )
            db.add_all([organization, user])
            db.flush()
            db.add(OrganizationMembership(
                organization_id=organization.id, user_id=user.id, role="owner",
            ))
            db.commit()
            print(f"Organization ID: {organization.id}")
            print("Add this value to the backend environment as CREDITSHIELD_DEFAULT_ORGANIZATION_ID.")
            print(f"Owner account: {email}")
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
