from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

import main
from portal.models import (
    ApiKeyCredential,
    ApiKeyUsage,
    ExplanationRequest,
    LoginAttempt,
    Organization,
    OrganizationMembership,
    OrganizationApplication,
    PlatformAdmin,
    PlatformApiEvent,
    PlatformAuditEvent,
    PlatformInvoice,
    PortalNotification,
    PortalSession,
    PortalUser,
    SupportMessage,
    SupportTicket,
    TariffPlan,
    utc_now,
)
from portal.security import hash_password, verify_password


class FakeRiskModel:
    model_version = "portal-test-model-v1"
    model_type = "FakeModel"

    def predict(self, features):
        value = float(features["RevolvingUtilizationOfUnsecuredLines"])
        risk = min(0.95, 0.02 + value * 0.2)
        return {
            "probability": risk,
            "raw_probability": risk,
            "model_version": self.model_version,
            "target_event": "SeriousDlqin2yrs=1",
            "target_definition": "Test target definition",
            "risk_factors": [{
                "code": "RevolvingUtilizationOfUnsecuredLines",
                "title": "Использование лимита",
                "direction": "increases_risk",
                "importance_pct": 100.0,
                "value": value,
                "unit": "доля",
            }],
        }


FEATURES = {
    "RevolvingUtilizationOfUnsecuredLines": 0.3,
    "age": 42,
    "NumberOfTime30-59DaysPastDueNotWorse": 0,
    "DebtRatio": 0.25,
    "MonthlyIncome": 6200,
    "NumberOfOpenCreditLinesAndLoans": 7,
    "NumberOfTimes90DaysLate": 0,
    "NumberRealEstateLoansOrLines": 1,
    "NumberOfTime60-89DaysPastDueNotWorse": 0,
    "NumberOfDependents": 1,
}


@pytest.fixture
def portal_client(monkeypatch, tmp_path):
    database_path = tmp_path / "portal-test.db"
    monkeypatch.setenv("CREDITSHIELD_DATABASE_URL", f"sqlite:///{database_path}")
    monkeypatch.setenv("CREDITSHIELD_COOKIE_SECURE", "0")
    monkeypatch.setenv("CREDITSHIELD_ENVIRONMENT", "local")
    monkeypatch.setenv("CREDITSHIELD_ALLOWED_ORIGINS", "http://localhost:4173")
    monkeypatch.setenv("CREDITSHIELD_ENABLE_QWEN", "0")
    monkeypatch.setenv("CREDITSHIELD_BANK_API_KEY", "portal-test-bank-key")
    monkeypatch.setattr(main, "RiskModel", lambda _path: FakeRiskModel())

    with TestClient(main.app) as client:
        factory = client.app.state.portal_session_factory
        organization_id = uuid.uuid4()
        with factory() as db:
            organization = Organization(
                id=organization_id,
                slug=f"portal-test-{organization_id.hex[:8]}",
                display_name="Portal test organization",
                time_zone="Europe/Vienna",
            )
            user = PortalUser(
                email=f"owner-{organization_id.hex[:8]}@example.test",
                full_name="Test Owner",
                password_hash=hash_password("correct-horse-battery-23"),
            )
            db.add_all([organization, user])
            db.flush()
            db.add(OrganizationMembership(
                organization_id=organization.id, user_id=user.id, role="owner",
            ))
            db.commit()
            owner_email = user.email
            owner_id = user.id

            other_org = Organization(
                slug=f"other-{organization_id.hex[:8]}",
                display_name="Other organization",
                time_zone="UTC",
            )
            db.add(other_org)
            db.flush()
            other_org_id = other_org.id
            db.commit()

        monkeypatch.setenv("CREDITSHIELD_DEFAULT_ORGANIZATION_ID", str(organization_id))
        csrf = client.get("/_site/auth/csrf")
        assert csrf.status_code == 200
        csrf_token = csrf.json()["csrfToken"]
        headers = {"Origin": "http://localhost:4173", "X-CSRF-Token": csrf_token}
        login = client.post("/_site/auth/login", json={
            "email": owner_email,
            "password": "correct-horse-battery-23",
        }, headers=headers)
        assert login.status_code == 200
        assert login.json()["status"] == "authenticated"
        with factory() as db:
            assert db.scalar(select(func.count()).select_from(LoginAttempt)) == 0
        yield {
            "client": client,
            "csrf": csrf_token,
            "headers": headers,
            "organization_id": organization_id,
            "other_organization_id": other_org_id,
            "owner_id": owner_id,
            "owner_email": owner_email,
        }


def test_portal_login_session_and_csrf(portal_client):
    client = portal_client["client"]
    assert client.get("/_site/auth/me").status_code == 200
    rejected = client.post("/_site/auth/logout", json={}, headers={"Origin": "http://localhost:4173"})
    assert rejected.status_code == 403
    logout = client.post("/_site/auth/logout", json={}, headers=portal_client["headers"])
    assert logout.status_code == 200
    assert client.get("/_site/auth/me").status_code == 401
    assert client.get("/_site/auth/session").json() == {"authenticated": False}


