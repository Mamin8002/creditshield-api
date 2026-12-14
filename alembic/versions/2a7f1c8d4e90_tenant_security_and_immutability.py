"""Tenant RLS, trusted transaction scopes, least-privilege roles and immutable records.

Revision ID: 2a7f1c8d4e90
Revises: 6f56dc2248f3
"""

from alembic import op

revision = "2a7f1c8d4e90"
down_revision = "6f56dc2248f3"
branch_labels = None
depends_on = None

TENANT_TABLES = {
    "organizations": "id",
    "integrations": "organization_id",
    "subjects": "organization_id, id",
    "decision_contexts": "organization_id, subject_id, integration_id",
    "decisions": "organization_id, subject_id, integration_id",
    "decision_revisions": "organization_id, subject_id, integration_id",
    "explanations": "organization_id, subject_id",
    "explanation_jobs": "organization_id, subject_id",
    "evidence_records": "organization_id, subject_id",
    "projections": "organization_id, subject_id",
    "scenarios": "organization_id, subject_id",
    "conversations": "organization_id, subject_id",
    "conversation_messages": "organization_id, subject_id",
    "reviews": "organization_id, subject_id",
    "review_events": "organization_id, subject_id",
    "idempotency_records": "organization_id, subject_id, integration_id",
    "service_api_keys": "organization_id, integration_id",
    "audit_events": "organization_id, subject_id",
    "delivery_tokens": "organization_id, subject_id",
    "delivery_receipts": "organization_id, subject_id",
    "usage_operations": "organization_id, subject_id",
    "outbox_events": "organization_id, subject_id",
    "resource_versions": "organization_id",
    "retention_policies": "organization_id",
    "deletion_requests": "organization_id, subject_id",
}

APPEND_ONLY_TABLES = (
    "decision_contexts",
    "decision_revisions",
    "evidence_records",
    "projections",
    "audit_events",
    "delivery_receipts",
    "usage_operations",
    "review_events",
)


def _scope_predicate(table: str, columns: str) -> str:
    org_scope = (
        "id = creditshield.current_organization_id()"
        if table == "organizations"
        else "organization_id = creditshield.current_organization_id()"
    )
    predicates = [org_scope]
    if table == "subjects":
        predicates.append("id = creditshield.current_subject_id()")
    elif "subject_id" in columns:
        predicates.append("(subject_id IS NULL OR subject_id = creditshield.current_subject_id())")
    if table == "integrations":
        predicates.append("id = creditshield.current_integration_id()")
    elif "integration_id" in columns:
        predicates.append("integration_id = creditshield.current_integration_id()")
    return " AND ".join(predicates)


