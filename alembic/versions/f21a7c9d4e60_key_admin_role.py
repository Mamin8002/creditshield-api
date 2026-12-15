"""Add a narrowly scoped database identity for service-key lifecycle operations.

Revision ID: f21a7c9d4e60
Revises: d4c8f19a2e73
"""

from alembic import op

revision = "f21a7c9d4e60"
down_revision = "d4c8f19a2e73"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Read-only schema-version metadata is required by the API/worker readiness probe.
    op.execute(
        "GRANT SELECT ON TABLE public.alembic_version TO creditshield_api, creditshield_worker"
    )
    op.execute("GRANT USAGE ON SCHEMA creditshield TO creditshield_key_admin")
    op.execute(
        """
        CREATE FUNCTION creditshield.key_admin_credential_environment(p_credential_id uuid)
        RETURNS text LANGUAGE plpgsql STABLE SECURITY DEFINER
        SET search_path = creditshield, pg_temp
        AS $$
        DECLARE v_environment text;
        BEGIN
            IF current_setting('role', true) <> 'creditshield_key_admin' THEN
                RAISE EXCEPTION 'key-admin database role required' USING ERRCODE = '42501';
            END IF;
            SELECT environment INTO v_environment FROM creditshield.service_api_keys
             WHERE id = p_credential_id;
            RETURN v_environment;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION creditshield.key_admin_issue(
            p_organization_id uuid, p_integration_id uuid, p_key_prefix text,
            p_verification_hash bytea, p_token_digest bytea, p_environment text,
            p_permissions jsonb, p_expires_at timestamptz, p_rotated_from_id uuid
        ) RETURNS uuid LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = creditshield, pg_temp
        AS $$
        DECLARE
            v_credential_id uuid := gen_random_uuid();
            v_allowed jsonb;
            v_parent_permissions jsonb;
        BEGIN
            IF current_setting('role', true) <> 'creditshield_key_admin' THEN
                RAISE EXCEPTION 'key-admin database role required' USING ERRCODE = '42501';
            END IF;
            IF p_environment NOT IN ('test', 'production')
               OR p_key_prefix !~ ('^cs_' || p_environment || '_[0-9a-f]{12}$')
               OR octet_length(p_verification_hash) <> 32
               OR octet_length(p_token_digest) <> 32
               OR jsonb_typeof(p_permissions) <> 'array'
               OR jsonb_array_length(p_permissions) = 0
               OR jsonb_array_length(p_permissions) > 64 THEN
                RAISE EXCEPTION 'invalid service credential material' USING ERRCODE = '22023';
            END IF;
            PERFORM 1 FROM creditshield.organizations
             WHERE id = p_organization_id AND status = 'ACTIVE' FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'organization is unavailable' USING ERRCODE = '42501';
            END IF;
            SELECT permissions INTO v_allowed FROM creditshield.integrations
             WHERE organization_id = p_organization_id AND id = p_integration_id
               AND status = 'ACTIVE' AND environment = p_environment FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'integration is unavailable' USING ERRCODE = '42501';
            END IF;
            IF EXISTS (
                SELECT 1 FROM jsonb_array_elements_text(p_permissions) AS requested(value)
                WHERE value !~ '^[a-z][a-z0-9_.:-]{0,79}$'
                   OR NOT (v_allowed ? value)
            ) THEN
                RAISE EXCEPTION 'requested permissions exceed integration grants'
                    USING ERRCODE = '42501';
            END IF;
            IF p_expires_at IS NOT NULL AND p_expires_at <= now() THEN
                RAISE EXCEPTION 'credential expiry must be in the future' USING ERRCODE = '22023';
            END IF;
            IF p_rotated_from_id IS NOT NULL THEN
                SELECT permissions INTO v_parent_permissions
                  FROM creditshield.service_api_keys
                 WHERE id = p_rotated_from_id AND organization_id = p_organization_id
                   AND integration_id = p_integration_id AND environment = p_environment
                   AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at > now())
                 FOR UPDATE;
                IF NOT FOUND THEN
                    RAISE EXCEPTION 'rotation source is unavailable' USING ERRCODE = '42501';
                END IF;
                IF EXISTS (
                    SELECT 1 FROM jsonb_array_elements_text(p_permissions) AS new_grant(value)
                    WHERE NOT (v_parent_permissions ? value)
                ) THEN
                    RAISE EXCEPTION 'replacement permissions exceed source credential grants'
                        USING ERRCODE = '42501';
                END IF;
            END IF;
            INSERT INTO creditshield.service_api_keys (
                id, organization_id, integration_id, key_prefix, verification_hash,
                token_digest, environment, permissions, expires_at, rotated_from_id
            ) VALUES (
                v_credential_id, p_organization_id, p_integration_id, p_key_prefix,
                p_verification_hash, p_token_digest, p_environment, p_permissions,
                p_expires_at, p_rotated_from_id
            );
            INSERT INTO creditshield.audit_events (
                id, organization_id, integration_id, actor_type, actor_id, action,
                resource_type, resource_id, check_result, metadata_safe
            ) VALUES (
                gen_random_uuid(), p_organization_id, NULL, 'ADMIN', session_user::text,
                'SERVICE_KEY_ISSUED', 'service_api_key', v_credential_id::text,
                'ALLOWED', jsonb_build_object(
                    'environment', p_environment, 'permissions', p_permissions
                )
            );
            RETURN v_credential_id;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION creditshield.key_admin_rotate(
            p_credential_id uuid, p_key_prefix text, p_verification_hash bytea,
            p_token_digest bytea, p_expires_at timestamptz
        ) RETURNS TABLE (
            credential_id uuid, organization_id uuid, integration_id uuid,
            environment text, permissions jsonb, expires_at timestamptz
        ) LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = creditshield, pg_temp
        AS $$
        DECLARE
            v_old creditshield.service_api_keys%ROWTYPE;
            v_allowed jsonb;
            v_permissions jsonb;
            v_new_id uuid;
            v_expiry timestamptz;
            v_organization_id uuid;
            v_integration_id uuid;
            v_environment text;
        BEGIN
            IF current_setting('role', true) <> 'creditshield_key_admin' THEN
                RAISE EXCEPTION 'key-admin database role required' USING ERRCODE = '42501';
            END IF;
            -- Discover immutable scope first, then acquire locks in the same
            -- organization -> integration -> credential order as issue().
            SELECT key_record.organization_id, key_record.integration_id, key_record.environment
              INTO v_organization_id, v_integration_id, v_environment
              FROM creditshield.service_api_keys AS key_record
             WHERE key_record.id = p_credential_id;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'credential is unavailable' USING ERRCODE = '42501';
            END IF;
            PERFORM 1 FROM creditshield.organizations
             WHERE id = v_organization_id AND status = 'ACTIVE' FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'organization is unavailable' USING ERRCODE = '42501';
            END IF;
            SELECT integration.permissions INTO v_allowed
              FROM creditshield.integrations AS integration
             WHERE integration.organization_id = v_organization_id
               AND integration.id = v_integration_id
               AND integration.status = 'ACTIVE'
               AND integration.environment = v_environment FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'integration is unavailable' USING ERRCODE = '42501';
            END IF;
            SELECT * INTO v_old FROM creditshield.service_api_keys AS key_record
             WHERE key_record.id = p_credential_id FOR UPDATE;
            IF NOT FOUND OR v_old.organization_id <> v_organization_id
               OR v_old.integration_id <> v_integration_id
               OR v_old.environment <> v_environment OR v_old.revoked_at IS NOT NULL
               OR (v_old.expires_at IS NOT NULL AND v_old.expires_at <= now()) THEN
                RAISE EXCEPTION 'credential is unavailable' USING ERRCODE = '42501';
            END IF;
            SELECT coalesce(jsonb_agg(value ORDER BY value), '[]'::jsonb)
              INTO v_permissions
              FROM jsonb_array_elements_text(v_old.permissions) AS old_grant(value)
             WHERE v_allowed ? value;
            IF jsonb_array_length(v_permissions) = 0 THEN
                RAISE EXCEPTION 'integration no longer grants any permission on this key'
                    USING ERRCODE = '42501';
            END IF;
            v_expiry := coalesce(p_expires_at, v_old.expires_at);
            v_new_id := creditshield.key_admin_issue(
                v_old.organization_id, v_old.integration_id, p_key_prefix,
                p_verification_hash, p_token_digest, v_old.environment,
                v_permissions, v_expiry, v_old.id
            );
            INSERT INTO creditshield.audit_events (
                id, organization_id, integration_id, actor_type, actor_id, action,
                resource_type, resource_id, check_result, metadata_safe
            ) VALUES (
                gen_random_uuid(), v_old.organization_id, NULL, 'ADMIN', session_user::text,
                'SERVICE_KEY_ROTATED', 'service_api_key', v_old.id::text,
                'ALLOWED', jsonb_build_object(
                    'replacement_id', v_new_id::text, 'old_key_remains_active', true
                )
            );
            RETURN QUERY SELECT v_new_id, v_old.organization_id, v_old.integration_id,
                                v_old.environment::text, v_permissions, v_expiry;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION creditshield.key_admin_revoke(p_credential_id uuid)
        RETURNS boolean LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = creditshield, pg_temp
        AS $$
        DECLARE v_key creditshield.service_api_keys%ROWTYPE;
        BEGIN
            IF current_setting('role', true) <> 'creditshield_key_admin' THEN
                RAISE EXCEPTION 'key-admin database role required' USING ERRCODE = '42501';
            END IF;
            SELECT * INTO v_key FROM creditshield.service_api_keys
             WHERE id = p_credential_id FOR UPDATE;
            IF NOT FOUND THEN RETURN false; END IF;
            IF v_key.revoked_at IS NULL THEN
                UPDATE creditshield.service_api_keys SET revoked_at = now()
                 WHERE id = p_credential_id;
                INSERT INTO creditshield.audit_events (
                    id, organization_id, integration_id, actor_type, actor_id, action,
                    resource_type, resource_id, check_result, metadata_safe
                ) VALUES (
                    gen_random_uuid(), v_key.organization_id, NULL, 'ADMIN', session_user::text,
                    'SERVICE_KEY_REVOKED', 'service_api_key', v_key.id::text,
                    'ALLOWED', jsonb_build_object('integration_id', v_key.integration_id::text)
                );
            END IF;
            RETURN true;
        END;
        $$
        """
    )
    op.execute("REVOKE ALL ON ALL TABLES IN SCHEMA creditshield FROM creditshield_key_admin")
    op.execute("REVOKE ALL ON ALL SEQUENCES IN SCHEMA creditshield FROM creditshield_key_admin")
    op.execute("REVOKE ALL ON ALL FUNCTIONS IN SCHEMA creditshield FROM creditshield_key_admin")
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE creditshield_migrator IN SCHEMA creditshield "
        "REVOKE ALL ON TABLES FROM creditshield_key_admin"
    )
    for signature in (
        "creditshield.key_admin_credential_environment(uuid)",
        "creditshield.key_admin_issue(uuid,uuid,text,bytea,bytea,text,jsonb,timestamptz,uuid)",
        "creditshield.key_admin_rotate(uuid,text,bytea,bytea,timestamptz)",
        "creditshield.key_admin_revoke(uuid)",
    ):
        op.execute(
            f"REVOKE ALL ON FUNCTION {signature} FROM PUBLIC, creditshield_api, creditshield_worker"
        )
        op.execute(f"GRANT EXECUTE ON FUNCTION {signature} TO creditshield_key_admin")


def downgrade() -> None:
    op.execute(
        "REVOKE SELECT ON TABLE public.alembic_version FROM creditshield_api, creditshield_worker"
    )
    op.execute("REVOKE USAGE ON SCHEMA creditshield FROM creditshield_key_admin")
    op.execute("DROP FUNCTION creditshield.key_admin_revoke(uuid)")
    op.execute("DROP FUNCTION creditshield.key_admin_rotate(uuid,text,bytea,bytea,timestamptz)")
    op.execute(
        "DROP FUNCTION creditshield.key_admin_issue("
        "uuid,uuid,text,bytea,bytea,text,jsonb,timestamptz,uuid)"
    )
    op.execute("DROP FUNCTION creditshield.key_admin_credential_environment(uuid)")