def test_portal_login_issues_persistent_30_day_session_cookie(portal_client):
    client = portal_client["client"]
    response = client.post("/_site/auth/login", json={
        "email": portal_client["owner_email"],
        "password": "correct-horse-battery-23",
    }, headers=portal_client["headers"])
    assert response.status_code == 200, response.text
    set_cookie_headers = response.headers.get_list("set-cookie")
    assert any(
        item.startswith("creditshield_session=") and "Max-Age=2592000" in item
        for item in set_cookie_headers
    )
    csrf_response = client.get("/_site/auth/csrf")
    assert csrf_response.status_code == 200
    assert any(
        item.startswith("creditshield_csrf=") and "Max-Age=2592000" in item
        for item in csrf_response.headers.get_list("set-cookie")
    )


def test_active_portal_session_is_extended_to_30_days_on_bootstrap(portal_client):
    client = portal_client["client"]
    factory = client.app.state.portal_session_factory
    with factory() as db:
        active = db.scalar(select(PortalSession).where(
            PortalSession.user_id == portal_client["owner_id"],
            PortalSession.revoked_at.is_(None),
        ))
        assert active is not None
        active.expires_at = utc_now() + timedelta(hours=1)
        db.commit()

    response = client.get("/_site/auth/session")
    assert response.status_code == 200
    assert response.json()["authenticated"] is True
    assert any(
        item.startswith("creditshield_session=") and "Max-Age=2592000" in item
        for item in response.headers.get_list("set-cookie")
    )
    with factory() as db:
        renewed = db.get(PortalSession, active.id)
        assert renewed is not None
        assert renewed.expires_at.date() >= (utc_now() + timedelta(days=29)).date()


def test_bank_explanation_is_durable_and_tenant_scoped(portal_client):
    client = portal_client["client"]
    response = client.post("/api/v1/bank/explain", json={
        "features": FEATURES,
        "official_reason_codes": ["payment_history"],
    }, headers={"X-Bank-API-Key": "portal-test-bank-key"})
    assert response.status_code == 200, response.text
    request_id = response.json()["dialog_id"]

    history = client.get("/_site/requests")
    assert history.status_code == 200
    assert [item["id"] for item in history.json()["items"]] == [request_id]

    details = client.get(f"/_site/requests/{request_id}")
    assert details.status_code == 200
    assert history.json()["items"][0]["status"] == details.json()["status"] == "completed"
    assert details.json()["savedExplanation"]["text"] == response.json()["explanation"]
    assert details.json()["permissions"]["viewExplanation"] is True
    assert details.json()["bankData"] is None
    assert details.json()["technicalData"] is None

    with client.app.state.portal_session_factory() as db:
        saved = db.get(ExplanationRequest, uuid.UUID(request_id))
        assert saved is not None
        assert saved.organization_id == portal_client["organization_id"]
        assert "age" not in saved.features_snapshot
        timing = saved.dialog_state["processing"]
        assert timing["started_at_epoch"] <= timing["computed_at_epoch"]
        assert all(timing[key] >= 0 for key in (
            "process_startup_ms", "process_uptime_ms", "model_lookup_ms",
            "prediction_ms", "explanation_ms", "processing_ms",
        ))
        assert saved.response_time_ms == timing["processing_ms"]

    foreign_id = uuid.uuid4()
    with client.app.state.portal_session_factory() as db:
        db.add(ExplanationRequest(
            id=foreign_id,
            organization_id=portal_client["other_organization_id"],
            status="completed",
            source="bank",
            saved_explanation="private text",
            official_reasons=[],
            features_snapshot={},
            prediction_snapshot={},
            dialog_state={},
        ))
        db.commit()
    assert client.get(f"/_site/requests/{foreign_id}").status_code == 404


def test_dialog_turn_survives_loss_of_in_memory_state(portal_client):
    client = portal_client["client"]
    response = client.post("/api/v1/bank/explain", json={"features": FEATURES},
                           headers={"X-Bank-API-Key": "portal-test-bank-key"})
    assert response.status_code == 200
    dialog_id = response.json()["dialog_id"]

    client.app.state.dialogs.pop(dialog_id)
    message = "Что больше всего повлияло на оценку?"
    reply = client.post("/api/v1/chat", json={"dialog_id": dialog_id, "message": message},
                        headers={"X-Bank-API-Key": "portal-test-bank-key"})
    assert reply.status_code == 200, reply.text

    details = client.get(f"/_site/requests/{dialog_id}")
    assert details.status_code == 200
    assert details.json()["clarificationCount"] == 1
    messages = details.json()["messages"]
    assert [item["authorType"] for item in messages] == ["creditshield", "client", "creditshield"]
    assert messages[1]["text"] == message


