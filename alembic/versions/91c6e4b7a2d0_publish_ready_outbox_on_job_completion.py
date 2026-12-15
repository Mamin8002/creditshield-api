"""Atomically publish verified current explanation-ready notifications.

Revision ID: 91c6e4b7a2d0
Revises: f5b8d2c9a641
"""

from alembic import op

revision = "91c6e4b7a2d0"
down_revision = "f5b8d2c9a641"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # One ready notification per immutable decision/revision/result version.
    op.execute(
        "CREATE UNIQUE INDEX uq_outbox_ready_business_event "
        "ON creditshield.outbox_events "
        "(organization_id, (payload->>'decision_id'), (payload->>'revision_id'), "
        "(payload->>'result_version')) "
        "WHERE event_type = 'explanation.ready'"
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
            v_decision_id uuid;
            v_integration_id uuid;
            v_result_version integer;
            v_projection_ready boolean := false;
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
            SELECT explanation.id, explanation.revision_id, decision.current_revision_id,
                   explanation.decision_id, decision.integration_id,
                   explanation.result_version
              INTO v_explanation_id, v_revision_id, v_current_revision_id, v_decision_id,
                   v_integration_id, v_result_version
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
             AND decision.status = 'ACTIVE'
            JOIN creditshield.integrations AS integration
              ON integration.organization_id = decision.organization_id
             AND integration.id = decision.integration_id
             AND integration.status = 'ACTIVE'
            WHERE job.id = p_job_id
              AND job.organization_id = v_scope.organization_id
              AND job.subject_id = v_scope.subject_id
            FOR SHARE OF organization, integration, decision, explanation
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

            -- A ready notification is publishable only when a current typed
            -- client projection is already persisted. The worker runtime separately
            -- enforces the typed execution receipt before it requests DONE.
            IF p_final_status = 'DONE' THEN
                SELECT EXISTS (
                    SELECT 1
                    FROM creditshield.projections AS projection
                    WHERE projection.organization_id = v_scope.organization_id
                      AND projection.explanation_id = v_explanation_id
                      AND projection.result_version = v_result_version
                      AND projection.mode IN ('FACTS_ONLY','INDEPENDENT','VERIFIED')
                      AND (
                          EXISTS (
                              SELECT 1
                              FROM jsonb_array_elements(
                                  CASE WHEN jsonb_typeof(projection.projection->'facts') = 'array'
                                       THEN projection.projection->'facts' ELSE '[]'::jsonb END
                              ) AS assertion(value)
                              WHERE jsonb_typeof(assertion.value) = 'object'
                                AND assertion.value ?& ARRAY['field','value','title','explanation']
                          )
                          OR EXISTS (
                              SELECT 1
                              FROM jsonb_array_elements(
                                  CASE
                                      WHEN jsonb_typeof(
                                          projection.projection->'official_reasons'
                                      ) = 'array'
                                      THEN projection.projection->'official_reasons'
                                      ELSE '[]'::jsonb
                                  END
                              ) AS assertion(value)
                              WHERE jsonb_typeof(assertion.value) = 'object'
                                AND assertion.value ?& ARRAY['code','title','explanation']
                          )
                          OR EXISTS (
                              SELECT 1
                              FROM jsonb_array_elements(
                                  CASE
                                      WHEN jsonb_typeof(
                                          projection.projection->'risk_factors'
                                      ) = 'array'
                                      THEN projection.projection->'risk_factors'
                                      ELSE '[]'::jsonb
                                  END
                              ) AS assertion(value)
                              WHERE jsonb_typeof(assertion.value) = 'object'
                                AND assertion.value ?& ARRAY[
                                    'code','direction','title','explanation','fact_refs'
                                ]
                          )
                      )
                ) INTO v_projection_ready;
                IF NOT v_projection_ready THEN
                    RAISE EXCEPTION
                        'verified current projection is required before job completion'
                        USING ERRCODE = '55000';
                END IF;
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

            -- The payload carries only stable IDs and version metadata.
            IF p_final_status = 'DONE' AND v_projection_ready THEN
                INSERT INTO creditshield.outbox_events (
                    id, event_id, organization_id, integration_id, subject_id,
                    event_type, schema_version, payload, status, attempts, available_at
                ) VALUES (
                    gen_random_uuid(), gen_random_uuid(), v_scope.organization_id,
                    v_integration_id, v_scope.subject_id,
                    'explanation.ready', 'creditshield.explanation-ready.v1',
                    jsonb_build_object(
                        'decision_id', v_decision_id,
                        'revision_id', v_revision_id,
                        'result_version', v_result_version
                    ),
                    'PENDING', 0, now()
                )
                ON CONFLICT DO NOTHING;
            END IF;
        END;
        $$
        """
    )


def downgrade() -> None:
    # Restore the complete function body installed by the preceding migration chain.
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
    op.drop_index(
        "uq_outbox_ready_business_event", table_name="outbox_events", schema="creditshield"
    )
