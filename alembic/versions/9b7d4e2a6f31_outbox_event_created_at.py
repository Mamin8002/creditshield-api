"""Expose the persisted event timestamp through the fenced outbox claim.

Revision ID: 9b7d4e2a6f31
Revises: a2c7e9f1b640
Create Date: 2026-12-15
"""

from __future__ import annotations

from alembic import op

revision = "9b7d4e2a6f31"
down_revision = "a2c7e9f1b640"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION creditshield.get_claimed_outbox_event_created_at(
            p_event_id uuid, p_worker_id text, p_fencing_token bigint
        ) RETURNS timestamptz
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = creditshield, pg_temp
        AS $$
        DECLARE
            v_created_at timestamptz;
        BEGIN
            IF current_setting('role', true) IS DISTINCT FROM 'creditshield_worker' THEN
                RAISE EXCEPTION 'worker database role required' USING ERRCODE = '42501';
            END IF;
            IF p_event_id IS NULL OR p_worker_id IS NULL
               OR length(p_worker_id) = 0 OR length(p_worker_id) > 120
               OR p_fencing_token IS NULL OR p_fencing_token < 1 THEN
                RAISE EXCEPTION 'invalid claimed outbox identity' USING ERRCODE = '22023';
            END IF;

            SELECT event.created_at INTO v_created_at
            FROM creditshield.outbox_events AS event
            WHERE event.event_id = p_event_id
              AND event.status = 'RUNNING'
              AND event.locked_by = p_worker_id
              AND event.fencing_token = p_fencing_token
              AND event.locked_until > clock_timestamp();
            IF NOT FOUND THEN
                RAISE EXCEPTION 'outbox event lease is unavailable' USING ERRCODE = '40001';
            END IF;
            RETURN v_created_at;
        END;
        $$
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION "
        "creditshield.get_claimed_outbox_event_created_at(uuid,text,bigint) "
        "FROM PUBLIC, creditshield_api, creditshield_key_admin"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION "
        "creditshield.get_claimed_outbox_event_created_at(uuid,text,bigint) "
        "TO creditshield_worker"
    )


def downgrade() -> None:
    op.execute(
        "REVOKE ALL ON FUNCTION "
        "creditshield.get_claimed_outbox_event_created_at(uuid,text,bigint) "
        "FROM PUBLIC, creditshield_api, creditshield_worker, creditshield_key_admin"
    )
    op.execute("DROP FUNCTION creditshield.get_claimed_outbox_event_created_at(uuid,text,bigint)")