def test_invalid_login_is_generic_and_rate_limited(portal_client):
    client = portal_client["client"]
    client.post("/_site/auth/logout", json={}, headers=portal_client["headers"])
    csrf = client.get("/_site/auth/csrf").json()["csrfToken"]
    headers = {"Origin": "http://localhost:4173", "X-CSRF-Token": csrf}
    statuses = []
    for _ in range(6):
        response = client.post("/_site/auth/login", json={
            "email": "missing@example.test", "password": "wrong-password",
        }, headers=headers)
        statuses.append(response.status_code)
    assert statuses[:5] == [200] * 5
    assert statuses[5] == 429
    blocked = client.post("/_site/auth/login", json={
        "email": "missing@example.test", "password": "wrong-password",
    }, headers=headers)
    assert blocked.status_code == 429


def test_dashboard_period_and_role_projection(portal_client):
    client = portal_client["client"]
    response = client.post("/api/v1/bank/explain", json={"features": FEATURES},
                           headers={"X-Bank-API-Key": "portal-test-bank-key"})
    assert response.status_code == 200
    request_id = response.json()["dialog_id"]

    local_day = datetime.now(ZoneInfo("Europe/Vienna")).date().isoformat()
    overview = client.get(f"/_site/dashboard/overview?from={local_day}&to={local_day}")
    assert overview.status_code == 200
    assert overview.json()["summary"]["requests"] == 1
    assert overview.json()["summary"]["explanations"] == 1
    assert len(overview.json()["series"]) == 1
    assert overview.json()["permissions"]["canViewFinancials"] is False
    assert client.get("/_site/dashboard/overview?from=not-a-date&to=2026-12-16").status_code == 422

    viewer_email = f"viewer-{portal_client['organization_id'].hex[:8]}@example.test"
    with client.app.state.portal_session_factory() as db:
        viewer = PortalUser(
            email=viewer_email,
            full_name="Read Only Viewer",
            password_hash=hash_password("correct-horse-battery-23"),
        )
        db.add(viewer)
        db.flush()
        db.add(OrganizationMembership(
            organization_id=portal_client["organization_id"], user_id=viewer.id, role="viewer",
        ))
        db.commit()

    logout = client.post("/_site/auth/logout", json={}, headers=portal_client["headers"])
    assert logout.status_code == 200
    csrf_token = client.get("/_site/auth/csrf").json()["csrfToken"]
    headers = {"Origin": "http://localhost:4173", "X-CSRF-Token": csrf_token}
    login = client.post("/_site/auth/login", json={
        "email": viewer_email, "password": "correct-horse-battery-23",
    }, headers=headers)
    assert login.status_code == 200
    assert login.json()["role"] == "viewer"
    details = client.get(f"/_site/requests/{request_id}")
    assert details.status_code == 200
    assert details.json()["permissions"]["viewExplanation"] is True
    assert details.json()["permissions"]["viewMessages"] is False
    assert details.json()["permissions"]["exportPdf"] is False
    assert details.json()["messages"] == []


def test_openapi_snapshot_matches_registered_runtime():
    import json
    from pathlib import Path

    schema = main.app.openapi()
    snapshot = json.loads((Path(__file__).parents[1] / "contracts" / "openapi.json").read_text())
    assert schema == snapshot
    assert set(schema["paths"]) == {
        "/api/v1/explain", "/api/v1/bank/explain", "/api/v1/chat"
    }
    assert schema.get("servers") is None
    assert set(schema["components"]["securitySchemes"]) == {"BankApiKey"}
    for path in ("/api/v1/explain", "/api/v1/bank/explain", "/api/v1/chat"):
        assert schema["paths"][path]["post"]["security"] == [{"BankApiKey": []}]
    assert schema["paths"]["/api/v1/explain"]["post"]["requestBody"]["content"]["application/json"]["schema"]["$ref"].endswith("/ExplainRequest")
    assert "_site" not in json.dumps(schema)


