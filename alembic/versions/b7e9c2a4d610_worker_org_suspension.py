"""Enforce organization suspension throughout worker job execution.

Revision ID: b7e9c2a4d610
Revises: a41c9e6d2b70
"""

from alembic import op

revision = "b7e9c2a4d610"
down_revision = "a41c9e6d2b70"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # CREATE OR REPLACE preserves the existing owner and EXECUTE ACLs.
    # Share-locking both organization and integration rows makes worker
    # authorization linearizable with concurrent suspension/revocation:
    # a disable waits for an in-flight worker transaction, and subsequent
    # worker transactions fail closed until both records are ACTIVE again.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION creditshield.set_worker_tenant_scope(
            p_job_id uuid, p_worker_id text
        ) RETURNS void LANGUAGE plpgsql VOLATILE SECURITY DEFINER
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
            JOIN creditshield.organizations AS organization
              ON organization.id = job.organization_id
             AND organization.status = 'ACTIVE'
            JOIN creditshield.explanations AS explanation
              ON explanation.organization_id = job.organization_id
             AND explanation.id = job.explanation_id
             AND explanation.subject_id = job.subject_id
            JOIN creditshield.decisions AS decision
              ON decision.organization_id = explanation.organization_id
             AND decision.id = explanation.decision_id
             AND decision.subject_id = explanation.subject_id
             AND decision.current_revision_id = explanation.revision_id
            JOIN creditshield.integrations AS integration
              ON integration.organization_id = decision.organization_id
             AND integration.id = decision.integration_id
             AND integration.status = 'ACTIVE'
            WHERE job.id = p_job_id
              AND job.status = 'RUNNING'
              AND job.locked_by = p_worker_id
              AND job.locked_until > now()
            FOR SHARE OF organization, integration
            FOR UPDATE OF job;
            IF NOT FOUND THEN
                RAISE EXCEPTION
                    'worker job lease is invalid, expired, or organization is unavailable'
                    USING ERRCODE = '42501';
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
        CREATE OR REPLACE FUNCTION creditshield.claim_next_explanation_job(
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
              AND job.attempts >= job.max_attempts
              AND EXISTS (
                  SELECT 1
                  FROM creditshield.organizations AS organization
                  JOIN creditshield.explanations AS explanation
                    ON explanation.organization_id = job.organization_id
                   AND explanation.id = job.explanation_id
                   AND explanation.subject_id = job.subject_id
                  JOIN creditshield.decisions AS decision
                    ON decision.organization_id = explanation.organization_id
                   AND decision.id = explanation.decision_id
                   AND decision.subject_id = explanation.subject_id
                  JOIN creditshield.integrations AS integration
                    ON integration.organization_id = decision.organization_id
                   AND integration.id = decision.integration_id
                   AND integration.status = 'ACTIVE'
                  WHERE organization.id = job.organization_id
                    AND organization.status = 'ACTIVE'
                  FOR SHARE OF organization, integration
              );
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
                  AND EXISTS (
                      SELECT 1
                      FROM creditshield.organizations AS organization
                      JOIN creditshield.integrations AS integration
                        ON integration.organization_id = organization.id
                       AND integration.id = decision.integration_id
                       AND integration.status = 'ACTIVE'
                      WHERE organization.id = job.organization_id
                        AND organization.status = 'ACTIVE'
                      FOR SHARE OF organization, integration
                  )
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
                JOIN creditshield.organizations AS organization
                  ON organization.id = job.organization_id
                 AND organization.status = 'ACTIVE'
                JOIN creditshield.explanations AS explanation
                  ON explanation.organization_id = job.organization_id
                 AND explanation.id = job.explanation_id
                 AND explanation.subject_id = job.subject_id
                JOIN creditshield.decisions AS decision
                  ON decision.organization_id = explanation.organization_id
                 AND decision.id = explanation.decision_id
                 AND decision.subject_id = explanation.subject_id
                JOIN creditshield.integrations AS integration
                  ON integration.organization_id = decision.organization_id
                 AND integration.id = decision.integration_id
                 AND integration.status = 'ACTIVE'
                WHERE job.attempts < job.max_attempts
                  AND ((job.status = 'QUEUED' AND job.available_at <= now())
                    OR (job.status = 'RUNNING' AND job.locked_until <= now()))
                ORDER BY job.available_at, job.created_at
                LIMIT 1
                FOR SHARE OF organization, integration
                FOR UPDATE OF job SKIP LOCKED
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
            JOIN creditshield.organizations AS organization
              ON organization.id = job.organization_id
             AND organization.status = 'ACTIVE'
            JOIN creditshield.explanations AS explanation
              ON explanation.organization_id = job.organization_id
             AND explanation.id = job.explanation_id
             AND explanation.subject_id = job.subject_id
            JOIN creditshield.decisions AS decision
              ON decision.organization_id = explanation.organization_id
             AND decision.id = explanation.decision_id
             AND decision.subject_id = explanation.subject_id
            JOIN creditshield.integrations AS integration
              ON integration.organization_id = decision.organization_id
             AND integration.id = decision.integration_id
             AND integration.status = 'ACTIVE'
            WHERE job.id = p_job_id
              AND job.organization_id = v_scope.organization_id
              AND job.subject_id = v_scope.subject_id
            FOR SHARE OF organization, integration
            FOR UPDATE OF job;
            IF NOT FOUND THEN
                RAISE EXCEPTION
                    'worker job is outside the verified scope or organization is unavailable'
                    USING ERRCODE = '42501';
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
    # Restore the exact function bodies that were active at revision a41c9e6d2b70.
    # CREATE OR REPLACE also leaves the pre-existing owner and ACLs untouched.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION creditshield.set_worker_tenant_scope(
            p_job_id uuid, p_worker_id text
        ) RETURNS void LANGUAGE plpgsql VOLATILE SECURITY DEFINER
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
        CREATE OR REPLACE FUNCTION creditshield.claim_next_explanation_job(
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
