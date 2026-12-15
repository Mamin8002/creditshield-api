"""Make legacy API subject binding one-way and credential-bound.

Revision ID: d6f2a9c7e410
Revises: 91c6e4b7a2d0
"""

from alembic import op

revision = "d6f2a9c7e410"
down_revision = "91c6e4b7a2d0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Preserve the compatibility entry point used to create an initially
    # unbound transaction scope and, when needed, bind its subject exactly once.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION creditshield.set_api_tenant_scope(
            p_token text, p_subject_ref_hash bytea, p_create_subject boolean DEFAULT false
        ) RETURNS void LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = creditshield, creditshield_private, pg_temp
        AS $$
        DECLARE
            v_prefix text;
            v_organization_id uuid;
            v_integration_id uuid;
            v_credential_id uuid;
            v_subject_id uuid;
            v_subject_status text;
            v_existing creditshield_private.tenant_scopes%ROWTYPE;
            v_scope_exists boolean;
        BEGIN
            IF current_setting('role', true) IS DISTINCT FROM 'creditshield_api' THEN
                RAISE EXCEPTION 'service credential or client subject is unavailable'
                    USING ERRCODE = '42501';
            END IF;
            IF p_create_subject IS NULL THEN
                RAISE EXCEPTION 'subject creation flag is required'
                    USING ERRCODE = '22023';
            END IF;

            v_prefix := substring(p_token from '^(cs_(test|production)_[0-9a-f]{12})_');
            IF v_prefix IS NULL THEN
                RAISE EXCEPTION 'service credential or client subject is unavailable'
                    USING ERRCODE = '42501';
            END IF;

            -- Hold the credential and tenant rows until transaction end so
            -- revocation, suspension and integration disable serialize with scope creation.
            SELECT key_record.organization_id, key_record.integration_id, key_record.id
              INTO v_organization_id, v_integration_id, v_credential_id
              FROM creditshield.service_api_keys AS key_record
              JOIN creditshield.organizations AS organization
                ON organization.id = key_record.organization_id
              JOIN creditshield.integrations AS integration
                ON integration.organization_id = key_record.organization_id
               AND integration.id = key_record.integration_id
             WHERE key_record.key_prefix = v_prefix
               AND key_record.token_digest = sha256(convert_to(p_token, 'UTF8'))
               AND key_record.environment = substring(v_prefix from '^cs_(test|production)_')
               AND key_record.revoked_at IS NULL
               AND (key_record.expires_at IS NULL
                    OR key_record.expires_at > clock_timestamp())
               AND organization.status = 'ACTIVE'
               AND integration.status = 'ACTIVE'
               AND integration.environment = key_record.environment
             FOR SHARE OF key_record, organization, integration;

            IF v_credential_id IS NULL THEN
                RAISE EXCEPTION 'service credential or client subject is unavailable'
                    USING ERRCODE = '42501';
            END IF;

            DELETE FROM creditshield_private.tenant_scopes
             WHERE backend_pid = pg_backend_pid()
               AND transaction_id <> txid_current();

            -- A transaction may establish an unbound integration scope and
            -- narrow it to one subject, but it may never change credentials,
            -- integration or an already-bound subject.
            SELECT * INTO v_existing
              FROM creditshield_private.tenant_scopes
             WHERE backend_pid = pg_backend_pid()
               AND transaction_id = txid_current()
             FOR UPDATE;
            v_scope_exists := FOUND;

            IF v_scope_exists AND (
                v_existing.actor_role IS DISTINCT FROM 'creditshield_api'
                OR v_existing.organization_id IS DISTINCT FROM v_organization_id
                OR v_existing.integration_id IS DISTINCT FROM v_integration_id
                OR v_existing.credential_id IS DISTINCT FROM v_credential_id
            ) THEN
                RAISE EXCEPTION 'service credential or client subject is unavailable'
                    USING ERRCODE = '42501';
            END IF;

            IF p_subject_ref_hash IS NOT NULL THEN
                IF octet_length(p_subject_ref_hash) <> 32 THEN
                    RAISE EXCEPTION 'subject reference hash must be 32 bytes'
                        USING ERRCODE = '22023';
                END IF;
                IF p_create_subject THEN
                    INSERT INTO creditshield.subjects (
                        organization_id, id, external_ref_hash, status
                    ) VALUES (
                        v_organization_id, gen_random_uuid(), p_subject_ref_hash, 'ACTIVE'
                    ) ON CONFLICT (organization_id, external_ref_hash) DO NOTHING;
                END IF;
                SELECT id, status INTO v_subject_id, v_subject_status
                  FROM creditshield.subjects
                 WHERE organization_id = v_organization_id
                   AND external_ref_hash = p_subject_ref_hash
                 FOR SHARE;
                IF NOT FOUND OR v_subject_status IS DISTINCT FROM 'ACTIVE' THEN
                    RAISE EXCEPTION 'service credential or client subject is unavailable'
                        USING ERRCODE = '42501';
                END IF;
            ELSIF p_create_subject THEN
                RAISE EXCEPTION 'subject hash is required to create a client'
                    USING ERRCODE = '22023';
            END IF;

            IF v_scope_exists THEN
                IF v_existing.subject_id IS NOT NULL
                   AND v_existing.subject_id IS DISTINCT FROM v_subject_id THEN
                    RAISE EXCEPTION 'service credential or client subject is unavailable'
                        USING ERRCODE = '42501';
                END IF;
                IF v_existing.subject_id IS NULL AND v_subject_id IS NOT NULL THEN
                    UPDATE creditshield_private.tenant_scopes
                       SET subject_id = v_subject_id, created_at = clock_timestamp()
                     WHERE backend_pid = pg_backend_pid()
                       AND transaction_id = txid_current();
                END IF;
            ELSE
                INSERT INTO creditshield_private.tenant_scopes (
                    backend_pid, transaction_id, actor_role, organization_id,
                    integration_id, subject_id, credential_id
                ) VALUES (
                    pg_backend_pid(), txid_current(), 'creditshield_api',
                    v_organization_id, v_integration_id, v_subject_id, v_credential_id
                );
            END IF;
        END;
        $$
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION creditshield.set_api_tenant_scope(text,bytea,boolean) "
        "FROM PUBLIC, creditshield_worker, creditshield_key_admin, "
        "creditshield_api_login, creditshield_worker_login, "
        "creditshield_migrator_login, creditshield_key_admin_login"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION creditshield.set_api_tenant_scope(text,bytea,boolean) "
        "TO creditshield_api"
    )