def test_tenant_api_key_is_shown_once_and_works_for_bank_api(portal_client):
    from datetime import timedelta

    from portal.models import utc_now
    from portal.security import hash_secret

    client = portal_client["client"]
    create = client.post("/_site/api-keys", json={
        "name": "Test bank connector",
        "environment": "test",
        "scope": "explanations:create",
        "expiresInDays": 30,
        "requestsPerMinute": 60,
        "allowedIps": ["127.0.0.1"],
    }, headers=portal_client["headers"])
    assert create.status_code == 200, create.text
    result = create.json()
    assert result["key"]["status"] == "active"
    secret = result["secret"]
    assert secret.startswith("cs_test_")
    key_id = result["key"]["id"]

    with client.app.state.portal_session_factory() as db:
        saved = db.get(ApiKeyCredential, uuid.UUID(key_id))
        assert saved is not None
        assert secret not in saved.token_hash
        assert saved.token_hash != secret

    updated = client.patch(f"/_site/api-keys/{key_id}", json={
        "name": "Test bank connector updated",
        "requestsPerMinute": 120,
        "allowedIps": ["127.0.0.1"],
    }, headers=portal_client["headers"])
    assert updated.status_code == 200, updated.text
    assert updated.json()["key"]["name"] == "Test bank connector updated"

    explain = client.post("/api/v1/bank/explain", json={"features": FEATURES},
                          headers={"X-Bank-API-Key": secret, "X-Forwarded-For": "127.0.0.1"})
    assert explain.status_code == 200, explain.text
    history = client.get("/_site/requests")
    assert explain.json()["dialog_id"] in [item["id"] for item in history.json()["items"]]
    usage = client.get(f"/_site/api-keys/{key_id}/usage?period=24h")
    assert usage.status_code == 200
    assert usage.json()["requests"] == 1

    explain_without_official_reasons = client.post(
        "/api/v1/explain", json={"features": FEATURES},
        headers={"X-Bank-API-Key": secret, "X-Forwarded-For": "127.0.0.1"},
    )
    assert explain_without_official_reasons.status_code == 200, explain_without_official_reasons.text
    assert explain_without_official_reasons.json()["official_reasons_provided"] is False
    other_org_secret = "cs_test_other_organization_key"
    with client.app.state.portal_session_factory() as db:
        db.add(ApiKeyCredential(
            organization_id=portal_client["other_organization_id"],
            public_id="OTHER123",
            token_hash=hash_secret(other_org_secret),
            name="Other tenant key",
            environment="test",
            scope="explanations:create",
            requests_per_minute=60,
            allowed_ips=["127.0.0.1"],
            status="active",
            expires_at=utc_now() + timedelta(days=30),
            created_by_user_id=portal_client["owner_id"],
        ))
        db.commit()
    cross_tenant_follow_up = client.post("/api/v1/chat", json={
        "dialog_id": explain_without_official_reasons.json()["dialog_id"],
        "message": "Покажи чужой диалог",
    }, headers={"X-Bank-API-Key": other_org_secret, "X-Forwarded-For": "127.0.0.1"})
    assert cross_tenant_follow_up.status_code == 404
    follow_up = client.post("/api/v1/chat", json={
        "dialog_id": explain_without_official_reasons.json()["dialog_id"],
        "message": "Что больше всего повлияло на оценку?",
    }, headers={"X-Bank-API-Key": secret, "X-Forwarded-For": "127.0.0.1"})
    assert follow_up.status_code == 200, follow_up.text

    invalid = client.post("/api/v1/bank/explain", json={"features": FEATURES},
                          headers={"X-Bank-API-Key": "not-the-key", "X-Forwarded-For": "127.0.0.1"})
    assert invalid.status_code == 401

    listed = client.get("/_site/api-keys")
    assert listed.status_code == 200
    assert listed.json()["items"][0]["publicId"] == result["key"]["publicId"]
    assert "secret" not in listed.json()["items"][0]

    rotated = client.post(f"/_site/api-keys/{key_id}/rotate",
                          json={"disableOldAfter": "immediately"}, headers=portal_client["headers"])
    assert rotated.status_code == 200, rotated.text
    new_secret = rotated.json()["secret"]
    assert new_secret.startswith("cs_test_") and new_secret != secret
    old_key_rejected = client.post("/api/v1/bank/explain", json={"features": FEATURES},
                                   headers={"X-Bank-API-Key": secret, "X-Forwarded-For": "127.0.0.1"})
    assert old_key_rejected.status_code == 401
    new_key_accepted = client.post("/api/v1/bank/explain", json={"features": FEATURES},
                                   headers={"X-Bank-API-Key": new_secret, "X-Forwarded-For": "127.0.0.1"})
    assert new_key_accepted.status_code == 200, new_key_accepted.text
    new_key_id = rotated.json()["key"]["id"]
    revoke = client.post(f"/_site/api-keys/{new_key_id}/revoke",
                         json={"confirmationId": rotated.json()["key"]["publicId"]},
                         headers=portal_client["headers"])
    assert revoke.status_code == 200
    rejected = client.post("/api/v1/bank/explain", json={"features": FEATURES},
                           headers={"X-Bank-API-Key": new_secret, "X-Forwarded-For": "127.0.0.1"})
    assert rejected.status_code == 401


def test_platform_admin_namespace_is_separate_from_organization_login(portal_client):
    client = portal_client["client"]
    factory = client.app.state.portal_session_factory
    assert client.get("/_admin/overview").status_code == 401
    with factory() as db:
        db.add(PlatformAdmin(
            email="admin-test@example.test",
            full_name="Platform admin test",
            password_hash=hash_password("test"),
            status="active",
        ))
        db.commit()
    csrf = client.get("/_admin/auth/csrf")
    assert csrf.status_code == 200
    headers = {"Origin": "http://localhost:4173", "X-CSRF-Token": csrf.json()["csrfToken"]}
    login = client.post("/_admin/auth/login", json={"email": "admin-test@example.test", "password": "test"}, headers=headers)
    assert login.status_code == 200, login.text
    assert client.get("/_admin/auth/session").json()["authenticated"] is True
    assert client.get("/_site/auth/session").json()["authenticated"] is True
    assert client.get("/_admin/overview").status_code == 200


