"""Add fenced, least-privilege outbox dispatch primitives.

Revision ID: f5b8d2c9a641
Revises: e3a91c7d5f20
"""

from alembic import op

revision = "f5b8d2c9a641"
down_revision = "e3a91c7d5f20"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE creditshield.outbox_events "
        "ADD COLUMN max_attempts integer NOT NULL DEFAULT 8, "
        "ADD COLUMN locked_by varchar(120), "
        "ADD COLUMN locked_until timestamptz, "
        "ADD COLUMN fencing_token bigint NOT NULL DEFAULT 0, "
        "ADD COLUMN last_error_code varchar(80)"
    )
    op.execute(
        "ALTER TABLE creditshield.outbox_events DROP CONSTRAINT ck_outbox_events_status_valid"
    )
    op.execute(
        "ALTER TABLE creditshield.outbox_events "
        "ADD CONSTRAINT ck_outbox_events_status_valid "
        "CHECK (status IN ('PENDING','RUNNING','DELIVERED','DEAD','SUPERSEDED'))"
    )
    op.execute(
        "ALTER TABLE creditshield.outbox_events "
        "ADD CONSTRAINT ck_outbox_events_attempts_valid "
        "CHECK (attempts >= 0 AND max_attempts > 0 AND fencing_token >= 0)"
    )
    op.execute(
        "CREATE INDEX ix_outbox_dispatch_claim "
        "ON creditshield.outbox_events (status, available_at, created_at) "
        "WHERE event_type = 'explanation.ready'"
    )

    op.execute(
        """
        CREATE FUNCTION creditshield.claim_next_outbox_event(
            p_worker_id text, p_lease_seconds integer DEFAULT 30
        ) RETURNS TABLE(
            event_id uuid, event_type text, schema_version text, organization_id uuid,
            decision_id uuid, revision_id uuid, result_version integer, review_id uuid,
            event_version integer, outcome text, fencing_token bigint
        ) LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = creditshield, pg_temp
        AS $$
        BEGIN
            IF current_setting('role', true) IS DISTINCT FROM 'creditshield_worker' THEN
                RAISE EXCEPTION 'worker database role required' USING ERRCODE = '42501';
            END IF;
            IF p_worker_id IS NULL OR length(p_worker_id) = 0 OR length(p_worker_id) > 120
               OR p_lease_seconds IS NULL OR p_lease_seconds < 5 OR p_lease_seconds > 300 THEN
                RAISE EXCEPTION 'invalid outbox lease parameters' USING ERRCODE = '22023';
            END IF;

            -- Ready notifications are current-revision gated; review.created events
            -- are state-version gated. Neither path returns the stored JSON payload.
            WITH stale AS (
                SELECT event.id
                FROM creditshield.outbox_events AS event
                WHERE event.event_type = 'explanation.ready'
                  AND event.status IN ('PENDING','RUNNING')
                  AND (event.status = 'PENDING' OR event.locked_until <= now())
                  AND NOT EXISTS (
                      SELECT 1
                      FROM creditshield.decisions AS decision
                      JOIN creditshield.explanations AS explanation
                        ON explanation.organization_id = decision.organization_id
                       AND explanation.decision_id = decision.id
                       AND explanation.subject_id = event.subject_id
                       AND explanation.revision_id = CASE
                           WHEN event.payload->>'revision_id' ~* (
                               '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-'
                               || '[0-9a-f]{4}-[0-9a-f]{12}$'
                           ) THEN (event.payload->>'revision_id')::uuid
                           ELSE NULL END
                      JOIN creditshield.projections AS projection
                        ON projection.organization_id = explanation.organization_id
                       AND projection.explanation_id = explanation.id
                       AND projection.result_version = explanation.result_version
                       AND projection.mode IN ('FACTS_ONLY','INDEPENDENT','VERIFIED')
                      WHERE decision.organization_id = event.organization_id
                        AND decision.id = CASE
                            WHEN event.payload->>'decision_id' ~* (
                                '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-'
                                || '[0-9a-f]{4}-[0-9a-f]{12}$'
                            ) THEN (event.payload->>'decision_id')::uuid
                            ELSE NULL END
                        AND decision.current_revision_id = explanation.revision_id
                        AND decision.integration_id = event.integration_id
                        AND decision.status = 'ACTIVE'
                        AND explanation.current IS TRUE
                        AND explanation.status IN ('COMPLETED','LIMITED')
                        AND explanation.result_version = CASE
                            WHEN event.payload->>'result_version' ~ '^[1-9][0-9]{0,8}$'
                            THEN (event.payload->>'result_version')::integer
                            ELSE NULL END
                        AND (
                           jsonb_array_length(
                               CASE WHEN jsonb_typeof(projection.projection->'facts') = 'array'
                                    THEN projection.projection->'facts' ELSE '[]'::jsonb END
                           )
                           + jsonb_array_length(
                               CASE
                                   WHEN jsonb_typeof(
                                       projection.projection->'official_reasons'
                                   ) = 'array'
                                   THEN projection.projection->'official_reasons'
                                   ELSE '[]'::jsonb
                               END
                           )
                           + jsonb_array_length(
                               CASE
                                   WHEN jsonb_typeof(
                                       projection.projection->'risk_factors'
                                   ) = 'array'
                                   THEN projection.projection->'risk_factors'
                                   ELSE '[]'::jsonb
                               END
                           )
                       ) > 0
                  )
                ORDER BY event.created_at, event.id
                FOR UPDATE OF event SKIP LOCKED
            )
            UPDATE creditshield.outbox_events AS event
            SET status = 'SUPERSEDED', locked_by = NULL, locked_until = NULL,
                last_error_code = 'STALE_READY_EVENT'
            FROM stale
            WHERE event.id = stale.id;

            WITH stale_reviews AS (
                SELECT event.id
                FROM creditshield.outbox_events AS event
                WHERE event.event_type = 'review.created'
                  AND event.status IN ('PENDING','RUNNING')
                  AND (event.status = 'PENDING' OR event.locked_until <= now())
                  AND NOT EXISTS (
                      SELECT 1
                      FROM creditshield.reviews AS review
                      JOIN creditshield.explanations AS explanation
                        ON explanation.organization_id = review.organization_id
                       AND explanation.id = review.explanation_id
                       AND explanation.subject_id = review.subject_id
                      JOIN creditshield.decisions AS decision
                        ON decision.organization_id = explanation.organization_id
                       AND decision.id = explanation.decision_id
                       AND decision.subject_id = explanation.subject_id
                       AND decision.integration_id = event.integration_id
                      JOIN creditshield.review_events AS review_event
                        ON review_event.organization_id = review.organization_id
                       AND review_event.review_id = review.id
                       AND review_event.subject_id = review.subject_id
                      WHERE review.organization_id = event.organization_id
                        AND review.id = CASE WHEN event.payload->>'review_id' ~* (
                            '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-'
                            || '[0-9a-f]{4}-[0-9a-f]{12}$'
                        ) THEN (event.payload->>'review_id')::uuid END
                        AND review.subject_id = event.subject_id
                        AND explanation.decision_id = CASE
                            WHEN event.payload->>'decision_id' ~* (
                                '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-'
                                || '[0-9a-f]{4}-[0-9a-f]{12}$'
                            ) THEN (event.payload->>'decision_id')::uuid END
                        AND explanation.revision_id = CASE
                            WHEN event.payload->>'revision_id' ~* (
                                '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-'
                                || '[0-9a-f]{4}-[0-9a-f]{12}$'
                            ) THEN (event.payload->>'revision_id')::uuid END
                        AND event.payload->>'state' = 'CREATED'
                        AND review.state = 'CREATED'
                        AND review.state_version = 1
                        AND review_event.event_id = 'review-created:' || review.id::text
                        AND review_event.expected_version = 1
                        AND review_event.resulting_state = 'CREATED'
                  )
                ORDER BY event.created_at, event.id
                FOR UPDATE OF event SKIP LOCKED
            )
            UPDATE creditshield.outbox_events AS event
            SET status = 'SUPERSEDED', locked_by = NULL, locked_until = NULL,
                last_error_code = 'STALE_REVIEW_EVENT'
            FROM stale_reviews
            WHERE event.id = stale_reviews.id;

            -- A crashed final lease is terminalized atomically before a new claim.
            UPDATE creditshield.outbox_events AS event
            SET status = 'DEAD', locked_by = NULL, locked_until = NULL,
                last_error_code = 'MAX_ATTEMPTS_EXCEEDED'
            WHERE event.event_type IN ('explanation.ready','review.created')
              AND event.status = 'RUNNING'
              AND event.locked_until <= now()
              AND event.attempts >= event.max_attempts;

            RETURN QUERY
            WITH ready_candidate AS (
                SELECT event.id, event.event_type, event.schema_version,
                       event.organization_id, decision.id AS decision_id,
                       explanation.revision_id, explanation.result_version,
                       NULL::uuid AS review_id, explanation.result_version AS event_version,
                       'READY'::text AS outcome, event.available_at, event.created_at
                FROM (
                    SELECT source.*,
                           CASE WHEN source.payload->>'decision_id' ~* (
                               '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-'
                               || '[0-9a-f]{4}-[0-9a-f]{12}$'
                           ) THEN (source.payload->>'decision_id')::uuid END AS decision_id,
                           CASE WHEN source.payload->>'revision_id' ~* (
                               '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-'
                               || '[0-9a-f]{4}-[0-9a-f]{12}$'
                           ) THEN (source.payload->>'revision_id')::uuid END AS revision_id,
                           CASE WHEN source.payload->>'result_version' ~ '^[1-9][0-9]{0,8}$'
                               THEN (source.payload->>'result_version')::integer END
                               AS result_version
                    FROM creditshield.outbox_events AS source
                    WHERE source.event_type = 'explanation.ready'
                ) AS event
                JOIN creditshield.organizations AS organization
                  ON organization.id = event.organization_id
                 AND organization.status = 'ACTIVE'
                JOIN creditshield.integrations AS integration
                  ON integration.organization_id = event.organization_id
                 AND integration.id = event.integration_id
                 AND integration.status = 'ACTIVE'
                JOIN creditshield.decisions AS decision
                  ON decision.organization_id = event.organization_id
                 AND decision.id = event.decision_id
                 AND decision.integration_id = event.integration_id
                 AND decision.current_revision_id = event.revision_id
                 AND decision.status = 'ACTIVE'
                JOIN creditshield.explanations AS explanation
                  ON explanation.organization_id = event.organization_id
                 AND explanation.decision_id = decision.id
                 AND explanation.subject_id = event.subject_id
                 AND explanation.revision_id = decision.current_revision_id
                 AND explanation.current IS TRUE
                 AND explanation.status IN ('COMPLETED','LIMITED')
                 AND explanation.result_version = event.result_version
                JOIN creditshield.projections AS projection
                  ON projection.organization_id = explanation.organization_id
                 AND projection.explanation_id = explanation.id
                 AND projection.result_version = explanation.result_version
                 AND projection.mode IN ('FACTS_ONLY','INDEPENDENT','VERIFIED')
                 AND (
                     jsonb_array_length(
                         CASE WHEN jsonb_typeof(projection.projection->'facts') = 'array'
                              THEN projection.projection->'facts' ELSE '[]'::jsonb END
                     )
                     + jsonb_array_length(
                         CASE
                             WHEN jsonb_typeof(projection.projection->'official_reasons') = 'array'
                             THEN projection.projection->'official_reasons' ELSE '[]'::jsonb
                         END
                     )
                     + jsonb_array_length(
                         CASE
                             WHEN jsonb_typeof(projection.projection->'risk_factors') = 'array'
                             THEN projection.projection->'risk_factors' ELSE '[]'::jsonb
                         END
                     )
                 ) > 0
                WHERE event.event_type = 'explanation.ready'
                  AND event.status IN ('PENDING','RUNNING')
                  AND event.attempts < event.max_attempts
                  AND event.available_at <= now()
                  AND (event.status = 'PENDING' OR event.locked_until <= now())
                  AND event.decision_id IS NOT NULL
                  AND event.revision_id IS NOT NULL
                  AND event.result_version IS NOT NULL
                ORDER BY event.available_at, event.created_at, event.id
                LIMIT 1
                FOR SHARE OF organization, integration, decision, explanation
                FOR UPDATE OF event SKIP LOCKED
            ), review_candidate AS (
                SELECT event.id, event.event_type, event.schema_version,
                       event.organization_id, decision.id AS decision_id,
                       explanation.revision_id, NULL::integer AS result_version,
                       review.id AS review_id, review.state_version AS event_version,
                       review.state AS outcome, event.available_at, event.created_at
                FROM creditshield.outbox_events AS event
                JOIN creditshield.organizations AS organization
                  ON organization.id = event.organization_id
                 AND organization.status = 'ACTIVE'
                JOIN creditshield.integrations AS integration
                  ON integration.organization_id = event.organization_id
                 AND integration.id = event.integration_id
                 AND integration.status = 'ACTIVE'
                JOIN creditshield.reviews AS review
                  ON review.organization_id = event.organization_id
                 AND review.id = CASE WHEN event.payload->>'review_id' ~* (
                     '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-'
                     || '[0-9a-f]{4}-[0-9a-f]{12}$'
                 ) THEN (event.payload->>'review_id')::uuid END
                 AND review.subject_id = event.subject_id
                 AND review.state = 'CREATED'
                 AND review.state_version = 1
                JOIN creditshield.explanations AS explanation
                  ON explanation.organization_id = review.organization_id
                 AND explanation.id = review.explanation_id
                 AND explanation.subject_id = review.subject_id
                 AND explanation.decision_id = CASE
                     WHEN event.payload->>'decision_id' ~* (
                         '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-'
                         || '[0-9a-f]{4}-[0-9a-f]{12}$'
                     ) THEN (event.payload->>'decision_id')::uuid END
                 AND explanation.revision_id = CASE
                     WHEN event.payload->>'revision_id' ~* (
                         '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-'
                         || '[0-9a-f]{4}-[0-9a-f]{12}$'
                     ) THEN (event.payload->>'revision_id')::uuid END
                JOIN creditshield.decisions AS decision
                  ON decision.organization_id = explanation.organization_id
                 AND decision.id = explanation.decision_id
                 AND decision.subject_id = explanation.subject_id
                 AND decision.integration_id = event.integration_id
                 AND decision.status = 'ACTIVE'
                JOIN creditshield.review_events AS review_event
                  ON review_event.organization_id = review.organization_id
                 AND review_event.review_id = review.id
                 AND review_event.subject_id = review.subject_id
                 AND review_event.event_id = 'review-created:' || review.id::text
                 AND review_event.expected_version = 1
                 AND review_event.resulting_state = 'CREATED'
                WHERE event.event_type = 'review.created'
                  AND event.status IN ('PENDING','RUNNING')
                  AND event.attempts < event.max_attempts
                  AND event.available_at <= now()
                  AND (event.status = 'PENDING' OR event.locked_until <= now())
                  AND event.payload->>'state' = 'CREATED'
                ORDER BY event.available_at, event.created_at, event.id
                LIMIT 1
                FOR SHARE OF organization, integration, review, explanation, decision
                FOR UPDATE OF event SKIP LOCKED
            ), candidate AS (
                SELECT * FROM ready_candidate
                UNION ALL
                SELECT * FROM review_candidate
                ORDER BY available_at, created_at, id
                LIMIT 1
            ), claimed AS (
                UPDATE creditshield.outbox_events AS event
                SET status = 'RUNNING', attempts = event.attempts + 1,
                    locked_by = p_worker_id,
                    locked_until = now() + make_interval(secs => p_lease_seconds),
                    fencing_token = event.fencing_token + 1
                FROM candidate
                WHERE event.id = candidate.id
                RETURNING event.event_id, candidate.event_type, event.schema_version,
                          event.organization_id, candidate.decision_id,
                          candidate.revision_id, candidate.result_version,
                          candidate.review_id, candidate.event_version,
                          candidate.outcome, event.fencing_token
            )
            SELECT claimed.event_id, claimed.event_type::text, claimed.schema_version::text,
                   claimed.organization_id, claimed.decision_id, claimed.revision_id,
                   claimed.result_version, claimed.review_id, claimed.event_version,
                   claimed.outcome, claimed.fencing_token
            FROM claimed;
        END;
        $$
        """
    )

    op.execute(
        """
        CREATE FUNCTION creditshield.complete_outbox_event(
            p_event_id uuid, p_worker_id text, p_fencing_token bigint,
            p_delivered boolean, p_error_code text DEFAULT NULL
        ) RETURNS text LANGUAGE plpgsql VOLATILE SECURITY DEFINER
        SET search_path = creditshield, pg_temp
        AS $$
        DECLARE
            v_event creditshield.outbox_events%ROWTYPE;
            v_status text;
        BEGIN
            IF current_setting('role', true) IS DISTINCT FROM 'creditshield_worker' THEN
                RAISE EXCEPTION 'worker database role required' USING ERRCODE = '42501';
            END IF;
            IF p_event_id IS NULL OR p_worker_id IS NULL OR length(p_worker_id) = 0
               OR p_fencing_token IS NULL OR p_fencing_token < 1
               OR p_delivered IS NULL THEN
                RAISE EXCEPTION 'invalid outbox completion parameters' USING ERRCODE = '22023';
            END IF;
            IF NOT p_delivered AND (
                p_error_code IS NULL OR p_error_code NOT IN
                    ('SINK_TRANSIENT_FAILURE','SINK_FAILURE','SINK_TIMEOUT')
            ) THEN
                RAISE EXCEPTION 'invalid outbox error code' USING ERRCODE = '22023';
            END IF;

            SELECT * INTO v_event
            FROM creditshield.outbox_events AS event
            WHERE event.event_id = p_event_id
              AND event.status = 'RUNNING'
              AND event.locked_by = p_worker_id
              AND event.fencing_token = p_fencing_token
              AND event.locked_until > now()
            FOR UPDATE;
            IF NOT FOUND THEN
                RAISE EXCEPTION 'outbox lease is stale' USING ERRCODE = '40001';
            END IF;

            IF p_delivered AND (
                (
                    v_event.event_type = 'explanation.ready'
                    AND EXISTS (
                SELECT 1
                FROM creditshield.decisions AS decision
                JOIN creditshield.organizations AS organization
                  ON organization.id = decision.organization_id
                 AND organization.status = 'ACTIVE'
                JOIN creditshield.integrations AS integration
                  ON integration.organization_id = decision.organization_id
                 AND integration.id = decision.integration_id
                 AND integration.status = 'ACTIVE'
                JOIN creditshield.explanations AS explanation
                  ON explanation.organization_id = decision.organization_id
                 AND explanation.decision_id = decision.id
                 AND explanation.subject_id = v_event.subject_id
                 AND explanation.revision_id = decision.current_revision_id
                 AND explanation.current IS TRUE
                 AND explanation.status IN ('COMPLETED','LIMITED')
                 AND explanation.result_version = (v_event.payload->>'result_version')::integer
                JOIN creditshield.projections AS projection
                  ON projection.organization_id = explanation.organization_id
                 AND projection.explanation_id = explanation.id
                 AND projection.result_version = explanation.result_version
                 AND projection.mode IN ('FACTS_ONLY','INDEPENDENT','VERIFIED')
                 AND (
                     jsonb_array_length(
                         CASE WHEN jsonb_typeof(projection.projection->'facts') = 'array'
                              THEN projection.projection->'facts' ELSE '[]'::jsonb END
                     )
                     + jsonb_array_length(
                         CASE
                             WHEN jsonb_typeof(projection.projection->'official_reasons') = 'array'
                             THEN projection.projection->'official_reasons' ELSE '[]'::jsonb
                         END
                     )
                     + jsonb_array_length(
                         CASE
                             WHEN jsonb_typeof(projection.projection->'risk_factors') = 'array'
                             THEN projection.projection->'risk_factors' ELSE '[]'::jsonb
                         END
                     )
                 ) > 0
                WHERE decision.organization_id = v_event.organization_id
                  AND decision.id = (v_event.payload->>'decision_id')::uuid
                  AND decision.integration_id = v_event.integration_id
                  AND decision.current_revision_id = (v_event.payload->>'revision_id')::uuid
                  AND decision.status = 'ACTIVE'
                    )
                )
                OR (
                    v_event.event_type = 'review.created'
                    AND EXISTS (
                        SELECT 1
                        FROM creditshield.reviews AS review
                        JOIN creditshield.explanations AS explanation
                          ON explanation.organization_id = review.organization_id
                         AND explanation.id = review.explanation_id
                         AND explanation.subject_id = review.subject_id
                        JOIN creditshield.decisions AS decision
                          ON decision.organization_id = explanation.organization_id
                         AND decision.id = explanation.decision_id
                         AND decision.subject_id = explanation.subject_id
                         AND decision.integration_id = v_event.integration_id
                         AND decision.status = 'ACTIVE'
                        JOIN creditshield.organizations AS organization
                          ON organization.id = decision.organization_id
                         AND organization.status = 'ACTIVE'
                        JOIN creditshield.integrations AS integration
                          ON integration.organization_id = decision.organization_id
                         AND integration.id = decision.integration_id
                         AND integration.status = 'ACTIVE'
                        JOIN creditshield.review_events AS review_event
                          ON review_event.organization_id = review.organization_id
                         AND review_event.review_id = review.id
                         AND review_event.subject_id = review.subject_id
                         AND review_event.event_id = 'review-created:' || review.id::text
                         AND review_event.expected_version = 1
                         AND review_event.resulting_state = 'CREATED'
                        WHERE review.organization_id = v_event.organization_id
                          AND review.id = (v_event.payload->>'review_id')::uuid
                          AND review.subject_id = v_event.subject_id
                          AND review.state = 'CREATED'
                          AND review.state_version = 1
                          AND explanation.decision_id =
                              (v_event.payload->>'decision_id')::uuid
                          AND explanation.revision_id =
                              (v_event.payload->>'revision_id')::uuid
                          AND v_event.payload->>'state' = 'CREATED'
                    )
                )
            ) THEN
                v_status := 'DELIVERED';
                UPDATE creditshield.outbox_events
                SET status = v_status, delivered_at = now(),
                    locked_by = NULL, locked_until = NULL, last_error_code = NULL
                WHERE id = v_event.id;
            ELSIF p_delivered THEN
                v_status := 'SUPERSEDED';
                UPDATE creditshield.outbox_events
                SET status = v_status, locked_by = NULL, locked_until = NULL,
                    last_error_code = CASE WHEN v_event.event_type = 'review.created'
                                           THEN 'STALE_REVIEW_EVENT'
                                           ELSE 'STALE_READY_EVENT' END
                WHERE id = v_event.id;
            ELSIF v_event.attempts >= v_event.max_attempts THEN
                v_status := 'DEAD';
                UPDATE creditshield.outbox_events
                SET status = v_status, locked_by = NULL, locked_until = NULL,
                    last_error_code = 'MAX_ATTEMPTS_EXCEEDED'
                WHERE id = v_event.id;
            ELSE
                v_status := 'PENDING';
                UPDATE creditshield.outbox_events
                SET status = v_status,
                    available_at = now() + make_interval(
                        secs => LEAST(3600, 5 * power(2, LEAST(attempts - 1, 10)))::integer
                    ),
                    locked_by = NULL, locked_until = NULL,
                    last_error_code = p_error_code
                WHERE id = v_event.id;
            END IF;
            RETURN v_status;
        END;
        $$
        """
    )

    op.execute(
        "REVOKE ALL ON FUNCTION creditshield.claim_next_outbox_event(text,integer) "
        "FROM PUBLIC, creditshield_api, creditshield_key_admin"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION creditshield.claim_next_outbox_event(text,integer) "
        "TO creditshield_worker"
    )
    op.execute(
        "REVOKE ALL ON FUNCTION creditshield.complete_outbox_event(uuid,text,bigint,boolean,text) "
        "FROM PUBLIC, creditshield_api, creditshield_key_admin"
    )
    op.execute(
        "GRANT EXECUTE ON FUNCTION "
        "creditshield.complete_outbox_event(uuid,text,bigint,boolean,text) "
        "TO creditshield_worker"
    )
    # API can append events in its existing atomic business transactions but cannot read them.
    op.execute(
        "REVOKE SELECT, UPDATE, DELETE, TRUNCATE "
        "ON creditshield.outbox_events FROM creditshield_api"
    )
    # Existing API workflows read only the generated row ID after inserting an event.
    op.execute("GRANT SELECT (id) ON creditshield.outbox_events TO creditshield_api")
    # Worker receives no direct table access; only the two narrow SECURITY DEFINER functions.
    op.execute("REVOKE ALL ON creditshield.outbox_events FROM creditshield_worker")
    scope_predicate = (
        "organization_id = creditshield.current_organization_id() "
        "AND integration_id = creditshield.current_integration_id() "
        "AND subject_id IS NOT DISTINCT FROM creditshield.current_subject_id()"
    )
    op.execute("DROP POLICY tenant_scope ON creditshield.outbox_events")
    op.execute(
        "CREATE POLICY tenant_scope ON creditshield.outbox_events "
        f"USING ({scope_predicate}) WITH CHECK ({scope_predicate} AND "
        "(current_setting('role', true) <> 'creditshield_api' "
        "OR event_type = 'review.created'))"
    )


