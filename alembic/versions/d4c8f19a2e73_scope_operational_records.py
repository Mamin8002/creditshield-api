"""Bind operational records to the authenticated integration.

Revision ID: d4c8f19a2e73
Revises: b7e9c2a4d610
"""

from alembic import op

revision = "d4c8f19a2e73"
down_revision = "b7e9c2a4d610"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Legacy rows stay unbound and therefore invisible to API/worker roles.
    # Attribution is intentionally not guessed from a shared subject UUID.
    for table in ("audit_events", "outbox_events", "deletion_requests"):
        op.execute(f"ALTER TABLE creditshield.{table} ADD COLUMN integration_id uuid")
        op.create_foreign_key(
            f"fk_{table}_organization_id_integrations",
            table,
            "integrations",
            ["organization_id", "integration_id"],
            ["organization_id", "id"],
            source_schema="creditshield",
            referent_schema="creditshield",
            ondelete="RESTRICT",
        )

    op.create_index(
        "ix_audit_events_org_integration_created",
        "audit_events",
        ["organization_id", "integration_id", "created_at"],
        schema="creditshield",
    )
    op.create_index(
        "ix_outbox_org_integration_status_available",
        "outbox_events",
        ["organization_id", "integration_id", "status", "available_at"],
        schema="creditshield",
    )
    op.create_index(
        "ix_deletion_requests_org_integration_subject",
        "deletion_requests",
        ["organization_id", "integration_id", "subject_id"],
        schema="creditshield",
    )

    # Scope is exact at all three dimensions. In particular, NULL-subject
    # operational rows are visible only to an integration-scoped transaction
    # that is itself not bound to a subject.
    for table in ("audit_events", "outbox_events", "deletion_requests"):
        predicate = (
            "organization_id = creditshield.current_organization_id() "
            "AND integration_id = creditshield.current_integration_id() "
            "AND subject_id IS NOT DISTINCT FROM creditshield.current_subject_id()"
        )
        op.execute(f"DROP POLICY tenant_scope ON creditshield.{table}")
        op.execute(
            f"CREATE POLICY tenant_scope ON creditshield.{table} "
            f"USING ({predicate}) WITH CHECK ({predicate})"
        )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION creditshield.lock_deletion_request(p_request_id uuid)
        RETURNS boolean LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = creditshield, creditshield_private, pg_temp
        AS $$
        DECLARE
            v_organization_id uuid;
            v_integration_id uuid;
            v_subject_id uuid;
        BEGIN
            IF current_setting('role', true) NOT IN ('creditshield_api','creditshield_worker') THEN
                RAISE EXCEPTION 'API or worker database role required' USING ERRCODE = '42501';
            END IF;
            SELECT organization_id, integration_id, subject_id
              INTO v_organization_id, v_integration_id, v_subject_id
            FROM creditshield_private.tenant_scopes
            WHERE backend_pid = pg_backend_pid()
              AND transaction_id = txid_current()
              AND actor_role = current_setting('role', true);
            IF v_organization_id IS NULL OR v_integration_id IS NULL OR v_subject_id IS NULL THEN
                RAISE EXCEPTION 'verified organization, integration and subject scope required'
                    USING ERRCODE = '42501';
            END IF;
            PERFORM 1 FROM creditshield.deletion_requests
            WHERE id = p_request_id
              AND organization_id = v_organization_id
              AND integration_id = v_integration_id
              AND subject_id = v_subject_id
            FOR UPDATE;
            RETURN FOUND;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION creditshield.block_deletion_request(
            p_request_id uuid, p_reason_code text
        ) RETURNS boolean LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = creditshield, creditshield_private, pg_temp
        AS $$
        DECLARE
            v_scope record;
            v_status text;
        BEGIN
            IF current_setting('role', true) NOT IN ('creditshield_api','creditshield_worker') THEN
                RAISE EXCEPTION 'API or worker database role required' USING ERRCODE = '42501';
            END IF;
            IF p_reason_code IS NULL OR length(p_reason_code) = 0 OR length(p_reason_code) > 80 THEN
                RAISE EXCEPTION 'invalid deletion block reason' USING ERRCODE = '22023';
            END IF;
            SELECT organization_id, integration_id, subject_id INTO v_scope
            FROM creditshield_private.tenant_scopes
            WHERE backend_pid = pg_backend_pid()
              AND transaction_id = txid_current()
              AND actor_role = current_setting('role', true);
            IF v_scope.organization_id IS NULL
               OR v_scope.integration_id IS NULL
               OR v_scope.subject_id IS NULL THEN
                RAISE EXCEPTION 'verified organization, integration and subject scope required'
                    USING ERRCODE = '42501';
            END IF;
            UPDATE creditshield.deletion_requests
            SET status = 'BLOCKED', reason_code = p_reason_code
            WHERE id = p_request_id
              AND organization_id = v_scope.organization_id
              AND integration_id = v_scope.integration_id
              AND subject_id = v_scope.subject_id
              AND status = 'PENDING';
            IF FOUND THEN
                RETURN true;
            END IF;
            SELECT status INTO v_status
            FROM creditshield.deletion_requests
            WHERE id = p_request_id
              AND organization_id = v_scope.organization_id
              AND integration_id = v_scope.integration_id
              AND subject_id = v_scope.subject_id;
            RETURN v_status = 'BLOCKED';
        END;
        $$
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION creditshield.lock_deletion_request(uuid)")
    op.execute(
        """
        CREATE FUNCTION creditshield.lock_deletion_request(p_request_id uuid)
        RETURNS boolean LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = creditshield, creditshield_private, pg_temp
        AS $$
        DECLARE
            v_organization_id uuid;
            v_subject_id uuid;
        BEGIN
            IF current_setting('role', true) NOT IN ('creditshield_api','creditshield_worker') THEN
                RAISE EXCEPTION 'API or worker database role required' USING ERRCODE = '42501';
            END IF;
            SELECT organization_id, subject_id INTO v_organization_id, v_subject_id
            FROM creditshield_private.tenant_scopes
            WHERE backend_pid = pg_backend_pid()
              AND transaction_id = txid_current()
              AND actor_role = current_setting('role', true);
            IF v_organization_id IS NULL OR v_subject_id IS NULL THEN
                RAISE EXCEPTION 'verified subject scope required' USING ERRCODE = '42501';
            END IF;
            PERFORM 1 FROM creditshield.deletion_requests
            WHERE id = p_request_id
              AND organization_id = v_organization_id
              AND subject_id = v_subject_id
            FOR UPDATE;
            RETURN FOUND;
        END;
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION creditshield.lock_deletion_request(uuid) FROM PUBLIC")
    op.execute(
        "GRANT EXECUTE ON FUNCTION creditshield.lock_deletion_request(uuid) "
        "TO creditshield_api, creditshield_worker"
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION creditshield.block_deletion_request(
            p_request_id uuid, p_reason_code text
        ) RETURNS boolean LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = creditshield, creditshield_private, pg_temp
        AS $$
        DECLARE
            v_scope record;
            v_status text;
        BEGIN
            IF current_setting('role', true) NOT IN ('creditshield_api','creditshield_worker') THEN
                RAISE EXCEPTION 'API or worker database role required' USING ERRCODE = '42501';
            END IF;
            IF p_reason_code IS NULL OR length(p_reason_code) = 0 OR length(p_reason_code) > 80 THEN
                RAISE EXCEPTION 'invalid deletion block reason' USING ERRCODE = '22023';
            END IF;
            SELECT organization_id, subject_id INTO v_scope
            FROM creditshield_private.tenant_scopes
            WHERE backend_pid = pg_backend_pid()
              AND transaction_id = txid_current()
              AND actor_role = current_setting('role', true);
            IF v_scope.organization_id IS NULL OR v_scope.subject_id IS NULL THEN
                RAISE EXCEPTION 'verified subject scope required' USING ERRCODE = '42501';
            END IF;
            UPDATE creditshield.deletion_requests
            SET status = 'BLOCKED', reason_code = p_reason_code
            WHERE id = p_request_id
              AND organization_id = v_scope.organization_id
              AND subject_id = v_scope.subject_id
              AND status = 'PENDING';
            IF FOUND THEN
                RETURN true;
            END IF;
            SELECT status INTO v_status
            FROM creditshield.deletion_requests
            WHERE id = p_request_id
              AND organization_id = v_scope.organization_id
              AND subject_id = v_scope.subject_id;
            RETURN v_status = 'BLOCKED';
        END;
        $$
        """
    )

    for table in ("audit_events", "outbox_events", "deletion_requests"):
        op.execute(f"DROP POLICY tenant_scope ON creditshield.{table}")
        predicate = (
            "organization_id = creditshield.current_organization_id() "
            "AND (subject_id IS NULL OR subject_id = creditshield.current_subject_id())"
        )
        op.execute(
            f"CREATE POLICY tenant_scope ON creditshield.{table} "
            f"USING ({predicate}) WITH CHECK ({predicate})"
        )

    op.drop_index(
        "ix_deletion_requests_org_integration_subject",
        table_name="deletion_requests",
        schema="creditshield",
    )
    op.drop_index(
        "ix_outbox_org_integration_status_available",
        table_name="outbox_events",
        schema="creditshield",
    )
    op.drop_index(
        "ix_audit_events_org_integration_created",
        table_name="audit_events",
        schema="creditshield",
    )
    for table in ("deletion_requests", "outbox_events", "audit_events"):
        op.drop_constraint(
            f"fk_{table}_organization_id_integrations",
            table,
            schema="creditshield",
            type_="foreignkey",
        )
        op.drop_column(table, "integration_id", schema="creditshield")