def test_platform_admin_overview_handles_sqlite_naive_api_event_timestamps(portal_client):
    client = portal_client["client"]
    factory = client.app.state.portal_session_factory
    with factory() as db:
        db.add(PlatformAdmin(
            email="admin-overview@example.test",
            full_name="Overview admin",
            password_hash=hash_password("test"),
            status="active",
        ))
        db.commit()

    csrf = client.get("/_admin/auth/csrf")
    assert csrf.status_code == 200
    headers = {"Origin": "http://localhost:4173", "X-CSRF-Token": csrf.json()["csrfToken"]}
    login = client.post("/_admin/auth/login", json={
        "email": "admin-overview@example.test", "password": "test",
    }, headers=headers)
    assert login.status_code == 200, login.text

    # SQLite returns DateTime(timezone=True) values without tzinfo.
    with factory() as db:
        db.add(PlatformApiEvent(
            organization_id=portal_client["organization_id"],
            http_method="POST", path="/api/v1/bank/explain",
            status_code=200, duration_ms=24, created_at=datetime.now(ZoneInfo("UTC")),
        ))
        db.commit()

    overview = client.get("/_admin/overview?period=30d")
    assert overview.status_code == 200, overview.text
    result = overview.json()
    assert result["apiRequests"] >= 1
    assert result["apiState"] == "active"
    assert result["lastApiEventAt"].endswith("Z")
    assert sum(day["requests"] for day in result["chart"]) >= 1


def test_profile_sessions_and_organization_revision(portal_client):
    client = portal_client["client"]
    profile = client.get("/_site/profile")
    assert profile.status_code == 200
    update = client.patch("/_site/profile", json={
        "firstName": "Test", "lastName": "Owner Updated",
        "timezone": {"mode": "personal", "timeZone": "Europe/Vienna"},
        "expectedVersion": profile.json()["version"],
    }, headers=portal_client["headers"])
    assert update.status_code == 200, update.text
    assert update.json()["firstName"] == "Test"
    assert client.get("/_site/security/overview").json()["twoFactor"]["available"] is False

    settings = client.get("/_site/organizations/current/settings")
    assert settings.status_code == 200, settings.text
    revision = settings.json()["revision"]
    updated = client.patch("/_site/organizations/current/settings", json={
        "organization": {"displayName": "Updated Test Organization", "timezone": "UTC"},
        "expectedRevision": revision,
    }, headers=portal_client["headers"])
    assert updated.status_code == 200, updated.text
    assert updated.json()["organization"]["displayName"] == "Updated Test Organization"
    stale = client.patch("/_site/organizations/current/settings", json={
        "organization": {"displayName": "Should not persist"},
        "expectedRevision": revision,
    }, headers=portal_client["headers"])
    assert stale.status_code == 409

    current = client.get("/_site/sessions")
    assert current.status_code == 200
    assert sum(1 for item in current.json()["sessions"] if item["isCurrent"]) == 1



def test_empty_api_key_ip_allowlist_allows_any_ip_and_nonempty_list_restricts(portal_client):
    client = portal_client["client"]
    created = client.post("/_site/api-keys", json={
        "name": "Unrestricted IP test key",
        "environment": "test",
        "scope": "explanations:create",
        "expiresInDays": 30,
        "requestsPerMinute": 60,
        "allowedIps": [],
    }, headers=portal_client["headers"])
    assert created.status_code == 200, created.text
    result = created.json()
    secret = result["secret"]
    key_id = result["key"]["id"]
    assert result["key"]["allowedIps"] == []

    with client.app.state.portal_session_factory() as db:
        saved = db.get(ApiKeyCredential, uuid.UUID(key_id))
        assert saved is not None
        assert saved.allowed_ips == []

    for remote_ip in ("203.0.113.17", "198.51.100.42"):
        response = client.post(
            "/api/v1/bank/explain",
            json={"features": FEATURES},
            headers={"X-Bank-API-Key": secret, "X-Forwarded-For": remote_ip},
        )
        assert response.status_code == 200, response.text

    restricted = client.patch(f"/_site/api-keys/{key_id}", json={
        "name": "Unrestricted IP test key",
        "requestsPerMinute": 60,
        "allowedIps": ["127.0.0.1"],
    }, headers=portal_client["headers"])
    assert restricted.status_code == 200, restricted.text

    denied = client.post(
        "/api/v1/bank/explain",
        json={"features": FEATURES},
        headers={"X-Bank-API-Key": secret, "X-Forwarded-For": "203.0.113.17"},
    )
    assert denied.status_code == 403
    assert denied.json()["detail"] == "IP-адрес не входит в список разрешённых."

