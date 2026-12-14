"""Bind derived records to the exact explanation revision they represent.

Revision ID: a41c9e6d2b70
Revises: 91d4e2a7c6b1
"""

from alembic import op
from sqlalchemy import text

revision = "a41c9e6d2b70"
down_revision = "91d4e2a7c6b1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Fail closed if historical/manual writes already forked a rotation lineage.
    # Never choose a child or rewrite credentials automatically during migration.
    op.execute(
        """
        DO $$
        DECLARE
            duplicate_parent_id uuid;
            duplicate_child_count bigint;
        BEGIN
            SELECT rotated_from_id, count(*)
              INTO duplicate_parent_id, duplicate_child_count
            FROM creditshield.service_api_keys
            WHERE rotated_from_id IS NOT NULL
            GROUP BY rotated_from_id
            HAVING count(*) > 1
            ORDER BY rotated_from_id
            LIMIT 1;

            IF duplicate_parent_id IS NOT NULL THEN
                RAISE EXCEPTION
                    'Cannot create uq_service_api_keys_rotated_from_id: parent % '
                    'has % children; resolve duplicates manually, then retry',
                    duplicate_parent_id, duplicate_child_count
                    USING ERRCODE = '23505';
            END IF;
        END;
        $$
        """
    )
    op.create_index(
        "uq_service_api_keys_rotated_from_id",
        "service_api_keys",
        ["rotated_from_id"],
        unique=True,
        schema="creditshield",
        postgresql_where=text("rotated_from_id IS NOT NULL"),
    )
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE creditshield_migrator IN SCHEMA creditshield "
        "REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC"
    )
    # Older rows may predate the binding guarantees. NOT VALID preserves those
    # rows while PostgreSQL enforces each rule for every new or changed row.
    op.execute(
        "ALTER TABLE creditshield.decision_contexts "
        "ADD CONSTRAINT ck_decision_contexts_revision_context_has_related_decision "
        "CHECK (operation <> 'REVISE_DECISION' OR related_decision_id IS NOT NULL) NOT VALID"
    )
    op.execute(
        "ALTER TABLE creditshield.decision_contexts "
        "ADD CONSTRAINT ck_decision_contexts_subject_binding_required "
        "CHECK (subject_binding_ref_hash IS NOT NULL) NOT VALID"
    )

    # Keep the authentication projection aligned with the adapter contract:
    # effective permissions are the intersection of credential and integration grants.
    op.execute("DROP FUNCTION creditshield.authenticate_service_key(text)")
    op.execute(
        """
        CREATE FUNCTION creditshield.authenticate_service_key(p_token text)
        RETURNS TABLE (
            credential_id uuid, organization_id uuid, integration_id uuid,
            verification_hash bytea, environment text, permissions jsonb,
            expires_at timestamptz, revoked_at timestamptz,
            integration_permissions jsonb, integration_status text,
            integration_environment text
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = creditshield, pg_temp
        AS $$
            SELECT key.id, key.organization_id, key.integration_id,
                   key.verification_hash, key.environment, key.permissions,
                   key.expires_at, key.revoked_at, integration.permissions,
                   integration.status, integration.environment
            FROM creditshield.service_api_keys AS key
            JOIN creditshield.integrations AS integration
              ON integration.organization_id = key.organization_id
             AND integration.id = key.integration_id
            JOIN creditshield.organizations AS organization
              ON organization.id = key.organization_id
            WHERE key.key_prefix = substring(p_token from '^(cs_(test|production)_[0-9a-f]{12})_')
              AND key.token_digest = sha256(convert_to(p_token, 'UTF8'))
              AND key.revoked_at IS NULL
              AND (key.expires_at IS NULL OR key.expires_at > now())
              AND integration.status = 'ACTIVE'
              AND integration.environment = key.environment
              AND organization.status = 'ACTIVE'
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION creditshield.authenticate_service_key(text) FROM PUBLIC")
    op.execute(
        "GRANT EXECUTE ON FUNCTION creditshield.authenticate_service_key(text) TO creditshield_api"
    )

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
        """
        CREATE OR REPLACE FUNCTION creditshield.touch_service_key(p_token text)
        RETURNS void LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = creditshield, pg_temp
        AS $$
        DECLARE v_prefix text;
        BEGIN
            v_prefix := substring(p_token from '^(cs_(test|production)_[0-9a-f]{12})_');
            UPDATE creditshield.service_api_keys AS key
            SET last_used_at = now()
            FROM creditshield.integrations AS integration,
                 creditshield.organizations AS organization
            WHERE key.key_prefix = v_prefix
              AND key.token_digest = sha256(convert_to(p_token, 'UTF8'))
              AND key.revoked_at IS NULL
              AND (key.expires_at IS NULL OR key.expires_at > now())
              AND integration.organization_id = key.organization_id
              AND integration.id = key.integration_id
              AND integration.status = 'ACTIVE'
              AND integration.environment = key.environment
              AND organization.id = key.organization_id
              AND organization.status = 'ACTIVE';
        END;
        $$
        """
    )

    op.create_unique_constraint(
        "uq_explanations_org_id_decision_subject_revision",
        "explanations",
        ["organization_id", "id", "decision_id", "subject_id", "revision_id"],
        schema="creditshield",
    )

    op.execute("ALTER TABLE creditshield.delivery_tokens ADD COLUMN decision_id uuid")
    op.execute(
        "UPDATE creditshield.delivery_tokens AS token "
        "SET decision_id = explanation.decision_id "
        "FROM creditshield.explanations AS explanation "
        "WHERE explanation.organization_id = token.organization_id "
        "AND explanation.id = token.explanation_id "
        "AND explanation.subject_id = token.subject_id"
    )
    op.execute("ALTER TABLE creditshield.delivery_tokens ALTER COLUMN decision_id SET NOT NULL")
    op.drop_constraint(
        "fk_delivery_tokens_organization_id_decision_revisions",
        "delivery_tokens",
        schema="creditshield",
        type_="foreignkey",
    )
    op.execute(
        "ALTER TABLE creditshield.delivery_tokens "
        "ADD CONSTRAINT fk_delivery_tokens_organization_id_decision_revisions "
        "FOREIGN KEY (organization_id, revision_id, decision_id, subject_id) "
        "REFERENCES creditshield.decision_revisions "
        "(organization_id, id, decision_id, subject_id) "
        "ON DELETE RESTRICT NOT VALID"
    )

    op.execute(
        "ALTER TABLE creditshield.scenarios "
        "ADD CONSTRAINT fk_scenarios_explanation_revision_match "
        "FOREIGN KEY (organization_id, explanation_id, decision_id, subject_id, base_revision_id) "
        "REFERENCES creditshield.explanations "
        "(organization_id, id, decision_id, subject_id, revision_id) "
        "ON DELETE RESTRICT NOT VALID"
    )
    op.execute(
        "ALTER TABLE creditshield.conversations "
        "ADD CONSTRAINT fk_conversations_explanation_revision_match "
        "FOREIGN KEY (organization_id, explanation_id, decision_id, subject_id, revision_id) "
        "REFERENCES creditshield.explanations "
        "(organization_id, id, decision_id, subject_id, revision_id) "
        "ON DELETE RESTRICT NOT VALID"
    )
    op.execute(
        "ALTER TABLE creditshield.delivery_tokens "
        "ADD CONSTRAINT fk_delivery_tokens_explanation_revision_match "
        "FOREIGN KEY (organization_id, explanation_id, decision_id, subject_id, revision_id) "
        "REFERENCES creditshield.explanations "
        "(organization_id, id, decision_id, subject_id, revision_id) "
        "ON DELETE RESTRICT NOT VALID"
    )


def downgrade() -> None:
    op.drop_index(
        "uq_service_api_keys_rotated_from_id",
        table_name="service_api_keys",
        schema="creditshield",
    )
    op.drop_constraint(
        "fk_delivery_tokens_explanation_revision_match",
        "delivery_tokens",
        schema="creditshield",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_conversations_explanation_revision_match",
        "conversations",
        schema="creditshield",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_scenarios_explanation_revision_match",
        "scenarios",
        schema="creditshield",
        type_="foreignkey",
    )
    op.drop_constraint(
        "fk_delivery_tokens_organization_id_decision_revisions",
        "delivery_tokens",
        schema="creditshield",
        type_="foreignkey",
    )
    op.drop_column("delivery_tokens", "decision_id", schema="creditshield")
    op.create_foreign_key(
        "fk_delivery_tokens_organization_id_decision_revisions",
        "delivery_tokens",
        "decision_revisions",
        ["organization_id", "revision_id", "subject_id"],
        ["organization_id", "id", "subject_id"],
        source_schema="creditshield",
        referent_schema="creditshield",
        ondelete="RESTRICT",
    )
    op.drop_constraint(
        "uq_explanations_org_id_decision_subject_revision",
        "explanations",
        schema="creditshield",
        type_="unique",
    )
    op.execute("DROP FUNCTION creditshield.authenticate_service_key(text)")
    op.execute(
        """
        CREATE FUNCTION creditshield.authenticate_service_key(p_token text)
        RETURNS TABLE (
            credential_id uuid, organization_id uuid, integration_id uuid,
            verification_hash bytea, environment text, permissions jsonb,
            expires_at timestamptz, revoked_at timestamptz,
            integration_status text, integration_environment text
        )
        LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = creditshield, pg_temp
        AS $$
            SELECT key.id, key.organization_id, key.integration_id,
                   key.verification_hash, key.environment, key.permissions,
                   key.expires_at, key.revoked_at, integration.status,
                   integration.environment
            FROM creditshield.service_api_keys AS key
            JOIN creditshield.integrations AS integration
              ON integration.organization_id = key.organization_id
             AND integration.id = key.integration_id
            WHERE key.key_prefix = substring(p_token from '^(cs_(test|production)_[0-9a-f]{12})_')
              AND key.token_digest = sha256(convert_to(p_token, 'UTF8'))
              AND key.revoked_at IS NULL
              AND (key.expires_at IS NULL OR key.expires_at > now())
              AND integration.status = 'ACTIVE'
              AND integration.environment = key.environment
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION creditshield.authenticate_service_key(text) FROM PUBLIC")
    op.execute(
        "GRANT EXECUTE ON FUNCTION creditshield.authenticate_service_key(text) TO creditshield_api"
    )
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
            WHERE key.key_prefix = v_prefix
              AND key.token_digest = sha256(convert_to(p_token, 'UTF8'))
              AND key.revoked_at IS NULL
              AND (key.expires_at IS NULL OR key.expires_at > now())
              AND integration.status = 'ACTIVE'
              AND integration.environment = key.environment;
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
        """
        CREATE OR REPLACE FUNCTION creditshield.touch_service_key(p_token text)
        RETURNS void LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = creditshield, pg_temp
        AS $$
        DECLARE v_prefix text;
        BEGIN
            v_prefix := substring(p_token from '^(cs_(test|production)_[0-9a-f]{12})_');
            UPDATE creditshield.service_api_keys AS key
            SET last_used_at = now()
            FROM creditshield.integrations AS integration
            WHERE key.key_prefix = v_prefix
              AND key.token_digest = sha256(convert_to(p_token, 'UTF8'))
              AND key.revoked_at IS NULL
              AND (key.expires_at IS NULL OR key.expires_at > now())
              AND integration.organization_id = key.organization_id
              AND integration.id = key.integration_id
              AND integration.status = 'ACTIVE'
              AND integration.environment = key.environment;
        END;
        $$
        """
    )
    op.execute(
        "ALTER TABLE creditshield.decision_contexts "
        "DROP CONSTRAINT ck_decision_contexts_subject_binding_required"
    )
    op.execute(
        "ALTER TABLE creditshield.decision_contexts "
        "DROP CONSTRAINT ck_decision_contexts_revision_context_has_related_decision"
    )
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE creditshield_migrator IN SCHEMA creditshield "
        "GRANT EXECUTE ON FUNCTIONS TO PUBLIC"
    )
