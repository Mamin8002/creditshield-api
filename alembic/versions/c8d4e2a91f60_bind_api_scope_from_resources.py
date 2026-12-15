"""Bind API tenant scope from an owned decision resource.

Revision ID: c8d4e2a91f60
Revises: 7c2e9a1d5b40
"""

from alembic import op

revision = "c8d4e2a91f60"
down_revision = "7c2e9a1d5b40"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION creditshield.set_api_tenant_scope_from_resource(
            service_token text, resource_type text, resource_id uuid
        ) RETURNS void
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = creditshield, creditshield_private, pg_temp
        AS $$
        DECLARE
            v_prefix text;
            v_organization_id uuid;
            v_integration_id uuid;
            v_credential_id uuid;
            v_subject_id uuid;
            v_existing creditshield_private.tenant_scopes%ROWTYPE;
        BEGIN
            IF current_setting('role', true) IS DISTINCT FROM 'creditshield_api' THEN
                RAISE EXCEPTION 'resource is unavailable' USING ERRCODE = '42501';
            END IF;

            IF resource_type IS NULL OR resource_type NOT IN
                ('DECISION', 'EXPLANATION', 'REVIEW', 'CONVERSATION') THEN
                RAISE EXCEPTION 'resource is unavailable' USING ERRCODE = '42501';
            END IF;

            v_prefix := substring(
                service_token from '^(cs_(test|production)_[0-9a-f]{12})_'
            );
            IF v_prefix IS NOT NULL THEN
                SELECT key_record.organization_id, key_record.integration_id, key_record.id
                  INTO v_organization_id, v_integration_id, v_credential_id
                  FROM creditshield.service_api_keys AS key_record
                  JOIN creditshield.organizations AS organization
                    ON organization.id = key_record.organization_id
                  JOIN creditshield.integrations AS integration
                    ON integration.organization_id = key_record.organization_id
                   AND integration.id = key_record.integration_id
                 WHERE key_record.key_prefix = v_prefix
                   AND key_record.token_digest = sha256(convert_to(service_token, 'UTF8'))
                   AND key_record.environment = substring(v_prefix from '^cs_(test|production)_')
                   AND key_record.revoked_at IS NULL
                   AND (key_record.expires_at IS NULL
                        OR key_record.expires_at > clock_timestamp())
                   AND organization.status = 'ACTIVE'
                   AND integration.status = 'ACTIVE'
                   AND integration.environment = key_record.environment
                 FOR SHARE OF key_record, organization, integration;
            END IF;

            IF v_credential_id IS NOT NULL THEN
                IF resource_type = 'DECISION' THEN
                    SELECT decision.subject_id INTO v_subject_id
                      FROM creditshield.decisions AS decision
                      JOIN creditshield.subjects AS subject
                        ON subject.organization_id = decision.organization_id
                       AND subject.id = decision.subject_id
                       AND subject.status = 'ACTIVE'
                     WHERE decision.id = resource_id
                       AND decision.organization_id = v_organization_id
                       AND decision.integration_id = v_integration_id
                     FOR SHARE OF decision, subject;
                ELSIF resource_type = 'EXPLANATION' THEN
                    SELECT decision.subject_id INTO v_subject_id
                      FROM creditshield.explanations AS explanation
                      JOIN creditshield.decisions AS decision
                        ON decision.organization_id = explanation.organization_id
                       AND decision.id = explanation.decision_id
                       AND decision.subject_id = explanation.subject_id
                      JOIN creditshield.subjects AS subject
                        ON subject.organization_id = decision.organization_id
                       AND subject.id = decision.subject_id
                       AND subject.status = 'ACTIVE'
                     WHERE explanation.id = resource_id
                       AND explanation.organization_id = v_organization_id
                       AND decision.integration_id = v_integration_id
                     FOR SHARE OF explanation, decision, subject;
                ELSIF resource_type = 'REVIEW' THEN
                    SELECT decision.subject_id INTO v_subject_id
                      FROM creditshield.reviews AS review_record
                      JOIN creditshield.explanations AS explanation
                        ON explanation.organization_id = review_record.organization_id
                       AND explanation.id = review_record.explanation_id
                       AND explanation.subject_id = review_record.subject_id
                      JOIN creditshield.decisions AS decision
                        ON decision.organization_id = explanation.organization_id
                       AND decision.id = explanation.decision_id
                       AND decision.subject_id = explanation.subject_id
                      JOIN creditshield.subjects AS subject
                        ON subject.organization_id = decision.organization_id
                       AND subject.id = decision.subject_id
                       AND subject.status = 'ACTIVE'
                     WHERE review_record.id = resource_id
                       AND review_record.organization_id = v_organization_id
                       AND decision.integration_id = v_integration_id
                     FOR SHARE OF review_record, explanation, decision, subject;
                ELSIF resource_type = 'CONVERSATION' THEN
                    SELECT decision.subject_id INTO v_subject_id
                      FROM creditshield.conversations AS conversation
                      JOIN creditshield.explanations AS explanation
                        ON explanation.organization_id = conversation.organization_id
                       AND explanation.id = conversation.explanation_id
                       AND explanation.decision_id = conversation.decision_id
                       AND explanation.subject_id = conversation.subject_id
                       AND explanation.revision_id = conversation.revision_id
                      JOIN creditshield.decisions AS decision
                        ON decision.organization_id = explanation.organization_id
                       AND decision.id = explanation.decision_id
                       AND decision.subject_id = explanation.subject_id
                      JOIN creditshield.subjects AS subject
                        ON subject.organization_id = decision.organization_id
                       AND subject.id = decision.subject_id
                       AND subject.status = 'ACTIVE'
                     WHERE conversation.id = resource_id
                       AND conversation.organization_id = v_organization_id
                       AND decision.integration_id = v_integration_id
                     FOR SHARE OF conversation, explanation, decision, subject;
                END IF;
            END IF;

            -- Credential, foreign-resource and unknown-resource failures are
            -- deliberately indistinguishable to callers.
            IF v_credential_id IS NULL OR v_subject_id IS NULL THEN
                RAISE EXCEPTION 'resource is unavailable' USING ERRCODE = '42501';
            END IF;

            DELETE FROM creditshield_private.tenant_scopes
             WHERE backend_pid = pg_backend_pid()
               AND transaction_id <> txid_current();

            SELECT * INTO v_existing
              FROM creditshield_private.tenant_scopes
             WHERE backend_pid = pg_backend_pid()
               AND transaction_id = txid_current()
               AND actor_role = 'creditshield_api'
             FOR UPDATE;

            IF FOUND THEN
                IF v_existing.organization_id IS DISTINCT FROM v_organization_id
                   OR v_existing.integration_id IS DISTINCT FROM v_integration_id
                   OR v_existing.credential_id IS DISTINCT FROM v_credential_id
                   OR (v_existing.subject_id IS NOT NULL
                       AND v_existing.subject_id IS DISTINCT FROM v_subject_id) THEN
                    RAISE EXCEPTION 'resource is unavailable' USING ERRCODE = '42501';
                END IF;
                IF v_existing.subject_id IS NULL THEN
                    UPDATE creditshield_private.tenant_scopes
                       SET subject_id = v_subject_id, created_at = clock_timestamp()
                     WHERE backend_pid = pg_backend_pid()
                       AND transaction_id = txid_current()
                       AND actor_role = 'creditshield_api';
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
        "REVOKE ALL ON FUNCTION "
        "creditshield.set_api_tenant_scope_from_resource(text,text,uuid) "
        "FROM PUBLIC, creditshield_worker, creditshield_key_admin, "
        "creditshield_migrator, creditshield_api_login, creditshield_worker_login, "
        "creditshield_migrator_login, creditshield_key_admin_login"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION "
        "creditshield.set_api_tenant_scope_from_resource(text,text,uuid) "
        "TO creditshield_api"
    )
    # The earlier context binder overwrote an existing transaction scope. Keep
    # its public signature while applying the same one-way binding invariant.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION creditshield.set_api_tenant_scope_from_context(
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
            v_existing creditshield_private.tenant_scopes%ROWTYPE;
        BEGIN
            IF current_setting('role', true) IS DISTINCT FROM 'creditshield_api' THEN
                RAISE EXCEPTION 'service credential or decision context is unavailable'
                    USING ERRCODE = '42501';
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
                   AND (key_record.expires_at IS NULL
                        OR key_record.expires_at > clock_timestamp())
                   AND organization.status = 'ACTIVE'
                   AND integration.status = 'ACTIVE'
                   AND integration.environment = key_record.environment
                   AND subject.status = 'ACTIVE'
                 FOR SHARE OF key_record, organization, integration,
                              context_record, subject;
            END IF;

            IF v_credential_id IS NULL OR v_subject_id IS NULL THEN
                RAISE EXCEPTION 'service credential or decision context is unavailable'
                    USING ERRCODE = '42501';
            END IF;

            DELETE FROM creditshield_private.tenant_scopes
             WHERE backend_pid = pg_backend_pid()
               AND transaction_id <> txid_current();
            SELECT * INTO v_existing
              FROM creditshield_private.tenant_scopes
             WHERE backend_pid = pg_backend_pid()
               AND transaction_id = txid_current()
               AND actor_role = 'creditshield_api'
             FOR UPDATE;

            IF FOUND THEN
                IF v_existing.organization_id IS DISTINCT FROM v_organization_id
                   OR v_existing.integration_id IS DISTINCT FROM v_integration_id
                   OR v_existing.credential_id IS DISTINCT FROM v_credential_id
                   OR (v_existing.subject_id IS NOT NULL
                       AND v_existing.subject_id IS DISTINCT FROM v_subject_id) THEN
                    RAISE EXCEPTION 'service credential or decision context is unavailable'
                        USING ERRCODE = '42501';
                END IF;
                IF v_existing.subject_id IS NULL THEN
                    UPDATE creditshield_private.tenant_scopes
                       SET subject_id = v_subject_id, created_at = clock_timestamp()
                     WHERE backend_pid = pg_backend_pid()
                       AND transaction_id = txid_current()
                       AND actor_role = 'creditshield_api';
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
    # A returned policy row is locked until the caller's transaction ends.
    # Revocation therefore linearizes either before the read or after it.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION creditshield.current_disclosure_policy()
        RETURNS SETOF creditshield.disclosure_policies
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = creditshield, pg_temp
        AS $$
        DECLARE
            v_organization_id uuid := creditshield.current_organization_id();
            v_integration_id uuid := creditshield.current_integration_id();
        BEGIN
            IF current_setting('role', true) NOT IN
                ('creditshield_api', 'creditshield_worker') THEN
                RETURN;
            END IF;
            RETURN QUERY
            SELECT policy.*
              FROM creditshield.disclosure_policies AS policy
             WHERE policy.organization_id = v_organization_id
               AND policy.integration_id = v_integration_id
               AND policy.status = 'ACTIVE'
               AND policy.effective_at <= statement_timestamp()
               AND (policy.expires_at IS NULL
                    OR policy.expires_at > statement_timestamp())
             FOR SHARE OF policy;
        END;
        $$
        """
    )


def downgrade() -> None:
    # Restore the exact function bodies and ACLs installed by 7c2e9a1d5b40.
    # CREATE OR REPLACE preserves the existing owner and grants, while the
    # explicit ACL statements below make the prior privilege contract clear.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION creditshield.set_api_tenant_scope_from_context(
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
        CREATE OR REPLACE FUNCTION creditshield.current_disclosure_policy()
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
        "REVOKE ALL ON FUNCTION "
        "creditshield.set_api_tenant_scope_from_context(text,uuid) "
        "FROM PUBLIC, creditshield_worker, creditshield_key_admin"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION "
        "creditshield.set_api_tenant_scope_from_context(text,uuid) TO creditshield_api"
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
        "REVOKE EXECUTE ON FUNCTION "
        "creditshield.set_api_tenant_scope_from_resource(text,text,uuid) "
        "FROM creditshield_api"
    )
    op.execute("DROP FUNCTION creditshield.set_api_tenant_scope_from_resource(text,text,uuid)")