def test_notifications_have_user_scope_and_sequence_boundary(portal_client):
    client = portal_client["client"]
    create = client.post("/_site/api-keys", json={
        "name": "Notifications test", "environment": "test",
        "scope": "explanations:create", "expiresInDays": 30,
        "requestsPerMinute": 50, "allowedIps": ["127.0.0.1"],
    }, headers=portal_client["headers"])
    assert create.status_code == 200
    listing = client.get("/_site/notifications")
    assert listing.status_code == 200
    assert len(listing.json()["items"]) == 1
    item = listing.json()["items"][0]
    count = client.get("/_site/notifications/unread-count")
    assert count.json()["unreadCount"] == 1
    marked = client.post(f"/_site/notifications/{item['id']}/read", json={},
                         headers=portal_client["headers"])
    assert marked.status_code == 200
    assert marked.json()["unreadCount"] == 0

    another_key = client.post("/_site/api-keys", json={
        "name": "Notifications test two", "environment": "test",
        "scope": "explanations:create", "expiresInDays": 30,
        "requestsPerMinute": 50, "allowedIps": ["127.0.0.1"],
    }, headers=portal_client["headers"])
    assert another_key.status_code == 200
    mark_all = client.post("/_site/notifications/read-all", json={},
                           headers=portal_client["headers"])
    assert mark_all.status_code == 200
    assert mark_all.json()["unreadCount"] == 0
    assert mark_all.json()["readThroughSequence"] >= item["sequence"]


def test_support_ticket_idempotency_messages_and_tenant_privacy(portal_client):
    client = portal_client["client"]
    headers = {**portal_client["headers"], "Idempotency-Key": "support-create-0001"}
    payload = {
        "category": "integration", "priority": "normal",
        "subject": "Вопрос по API",
        "description": "Нужно уточнить порядок подключения банковской интеграции.",
    }
    created = client.post("/_site/support", json=payload, headers=headers)
    assert created.status_code == 200, created.text
    ticket = created.json()["ticket"]
    repeated = client.post("/_site/support", json=payload, headers=headers)
    assert repeated.status_code == 200
    assert repeated.json()["duplicate"] is True
    ticket_id = ticket["id"]

    messages = client.get(f"/_site/support/{ticket_id}/messages")
    assert messages.status_code == 200
    assert len(messages.json()["items"]) == 1
    sent = client.post(f"/_site/support/{ticket_id}/messages", json={
        "text": "Дополняю обращение: используем тестовую среду."
    }, headers={**portal_client["headers"], "Idempotency-Key": "support-message-0001"})
    assert sent.status_code == 200, sent.text
    duplicate = client.post(f"/_site/support/{ticket_id}/messages", json={
        "text": "Дополняю обращение: используем тестовую среду."
    }, headers={**portal_client["headers"], "Idempotency-Key": "support-message-0001"})
    assert duplicate.status_code == 200
    assert duplicate.json().get("duplicate") is True
    assert len(client.get(f"/_site/support/{ticket_id}/messages").json()["items"]) == 2

    resolved = client.post(f"/_site/support/{ticket_id}/resolve", json={},
                           headers={**portal_client["headers"], "Idempotency-Key": "support-resolve-0001"})
    assert resolved.status_code == 200
    rating_headers = {**portal_client["headers"], "Idempotency-Key": "support-rating-0001"}
    rated = client.post(f"/_site/support/{ticket_id}/rate", json={"rating": 5}, headers=rating_headers)
    assert rated.status_code == 200
    repeated_rating = client.post(f"/_site/support/{ticket_id}/rate", json={"rating": 5}, headers=rating_headers)
    assert repeated_rating.status_code == 200
    assert repeated_rating.json()["duplicate"] is True
    reopen_headers = {**portal_client["headers"], "Idempotency-Key": "support-reopen-0001"}
    reopen_payload = {"reason": "Нужно уточнить ещё один технический вопрос."}
    reopened = client.post(f"/_site/support/{ticket_id}/reopen", json=reopen_payload, headers=reopen_headers)
    assert reopened.status_code == 200
    duplicate_reopen = client.post(f"/_site/support/{ticket_id}/reopen", json=reopen_payload,
                                   headers=reopen_headers)
    assert duplicate_reopen.status_code == 200
    assert duplicate_reopen.json()["duplicate"] is True

    foreign_id = uuid.uuid4()
    with client.app.state.portal_session_factory() as db:
        db.add(SupportTicket(
            id=foreign_id, organization_id=portal_client["other_organization_id"],
            created_by_user_id=portal_client["owner_id"], ticket_number="CS-FOREIGN-1",
            category="other", priority="normal", status="new", subject="private",
            description="private",
        ))
        db.commit()
    assert client.get(f"/_site/support/{foreign_id}").status_code == 404