def downgrade() -> None:
    op.execute("GRANT SELECT ON creditshield.outbox_events TO creditshield_worker")
    op.execute("GRANT SELECT, INSERT ON creditshield.outbox_events TO creditshield_api")
    scope_predicate = (
        "organization_id = creditshield.current_organization_id() "
        "AND integration_id = creditshield.current_integration_id() "
        "AND subject_id IS NOT DISTINCT FROM creditshield.current_subject_id()"
    )
    op.execute("DROP POLICY tenant_scope ON creditshield.outbox_events")
    op.execute(
        "CREATE POLICY tenant_scope ON creditshield.outbox_events "
        f"USING ({scope_predicate}) WITH CHECK ({scope_predicate})"
    )
    op.execute(
        "REVOKE EXECUTE ON FUNCTION "
        "creditshield.complete_outbox_event(uuid,text,bigint,boolean,text) "
        "FROM PUBLIC, creditshield_api, creditshield_worker, creditshield_key_admin"
    )
    op.execute("DROP FUNCTION creditshield.complete_outbox_event(uuid,text,bigint,boolean,text)")
    op.execute(
        "REVOKE EXECUTE ON FUNCTION creditshield.claim_next_outbox_event(text,integer) "
        "FROM PUBLIC, creditshield_api, creditshield_worker, creditshield_key_admin"
    )
    op.execute("DROP FUNCTION creditshield.claim_next_outbox_event(text,integer)")
    op.drop_index("ix_outbox_dispatch_claim", table_name="outbox_events", schema="creditshield")
    op.execute(
        "ALTER TABLE creditshield.outbox_events DROP CONSTRAINT ck_outbox_events_attempts_valid"
    )
    op.execute(
        "ALTER TABLE creditshield.outbox_events DROP CONSTRAINT ck_outbox_events_status_valid"
    )
    op.execute(
        "ALTER TABLE creditshield.outbox_events "
        "ADD CONSTRAINT ck_outbox_events_status_valid "
        "CHECK (status IN ('PENDING','DELIVERED','DEAD'))"
    )
    op.execute(
        "ALTER TABLE creditshield.outbox_events "
        "DROP COLUMN last_error_code, DROP COLUMN fencing_token, DROP COLUMN locked_until, "
        "DROP COLUMN locked_by, DROP COLUMN max_attempts"
    )
