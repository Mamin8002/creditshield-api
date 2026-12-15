"""Add a maintenance-only, non-claiming explanation-job sweep."""

from alembic import op

revision = "f8c3a1d9e620"
down_revision = "e7b4c91a6d20"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION creditshield.sweep_explanation_jobs()
        RETURNS TABLE(dead_count bigint, superseded_count bigint)
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = creditshield, pg_temp
        AS $$
        DECLARE
            v_dead bigint := 0;
            v_superseded bigint := 0;
        BEGIN
            IF current_setting('role', true) <> 'creditshield_worker' THEN
                RAISE EXCEPTION 'worker database role required' USING ERRCODE = '42501';
            END IF;

            -- Stale revisions take precedence, including exhausted RUNNING jobs.
            WITH candidates AS (
                SELECT job.id, job.organization_id, job.subject_id, job.explanation_id
                FROM creditshield.explanation_jobs AS job
                JOIN creditshield.explanations AS explanation
                  ON explanation.organization_id = job.organization_id
                 AND explanation.id = job.explanation_id
                 AND explanation.subject_id = job.subject_id
                JOIN creditshield.decisions AS decision
                  ON decision.organization_id = explanation.organization_id
                 AND decision.id = explanation.decision_id
                 AND decision.subject_id = explanation.subject_id
                JOIN creditshield.organizations AS organization
                  ON organization.id = job.organization_id
                 AND organization.status = 'ACTIVE'
                JOIN creditshield.integrations AS integration
                  ON integration.organization_id = decision.organization_id
                 AND integration.id = decision.integration_id
                 AND integration.status = 'ACTIVE'
                WHERE job.status IN ('QUEUED', 'RUNNING')
                  AND explanation.revision_id IS DISTINCT FROM decision.current_revision_id
                ORDER BY job.created_at, job.id
                FOR SHARE OF organization, integration, decision
                FOR UPDATE OF job SKIP LOCKED
            ), changed AS (
                UPDATE creditshield.explanation_jobs AS job
                SET status = 'SUPERSEDED', locked_by = NULL, locked_until = NULL,
                    last_error_code = 'REVISION_SUPERSEDED'
                FROM candidates
                WHERE job.id = candidates.id
                  AND job.organization_id = candidates.organization_id
                  AND job.subject_id = candidates.subject_id
                  AND job.explanation_id = candidates.explanation_id
                  AND job.status IN ('QUEUED', 'RUNNING')
                RETURNING job.organization_id, job.subject_id, job.explanation_id
            ), explanation_changed AS (
                UPDATE creditshield.explanations AS explanation
                SET status = 'SUPERSEDED', current = false,
                    failure_code = 'REVISION_SUPERSEDED'
                FROM changed
                WHERE explanation.organization_id = changed.organization_id
                  AND explanation.subject_id = changed.subject_id
                  AND explanation.id = changed.explanation_id
                RETURNING explanation.id
            )
            SELECT count(*) INTO v_superseded FROM changed;

            WITH candidates AS (
                SELECT job.id, job.organization_id, job.subject_id, job.explanation_id
                FROM creditshield.explanation_jobs AS job
                JOIN creditshield.explanations AS explanation
                  ON explanation.organization_id = job.organization_id
                 AND explanation.id = job.explanation_id
                 AND explanation.subject_id = job.subject_id
                JOIN creditshield.decisions AS decision
                  ON decision.organization_id = explanation.organization_id
                 AND decision.id = explanation.decision_id
                 AND decision.subject_id = explanation.subject_id
                JOIN creditshield.organizations AS organization
                  ON organization.id = job.organization_id
                 AND organization.status = 'ACTIVE'
                JOIN creditshield.integrations AS integration
                  ON integration.organization_id = decision.organization_id
                 AND integration.id = decision.integration_id
                 AND integration.status = 'ACTIVE'
                WHERE job.status = 'RUNNING'
                  AND job.locked_until <= now()
                  AND job.attempts >= job.max_attempts
                  AND explanation.revision_id IS NOT DISTINCT FROM decision.current_revision_id
                ORDER BY job.created_at, job.id
                FOR SHARE OF organization, integration, decision
                FOR UPDATE OF job SKIP LOCKED
            ), changed AS (
                UPDATE creditshield.explanation_jobs AS job
                SET status = 'DEAD', locked_by = NULL, locked_until = NULL,
                    last_error_code = 'MAX_ATTEMPTS_EXCEEDED'
                FROM candidates
                WHERE job.id = candidates.id
                  AND job.organization_id = candidates.organization_id
                  AND job.subject_id = candidates.subject_id
                  AND job.explanation_id = candidates.explanation_id
                  AND job.status = 'RUNNING'
                  AND job.locked_until <= now()
                  AND job.attempts >= job.max_attempts
                RETURNING job.organization_id, job.subject_id, job.explanation_id
            ), explanation_changed AS (
                UPDATE creditshield.explanations AS explanation
                SET status = 'FAILED', failure_code = 'MAX_ATTEMPTS_EXCEEDED'
                FROM changed
                WHERE explanation.organization_id = changed.organization_id
                  AND explanation.subject_id = changed.subject_id
                  AND explanation.id = changed.explanation_id
                RETURNING explanation.id
            )
            SELECT count(*) INTO v_dead FROM changed;

            RETURN QUERY SELECT v_dead, v_superseded;
        END;
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION creditshield.sweep_explanation_jobs() FROM PUBLIC")
    op.execute(
        "GRANT EXECUTE ON FUNCTION creditshield.sweep_explanation_jobs() TO creditshield_worker"
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION creditshield.sweep_explanation_jobs()")