def upgrade() -> None:
    op.execute("CREATE SCHEMA creditshield_private AUTHORIZATION creditshield_migrator")
    op.execute("REVOKE ALL ON SCHEMA creditshield_private FROM PUBLIC")
    op.execute(
        """
        CREATE TABLE creditshield_private.tenant_scopes (
            backend_pid integer NOT NULL,
            transaction_id bigint NOT NULL,
            actor_role text NOT NULL CHECK (
                actor_role IN ('creditshield_api','creditshield_worker')
            ),
            organization_id uuid NOT NULL,
            integration_id uuid NOT NULL,
            subject_id uuid,
            credential_id uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (backend_pid, transaction_id),
            FOREIGN KEY (organization_id)
                REFERENCES creditshield.organizations(id) ON DELETE CASCADE,
            FOREIGN KEY (organization_id, integration_id)
                REFERENCES creditshield.integrations(organization_id, id) ON DELETE CASCADE,
            FOREIGN KEY (organization_id, subject_id)
                REFERENCES creditshield.subjects(organization_id, id) ON DELETE CASCADE
        )
        """
    )
    op.execute("REVOKE ALL ON creditshield_private.tenant_scopes FROM PUBLIC")
    op.execute(
        "REVOKE ALL ON creditshield_private.tenant_scopes "
        "FROM creditshield_api, creditshield_worker"
    )

    op.execute(
        """
        CREATE FUNCTION creditshield.current_organization_id()
        RETURNS uuid LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = creditshield_private, pg_temp
        AS $$
            SELECT organization_id FROM tenant_scopes
            WHERE backend_pid = pg_backend_pid()
              AND transaction_id = txid_current()
              AND actor_role = current_setting('role', true)
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION creditshield.current_integration_id()
        RETURNS uuid LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = creditshield_private, pg_temp
        AS $$
            SELECT integration_id FROM tenant_scopes
            WHERE backend_pid = pg_backend_pid()
              AND transaction_id = txid_current()
              AND actor_role = current_setting('role', true)
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION creditshield.current_subject_id()
        RETURNS uuid LANGUAGE sql STABLE SECURITY DEFINER
        SET search_path = creditshield_private, pg_temp
        AS $$
            SELECT subject_id FROM tenant_scopes
            WHERE backend_pid = pg_backend_pid()
              AND transaction_id = txid_current()
              AND actor_role = current_setting('role', true)
        $$
        """
    )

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
            IF p_subject_id IS NOT NULL AND NOT EXISTS (
                SELECT 1 FROM creditshield.subjects AS subject
                WHERE subject.organization_id = v_organization_id
                  AND subject.id = p_subject_id
                  AND subject.status = 'ACTIVE'
            ) THEN
                RAISE EXCEPTION 'client subject is unavailable' USING ERRCODE = '42501';
            END IF;
            DELETE FROM creditshield_private.tenant_scopes
            WHERE backend_pid = pg_backend_pid()
              AND transaction_id <> txid_current();
            INSERT INTO creditshield_private.tenant_scopes (
                backend_pid, transaction_id, actor_role, organization_id,
                integration_id, subject_id, credential_id
            ) VALUES (
                pg_backend_pid(), txid_current(), 'creditshield_api',
                v_organization_id, v_integration_id, p_subject_id, v_credential_id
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
        """
        CREATE FUNCTION creditshield.resolve_client_subject(p_external_ref_hash bytea)
        RETURNS uuid LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = creditshield, creditshield_private, pg_temp
        AS $$
        DECLARE
            v_organization_id uuid;
            v_subject_id uuid;
        BEGIN
            IF current_setting('role', true) <> 'creditshield_api' THEN
                RAISE EXCEPTION 'API database role required' USING ERRCODE = '42501';
            END IF;
            SELECT organization_id INTO v_organization_id
            FROM creditshield_private.tenant_scopes
            WHERE backend_pid = pg_backend_pid()
              AND transaction_id = txid_current()
              AND actor_role = 'creditshield_api';
            IF v_organization_id IS NULL THEN
                RAISE EXCEPTION 'verified tenant scope required' USING ERRCODE = '42501';
            END IF;
            SELECT id INTO v_subject_id
            FROM creditshield.subjects
            WHERE organization_id = v_organization_id
              AND external_ref_hash = p_external_ref_hash
              AND status = 'ACTIVE';
            IF v_subject_id IS NOT NULL THEN
                UPDATE creditshield_private.tenant_scopes
                SET subject_id = v_subject_id
                WHERE backend_pid = pg_backend_pid()
                  AND transaction_id = txid_current()
                  AND actor_role = 'creditshield_api';
            END IF;
            RETURN v_subject_id;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION creditshield.register_client_subject(p_external_ref_hash bytea)
        RETURNS uuid LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = creditshield, creditshield_private, pg_temp
        AS $$
        DECLARE
            v_organization_id uuid;
            v_subject_id uuid;
            v_status text;
        BEGIN
            IF current_setting('role', true) <> 'creditshield_api' THEN
                RAISE EXCEPTION 'API database role required' USING ERRCODE = '42501';
            END IF;
            IF octet_length(p_external_ref_hash) <> 32 THEN
                RAISE EXCEPTION 'client reference hash must be SHA-256 sized'
                    USING ERRCODE = '22023';
            END IF;
            SELECT organization_id INTO v_organization_id
            FROM creditshield_private.tenant_scopes
            WHERE backend_pid = pg_backend_pid()
              AND transaction_id = txid_current()
              AND actor_role = 'creditshield_api';
            IF v_organization_id IS NULL THEN
                RAISE EXCEPTION 'verified tenant scope required' USING ERRCODE = '42501';
            END IF;
            INSERT INTO creditshield.subjects (organization_id, id, external_ref_hash, status)
            VALUES (v_organization_id, gen_random_uuid(), p_external_ref_hash, 'ACTIVE')
            ON CONFLICT (organization_id, external_ref_hash) DO NOTHING;
            SELECT id, status INTO v_subject_id, v_status
            FROM creditshield.subjects
            WHERE organization_id = v_organization_id
              AND external_ref_hash = p_external_ref_hash;
            IF v_status <> 'ACTIVE' THEN
                RAISE EXCEPTION 'client subject is not active' USING ERRCODE = '42501';
            END IF;
            UPDATE creditshield_private.tenant_scopes
            SET subject_id = v_subject_id
            WHERE backend_pid = pg_backend_pid()
              AND transaction_id = txid_current()
              AND actor_role = 'creditshield_api';
            RETURN v_subject_id;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION creditshield.set_worker_tenant_scope(p_job_id uuid, p_worker_id text)
        RETURNS void LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = creditshield, creditshield_private, pg_temp
        AS $$
        DECLARE
            v_organization_id uuid;
            v_subject_id uuid;
            v_integration_id uuid;
        BEGIN
            IF current_setting('role', true) <> 'creditshield_worker' THEN
                RAISE EXCEPTION 'worker database role required' USING ERRCODE = '42501';
            END IF;
            SELECT job.organization_id, job.subject_id, decision.integration_id
              INTO v_organization_id, v_subject_id, v_integration_id
            FROM creditshield.explanation_jobs AS job
            JOIN creditshield.explanations AS explanation
              ON explanation.organization_id = job.organization_id
             AND explanation.id = job.explanation_id
             AND explanation.subject_id = job.subject_id
            JOIN creditshield.decisions AS decision
              ON decision.organization_id = explanation.organization_id
             AND decision.id = explanation.decision_id
             AND decision.subject_id = explanation.subject_id
             AND decision.current_revision_id = explanation.revision_id
            WHERE job.id = p_job_id
              AND job.status = 'RUNNING'
              AND job.locked_by = p_worker_id
              AND job.locked_until > now()
            FOR UPDATE OF job;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'worker job lease is invalid or expired' USING ERRCODE = '42501';
            END IF;
            DELETE FROM creditshield_private.tenant_scopes
            WHERE backend_pid = pg_backend_pid()
              AND transaction_id <> txid_current();
            INSERT INTO creditshield_private.tenant_scopes (
                backend_pid, transaction_id, actor_role, organization_id,
                integration_id, subject_id
            ) VALUES (
                pg_backend_pid(), txid_current(), 'creditshield_worker',
                v_organization_id, v_integration_id, v_subject_id
            )
            ON CONFLICT (backend_pid, transaction_id) DO UPDATE SET
                actor_role = EXCLUDED.actor_role,
                organization_id = EXCLUDED.organization_id,
                integration_id = EXCLUDED.integration_id,
                subject_id = EXCLUDED.subject_id,
                credential_id = NULL,
                created_at = now();
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION creditshield.claim_next_explanation_job(
            p_worker_id text, p_lease_seconds integer DEFAULT 60
        )
        RETURNS TABLE(job_id uuid, organization_id uuid, subject_id uuid,
                      integration_id uuid, fencing_token bigint)
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = creditshield, pg_temp
        AS $$
        BEGIN
            IF current_setting('role', true) <> 'creditshield_worker' THEN
                RAISE EXCEPTION 'worker database role required' USING ERRCODE = '42501';
            END IF;
            IF p_worker_id IS NULL OR length(p_worker_id) = 0
               OR p_lease_seconds < 5 OR p_lease_seconds > 300 THEN
                RAISE EXCEPTION 'invalid worker lease parameters' USING ERRCODE = '22023';
            END IF;
            UPDATE creditshield.explanation_jobs AS job
            SET status = 'DEAD', locked_by = NULL, locked_until = NULL,
                last_error_code = 'MAX_ATTEMPTS_EXCEEDED'
            WHERE job.status = 'RUNNING'
              AND job.locked_until <= now()
              AND job.attempts >= job.max_attempts;
            WITH stale_jobs AS (
                UPDATE creditshield.explanation_jobs AS job
                SET status = 'SUPERSEDED', locked_by = NULL, locked_until = NULL,
                    last_error_code = 'REVISION_SUPERSEDED'
                FROM creditshield.explanations AS explanation
                JOIN creditshield.decisions AS decision
                  ON decision.organization_id = explanation.organization_id
                 AND decision.id = explanation.decision_id
                 AND decision.subject_id = explanation.subject_id
                WHERE job.organization_id = explanation.organization_id
                  AND job.explanation_id = explanation.id
                  AND job.subject_id = explanation.subject_id
                  AND job.status IN ('QUEUED','RUNNING')
                  AND explanation.revision_id <> decision.current_revision_id
                RETURNING job.organization_id, job.subject_id, job.explanation_id
            )
            UPDATE creditshield.explanations AS explanation
            SET status = 'SUPERSEDED', current = false
            FROM stale_jobs
            WHERE explanation.organization_id = stale_jobs.organization_id
              AND explanation.subject_id = stale_jobs.subject_id
              AND explanation.id = stale_jobs.explanation_id;
            RETURN QUERY
            WITH candidate AS (
                SELECT job.id
                FROM creditshield.explanation_jobs AS job
                WHERE job.attempts < job.max_attempts
                  AND ((job.status = 'QUEUED' AND job.available_at <= now())
                    OR (job.status = 'RUNNING' AND job.locked_until <= now()))
                ORDER BY job.available_at, job.created_at
                FOR UPDATE SKIP LOCKED
                LIMIT 1
            ), claimed AS (
                UPDATE creditshield.explanation_jobs AS job
                SET status = 'RUNNING', attempts = job.attempts + 1,
                    locked_by = p_worker_id,
                    locked_until = now() + make_interval(secs => p_lease_seconds),
                    fencing_token = job.fencing_token + 1
                FROM candidate
                WHERE job.id = candidate.id
                RETURNING job.id, job.organization_id, job.subject_id,
                          job.explanation_id, job.fencing_token
            )
            SELECT claimed.id, claimed.organization_id, claimed.subject_id,
                   decision.integration_id, claimed.fencing_token
            FROM claimed
            JOIN creditshield.explanations AS explanation
              ON explanation.organization_id = claimed.organization_id
             AND explanation.id = claimed.explanation_id
             AND explanation.subject_id = claimed.subject_id
            JOIN creditshield.decisions AS decision
              ON decision.organization_id = explanation.organization_id
             AND decision.id = explanation.decision_id
             AND decision.subject_id = explanation.subject_id;
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION creditshield.complete_explanation_job(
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
                  AND fencing_token = p_fencing_token;
                UPDATE creditshield.explanations
                SET status = 'SUPERSEDED', current = false
                WHERE id = (
                    SELECT explanation_id FROM creditshield.explanation_jobs
                    WHERE id = p_job_id AND organization_id = v_scope.organization_id
                );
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
    op.execute(
        """
        CREATE FUNCTION creditshield.clear_tenant_scope()
        RETURNS void LANGUAGE sql VOLATILE SECURITY DEFINER
        SET search_path = creditshield_private, pg_temp
        AS $$
            DELETE FROM tenant_scopes
            WHERE backend_pid = pg_backend_pid()
              AND transaction_id = txid_current()
              AND actor_role = current_setting('role', true)
        $$
        """
    )
    op.execute(
        """
        CREATE FUNCTION creditshield.block_deletion_request(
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
    op.execute(
        """
        CREATE FUNCTION creditshield.touch_service_key(p_token text)
        RETURNS void LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = creditshield, pg_temp
        AS $$
        DECLARE
            v_prefix text;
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

    for function in (
        "current_organization_id()",
        "current_integration_id()",
        "current_subject_id()",
        "set_api_tenant_scope(text, uuid)",
        "resolve_client_subject(bytea)",
        "register_client_subject(bytea)",
        "set_worker_tenant_scope(uuid, text)",
        "claim_next_explanation_job(text, integer)",
        "complete_explanation_job(uuid, text, bigint, text, text)",
        "block_deletion_request(uuid, text)",
        "clear_tenant_scope()",
        "authenticate_service_key(text)",
        "touch_service_key(text)",
    ):
        op.execute(f"REVOKE ALL ON FUNCTION creditshield.{function} FROM PUBLIC")

    op.execute(
        "GRANT EXECUTE ON FUNCTION creditshield.current_organization_id(), "
        "creditshield.current_integration_id(), creditshield.current_subject_id(), "
        "creditshield.set_api_tenant_scope(text, uuid), "
        "creditshield.resolve_client_subject(bytea), creditshield.register_client_subject(bytea), "
        "creditshield.clear_tenant_scope(), creditshield.authenticate_service_key(text), "
        "creditshield.touch_service_key(text), "
        "creditshield.block_deletion_request(uuid, text) TO creditshield_api"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION creditshield.current_organization_id(), "
        "creditshield.current_integration_id(), creditshield.current_subject_id(), "
        "creditshield.set_worker_tenant_scope(uuid, text), "
        "creditshield.claim_next_explanation_job(text, integer), "
        "creditshield.complete_explanation_job(uuid, text, bigint, text, text), "
        "creditshield.clear_tenant_scope(), "
        "creditshield.block_deletion_request(uuid, text) TO creditshield_worker"
    )

    op.execute("GRANT USAGE ON SCHEMA creditshield TO creditshield_api, creditshield_worker")
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE creditshield_migrator IN SCHEMA creditshield "
        "REVOKE ALL ON TABLES FROM creditshield_api, creditshield_worker"
    )
    op.execute("GRANT SELECT, INSERT ON ALL TABLES IN SCHEMA creditshield TO creditshield_api")
    op.execute("GRANT SELECT ON ALL TABLES IN SCHEMA creditshield TO creditshield_worker")
    op.execute(
        "GRANT INSERT ON creditshield.evidence_records, creditshield.projections, "
        "creditshield.audit_events, creditshield.outbox_events TO creditshield_worker"
    )
    op.execute(
        "REVOKE UPDATE, DELETE, TRUNCATE ON ALL TABLES IN SCHEMA creditshield "
        "FROM creditshield_api, creditshield_worker"
    )
    op.execute(
        "REVOKE ALL ON creditshield.service_api_keys FROM creditshield_api, creditshield_worker"
    )
    op.execute(
        "REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON creditshield.subjects "
        "FROM creditshield_api, creditshield_worker"
    )
    op.execute("GRANT SELECT ON creditshield.subjects TO creditshield_api")
    op.execute(
        "REVOKE INSERT ON creditshield.organizations, creditshield.integrations, "
        "creditshield.retention_policies, creditshield.resource_versions "
        "FROM creditshield_api, creditshield_worker"
    )
    op.execute(
        "GRANT UPDATE (current_revision_id, current_version, status) "
        "ON creditshield.decisions TO creditshield_api"
    )
    op.execute("GRANT UPDATE (version, status) ON creditshield.conversations TO creditshield_api")
    op.execute(
        "GRANT UPDATE (state, state_version, frozen) ON creditshield.reviews TO creditshield_api"
    )
    op.execute("GRANT UPDATE (status, current) ON creditshield.explanations TO creditshield_api")
    op.execute(
        "GRANT UPDATE (fingerprint, resource_type, resource_id, response_status, "
        "expires_at, subject_id) "
        "ON creditshield.idempotency_records TO creditshield_api"
    )
    for table, columns in TENANT_TABLES.items():
        predicate = _scope_predicate(table, columns)
        op.execute(f"ALTER TABLE creditshield.{table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE creditshield.{table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY tenant_scope ON creditshield.{table} "
            f"USING ({predicate}) WITH CHECK ({predicate})"
        )

    op.execute(
        """
        CREATE FUNCTION creditshield.reject_immutable_mutation()
        RETURNS trigger LANGUAGE plpgsql
        SET search_path = creditshield, pg_temp
        AS $$
        BEGIN
            RAISE EXCEPTION 'immutable record cannot be changed' USING ERRCODE = '55000';
        END;
        $$
        """
    )
    for table in APPEND_ONLY_TABLES:
        op.execute(
            f"CREATE TRIGGER immutable_{table} BEFORE UPDATE OR DELETE "
            f"ON creditshield.{table} FOR EACH ROW "
            "EXECUTE FUNCTION creditshield.reject_immutable_mutation()"
        )


def downgrade() -> None:
    for table in reversed(APPEND_ONLY_TABLES):
        op.execute(f"DROP TRIGGER immutable_{table} ON creditshield.{table}")
    op.execute("DROP FUNCTION creditshield.reject_immutable_mutation()")

    for table in reversed(tuple(TENANT_TABLES)):
        op.execute(f"DROP POLICY tenant_scope ON creditshield.{table}")
        op.execute(f"ALTER TABLE creditshield.{table} NO FORCE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE creditshield.{table} DISABLE ROW LEVEL SECURITY")

    for function in (
        "touch_service_key(text)",
        "authenticate_service_key(text)",
        "block_deletion_request(uuid, text)",
        "clear_tenant_scope()",
        "complete_explanation_job(uuid, text, bigint, text, text)",
        "claim_next_explanation_job(text, integer)",
        "set_worker_tenant_scope(uuid, text)",
        "register_client_subject(bytea)",
        "resolve_client_subject(bytea)",
        "set_api_tenant_scope(text, uuid)",
        "current_subject_id()",
        "current_integration_id()",
        "current_organization_id()",
    ):
        op.execute(f"DROP FUNCTION creditshield.{function}")

    op.execute("REVOKE ALL ON ALL TABLES IN SCHEMA creditshield FROM creditshield_api")
    op.execute("REVOKE ALL ON ALL TABLES IN SCHEMA creditshield FROM creditshield_worker")
    op.execute("REVOKE USAGE ON SCHEMA creditshield FROM creditshield_api, creditshield_worker")
    op.execute(
        "ALTER DEFAULT PRIVILEGES FOR ROLE creditshield_migrator IN SCHEMA creditshield "
        "REVOKE ALL ON TABLES FROM creditshield_api, creditshield_worker"
    )
    op.execute("DROP TABLE creditshield_private.tenant_scopes")
    op.execute("DROP SCHEMA creditshield_private")