def downgrade() -> None:
    # Restore the exact pre-revision implementation from a41c9e6d2b70.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION creditshield.set_api_tenant_scope(
            p_token text, p_subject_ref_hash bytea, p_create_subject boolean DEFAULT false
        ) RETURNS void LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = creditshield, creditshield_private, pg_temp
        AS $$
        DECLARE
            v_prefix text; v_organization_id uuid; v_integration_id uuid;
            v_credential_id uuid; v_subject_id uuid; v_subject_status text;
        BEGIN
            IF current_setting('role', true) <> 'creditshield_api' THEN
                RAISE EXCEPTION 'API database role required' USING ERRCODE = '42501';
            END IF;
            v_prefix := substring(p_token from '^(cs_(test|production)_[0-9a-f]{12})_');
            IF v_prefix IS NULL THEN
                RAISE EXCEPTION 'invalid service credential' USING ERRCODE = '42501';
            END IF;
            SELECT key.organization_id, key.integration_id, key.id
              INTO v_organization_id, v_integration_id, v_credential_id
            FROM creditshield.service_api_keys AS key
            JOIN creditshield.integrations AS integration
              ON integration.organization_id = key.organization_id
             AND integration.id = key.integration_id
            JOIN creditshield.organizations AS organization
              ON organization.id = key.organization_id
            WHERE key.key_prefix = v_prefix
              AND key.token_digest = sha256(convert_to(p_token, 'UTF8'))
              AND key.revoked_at IS NULL
              AND (key.expires_at IS NULL OR key.expires_at > now())
              AND integration.status = 'ACTIVE'
              AND integration.environment = key.environment
              AND organization.status = 'ACTIVE';
            IF NOT FOUND THEN
                RAISE EXCEPTION 'invalid service credential' USING ERRCODE = '42501';
            END IF;
            IF p_subject_ref_hash IS NOT NULL THEN
                IF octet_length(p_subject_ref_hash) <> 32 THEN
                    RAISE EXCEPTION 'subject reference hash must be 32 bytes'
                        USING ERRCODE = '22023';
                END IF;
                IF p_create_subject THEN
                    INSERT INTO creditshield.subjects (
                        organization_id, id, external_ref_hash, status
                    )
                    VALUES (v_organization_id, gen_random_uuid(), p_subject_ref_hash, 'ACTIVE')
                    ON CONFLICT (organization_id, external_ref_hash) DO NOTHING;
                END IF;
                SELECT id, status INTO v_subject_id, v_subject_status
                FROM creditshield.subjects
                WHERE organization_id = v_organization_id
                  AND external_ref_hash = p_subject_ref_hash;
                IF NOT FOUND OR v_subject_status <> 'ACTIVE' THEN
                    RAISE EXCEPTION 'client subject is unavailable' USING ERRCODE = '42501';
                END IF;
            ELSIF p_create_subject THEN
                RAISE EXCEPTION 'subject hash is required to create a client'
                    USING ERRCODE = '22023';
            END IF;
            DELETE FROM creditshield_private.tenant_scopes
            WHERE backend_pid = pg_backend_pid() AND transaction_id <> txid_current();
            INSERT INTO creditshield_private.tenant_scopes (
                backend_pid, transaction_id, actor_role, organization_id,
                integration_id, subject_id, credential_id
            ) VALUES (
                pg_backend_pid(), txid_current(), 'creditshield_api',
                v_organization_id, v_integration_id, v_subject_id, v_credential_id
            ) ON CONFLICT (backend_pid, transaction_id) DO UPDATE SET
                actor_role = EXCLUDED.actor_role, organization_id = EXCLUDED.organization_id,
                integration_id = EXCLUDED.integration_id, subject_id = EXCLUDED.subject_id,
                credential_id = EXCLUDED.credential_id, created_at = now();
        END;
        $$
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION creditshield.set_api_tenant_scope(text,bytea,boolean) "
        "FROM PUBLIC, creditshield_worker, creditshield_key_admin, "
        "creditshield_api_login, creditshield_worker_login, "
        "creditshield_migrator_login, creditshield_key_admin_login"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION creditshield.set_api_tenant_scope(text,bytea,boolean) "
        "TO creditshield_api"
    )
