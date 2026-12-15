"""Finalize exhausted worker jobs and their explanations atomically.

Revision ID: e3a91c7d5f20
Revises: c8d4e2a91f60
"""

from alembic import op

revision = "e3a91c7d5f20"
down_revision = "c8d4e2a91f60"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # CREATE OR REPLACE preserves the SECURITY DEFINER owner and existing EXECUTE ACLs.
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

            -- A crashed final attempt is terminalized as one indivisible transition.
            -- Lock the decision as well as the job so revision append cannot race the
            -- current/stale classification. SKIP LOCKED makes concurrent reclaimers
            -- harmless; the terminal status makes replay a no-op.
            WITH exhausted AS (
                SELECT job.id, job.organization_id, job.subject_id,
                       job.explanation_id,
                       CASE WHEN explanation.revision_id
                                      IS DISTINCT FROM decision.current_revision_id
                            THEN 'SUPERSEDED' ELSE 'DEAD' END AS final_status,
                       CASE WHEN explanation.revision_id
                                      IS DISTINCT FROM decision.current_revision_id
                            THEN 'REVISION_SUPERSEDED'
                            ELSE 'MAX_ATTEMPTS_EXCEEDED' END AS failure_code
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
                WHERE job.status = 'RUNNING'
                  AND job.locked_until <= now()
                  AND job.attempts >= job.max_attempts
                ORDER BY job.created_at, job.id
                FOR SHARE OF organization, integration, decision
                FOR UPDATE OF job SKIP LOCKED
            ), finalized AS (
                UPDATE creditshield.explanation_jobs AS job
                SET status = exhausted.final_status,
                    locked_by = NULL,
                    locked_until = NULL,
                    last_error_code = exhausted.failure_code
                FROM exhausted
                WHERE job.id = exhausted.id
                  AND job.organization_id = exhausted.organization_id
                  AND job.subject_id = exhausted.subject_id
                  AND job.explanation_id = exhausted.explanation_id
                  AND job.status = 'RUNNING'
                  AND job.locked_until <= now()
                  AND job.attempts >= job.max_attempts
                RETURNING job.organization_id, job.subject_id, job.explanation_id,
                          exhausted.final_status, exhausted.failure_code
            )
            UPDATE creditshield.explanations AS explanation
            SET status = CASE WHEN finalized.final_status = 'DEAD'
                              THEN 'FAILED' ELSE 'SUPERSEDED' END,
                current = CASE WHEN finalized.final_status = 'SUPERSEDED'
                               THEN false ELSE explanation.current END,
                failure_code = finalized.failure_code
            FROM finalized
            WHERE explanation.organization_id = finalized.organization_id
              AND explanation.subject_id = finalized.subject_id
              AND explanation.id = finalized.explanation_id;

            -- Preserve the existing stale-revision sweep for non-exhausted jobs.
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
            SET status = 'SUPERSEDED', current = false,
                failure_code = 'REVISION_SUPERSEDED'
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


def downgrade() -> None:
    # Restore the claim implementation installed by c8d4e2a91f60's parent chain.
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
