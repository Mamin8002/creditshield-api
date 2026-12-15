"""Bind API tenant scope through immutable decision contexts and store disclosure policies.

Revision ID: 7c2e9a1d5b40
Revises: f21a7c9d4e60
"""

from alembic import op

revision = "7c2e9a1d5b40"
down_revision = "f21a7c9d4e60"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION creditshield.set_api_tenant_scope_from_context(
            service_token text, context_id uuid
        ) RETURNS void LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = creditshield, creditshield_private, pg_temp
        AS $$
        DECLARE
            v_prefix text;
            v_organization_id uuid;
            v_integration_id uuid;
            v_subject_id uuid;
            v_credential_id uuid;
        BEGIN
            IF current_setting('role', true) <> 'creditshield_api' THEN
                RAISE EXCEPTION 'API database role required' USING ERRCODE = '42501';
            END IF;

            v_prefix := substring(
                service_token from '^(cs_(test|production)_[0-9a-f]{12})_'
            );
            IF v_prefix IS NOT NULL THEN
                SELECT key_record.organization_id, key_record.integration_id,
                       context_record.subject_id, key_record.id
                  INTO v_organization_id, v_integration_id, v_subject_id, v_credential_id
                  FROM creditshield.service_api_keys AS key_record
                  JOIN creditshield.organizations AS organization
                    ON organization.id = key_record.organization_id
                  JOIN creditshield.integrations AS integration
                    ON integration.organization_id = key_record.organization_id
                   AND integration.id = key_record.integration_id
                  JOIN creditshield.decision_contexts AS context_record
                    ON context_record.organization_id = key_record.organization_id
                   AND context_record.integration_id = key_record.integration_id
                   AND context_record.id = context_id
                  JOIN creditshield.subjects AS subject
                    ON subject.organization_id = context_record.organization_id
                   AND subject.id = context_record.subject_id
                 WHERE key_record.key_prefix = v_prefix
                   AND key_record.token_digest = sha256(convert_to(service_token, 'UTF8'))
                   AND key_record.environment = substring(
                       v_prefix from '^cs_(test|production)_'
                   )
                   AND key_record.revoked_at IS NULL
                   AND (key_record.expires_at IS NULL OR key_record.expires_at > clock_timestamp())
                   AND organization.status = 'ACTIVE'
                   AND integration.status = 'ACTIVE'
                   AND integration.environment = key_record.environment
                   AND subject.status = 'ACTIVE'
                 FOR SHARE OF key_record, organization, integration, subject;
            END IF;

            -- Credential and context failures deliberately share one SQLSTATE and
            -- message so callers cannot distinguish a foreign ID from an unknown one.
            IF v_credential_id IS NULL OR v_subject_id IS NULL THEN
                RAISE EXCEPTION 'service credential or decision context is unavailable'
                    USING ERRCODE = '42501';
            END IF;

            DELETE FROM creditshield_private.tenant_scopes
             WHERE backend_pid = pg_backend_pid()
               AND transaction_id <> txid_current();
            INSERT INTO creditshield_private.tenant_scopes (
                backend_pid, transaction_id, actor_role, organization_id,
                integration_id, subject_id, credential_id
            ) VALUES (
                pg_backend_pid(), txid_current(), 'creditshield_api',
                v_organization_id, v_integration_id, v_subject_id, v_credential_id
            )
            ON CONFLICT (backend_pid, transaction_id) DO UPDATE SET
                actor_role = EXCLUDED.actor_role,
                organization_id = EXCLUDED.organization_id,
                integration_id = EXCLUDED.integration_id,
                subject_id = EXCLUDED.subject_id,
                credential_id = EXCLUDED.credential_id,
                created_at = clock_timestamp();
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION creditshield_private.valid_disclosure_policy_json(
            p_policy jsonb, p_version text
        ) RETURNS boolean LANGUAGE plpgsql IMMUTABLE STRICT
        SET search_path = pg_catalog, pg_temp
        AS $$
        DECLARE
            v_field text;
            v_maxima jsonb;
            v_key_count integer;
        BEGIN
            IF jsonb_typeof(p_policy) <> 'object' THEN
                RETURN false;
            END IF;
            SELECT count(*) INTO v_key_count FROM jsonb_object_keys(p_policy);
            IF v_key_count <> 14
               OR length(btrim(p_version)) = 0
               OR NOT (p_policy ?& ARRAY[
                    'version', 'allowed_permission_ids', 'allowed_source_ids',
                    'allowed_fact_fields', 'allowed_reason_codes', 'allowed_risk_codes',
                    'allowed_model_versions', 'allowed_profile_versions',
                    'allowed_catalog_versions', 'allowed_recommendation_codes',
                    'max_raw_ratio_by_field', 'allow_official_reasons',
                    'allow_model_factors', 'editable_scenario_fields'
               ])
               OR p_policy ->> 'version' IS DISTINCT FROM p_version THEN
                RETURN false;
            END IF;

            FOREACH v_field IN ARRAY ARRAY[
                'allowed_permission_ids', 'allowed_source_ids', 'allowed_fact_fields',
                'allowed_reason_codes', 'allowed_risk_codes', 'allowed_model_versions',
                'allowed_profile_versions', 'allowed_catalog_versions',
                'allowed_recommendation_codes', 'editable_scenario_fields'
            ] LOOP
                IF jsonb_typeof(p_policy -> v_field) <> 'array' THEN
                    RETURN false;
                END IF;
                IF EXISTS (
                    SELECT 1 FROM jsonb_array_elements(p_policy -> v_field) AS item(value)
                     WHERE jsonb_typeof(item.value) <> 'string'
                        OR length(btrim(item.value #>> '{}')) = 0
                ) THEN
                    RETURN false;
                END IF;
                IF EXISTS (
                    SELECT item.value
                      FROM jsonb_array_elements_text(p_policy -> v_field) AS item(value)
                     GROUP BY item.value HAVING count(*) > 1
                ) THEN
                    RETURN false;
                END IF;
            END LOOP;

            IF jsonb_typeof(p_policy -> 'allow_official_reasons') <> 'boolean'
               OR jsonb_typeof(p_policy -> 'allow_model_factors') <> 'boolean' THEN
                RETURN false;
            END IF;

            v_maxima := p_policy -> 'max_raw_ratio_by_field';
            IF jsonb_typeof(v_maxima) <> 'object' THEN
                RETURN false;
            END IF;
            IF EXISTS (
                SELECT 1 FROM jsonb_each(v_maxima) AS item(key, value)
                 WHERE length(btrim(item.key)) = 0
                    OR jsonb_typeof(item.value) <> 'string'
                    OR (item.value #>> '{}') !~ '^[0-9]+(\\.[0-9]+)?$'
                    OR (item.value #>> '{}')::numeric <= 1
            ) THEN
                RETURN false;
            END IF;
            RETURN true;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TABLE creditshield.disclosure_policies (
            organization_id uuid NOT NULL,
            integration_id uuid NOT NULL,
            version varchar(96) NOT NULL,
            policy_json jsonb NOT NULL,
            policy_sha256 varchar(64) NOT NULL,
            status varchar(16) NOT NULL DEFAULT 'DRAFT',
            effective_at timestamptz NOT NULL,
            expires_at timestamptz,
            actor_type varchar(16) NOT NULL,
            actor_id varchar(160) NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_disclosure_policies PRIMARY KEY
                (organization_id, integration_id, version),
            CONSTRAINT fk_disclosure_policies_integration FOREIGN KEY
                (organization_id, integration_id)
                REFERENCES creditshield.integrations (organization_id, id)
                ON DELETE RESTRICT,
            CONSTRAINT ck_disclosure_policies_policy_json CHECK
                (creditshield_private.valid_disclosure_policy_json(policy_json, version)),
            CONSTRAINT ck_disclosure_policies_sha256 CHECK
                (policy_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_disclosure_policies_status CHECK
                (status IN ('DRAFT','ACTIVE','REVOKED')),
            CONSTRAINT ck_disclosure_policies_expiry CHECK
                (expires_at IS NULL OR expires_at > effective_at),
            CONSTRAINT ck_disclosure_policies_actor_type CHECK
                (actor_type IN ('ADMIN','SYSTEM')),
            CONSTRAINT ck_disclosure_policies_actor_id CHECK
                (length(btrim(actor_id)) > 0)
        )
        """
    )
    op.execute(
        "CREATE UNIQUE INDEX uq_disclosure_policies_one_active "
        "ON creditshield.disclosure_policies (organization_id, integration_id) "
        "WHERE status = 'ACTIVE'"
    )
    op.execute(
        "CREATE INDEX ix_disclosure_policies_current_lookup "
        "ON creditshield.disclosure_policies "
        "(organization_id, integration_id, effective_at) WHERE status = 'ACTIVE'"
    )

    op.execute(
        """
        CREATE FUNCTION creditshield.guard_disclosure_policy_mutation()
        RETURNS trigger LANGUAGE plpgsql
        SET search_path = creditshield, pg_temp
        AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'disclosure policy versions cannot be deleted'
                    USING ERRCODE = '55000';
            END IF;
            IF ROW(
                NEW.organization_id, NEW.integration_id, NEW.version,
                NEW.policy_json, NEW.policy_sha256, NEW.actor_type, NEW.actor_id,
                NEW.created_at
            ) IS DISTINCT FROM ROW(
                OLD.organization_id, OLD.integration_id, OLD.version,
                OLD.policy_json, OLD.policy_sha256, OLD.actor_type, OLD.actor_id,
                OLD.created_at
            ) THEN
                RAISE EXCEPTION 'disclosure policy content and audit identity are immutable'
                    USING ERRCODE = '55000';
            END IF;
            IF OLD.status = 'REVOKED' AND NEW.status <> 'REVOKED' THEN
                RAISE EXCEPTION 'revoked disclosure policy cannot be reactivated'
                    USING ERRCODE = '55000';
            END IF;
            IF OLD.status = 'ACTIVE' AND
               (NEW.status = 'DRAFT'
                OR NEW.effective_at IS DISTINCT FROM OLD.effective_at
                OR NEW.expires_at IS DISTINCT FROM OLD.expires_at) THEN
                RAISE EXCEPTION 'active disclosure policy validity is immutable'
                    USING ERRCODE = '55000';
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION creditshield.verify_disclosure_policy_hash()
        RETURNS trigger LANGUAGE plpgsql
        SET search_path = creditshield, pg_temp
        AS $$
        DECLARE v_expected text;
        BEGIN
            v_expected := encode(sha256(convert_to(NEW.policy_json::text, 'UTF8')), 'hex');
            IF NEW.policy_sha256 <> v_expected THEN
                RAISE EXCEPTION 'disclosure policy SHA-256 does not match policy JSON'
                    USING ERRCODE = '22000';
            END IF;
            RETURN NEW;
        END;
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER guard_disclosure_policy_mutation "
        "BEFORE UPDATE OR DELETE ON creditshield.disclosure_policies "
        "FOR EACH ROW EXECUTE FUNCTION creditshield.guard_disclosure_policy_mutation()"
    )
    op.execute(
        "CREATE TRIGGER verify_disclosure_policy_hash "
        "BEFORE INSERT ON creditshield.disclosure_policies "
        "FOR EACH ROW EXECUTE FUNCTION creditshield.verify_disclosure_policy_hash()"
    )

    op.execute("ALTER TABLE creditshield.disclosure_policies ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE creditshield.disclosure_policies FORCE ROW LEVEL SECURITY")
    op.execute(
        """
        CREATE POLICY tenant_scope ON creditshield.disclosure_policies
        USING (
            organization_id = creditshield.current_organization_id()
            AND integration_id = creditshield.current_integration_id()
        )
        WITH CHECK (
            organization_id = creditshield.current_organization_id()
            AND integration_id = creditshield.current_integration_id()
        )
        """
    )

    # The function is invoker-security and VOLATILE: each call evaluates the
    # current clock and current tenant scope, and no policy result is cached.
    op.execute(
        """
        CREATE FUNCTION creditshield.current_disclosure_policy()
        RETURNS SETOF creditshield.disclosure_policies
        LANGUAGE sql VOLATILE SECURITY INVOKER
        SET search_path = creditshield, pg_temp
        AS $$
            SELECT policy.*
              FROM creditshield.disclosure_policies AS policy
             WHERE policy.organization_id = creditshield.current_organization_id()
               AND policy.integration_id = creditshield.current_integration_id()
               AND policy.status = 'ACTIVE'
               AND policy.effective_at <= clock_timestamp()
               AND (policy.expires_at IS NULL OR policy.expires_at > clock_timestamp())
        $$
        """
    )

    op.execute(
        "REVOKE ALL ON TABLE creditshield.disclosure_policies FROM PUBLIC, creditshield_key_admin"
    )
    op.execute(
        "GRANT SELECT ON TABLE creditshield.disclosure_policies "
        "TO creditshield_api, creditshield_worker"
    )
    op.execute(
        "REVOKE ALL ON FUNCTION creditshield.set_api_tenant_scope_from_context(text,uuid) "
        "FROM PUBLIC, creditshield_worker, creditshield_key_admin"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION creditshield.set_api_tenant_scope_from_context(text,uuid) "
        "TO creditshield_api"
    )
    op.execute(
        "REVOKE ALL ON FUNCTION creditshield.current_disclosure_policy() "
        "FROM PUBLIC, creditshield_key_admin"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION creditshield.current_disclosure_policy() "
        "TO creditshield_api, creditshield_worker"
    )
    op.execute(
        "REVOKE ALL ON FUNCTION creditshield_private.valid_disclosure_policy_json(jsonb,text) "
        "FROM PUBLIC, creditshield_api, creditshield_worker, creditshield_key_admin"
    )
    op.execute(
        "REVOKE ALL ON FUNCTION creditshield.guard_disclosure_policy_mutation() "
        "FROM PUBLIC, creditshield_api, creditshield_worker, creditshield_key_admin"
    )
    op.execute(
        "REVOKE ALL ON FUNCTION creditshield.verify_disclosure_policy_hash() "
        "FROM PUBLIC, creditshield_api, creditshield_worker, creditshield_key_admin"
    )


def downgrade() -> None:
    op.execute(
        "REVOKE EXECUTE ON FUNCTION creditshield.current_disclosure_policy() "
        "FROM creditshield_api, creditshield_worker"
    )
    op.execute("DROP FUNCTION creditshield.current_disclosure_policy()")
    op.execute("DROP POLICY tenant_scope ON creditshield.disclosure_policies")
    op.execute("ALTER TABLE creditshield.disclosure_policies NO FORCE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE creditshield.disclosure_policies DISABLE ROW LEVEL SECURITY")
    op.execute("DROP TRIGGER verify_disclosure_policy_hash ON creditshield.disclosure_policies")
    op.execute("DROP TRIGGER guard_disclosure_policy_mutation ON creditshield.disclosure_policies")
    op.execute("DROP FUNCTION creditshield.verify_disclosure_policy_hash()")
    op.execute("DROP FUNCTION creditshield.guard_disclosure_policy_mutation()")
    op.execute("DROP TABLE creditshield.disclosure_policies")
    op.execute("DROP FUNCTION creditshield_private.valid_disclosure_policy_json(jsonb,text)")
    op.execute(
        "REVOKE EXECUTE ON FUNCTION creditshield.set_api_tenant_scope_from_context(text,uuid) "
        "FROM creditshield_api"
    )
    op.execute("DROP FUNCTION creditshield.set_api_tenant_scope_from_context(text,uuid)")
