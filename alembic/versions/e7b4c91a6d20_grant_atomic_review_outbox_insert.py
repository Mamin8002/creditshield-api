"""Allow the API to append its tenant-scoped review-created outbox event.

Revision ID: e7b4c91a6d20
Revises: d6f2a9c7e410
Create Date: 2026-12-15
"""

from __future__ import annotations

from alembic import op

revision = "e7b4c91a6d20"
down_revision = "d6f2a9c7e410"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # RLS continues to constrain API inserts to the authenticated tenant scope
    # and event_type='review.created'. SELECT remains column-limited to id only.
    op.execute("GRANT INSERT ON creditshield.outbox_events TO creditshield_api")


def downgrade() -> None:
    op.execute("REVOKE INSERT ON creditshield.outbox_events FROM creditshield_api")