def test_billing_returns_real_usage_units_but_no_unconfigured_money(portal_client):
    client = portal_client["client"]
    created = client.post("/api/v1/bank/explain", json={"features": FEATURES},
                          headers={"X-Bank-API-Key": "portal-test-bank-key"})
    assert created.status_code == 200
    from datetime import datetime, timedelta
    month = datetime.now(ZoneInfo("Europe/Vienna")).strftime("%Y-%m")
    summary = client.get(f"/_site/billing/periods/{month}")
    assert summary.status_code == 200
    assert summary.json()["accrual"]["billableUnits"] == 1
    assert summary.json()["accrual"]["amount"] is None
    assert summary.json()["tariff"]["amountPerUnit"] is None
    assert summary.json()["tariff"]["unitLabel"] == "одно объяснение"
    assert client.get("/_site/billing/invoices").json()["items"] == []
    details = client.get(f"/_site/billing/periods/{month}/details")
    assert details.status_code == 200
    assert details.json()["totalRows"] == 1
    assert details.json()["items"][0]["units"] == 1
    assert details.json()["items"][0]["amount"] is None
    assert details.json()["items"][0]["clarificationsCount"] == 0

    dialog_id = created.json()["dialog_id"]
    follow_up = client.post("/api/v1/chat", json={
        "dialog_id": dialog_id, "message": "Объясните проще",
    }, headers={"X-Bank-API-Key": "portal-test-bank-key"})
    assert follow_up.status_code == 200, follow_up.text
    updated = client.get(f"/_site/billing/periods/{month}/details")
    assert updated.status_code == 200
    assert updated.json()["items"][0]["clarificationsCount"] == 1

    exported = client.get(f"/_site/billing/periods/{month}/details.csv")
    assert exported.status_code == 200, exported.text
    assert exported.headers["content-type"].startswith("text/csv")
    assert "attachment; filename=\"creditshield-billing-" in exported.headers["content-disposition"]
    assert "Уточнения" in exported.text
    assert dialog_id in exported.text
    assert ";Готово;1;1;;" in exported.text


@pytest.mark.parametrize("record_count", [0, 5, 6, 8])
def test_billing_details_returns_every_row_for_pagination_boundaries(portal_client, record_count):
    client = portal_client["client"]
    for _ in range(record_count):
        response = client.post("/api/v1/bank/explain", json={"features": FEATURES},
                               headers={"X-Bank-API-Key": "portal-test-bank-key"})
        assert response.status_code == 200, response.text
    month = datetime.now(ZoneInfo("Europe/Vienna")).strftime("%Y-%m")
    response = client.get(f"/_site/billing/periods/{month}/details")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["totalRows"] == record_count
    assert len(payload["items"]) == record_count


def test_public_application_rejects_bad_name_and_phone_and_allows_empty_phone(portal_client):
    client = portal_client["client"]
    csrf = client.get("/_site/auth/csrf").json()["csrfToken"]
    headers = {"Origin": "http://localhost:4173", "X-CSRF-Token": csrf}
    common = {
        "organization": "QA TEST", "organizationType": "bank",
        "email": "qa-contact@example.test",
    }
    invalid = client.post("/_site/public/applications", json={
        **common, "name": "123", "phone": "abc",
    }, headers=headers)
    assert invalid.status_code == 422
    error_fields = {tuple(item["loc"]) for item in invalid.json()["detail"]}
    assert ("body", "name") in error_fields
    assert ("body", "phone") in error_fields

    valid = client.post("/_site/public/applications", json={
        **common, "name": "Тестовый контакт", "phone": "   ",
    }, headers=headers)
    assert valid.status_code == 201, valid.text
    with client.app.state.portal_session_factory() as db:
        saved = db.scalar(select(OrganizationApplication).where(
            OrganizationApplication.application_number == valid.json()["applicationNumber"]
        ))
        assert saved is not None and saved.contact_phone is None


def test_public_application_approval_creates_real_organization_and_owner(portal_client):
    client = portal_client["client"]
    factory = client.app.state.portal_session_factory
    site_csrf = client.get("/_site/auth/csrf").json()["csrfToken"]
    application_response = client.post("/_site/public/applications", json={
        "organization": "Пример банк", "organizationType": "bank",
        "name": "Тестовый владелец", "email": "new-owner@example.test",
        "phone": "+43 660 111 222", "message": "Просим подключить API.",
    }, headers={"Origin": "http://localhost:4173", "X-CSRF-Token": site_csrf})
    assert application_response.status_code == 201, application_response.text

    with factory() as db:
        db.add(PlatformAdmin(email="admin-approve@example.test", full_name="Admin",
                             password_hash=hash_password("test"), status="active"))
        db.commit()
    admin_csrf = client.get("/_admin/auth/csrf").json()["csrfToken"]
    admin_headers = {"Origin": "http://localhost:4173", "X-CSRF-Token": admin_csrf}
    login = client.post("/_admin/auth/login", json={"email": "admin-approve@example.test", "password": "test"},
                        headers=admin_headers)
    assert login.status_code == 200, login.text

    applications = client.get("/_admin/applications")
    application = next(item for item in applications.json()["items"]
                       if item["number"] == application_response.json()["applicationNumber"])
    approved = client.post(f"/_admin/applications/{application['id']}/approve", json={
        "timeZone": "Europe/Vienna", "planId": None,
    }, headers=admin_headers)
    assert approved.status_code == 201, approved.text
    result = approved.json()
    assert result["application"]["status"] == "approved"
    assert result["organization"]["name"] == "Пример банк"
    assert result["owner"]["email"] == "new-owner@example.test"
    credentials = result["credentials"]

    with factory() as db:
        owner = db.scalar(select(PortalUser).where(PortalUser.email == credentials["email"]))
        membership = db.scalar(select(OrganizationMembership).where(
            OrganizationMembership.user_id == owner.id,
            OrganizationMembership.organization_id == uuid.UUID(result["organization"]["id"])))
        assert verify_password(credentials["temporaryPassword"], owner.password_hash)
        assert membership.role == "owner"
        assert membership.status == "active"
        assert db.scalar(select(func.count()).select_from(PlatformAuditEvent).where(
            PlatformAuditEvent.action == "application.approved")) == 1


