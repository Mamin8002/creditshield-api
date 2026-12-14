"""Bind revision contexts to decisions and align persistence limits with v1 DTOs.

Revision ID: 91d4e2a7c6b1
Revises: 2a7f1c8d4e90
"""

from alembic import op

revision = "91d4e2a7c6b1"
down_revision = "2a7f1c8d4e90"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE creditshield.decision_contexts ADD COLUMN related_decision_id uuid")
    op.execute(
        "ALTER TABLE creditshield.decision_contexts ADD COLUMN subject_binding_ref_hash bytea"
    )
    op.execute(
        "ALTER TABLE creditshield.decision_contexts "
        "ADD CONSTRAINT ck_decision_contexts_subject_binding_hash_length "
        "CHECK (subject_binding_ref_hash IS NULL OR octet_length(subject_binding_ref_hash) = 32)"
    )
    op.execute(
        "ALTER TABLE creditshield.decision_contexts ALTER COLUMN profile_version TYPE varchar(96)"
    )
    op.execute(
        "ALTER TABLE creditshield.decision_revisions ALTER COLUMN reason_code TYPE varchar(96)"
    )
    op.execute(
        "ALTER TABLE creditshield.decision_contexts "
        "ADD CONSTRAINT fk_decision_contexts_related_decision "
        "FOREIGN KEY (organization_id, related_decision_id, subject_id, integration_id) "
        "REFERENCES creditshield.decisions "
        "(organization_id, id, subject_id, integration_id) ON DELETE RESTRICT"
    )
    # NOT VALID preserves previously stored legacy rows while enforcing the rule
    # for every new context. The application rejects revision contexts without a link.
    op.execute(
        "ALTER TABLE creditshield.decision_contexts "
        "ADD CONSTRAINT ck_decision_contexts_register_context_unlinked "
        "CHECK (operation <> 'REGISTER_DECISION' OR related_decision_id IS NULL) NOT VALID"
    )
    op.execute(
        "CREATE INDEX ix_decision_contexts_related_decision "
        "ON creditshield.decision_contexts "
        "(organization_id, related_decision_id, subject_id, integration_id) "
        "WHERE related_decision_id IS NOT NULL"
    )
    op.execute("DROP FUNCTION creditshield.set_api_tenant_scope(text, uuid)")
    op.execute(
        """
        CREATE FUNCTION creditshield.set_api_tenant_scope(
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
                    ) VALUES (
                        v_organization_id, gen_random_uuid(), p_subject_ref_hash, 'ACTIVE'
                    ) ON CONFLICT (organization_id, external_ref_hash) DO NOTHING;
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
                created_at = now();
        END;
        $$
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION creditshield.set_api_tenant_scope(text, bytea, boolean) FROM PUBLIC"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION creditshield.set_api_tenant_scope(text, bytea, boolean) "
        "TO creditshield_api"
    )
    op.execute(
        """
        CREATE FUNCTION creditshield.current_credential_id()
        RETURNS uuid LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = creditshield_private, pg_temp
        AS $$
            SELECT credential_id FROM tenant_scopes
            WHERE backend_pid = pg_backend_pid()
              AND transaction_id = txid_current()
              AND actor_role = current_setting('role', true)
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION creditshield.current_credential_id() FROM PUBLIC")
    op.execute("GRANT EXECUTE ON FUNCTION creditshield.current_credential_id() TO creditshield_api")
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

    # Child records without a denormalized integration_id inherit the integration
    # boundary through their immutable decision/revision parent.
    integration_policies = {
        "explanations": """EXISTS (
            SELECT 1 FROM creditshield.decisions d
            WHERE d.organization_id = explanations.organization_id
              AND d.id = explanations.decision_id
              AND d.subject_id = explanations.subject_id
              AND d.integration_id = creditshield.current_integration_id()
        )""",
        "explanation_jobs": """EXISTS (
            SELECT 1 FROM creditshield.explanations e
            JOIN creditshield.decisions d
              ON d.organization_id = e.organization_id
             AND d.id = e.decision_id AND d.subject_id = e.subject_id
            WHERE e.organization_id = explanation_jobs.organization_id
              AND e.id = explanation_jobs.explanation_id
              AND e.subject_id = explanation_jobs.subject_id
              AND d.integration_id = creditshield.current_integration_id()
        )""",
        "evidence_records": """EXISTS (
            SELECT 1 FROM creditshield.decision_revisions r
            WHERE r.organization_id = evidence_records.organization_id
              AND r.id = evidence_records.revision_id
              AND r.subject_id = evidence_records.subject_id
              AND r.integration_id = creditshield.current_integration_id()
        )""",
        "projections": """EXISTS (
            SELECT 1 FROM creditshield.explanations e
            JOIN creditshield.decisions d
              ON d.organization_id = e.organization_id
             AND d.id = e.decision_id AND d.subject_id = e.subject_id
            WHERE e.organization_id = projections.organization_id
              AND e.id = projections.explanation_id
              AND e.subject_id = projections.subject_id
              AND d.integration_id = creditshield.current_integration_id()
        )""",
        "scenarios": """EXISTS (
            SELECT 1 FROM creditshield.decisions d
            WHERE d.organization_id = scenarios.organization_id
              AND d.id = scenarios.decision_id
              AND d.subject_id = scenarios.subject_id
              AND d.integration_id = creditshield.current_integration_id()
        )""",
        "conversations": """EXISTS (
            SELECT 1 FROM creditshield.decisions d
            WHERE d.organization_id = conversations.organization_id
              AND d.id = conversations.decision_id
              AND d.subject_id = conversations.subject_id
              AND d.integration_id = creditshield.current_integration_id()
        )""",
        "conversation_messages": """EXISTS (
            SELECT 1 FROM creditshield.conversations c
            JOIN creditshield.decisions d
              ON d.organization_id = c.organization_id
             AND d.id = c.decision_id AND d.subject_id = c.subject_id
            WHERE c.organization_id = conversation_messages.organization_id
              AND c.id = conversation_messages.conversation_id
              AND c.subject_id = conversation_messages.subject_id
              AND d.integration_id = creditshield.current_integration_id()
        )""",
        "reviews": """EXISTS (
            SELECT 1 FROM creditshield.explanations e
            JOIN creditshield.decisions d
              ON d.organization_id = e.organization_id
             AND d.id = e.decision_id AND d.subject_id = e.subject_id
            WHERE e.organization_id = reviews.organization_id
              AND e.id = reviews.explanation_id
              AND e.subject_id = reviews.subject_id
              AND d.integration_id = creditshield.current_integration_id()
        )""",
        "review_events": """EXISTS (
            SELECT 1 FROM creditshield.reviews r
            JOIN creditshield.explanations e
              ON e.organization_id = r.organization_id
             AND e.id = r.explanation_id AND e.subject_id = r.subject_id
            JOIN creditshield.decisions d
              ON d.organization_id = e.organization_id
             AND d.id = e.decision_id AND d.subject_id = e.subject_id
            WHERE r.organization_id = review_events.organization_id
              AND r.id = review_events.review_id
              AND r.subject_id = review_events.subject_id
              AND d.integration_id = creditshield.current_integration_id()
        )""",
        "delivery_tokens": """EXISTS (
            SELECT 1 FROM creditshield.explanations e
            JOIN creditshield.decisions d
              ON d.organization_id = e.organization_id
             AND d.id = e.decision_id AND d.subject_id = e.subject_id
            WHERE e.organization_id = delivery_tokens.organization_id
              AND e.id = delivery_tokens.explanation_id
              AND e.subject_id = delivery_tokens.subject_id
              AND d.integration_id = creditshield.current_integration_id()
        )""",
        "delivery_receipts": """EXISTS (
            SELECT 1 FROM creditshield.decisions d
            WHERE d.organization_id = delivery_receipts.organization_id
              AND d.id = delivery_receipts.decision_id
              AND d.subject_id = delivery_receipts.subject_id
              AND d.integration_id = creditshield.current_integration_id()
        )""",
        "usage_operations": """EXISTS (
            SELECT 1 FROM creditshield.decisions d
            WHERE d.organization_id = usage_operations.organization_id
              AND d.id = usage_operations.decision_id
              AND d.subject_id = usage_operations.subject_id
              AND d.integration_id = creditshield.current_integration_id()
        )""",
    }
    for table, integration_predicate in integration_policies.items():
        predicate = (
            f"organization_id = creditshield.current_organization_id() AND "
            f"subject_id = creditshield.current_subject_id() AND {integration_predicate}"
        )
        op.execute(f"DROP POLICY tenant_scope ON creditshield.{table}")
        op.execute(
            f"CREATE POLICY tenant_scope ON creditshield.{table} "
            f"USING ({predicate}) WITH CHECK ({predicate})"
        )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION creditshield.complete_explanation_job(
            p_job_id uuid, p_worker_id text, p_fencing_token bigint,
            p_final_status text, p_error_code text DEFAULT NULL
        ) RETURNS void LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = creditshield, creditshield_private, pg_temp
        AS $$
        DECLARE
            v_scope record;
            v_explanation_id uuid;
            v_revision_id uuid;
            v_current_revision_id uuid;
        BEGIN
            IF current_setting('role', true) <> 'creditshield_worker' THEN
                RAISE EXCEPTION 'worker database role required' USING ERRCODE = '42501';
            END IF;
            IF p_final_status NOT IN ('DONE','DEAD') THEN
                RAISE EXCEPTION 'invalid terminal job status' USING ERRCODE = '22023';
            END IF;
            SELECT organization_id, subject_id INTO v_scope
            FROM creditshield_private.tenant_scopes
            WHERE backend_pid = pg_backend_pid()
              AND transaction_id = txid_current()
              AND actor_role = 'creditshield_worker';
            IF v_scope.organization_id IS NULL THEN
                RAISE EXCEPTION 'verified worker scope required' USING ERRCODE = '42501';
            END IF;
            SELECT explanation.revision_id, decision.current_revision_id
              INTO v_revision_id, v_current_revision_id
            FROM creditshield.explanation_jobs AS job
            JOIN creditshield.explanations AS explanation
              ON explanation.organization_id = job.organization_id
             AND explanation.id = job.explanation_id
             AND explanation.subject_id = job.subject_id
            JOIN creditshield.decisions AS decision
              ON decision.organization_id = explanation.organization_id
             AND decision.id = explanation.decision_id
             AND decision.subject_id = explanation.subject_id
            WHERE job.id = p_job_id
              AND job.organization_id = v_scope.organization_id
              AND job.subject_id = v_scope.subject_id
            FOR UPDATE OF job;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'worker job is outside the verified scope' USING ERRCODE = '42501';
            END IF;
            IF v_revision_id IS DISTINCT FROM v_current_revision_id THEN
                UPDATE creditshield.explanation_jobs
                SET status = 'SUPERSEDED', locked_by = NULL, locked_until = NULL,
                    last_error_code = 'REVISION_SUPERSEDED'
                WHERE id = p_job_id
                  AND organization_id = v_scope.organization_id
                  AND subject_id = v_scope.subject_id
                  AND status = 'RUNNING'
                  AND locked_by = p_worker_id
                  AND fencing_token = p_fencing_token
                  AND locked_until > now()
                RETURNING explanation_id INTO v_explanation_id;
                IF NOT FOUND THEN
                    RAISE EXCEPTION 'stale worker fencing token or lease' USING ERRCODE = '40001';
                END IF;
                UPDATE creditshield.explanations
                SET status = 'SUPERSEDED', current = false
                WHERE organization_id = v_scope.organization_id
                  AND subject_id = v_scope.subject_id
                  AND id = v_explanation_id;
                RETURN;
            END IF;
            UPDATE creditshield.explanation_jobs AS job
            SET status = p_final_status,
                locked_by = NULL,
                locked_until = NULL,
                last_error_code = p_error_code
            WHERE job.id = p_job_id
              AND job.organization_id = v_scope.organization_id
              AND job.subject_id = v_scope.subject_id
              AND job.status = 'RUNNING'
              AND job.locked_by = p_worker_id
              AND job.fencing_token = p_fencing_token
              AND job.locked_until > now()
            RETURNING job.explanation_id INTO v_explanation_id;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'stale worker fencing token or lease' USING ERRCODE = '40001';
            END IF;
            UPDATE creditshield.explanations
            SET status = CASE WHEN p_final_status = 'DONE' THEN 'COMPLETED' ELSE 'FAILED' END,
                failure_code = p_error_code
            WHERE organization_id = v_scope.organization_id
              AND subject_id = v_scope.subject_id
              AND id = v_explanation_id;
        END;
        $$
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION creditshield.lock_deletion_request(uuid)")
    op.execute("DROP FUNCTION creditshield.current_credential_id()")
    op.execute(
        "ALTER TABLE creditshield.decision_contexts "
        "DROP CONSTRAINT ck_decision_contexts_subject_binding_hash_length"
    )
    op.execute("ALTER TABLE creditshield.decision_contexts DROP COLUMN subject_binding_ref_hash")
    op.execute("DROP FUNCTION creditshield.set_api_tenant_scope(text, bytea, boolean)")
    op.execute(
        """
        CREATE FUNCTION creditshield.set_api_tenant_scope(p_token text, p_subject_id uuid)
        RETURNS void LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = creditshield, creditshield_private, pg_temp
        AS $$
        DECLARE
            v_prefix text;
            v_organization_id uuid;
            v_integration_id uuid;
            v_credential_id uuid;
        BEGIN
            IF current_setting('role', true) <> 'creditshield_api' THEN
                RAISE EXCEPTION 'API database role required' USING ERRCODE = '42501';
            END IF;
            v_prefix := substring(p_token from '^(cs_(test|production)_[0-9a-f]{12})_');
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
            IF NOT FOUND OR (p_subject_id IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM creditshield.subjects
                WHERE organization_id = v_organization_id AND id = p_subject_id
                  AND status = 'ACTIVE'
            )) THEN
                RAISE EXCEPTION 'invalid service credential or client' USING ERRCODE = '42501';
            END IF;
            INSERT INTO creditshield_private.tenant_scopes (
                backend_pid, transaction_id, actor_role, organization_id,
                integration_id, subject_id, credential_id
            ) VALUES (
                pg_backend_pid(), txid_current(), 'creditshield_api',
                v_organization_id, v_integration_id, p_subject_id, v_credential_id
            ) ON CONFLICT (backend_pid, transaction_id) DO UPDATE SET
                actor_role = EXCLUDED.actor_role,
                organization_id = EXCLUDED.organization_id,
                integration_id = EXCLUDED.integration_id,
                subject_id = EXCLUDED.subject_id,
                credential_id = EXCLUDED.credential_id;
        END;
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION creditshield.set_api_tenant_scope(text, uuid) FROM PUBLIC")
    op.execute(
        "GRANT EXECUTE ON FUNCTION creditshield.set_api_tenant_scope(text, uuid) "
        "TO creditshield_api"
    )
    op.execute("DROP INDEX creditshield.ix_decision_contexts_related_decision")
    op.execute(
        "ALTER TABLE creditshield.decision_contexts "
        "DROP CONSTRAINT ck_decision_contexts_register_context_unlinked"
    )
    op.execute(
        "ALTER TABLE creditshield.decision_contexts "
        "DROP CONSTRAINT fk_decision_contexts_related_decision"
    )
    op.execute(
        "ALTER TABLE creditshield.decision_contexts ALTER COLUMN profile_version TYPE varchar(80)"
    )
    op.execute(
        "ALTER TABLE creditshield.decision_revisions ALTER COLUMN reason_code TYPE varchar(80)"
    )
    op.execute("ALTER TABLE creditshield.decision_contexts DROP COLUMN related_decision_id")
