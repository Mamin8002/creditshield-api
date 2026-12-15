"""Require a revision-bound typed Core envelope before completing jobs."""

# The embedded PL/pgSQL is kept as readable SQL; its long validation predicates
# are intentionally not Python source lines.
# ruff: noqa: E501

from alembic import op

revision = "a2c7e9f1b640"
down_revision = "f8c3a1d9e620"
branch_labels = None
depends_on = None


def upgrade() -> None:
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
            v_revision_version integer;
            v_revision_hash text;
            v_projection_mode text;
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
                   explanation.result_version, revision.revision_version, revision.data_hash
              INTO v_explanation_id, v_revision_id, v_current_revision_id, v_decision_id,
                   v_integration_id, v_result_version, v_revision_version, v_revision_hash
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
            JOIN creditshield.decision_revisions AS revision
              ON revision.organization_id = explanation.organization_id
             AND revision.id = explanation.revision_id
             AND revision.decision_id = explanation.decision_id
             AND revision.subject_id = explanation.subject_id
            JOIN creditshield.integrations AS integration
              ON integration.organization_id = decision.organization_id
             AND integration.id = decision.integration_id
             AND integration.status = 'ACTIVE'
            WHERE job.id = p_job_id
              AND job.organization_id = v_scope.organization_id
              AND job.subject_id = v_scope.subject_id
            FOR SHARE OF organization, integration, decision, explanation, revision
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

            IF p_final_status = 'DONE' THEN
                SELECT projection.mode INTO v_projection_mode
                FROM creditshield.projections AS projection
                WHERE projection.organization_id = v_scope.organization_id
                  AND projection.subject_id = v_scope.subject_id
                  AND projection.explanation_id = v_explanation_id
                  AND projection.result_version = v_result_version
                  AND projection.rule_version = 'creditshield.core-explanation.v1'
                  AND jsonb_typeof(projection.projection) = 'object'
                  AND projection.projection->>'schema' =
                      'creditshield.typed-explanation-material'
                  AND jsonb_typeof(projection.projection->'schema_version') = 'number'
                  AND projection.projection->>'schema_version' = '1'
                  AND projection.projection->'schema_version' = '1'::jsonb
                  AND jsonb_typeof(projection.projection->'identity') = 'object'
                  AND projection.projection->'identity' ?& ARRAY[
                      'decision_id','revision_id','revision_version','profile_version','snapshot_hash'
                  ]
                  AND jsonb_typeof(
                      projection.projection->'identity'->'profile_version'
                  ) = 'string'
                  AND jsonb_typeof(
                      projection.projection->'identity'->'revision_version'
                  ) = 'number'
                  AND btrim(projection.projection->'identity'->>'profile_version') <> ''
                  AND projection.projection->'identity'->>'decision_id' = v_decision_id::text
                  AND projection.projection->'identity'->>'revision_id' = v_revision_id::text
                  AND projection.projection->'identity'->>'revision_version' =
                      v_revision_version::text
                  AND projection.projection->'identity'->>'snapshot_hash' = v_revision_hash
                  AND jsonb_typeof(projection.projection->'snapshot') = 'object'
                  AND projection.projection->'snapshot' ?& ARRAY[
                      'decision_id','revision_id','revision_version','decision_at','snapshot_hash',
                      'facts','official_reasons','risk_factors','recommendations',
                      'model_availability','model_version','profile_version','policy_version',
                      'catalog_version'
                  ]
                  AND projection.projection->'snapshot'->>'profile_version' =
                      projection.projection->'identity'->>'profile_version'
                  AND jsonb_typeof(
                      projection.projection->'snapshot'->'model_availability'
                  ) = 'string'
                  AND btrim(projection.projection->'snapshot'->>'model_availability') <> ''
                  AND jsonb_typeof(
                      projection.projection->'snapshot'->'policy_version'
                  ) = 'string'
                  AND btrim(projection.projection->'snapshot'->>'policy_version') <> ''
                  AND jsonb_typeof(
                      projection.projection->'snapshot'->'catalog_version'
                  ) = 'string'
                  AND btrim(projection.projection->'snapshot'->>'catalog_version') <> ''
                  AND jsonb_typeof(projection.projection->'evidence') = 'array'
                  AND jsonb_typeof(projection.projection->'catalog') = 'object'
                  AND jsonb_typeof(projection.projection->'model_compatibility') = 'array'
                  AND projection.projection->'snapshot'->>'decision_id' = v_decision_id::text
                  AND projection.projection->'snapshot'->>'revision_id' = v_revision_id::text
                  AND projection.projection->'snapshot'->>'revision_version' =
                      v_revision_version::text
                  AND jsonb_typeof(
                      projection.projection->'snapshot'->'revision_version'
                  ) = 'number'
                  AND projection.projection->'snapshot'->>'snapshot_hash' = v_revision_hash
                  AND jsonb_typeof(projection.projection->'snapshot'->'facts') = 'array'
                  AND jsonb_typeof(projection.projection->'snapshot'->'official_reasons') = 'array'
                  AND jsonb_typeof(projection.projection->'snapshot'->'risk_factors') = 'array'
                  AND jsonb_typeof(projection.projection->'snapshot'->'recommendations') = 'array'
                  AND (
                    NOT EXISTS (
                      SELECT 1 FROM jsonb_array_elements(
                        CASE WHEN jsonb_typeof(projection.projection->'snapshot'->'facts') = 'array'
                             THEN projection.projection->'snapshot'->'facts' ELSE '[]'::jsonb END
                      ) AS item(value)
                      WHERE jsonb_typeof(item.value) IS DISTINCT FROM 'object'
                         OR (SELECT count(*) FROM jsonb_object_keys(
                             CASE WHEN jsonb_typeof(item.value) = 'object'
                                  THEN item.value ELSE '{}'::jsonb END
                         )) <> 8
                         OR item.value->>'type' IS DISTINCT FROM 'fact'
                         OR NOT (item.value ?& ARRAY['assertion_id','field','value','unit','title','explanation','evidence_refs','type'])
                         OR jsonb_typeof(item.value->'value') NOT IN ('null','string','number','object')
                         OR (jsonb_typeof(item.value->'value') = 'object' AND (
                             (SELECT count(*) FROM jsonb_object_keys(
                                 CASE WHEN jsonb_typeof(item.value->'value') = 'object'
                                      THEN item.value->'value' ELSE '{}'::jsonb END
                             )) <> 2
                             OR
                             item.value->'value'->>'$type' IS DISTINCT FROM 'decimal'
                             OR jsonb_typeof(item.value->'value'->'value') IS DISTINCT FROM 'string'
                         ))
                         OR jsonb_typeof(item.value->'unit') NOT IN ('null','string')
                         OR jsonb_typeof(item.value->'evidence_refs') IS DISTINCT FROM 'array'
                         OR jsonb_array_length(CASE WHEN jsonb_typeof(item.value->'evidence_refs') = 'array' THEN item.value->'evidence_refs' ELSE '[]'::jsonb END) = 0
                         OR EXISTS (SELECT 1 FROM jsonb_array_elements(CASE WHEN jsonb_typeof(item.value->'evidence_refs') = 'array' THEN item.value->'evidence_refs' ELSE '[]'::jsonb END) ref(value) WHERE jsonb_typeof(ref.value) IS DISTINCT FROM 'string' OR btrim(ref.value #>> '{}') = '')
                         OR EXISTS (SELECT 1 FROM jsonb_each(CASE WHEN jsonb_typeof(item.value) = 'object' THEN item.value ELSE '{}'::jsonb END) field(key,value) WHERE field.key IN ('assertion_id','field','title','explanation') AND (jsonb_typeof(field.value) IS DISTINCT FROM 'string' OR btrim(field.value #>> '{}') = ''))
                    )
                  )
                  AND NOT EXISTS (
                    SELECT 1 FROM jsonb_array_elements(
                      CASE WHEN jsonb_typeof(projection.projection->'snapshot'->'official_reasons') = 'array'
                           THEN projection.projection->'snapshot'->'official_reasons' ELSE '[]'::jsonb END
                    ) AS item(value)
                    WHERE jsonb_typeof(item.value) IS DISTINCT FROM 'object'
                       OR (SELECT count(*) FROM jsonb_object_keys(
                           CASE WHEN jsonb_typeof(item.value) = 'object'
                                THEN item.value ELSE '{}'::jsonb END
                       )) <> 7
                       OR item.value->>'type' IS DISTINCT FROM 'official_reason'
                       OR NOT (item.value ?& ARRAY['assertion_id','code','catalog_version','title','explanation','evidence_refs','type'])
                       OR jsonb_typeof(item.value->'evidence_refs') IS DISTINCT FROM 'array'
                       OR jsonb_array_length(CASE WHEN jsonb_typeof(item.value->'evidence_refs') = 'array' THEN item.value->'evidence_refs' ELSE '[]'::jsonb END) = 0
                       OR EXISTS (SELECT 1 FROM jsonb_array_elements(CASE WHEN jsonb_typeof(item.value->'evidence_refs') = 'array' THEN item.value->'evidence_refs' ELSE '[]'::jsonb END) ref(value) WHERE jsonb_typeof(ref.value) IS DISTINCT FROM 'string' OR btrim(ref.value #>> '{}') = '')
                       OR EXISTS (SELECT 1 FROM jsonb_each(CASE WHEN jsonb_typeof(item.value) = 'object' THEN item.value ELSE '{}'::jsonb END) field(key,value) WHERE field.key IN ('assertion_id','code','catalog_version','title','explanation') AND (jsonb_typeof(field.value) IS DISTINCT FROM 'string' OR btrim(field.value #>> '{}') = ''))
                  )
                  AND NOT EXISTS (
                    SELECT 1 FROM jsonb_array_elements(
                      CASE WHEN jsonb_typeof(projection.projection->'snapshot'->'risk_factors') = 'array'
                           THEN projection.projection->'snapshot'->'risk_factors' ELSE '[]'::jsonb END
                    ) AS item(value)
                    WHERE jsonb_typeof(item.value) IS DISTINCT FROM 'object'
                       OR (SELECT count(*) FROM jsonb_object_keys(
                           CASE WHEN jsonb_typeof(item.value) = 'object'
                                THEN item.value ELSE '{}'::jsonb END
                       )) <> 12
                       OR item.value->>'type' IS DISTINCT FROM 'risk_factor'
                       OR NOT (item.value ?& ARRAY['assertion_id','code','direction','model_version','output_scale','contribution','fact_refs','stability_verified','title','explanation','evidence_refs','type'])
                       OR jsonb_typeof(item.value->'evidence_refs') IS DISTINCT FROM 'array'
                       OR jsonb_array_length(CASE WHEN jsonb_typeof(item.value->'evidence_refs') = 'array' THEN item.value->'evidence_refs' ELSE '[]'::jsonb END) = 0
                       OR EXISTS (SELECT 1 FROM jsonb_array_elements(CASE WHEN jsonb_typeof(item.value->'evidence_refs') = 'array' THEN item.value->'evidence_refs' ELSE '[]'::jsonb END) ref(value) WHERE jsonb_typeof(ref.value) IS DISTINCT FROM 'string' OR btrim(ref.value #>> '{}') = '')
                       OR jsonb_typeof(item.value->'stability_verified') IS DISTINCT FROM 'boolean'
                       OR jsonb_typeof(item.value->'fact_refs') IS DISTINCT FROM 'array'
                       OR jsonb_array_length(CASE WHEN jsonb_typeof(item.value->'fact_refs') = 'array' THEN item.value->'fact_refs' ELSE '[]'::jsonb END) = 0
                       OR EXISTS (SELECT 1 FROM jsonb_array_elements(CASE WHEN jsonb_typeof(item.value->'fact_refs') = 'array' THEN item.value->'fact_refs' ELSE '[]'::jsonb END) fact_ref(value) WHERE jsonb_typeof(fact_ref.value) IS DISTINCT FROM 'string' OR btrim(fact_ref.value #>> '{}') = '')
                       OR item.value->>'direction' NOT IN ('INCREASES_RISK','DECREASES_RISK','NEUTRAL')
                       OR jsonb_typeof(item.value->'contribution') IS DISTINCT FROM 'object'
                       OR (SELECT count(*) FROM jsonb_object_keys(
                           CASE WHEN jsonb_typeof(item.value->'contribution') = 'object'
                                THEN item.value->'contribution' ELSE '{}'::jsonb END
                       )) <> 2
                       OR item.value->'contribution'->>'$type' IS DISTINCT FROM 'decimal'
                       OR jsonb_typeof(item.value->'contribution'->'value') IS DISTINCT FROM 'string'
                       OR EXISTS (SELECT 1 FROM jsonb_each(CASE WHEN jsonb_typeof(item.value) = 'object' THEN item.value ELSE '{}'::jsonb END) field(key,value) WHERE field.key IN ('assertion_id','code','direction','model_version','output_scale','title','explanation') AND (jsonb_typeof(field.value) IS DISTINCT FROM 'string' OR btrim(field.value #>> '{}') = ''))
                  )
                  AND NOT EXISTS (
                    SELECT 1 FROM jsonb_array_elements(
                      CASE WHEN jsonb_typeof(projection.projection->'snapshot'->'recommendations') = 'array'
                           THEN projection.projection->'snapshot'->'recommendations' ELSE '[]'::jsonb END
                    ) AS item(value)
                    WHERE jsonb_typeof(item.value) IS DISTINCT FROM 'object'
                       OR (SELECT count(*) FROM jsonb_object_keys(
                           CASE WHEN jsonb_typeof(item.value) = 'object'
                                THEN item.value ELSE '{}'::jsonb END
                       )) <> 9
                       OR item.value->>'type' IS DISTINCT FROM 'recommendation'
                       OR NOT (item.value ?& ARRAY['assertion_id','code','catalog_version','related_factor_id','related_reason_id','title','explanation','evidence_refs','type'])
                       OR jsonb_typeof(item.value->'evidence_refs') IS DISTINCT FROM 'array'
                       OR jsonb_array_length(CASE WHEN jsonb_typeof(item.value->'evidence_refs') = 'array' THEN item.value->'evidence_refs' ELSE '[]'::jsonb END) = 0
                       OR EXISTS (SELECT 1 FROM jsonb_array_elements(CASE WHEN jsonb_typeof(item.value->'evidence_refs') = 'array' THEN item.value->'evidence_refs' ELSE '[]'::jsonb END) ref(value) WHERE jsonb_typeof(ref.value) IS DISTINCT FROM 'string' OR btrim(ref.value #>> '{}') = '')
                       OR jsonb_typeof(item.value->'related_factor_id') NOT IN ('null','string')
                       OR jsonb_typeof(item.value->'related_reason_id') NOT IN ('null','string')
                       OR EXISTS (SELECT 1 FROM jsonb_each(CASE WHEN jsonb_typeof(item.value) = 'object' THEN item.value ELSE '{}'::jsonb END) field(key,value) WHERE field.key IN ('assertion_id','code','catalog_version','title','explanation') AND (jsonb_typeof(field.value) IS DISTINCT FROM 'string' OR btrim(field.value #>> '{}') = ''))
                  )
                  AND (
                    (projection.mode = 'VERIFIED'
                     AND jsonb_typeof(projection.projection->'snapshot'->'decision_at') = 'string'
                     AND jsonb_array_length(CASE WHEN jsonb_typeof(projection.projection->'snapshot'->'official_reasons') = 'array' THEN projection.projection->'snapshot'->'official_reasons' ELSE '[]'::jsonb END) > 0
                     AND jsonb_array_length(CASE WHEN jsonb_typeof(projection.projection->'snapshot'->'risk_factors') = 'array' THEN projection.projection->'snapshot'->'risk_factors' ELSE '[]'::jsonb END) = 0)
                    OR (projection.mode = 'INDEPENDENT'
                     AND jsonb_typeof(projection.projection->'snapshot'->'decision_at') = 'string'
                     AND jsonb_array_length(CASE WHEN jsonb_typeof(projection.projection->'snapshot'->'risk_factors') = 'array' THEN projection.projection->'snapshot'->'risk_factors' ELSE '[]'::jsonb END) > 0
                     AND jsonb_array_length(CASE WHEN jsonb_typeof(projection.projection->'snapshot'->'official_reasons') = 'array' THEN projection.projection->'snapshot'->'official_reasons' ELSE '[]'::jsonb END) = 0)
                    OR (projection.mode = 'FACTS_ONLY'
                     AND jsonb_typeof(projection.projection->'snapshot'->'decision_at') = 'string'
                     AND jsonb_array_length(CASE WHEN jsonb_typeof(projection.projection->'snapshot'->'facts') = 'array' THEN projection.projection->'snapshot'->'facts' ELSE '[]'::jsonb END) > 0
                     AND jsonb_array_length(CASE WHEN jsonb_typeof(projection.projection->'snapshot'->'risk_factors') = 'array' THEN projection.projection->'snapshot'->'risk_factors' ELSE '[]'::jsonb END) = 0
                     AND jsonb_array_length(CASE WHEN jsonb_typeof(projection.projection->'snapshot'->'official_reasons') = 'array' THEN projection.projection->'snapshot'->'official_reasons' ELSE '[]'::jsonb END) = 0)
                    OR (projection.mode IS NULL
                     AND projection.projection->'snapshot'->>'model_availability' = 'NOT_EXPECTED'
                     AND jsonb_array_length(CASE WHEN jsonb_typeof(projection.projection->'snapshot'->'facts') = 'array' THEN projection.projection->'snapshot'->'facts' ELSE '[]'::jsonb END) = 0
                     AND jsonb_array_length(CASE WHEN jsonb_typeof(projection.projection->'snapshot'->'official_reasons') = 'array' THEN projection.projection->'snapshot'->'official_reasons' ELSE '[]'::jsonb END) = 0
                     AND jsonb_array_length(CASE WHEN jsonb_typeof(projection.projection->'snapshot'->'risk_factors') = 'array' THEN projection.projection->'snapshot'->'risk_factors' ELSE '[]'::jsonb END) = 0
                     AND jsonb_array_length(CASE WHEN jsonb_typeof(projection.projection->'snapshot'->'recommendations') = 'array' THEN projection.projection->'snapshot'->'recommendations' ELSE '[]'::jsonb END) = 0)
                  )
                LIMIT 1;
                v_projection_ready := FOUND;
                IF NOT v_projection_ready THEN
                    RAISE EXCEPTION
                        'current revision-bound typed Core projection is required before job completion'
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
            SET status = CASE
                    WHEN p_final_status <> 'DONE' THEN 'FAILED'
                    WHEN v_projection_mode IS NULL THEN 'LIMITED'
                    ELSE 'COMPLETED'
                END,
                failure_code = p_error_code
            WHERE organization_id = v_scope.organization_id
              AND subject_id = v_scope.subject_id
              AND id = v_explanation_id;

            IF p_final_status = 'DONE' AND v_projection_mode IS NOT NULL THEN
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
    op.execute(
        """
        CREATE FUNCTION creditshield.next_explanation_result_version(
            p_job_id uuid,
            p_worker_id text,
            p_fencing_token bigint,
            p_revision_id uuid
        ) RETURNS integer
        LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = creditshield, creditshield_private, pg_temp
        AS $$
        DECLARE
            v_scope record;
            v_state record;
            v_result_version integer;
        BEGIN
            IF current_setting('role', true) <> 'creditshield_worker' THEN
                RAISE EXCEPTION 'worker database role required' USING ERRCODE = '42501';
            END IF;
            IF p_job_id IS NULL OR p_worker_id IS NULL OR btrim(p_worker_id) = ''
               OR p_fencing_token IS NULL OR p_fencing_token < 1
               OR p_revision_id IS NULL THEN
                RAISE EXCEPTION 'invalid result version allocation parameters'
                    USING ERRCODE = '22023';
            END IF;

            SELECT organization_id, subject_id INTO v_scope
            FROM creditshield_private.tenant_scopes
            WHERE backend_pid = pg_backend_pid()
              AND transaction_id = txid_current()
              AND actor_role = 'creditshield_worker';
            IF NOT FOUND OR v_scope.organization_id IS NULL OR v_scope.subject_id IS NULL THEN
                RAISE EXCEPTION 'verified worker scope required' USING ERRCODE = '42501';
            END IF;

            SELECT job.status AS job_status, job.locked_by, job.locked_until,
                   job.fencing_token, explanation.id AS explanation_id,
                   explanation.revision_id, explanation.current AS explanation_current,
                   explanation.status AS explanation_status,
                   explanation.result_version, decision.current_revision_id
              INTO v_state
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
            FOR UPDATE OF job, explanation, decision;
            IF NOT FOUND THEN
                RAISE EXCEPTION
                    'worker job is outside the verified scope or resources are unavailable'
                    USING ERRCODE = '42501';
            END IF;

            IF v_state.job_status <> 'RUNNING'
               OR v_state.locked_by IS DISTINCT FROM p_worker_id
               OR v_state.locked_until IS NULL OR v_state.locked_until <= now()
               OR v_state.fencing_token IS DISTINCT FROM p_fencing_token THEN
                RAISE EXCEPTION 'stale worker lease or fencing token' USING ERRCODE = '40001';
            END IF;
            IF v_state.explanation_current IS DISTINCT FROM TRUE
               OR v_state.explanation_status NOT IN ('QUEUED', 'RUNNING')
               OR v_state.revision_id IS DISTINCT FROM p_revision_id
               OR v_state.current_revision_id IS DISTINCT FROM p_revision_id THEN
                RAISE EXCEPTION 'explanation revision is no longer current' USING ERRCODE = '40001';
            END IF;

            UPDATE creditshield.explanations AS explanation
            SET result_version = explanation.result_version + 1
            WHERE explanation.organization_id = v_scope.organization_id
              AND explanation.subject_id = v_scope.subject_id
              AND explanation.id = v_state.explanation_id
              AND explanation.current IS TRUE
              AND explanation.revision_id = p_revision_id
              AND explanation.result_version = v_state.result_version
            RETURNING explanation.result_version INTO v_result_version;
            IF NOT FOUND OR v_result_version IS NULL OR v_result_version <= 0 THEN
                RAISE EXCEPTION 'result version allocation lost its locked row'
                    USING ERRCODE = '40001';
            END IF;
            RETURN v_result_version;
        END;
        $$
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION creditshield.next_explanation_result_version(uuid, text, bigint, uuid) FROM PUBLIC"
    )
    op.execute(
        "REVOKE ALL ON FUNCTION creditshield.next_explanation_result_version(uuid, text, bigint, uuid) FROM creditshield_api, creditshield_api_login"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION creditshield.next_explanation_result_version(uuid, text, bigint, uuid) TO creditshield_worker"
    )


def downgrade() -> None:
    # Restore the exact function body installed by revision 91c6e4b7a2d0.
    op.execute(
        "DROP FUNCTION creditshield.next_explanation_result_version(uuid, text, bigint, uuid)"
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