def test_platform_admin_can_add_staff_and_issue_one_time_credentials(portal_client):
    client = portal_client["client"]
    factory = client.app.state.portal_session_factory
    with factory() as db:
        db.add(PlatformAdmin(email="admin-staff@example.test", full_name="Admin",
                             password_hash=hash_password("test"), status="active"))
        db.commit()
    csrf = client.get("/_admin/auth/csrf").json()["csrfToken"]
    headers = {"Origin": "http://localhost:4173", "X-CSRF-Token": csrf}
    login = client.post("/_admin/auth/login", json={"email": "admin-staff@example.test", "password": "test"},
                        headers=headers)
    assert login.status_code == 200, login.text

    created = client.post("/_admin/staff", json={
        "organizationId": str(portal_client["organization_id"]),
        "email": "analyst@example.test", "fullName": "New Analyst", "role": "analyst",
    }, headers=headers)
    assert created.status_code == 201, created.text
    payload = created.json()
    assert payload["credentials"]["email"] == "analyst@example.test"

    with factory() as db:
        user = db.scalar(select(PortalUser).where(PortalUser.email == "analyst@example.test"))
        membership = db.scalar(select(OrganizationMembership).where(
            OrganizationMembership.user_id == user.id,
            OrganizationMembership.organization_id == portal_client["organization_id"],
        ))
        assert verify_password(payload["credentials"]["temporaryPassword"], user.password_hash)
        assert membership.role == "analyst" and membership.status == "active"


def test_platform_tariffs_invoices_payments_and_api_monitor_are_live(portal_client):
    client = portal_client["client"]
    factory = client.app.state.portal_session_factory
    with factory() as db:
        db.add(PlatformAdmin(email="admin-finance@example.test", full_name="Admin",
                             password_hash=hash_password("test"), status="active"))
        db.commit()
    csrf = client.get("/_admin/auth/csrf").json()["csrfToken"]
    admin_headers = {"Origin": "http://localhost:4173", "X-CSRF-Token": csrf}
    login = client.post("/_admin/auth/login", json={"email": "admin-finance@example.test", "password": "test"},
                        headers=admin_headers)
    assert login.status_code == 200, login.text

    plan_response = client.post("/_admin/plans", json={
        "code": "standard-test", "name": "Стандарт", "pricePerRequest": "1.25",
        "currency": "RUB", "includedRequests": 0, "status": "active",
    }, headers=admin_headers)
    assert plan_response.status_code == 201, plan_response.text
    plan_id = plan_response.json()["plan"]["id"]
    organization_id = str(portal_client["organization_id"])
    assigned = client.put(f"/_admin/organizations/{organization_id}/plan", json={"planId": plan_id},
                          headers=admin_headers)
    assert assigned.status_code == 200, assigned.text

    explained = client.post("/api/v1/bank/explain", json={"features": FEATURES},
                            headers={"X-Bank-API-Key": "portal-test-bank-key"})
    assert explained.status_code == 200, explained.text
    period = datetime.now().strftime("%Y-%m")
    invoice_response = client.post("/_admin/finance/invoices/generate", json={
        "organizationId": organization_id, "billingPeriod": period, "dueInDays": 14,
    }, headers=admin_headers)
    assert invoice_response.status_code == 201, invoice_response.text
    invoice = invoice_response.json()["invoice"]
    assert invoice["billableRequests"] >= 1
    assert Decimal(invoice["amount"]) >= Decimal("1.25")

    payment = client.post(f"/_admin/finance/invoices/{invoice['id']}/payments", json={
        "amount": invoice["amount"], "paymentReference": "BANK-REF-TEST-0001",
        "paymentMethod": "bank_transfer", "note": "Тестовое зачисление",
    }, headers=admin_headers)
    assert payment.status_code == 201, payment.text
    assert payment.json()["invoice"]["status"] == "paid"

    customer_invoices = client.get("/_site/billing/invoices")
    assert customer_invoices.status_code == 200, customer_invoices.text
    customer_invoice = next(item for item in customer_invoices.json()["items"] if item["id"] == invoice["id"])
    assert customer_invoice["status"] == "paid"
    assert Decimal(str(customer_invoice["balanceDue"])) == Decimal("0")
    customer_summary = client.get(f"/_site/billing/periods/{period}")
    assert customer_summary.status_code == 200, customer_summary.text
    assert Decimal(str(customer_summary.json()["accrual"]["amount"])) == Decimal(invoice["amount"])
    customer_details = client.get(f"/_site/billing/periods/{period}/details")
    assert customer_details.status_code == 200, customer_details.text
    assert customer_details.json()["totalRows"] >= 1

    monitor = client.get("/_admin/api-monitor?period=24h")
    assert monitor.status_code == 200, monitor.text
    assert monitor.json()["totalRequests"] >= 1
    assert any(item["path"] == "/api/v1/bank/explain" for item in monitor.json()["events"])
