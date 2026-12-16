from __future__ import annotations

import hmac
import ipaddress
import asyncio
import csv
import io
import os
import uuid
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Generator, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session
from starlette.responses import StreamingResponse

from portal.models import (
    ApiKeyCredential,
    ApiKeyUsage,
    ExplanationMessage,
    ExplanationRequest,
    LoginAttempt,
    Organization,
    OrganizationMembership,
    OrganizationTariff,
    PlatformInvoice,
    PortalAuditEvent,
    PortalLegalChangeRequest,
    PortalNotification,
    PortalSession,
    PortalUser,
    PlatformPayment,
    SupportMessage,
    SupportTicket,
    TariffPlan,
    utc_now,
)
from portal.security import hash_password, hash_secret, new_token, verify_password


# Private website backend. These routes serve the cabinet only and are
# intentionally excluded from the public CreditShield decision API contract.
router = APIRouter(prefix="/_site", tags=["website"], include_in_schema=False)
SESSION_COOKIE = "creditshield_session"
CSRF_COOKIE = "creditshield_csrf"
SESSION_TTL = timedelta(days=30)
LOGIN_WINDOW = timedelta(minutes=15)
LOGIN_MAX_ATTEMPTS = 5

ROLE_PERMISSIONS: dict[str, dict[str, bool]] = {
    "owner": {
        "readHistory": True, "exportHistory": True, "viewExplanation": True,
        "viewMessages": True, "viewBankData": False, "viewBilling": True,
        "downloadDocuments": True,
        "viewTechnicalData": False, "exportPdf": True,
        "manageOrganization": True, "manageApiKeys": True, "viewApiKeys": True,
        "viewOrganization": True, "updateOrganization": True, "requestLegalChange": True,
        "viewEmployees": True, "manageEmployees": True, "inviteEmployee": False,
        "viewRoles": True, "createRoles": False, "editRoles": False,
        "viewSecurity": True, "manageSecurityPolicies": False, "terminateSessions": True,
        "viewAudit": True, "viewNotifications": True, "manageNotifications": False,
        "readSupport": True, "manageSupport": True,
    },
    "admin": {
        "readHistory": True, "exportHistory": True, "viewExplanation": True,
        "viewMessages": True, "viewBankData": False, "viewBilling": True,
        "downloadDocuments": True,
        "viewTechnicalData": False, "exportPdf": True,
        "manageOrganization": True, "manageApiKeys": True, "viewApiKeys": True,
        "viewOrganization": True, "updateOrganization": True, "requestLegalChange": False,
        "viewEmployees": True, "manageEmployees": True, "inviteEmployee": False,
        "viewRoles": True, "createRoles": False, "editRoles": False,
        "viewSecurity": True, "manageSecurityPolicies": False, "terminateSessions": True,
        "viewAudit": True, "viewNotifications": True, "manageNotifications": False,
        "readSupport": True, "manageSupport": True,
    },
    "analyst": {
        "readHistory": True, "exportHistory": True, "viewExplanation": True,
        "viewMessages": True, "viewBankData": False, "viewBilling": False,
        "downloadDocuments": False,
        "viewTechnicalData": False, "exportPdf": True,
        "manageOrganization": False, "manageApiKeys": False, "viewApiKeys": False,
        "viewOrganization": False, "updateOrganization": False, "requestLegalChange": False,
        "viewEmployees": False, "manageEmployees": False, "inviteEmployee": False,
        "viewRoles": False, "createRoles": False, "editRoles": False,
        "viewSecurity": False, "manageSecurityPolicies": False, "terminateSessions": False,
        "viewAudit": False, "viewNotifications": True, "manageNotifications": False,
        "readSupport": True, "manageSupport": False,
    },
    "viewer": {
        "readHistory": True, "exportHistory": False, "viewExplanation": True,
        "viewMessages": False, "viewBankData": False, "viewBilling": False,
        "downloadDocuments": False,
        "viewTechnicalData": False, "exportPdf": False,
        "manageOrganization": False, "manageApiKeys": False, "viewApiKeys": False,
        "viewOrganization": False, "updateOrganization": False, "requestLegalChange": False,
        "viewEmployees": False, "manageEmployees": False, "inviteEmployee": False,
        "viewRoles": False, "createRoles": False, "editRoles": False,
        "viewSecurity": False, "manageSecurityPolicies": False, "terminateSessions": False,
        "viewAudit": False, "viewNotifications": True, "manageNotifications": False,
        "readSupport": True, "manageSupport": False,
    },
}


class LoginPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=1024)


class ApiKeyCreatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    environment: str = Field(pattern="^(test|production)$")
    scope: str = Field(pattern="^(explanations:create|explanations:read|explanations:create,explanations:read)$")
    expiresInDays: int = Field(ge=1, le=365)
    requestsPerMinute: int = Field(ge=1, le=10000)
    allowedIps: list[str] = Field(max_length=32)


class ApiKeyUpdatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    requestsPerMinute: int = Field(ge=1, le=10000)
    allowedIps: list[str] = Field(max_length=32)


class ApiKeyRotatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    disableOldAfter: str = Field(pattern="^(24h|immediately)$")


class ApiKeyRevokePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmationId: str = Field(min_length=1, max_length=16)


class ProfileUpdatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    firstName: str = Field(min_length=1, max_length=100)
    lastName: str = Field(min_length=1, max_length=100)
    timezone: dict[str, Any]
    expectedVersion: str = Field(min_length=1, max_length=24)


class PasswordChangePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    currentPassword: str = Field(min_length=1, max_length=1024)
    newPassword: str = Field(min_length=12, max_length=1024)


class OrganizationUpdatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    organization: dict[str, Any]
    expectedRevision: str = Field(min_length=1, max_length=24)


class LegalChangePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    description: str = Field(min_length=10, max_length=4000)


class EmployeeUpdatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["change-role", "block", "restore", "revoke"]
    roleId: str | None = Field(default=None, max_length=32)
    expectedRevision: str | None = Field(default=None, max_length=24)


class SupportCreatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: str = Field(min_length=1, max_length=40)
    priority: Literal["high", "normal", "low"] = "normal"
    subject: str = Field(min_length=3, max_length=180)
    description: str = Field(min_length=10, max_length=5000)


class SupportMessagePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=5000)


class SupportRatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rating: int = Field(ge=1, le=5)


class SupportReopenPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason: str = Field(min_length=5, max_length=2000)


class NotificationMarkReadPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=80)


@dataclass(frozen=True)
class AuthContext:
    session: PortalSession
    user: PortalUser
    organization: Organization
    membership: OrganizationMembership

    @property
    def permissions(self) -> dict[str, bool]:
        return ROLE_PERMISSIONS.get(self.membership.role, ROLE_PERMISSIONS["viewer"]).copy()


def get_db(request: Request) -> Generator[Session, None, None]:
    factory = getattr(request.app.state, "portal_session_factory", None)
    if factory is None:
        raise HTTPException(status_code=503, detail="Хранилище кабинета не настроено.")
    with factory() as db:
        yield db


@router.get("/health/ready", tags=["health"])
def portal_readiness(db: Session = Depends(get_db)) -> dict[str, str]:
    db.execute(select(1)).scalar_one()
    return {"status": "ok", "database": "ok"}


def _secure_cookie() -> bool:
    environment = os.environ.get("CREDITSHIELD_ENVIRONMENT", "local").lower()
    configured = os.environ.get("CREDITSHIELD_COOKIE_SECURE")
    if configured is not None:
        return configured.strip().lower() in {"1", "true", "yes", "on"}
    return environment in {"staging", "production"}


def _allowed_origins() -> set[str]:
    raw = os.environ.get(
        "CREDITSHIELD_ALLOWED_ORIGINS",
        "http://localhost:4173,http://127.0.0.1:4173",
    )
    return {item.strip().rstrip("/") for item in raw.split(",") if item.strip()}


def _validate_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if origin:
        if origin.rstrip("/") not in _allowed_origins():
            raise HTTPException(status_code=403, detail="Источник запроса не разрешён.")
    elif os.environ.get("CREDITSHIELD_ENVIRONMENT", "local").lower() == "production":
        raise HTTPException(status_code=403, detail="Для операции требуется same-origin запрос.")


def _csrf_token(request: Request) -> str:
    cookie = request.cookies.get(CSRF_COOKIE, "")
    header = request.headers.get("x-csrf-token", "")
    if not cookie or not header or not hmac.compare_digest(cookie, header):
        raise HTTPException(status_code=403, detail="Проверка CSRF не пройдена.")
    return header


def _validate_csrf(request: Request, session: PortalSession | None = None) -> str:
    _validate_origin(request)
    token = _csrf_token(request)
    if session is not None and not hmac.compare_digest(
        hash_secret(token), session.csrf_token_hash
    ):
        raise HTTPException(status_code=403, detail="Проверка CSRF не пройдена.")
    return token


def _set_csrf_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        CSRF_COOKIE, token, max_age=int(SESSION_TTL.total_seconds()), path="/",
        secure=_secure_cookie(), httponly=False, samesite="lax",
    )


def _set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        SESSION_COOKIE, token, max_age=int(SESSION_TTL.total_seconds()), path="/",
        secure=_secure_cookie(), httponly=True, samesite="lax",
    )


def _clear_auth_cookies(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/", secure=_secure_cookie(), httponly=True, samesite="lax")
    response.delete_cookie(CSRF_COOKIE, path="/", secure=_secure_cookie(), httponly=False, samesite="lax")


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _auth_context(request: Request, db: Session, *, required: bool = True) -> AuthContext | None:
    raw_token = request.cookies.get(SESSION_COOKIE, "")
    if not raw_token:
        if required:
            raise HTTPException(status_code=401, detail="Требуется вход в кабинет.")
        return None

    active_session = db.scalar(
        select(PortalSession).where(PortalSession.token_hash == hash_secret(raw_token))
    )
    now = utc_now()
    if (
        active_session is None
        or active_session.revoked_at is not None
        or _aware(active_session.expires_at) <= now
    ):
        if required:
            raise HTTPException(status_code=401, detail="Сессия истекла. Войдите снова.")
        return None

    user = db.get(PortalUser, active_session.user_id)
    organization = db.get(Organization, active_session.organization_id)
    membership = db.scalar(
        select(OrganizationMembership).where(
            OrganizationMembership.user_id == active_session.user_id,
            OrganizationMembership.organization_id == active_session.organization_id,
            OrganizationMembership.status == "active",
        )
    )
    if (
        user is None or user.status != "active" or organization is None
        or organization.status != "active" or membership is None
    ):
        active_session.revoked_at = now
        db.commit()
        if required:
            raise HTTPException(status_code=401, detail="Доступ к кабинету отозван.")
        return None

    if (now - _aware(active_session.last_seen_at)).total_seconds() >= 300:
        active_session.last_seen_at = now
        db.commit()
    return AuthContext(active_session, user, organization, membership)


def _require_permission(context: AuthContext, permission: str) -> None:
    if context.permissions.get(permission) is not True:
        raise HTTPException(status_code=403, detail="Недостаточно прав для этой операции.")


def _date_range(
    date_from: str | None, date_to: str | None, time_zone: str
) -> tuple[datetime | None, datetime | None, date | None, date | None]:
    try:
        zone = ZoneInfo(time_zone)
        start_day = date.fromisoformat(date_from) if date_from else None
        end_day = date.fromisoformat(date_to) if date_to else None
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise HTTPException(status_code=422, detail="Некорректный период или часовой пояс.") from exc
    if start_day and end_day and start_day > end_day:
        raise HTTPException(status_code=422, detail="Начало периода не может быть позже окончания.")
    start = datetime.combine(start_day, time.min, zone).astimezone(timezone.utc) if start_day else None
    end = (
        datetime.combine(end_day + timedelta(days=1), time.min, zone).astimezone(timezone.utc)
        if end_day else None
    )
    return start, end, start_day, end_day


def _query_requests(
    db: Session, organization_id: uuid.UUID, start: datetime | None, end: datetime | None
) -> list[ExplanationRequest]:
    statement = select(ExplanationRequest).where(
        ExplanationRequest.organization_id == organization_id
    )
    if start is not None:
        statement = statement.where(ExplanationRequest.created_at >= start)
    if end is not None:
        statement = statement.where(ExplanationRequest.created_at < end)
    return list(db.scalars(statement.order_by(ExplanationRequest.created_at.desc())))


def _request_summary(record: ExplanationRequest) -> dict[str, Any]:
    created = _aware(record.created_at).isoformat().replace("+00:00", "Z")
    return {
        "id": str(record.id),
        "createdAt": created,
        "status": record.status,
        "clarificationsCount": record.clarification_count,
        "responseTimeMs": record.response_time_ms,
        "responseTimeSeconds": (
            round(record.response_time_ms / 1000, 3) if record.response_time_ms is not None else None
        ),
    }


def _require_request_id(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except (ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(status_code=404, detail="Запрос не найден.") from exc


def _record_audit(
    db: Session,
    context: AuthContext,
    action: str,
    *,
    target_type: str | None = None,
    target_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    db.add(PortalAuditEvent(
        organization_id=context.organization.id,
        actor_user_id=context.user.id,
        action=action,
        result="success",
        target_type=target_type,
        target_id=target_id,
        details=details or {},
    ))


def _notify_organization(
    db: Session,
    organization_id: uuid.UUID,
    *,
    category: str,
    title: str,
    description: str,
    href: str | None = None,
    resource_id: str | None = None,
) -> None:
    recipients = db.scalars(select(OrganizationMembership.user_id).where(
        OrganizationMembership.organization_id == organization_id,
        OrganizationMembership.status == "active",
    ))
    for user_id in recipients:
        db.add(PortalNotification(
            organization_id=organization_id,
            recipient_user_id=user_id,
            category=category,
            title=title[:160],
            description=description[:500],
            href=href,
            related_resource_id=resource_id,
        ))


def _validate_ipv4_list(values: list[str]) -> list[str]:
    normalized: list[str] = []
    for value in values:
        raw_value = value.strip()
        if not raw_value:
            continue
        try:
            address = ipaddress.ip_address(raw_value)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Разрешён только список отдельных IPv4-адресов.") from exc
        if address.version != 4:
            raise HTTPException(status_code=422, detail="Разрешены только IPv4-адреса.")
        normalized.append(str(address))
    if len(set(normalized)) != len(normalized):
        raise HTTPException(status_code=422, detail="Список IP-адресов содержит повторы.")
    return normalized


def _key_status(key: ApiKeyCredential, now: datetime | None = None) -> str:
    instant = now or utc_now()
    if key.revoked_at is not None or key.status == "revoked":
        return "revoked"
    if _aware(key.expires_at) <= instant or (key.disable_at and _aware(key.disable_at) <= instant):
        return "expired" if _aware(key.expires_at) <= instant else "revoked"
    if (_aware(key.expires_at) - instant).total_seconds() <= 7 * 86400:
        return "expiring"
    return "active"


def _key_dto(key: ApiKeyCredential) -> dict[str, Any]:
    scope_labels = {
        "explanations:create": "Создание объяснений",
        "explanations:read": "Чтение объяснений",
        "explanations:create,explanations:read": "Создание и чтение объяснений",
    }
    return {
        "id": str(key.id),
        "publicId": key.public_id,
        "name": key.name,
        "environment": key.environment,
        "scope": key.scope,
        "scopeLabel": scope_labels.get(key.scope, "Ограниченный доступ"),
        "requestsPerMinute": key.requests_per_minute,
        "allowedIps": key.allowed_ips or [],
        "lastUsedAt": _aware(key.last_used_at).isoformat().replace("+00:00", "Z") if key.last_used_at else None,
        "expiresAt": _aware(key.expires_at).isoformat().replace("+00:00", "Z"),
        "scheduledDisableAt": _aware(key.disable_at).isoformat().replace("+00:00", "Z") if key.disable_at else None,
        "status": _key_status(key),
        "createdAt": _aware(key.created_at).isoformat().replace("+00:00", "Z"),
    }


def _new_api_key(
    db: Session,
    context: AuthContext,
    *,
    name: str,
    environment: str,
    scope: str,
    expires_in_days: int,
    requests_per_minute: int,
    allowed_ips: list[str],
) -> tuple[ApiKeyCredential, str]:
    raw = new_token()
    prefix = "cs_live_" if environment == "production" else "cs_test_"
    secret = prefix + raw
    key = ApiKeyCredential(
        organization_id=context.organization.id,
        public_id=uuid.uuid4().hex[:8].upper(),
        token_hash=hash_secret(secret),
        name=name.strip(),
        environment=environment,
        scope=scope,
        requests_per_minute=requests_per_minute,
        allowed_ips=allowed_ips,
        status="active",
        expires_at=utc_now() + timedelta(days=expires_in_days),
        created_by_user_id=context.user.id,
    )
    db.add(key)
    db.flush()
    return key, secret


def authenticate_bank_api_key(request: Request, supplied: str) -> dict[str, str] | None:
    """Authenticate a tenant-scoped key for the server-to-server explanation API."""
    factory = getattr(request.app.state, "portal_session_factory", None)
    if factory is None:
        return None
    supplied_hash = hash_secret(supplied)
    remote_ip = request.client.host if request.client else "unknown"
    trusted_proxy = remote_ip in {"127.0.0.1", "::1", "testclient"}
    forwarded_ip = request.headers.get("x-forwarded-for", "").split(",", 1)[0].strip()
    client_ip = forwarded_ip if trusted_proxy and forwarded_ip else remote_ip
    now = utc_now()

    with factory() as db:
        key = db.scalar(select(ApiKeyCredential).where(ApiKeyCredential.token_hash == supplied_hash))
        if key is None:
            return None
        if key.status != "active" or key.revoked_at is not None or _aware(key.expires_at) <= now:
            raise HTTPException(status_code=401, detail="Недействительный или истёкший API-ключ.")
        if key.disable_at is not None and _aware(key.disable_at) <= now:
            key.status = "revoked"
            key.revoked_at = now
            db.commit()
            raise HTTPException(status_code=401, detail="API-ключ отключён после ротации.")
        if key.scope not in {"explanations:create", "explanations:create,explanations:read"}:
            raise HTTPException(status_code=403, detail="У API-ключа нет разрешения на создание объяснений.")
        if key.allowed_ips and client_ip not in key.allowed_ips:
            raise HTTPException(status_code=403, detail="IP-адрес не входит в список разрешённых.")
        usage_count = db.scalar(select(func.count()).select_from(ApiKeyUsage).where(
            ApiKeyUsage.api_key_id == key.id,
            ApiKeyUsage.created_at >= now - timedelta(minutes=1),
        )) or 0
        if usage_count >= key.requests_per_minute:
            raise HTTPException(status_code=429, detail="Превышен лимит запросов API-ключа.",
                                headers={"Retry-After": "60"})
        organization = db.get(Organization, key.organization_id)
        if organization is None or organization.status != "active":
            raise HTTPException(status_code=403, detail="Организация интеграции отключена.")
        key.last_used_at = now
        db.commit()
        request.state.portal_bank_organization_id = str(key.organization_id)
        request.state.portal_api_key_id = str(key.id)
        request.state.portal_api_key_environment = key.environment
        return {"organization_id": str(key.organization_id), "api_key_id": str(key.id)}


@router.get("/auth/csrf")
def issue_csrf(request: Request, response: Response, db: Session = Depends(get_db)) -> dict[str, str]:
    token = new_token()
    context = _auth_context(request, db, required=False)
    if context is not None:
        context.session.csrf_token_hash = hash_secret(token)
        db.commit()
    _set_csrf_cookie(response, token)
    return {"csrfToken": token}


@router.post("/auth/login")
def login(payload: LoginPayload, request: Request, response: Response,
          db: Session = Depends(get_db)) -> dict[str, Any]:
    csrf_token = _validate_csrf(request)
    normalized_email = payload.email.strip().casefold()
    remote_ip = request.client.host if request.client else "unknown"
    trusted_local_proxy = remote_ip in {"127.0.0.1", "::1", "testclient"}
    forwarded_ip = request.headers.get("x-forwarded-for", "").split(",", 1)[0].strip()
    client_ip = forwarded_ip if trusted_local_proxy and forwarded_ip else remote_ip
    pepper = os.environ.get("CREDITSHIELD_AUTH_RATE_LIMIT_PEPPER", "local-rate-limit-pepper")
    email_hash = hash_secret(f"{pepper}:{normalized_email}")
    ip_hash = hash_secret(f"{pepper}:{client_ip}")
    now = utc_now()
    cutoff = now - LOGIN_WINDOW

    attempts = db.scalar(
        select(func.count()).select_from(LoginAttempt).where(
            LoginAttempt.attempted_at >= cutoff,
            or_(LoginAttempt.email_hash == email_hash, LoginAttempt.ip_hash == ip_hash),
        )
    ) or 0
    if attempts >= LOGIN_MAX_ATTEMPTS:
        raise HTTPException(status_code=429, detail="Слишком много попыток входа. Повторите позже.",
                            headers={"Retry-After": str(int(LOGIN_WINDOW.total_seconds()))})

    db.execute(delete(LoginAttempt).where(
        LoginAttempt.attempted_at < now - timedelta(days=7)
    ))
    user = db.scalar(select(PortalUser).where(PortalUser.email == normalized_email))
    valid_password = verify_password(payload.password, user.password_hash) if user else False
    if user is None or user.status != "active" or not valid_password:
        db.add(LoginAttempt(email_hash=email_hash, ip_hash=ip_hash, attempted_at=now))
        db.commit()
        return {"status": "invalid_credentials"}

    memberships = list(db.scalars(
        select(OrganizationMembership).where(
            OrganizationMembership.user_id == user.id,
            OrganizationMembership.status == "active",
        ).order_by(OrganizationMembership.created_at.asc())
    ))
    membership = next((item for item in memberships
                       if (org := db.get(Organization, item.organization_id)) is not None
                       and org.status == "active"), None)
    if membership is None:
        db.add(LoginAttempt(email_hash=email_hash, ip_hash=ip_hash, attempted_at=now))
        db.commit()
        return {"status": "invalid_credentials"}

    organization = db.get(Organization, membership.organization_id)
    assert organization is not None
    raw_session = new_token()
    now = utc_now()
    portal_session = PortalSession(
        token_hash=hash_secret(raw_session), csrf_token_hash=hash_secret(csrf_token),
        user_id=user.id, organization_id=organization.id,
        expires_at=now + SESSION_TTL, last_seen_at=now,
        user_agent_hash=hash_secret(request.headers.get("user-agent", "")) if request.headers.get("user-agent") else None,
    )
    user.last_login_at = now
    db.add(portal_session)
    db.commit()
    _set_session_cookie(response, raw_session)
    return {
        "status": "authenticated",
        "user": {"id": str(user.id), "email": user.email, "fullName": user.full_name},
        "organization": {
            "id": str(organization.id), "slug": organization.slug,
            "name": organization.display_name, "timeZone": organization.time_zone,
        },
        "role": membership.role,
        "permissions": ROLE_PERMISSIONS.get(membership.role, ROLE_PERMISSIONS["viewer"]),
    }


@router.get("/auth/me")
def current_user(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    return {
        "user": {"id": str(context.user.id), "email": context.user.email,
                 "fullName": context.user.full_name},
        "organization": {"id": str(context.organization.id), "slug": context.organization.slug,
                         "name": context.organization.display_name,
                         "timeZone": context.organization.time_zone},
        "role": context.membership.role,
        "permissions": context.permissions,
        "expiresAt": _aware(context.session.expires_at).isoformat().replace("+00:00", "Z"),
    }


@router.get("/auth/session")
def session_state(request: Request, response: Response,
                  db: Session = Depends(get_db)) -> dict[str, Any]:
    """Return the SPA session state and renew a still-active persistent session."""
    context = _auth_context(request, db, required=False)
    if context is None:
        return {"authenticated": False}

    # Upgrade existing short-lived sessions and keep the browser cookie in sync.
    now = utc_now()
    context.session.expires_at = now + SESSION_TTL
    context.session.last_seen_at = now
    db.commit()
    raw_token = request.cookies.get(SESSION_COOKIE, "")
    if raw_token:
        _set_session_cookie(response, raw_token)

    return {
        "authenticated": True,
        "user": {"id": str(context.user.id), "email": context.user.email,
                 "fullName": context.user.full_name},
        "organization": {"id": str(context.organization.id), "slug": context.organization.slug,
                         "name": context.organization.display_name,
                         "timeZone": context.organization.time_zone},
        "role": context.membership.role,
        "permissions": context.permissions,
    }


@router.post("/auth/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)) -> dict[str, str]:
    context = _auth_context(request, db, required=False)
    if context is not None:
        _validate_csrf(request, context.session)
        context.session.revoked_at = utc_now()
        db.commit()
    else:
        _validate_csrf(request)
    _clear_auth_cookies(response)
    return {"status": "logged_out"}


@router.get("/organizations/current")
def current_organization(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    return {
        "id": str(context.organization.id), "slug": context.organization.slug,
        "name": context.organization.display_name, "timeZone": context.organization.time_zone,
        "role": context.membership.role,
    }


@router.get("/requests")
def list_requests(request: Request, date_from: str | None = Query(None, alias="from"),
                  date_to: str | None = Query(None, alias="to"),
                  db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _require_permission(context, "readHistory")
    start, end, _, _ = _date_range(date_from, date_to, context.organization.time_zone)
    records = _query_requests(db, context.organization.id, start, end)
    return {"items": [_request_summary(record) for record in records],
            "timeZone": context.organization.time_zone}


@router.get("/requests/{request_id}")
def request_details(request_id: str, request: Request,
                    db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _require_permission(context, "readHistory")
    request_uuid = _require_request_id(request_id)
    record = db.scalar(select(ExplanationRequest).where(
        ExplanationRequest.id == request_uuid,
        ExplanationRequest.organization_id == context.organization.id,
    ))
    if record is None:
        raise HTTPException(status_code=404, detail="Запрос не найден.")

    permissions = context.permissions
    messages: list[dict[str, Any]] = []
    if permissions["viewMessages"]:
        saved_messages = db.scalars(select(ExplanationMessage).where(
            ExplanationMessage.request_id == record.id,
            ExplanationMessage.organization_id == context.organization.id,
        ).order_by(ExplanationMessage.sequence.asc()))
        messages = [{
            "id": str(item.id), "authorType": item.author_type,
            "text": item.text,
            "createdAt": _aware(item.created_at).isoformat().replace("+00:00", "Z"),
        } for item in saved_messages]

    response_time_seconds = (
        round(record.response_time_ms / 1000, 3) if record.response_time_ms is not None else None
    )
    return {
        "id": str(record.id), "status": record.status,
        "createdAt": _aware(record.created_at).isoformat().replace("+00:00", "Z"),
        "organizationTimeZone": context.organization.time_zone,
        "responseDurationSeconds": response_time_seconds,
        "clarificationCount": record.clarification_count,
        "permissions": {
            "viewExplanation": permissions["viewExplanation"],
            "viewMessages": permissions["viewMessages"],
            "viewBankData": permissions["viewBankData"],
            "viewBilling": permissions["viewBilling"],
            "viewTechnicalData": permissions["viewTechnicalData"],
            "exportPdf": permissions["exportPdf"],
        },
        "savedExplanation": ({
            "text": record.saved_explanation,
            "source": "bank_confirmed" if record.official_reasons else "model_factor",
        } if permissions["viewExplanation"] else None),
        "messages": messages,
        "billing": None,
        "bankData": None,
        "technicalData": None,
    }


@router.get("/dashboard/overview")
def dashboard_overview(request: Request, date_from: str | None = Query(None, alias="from"),
                       date_to: str | None = Query(None, alias="to"),
                       granularity: str = "day", db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _require_permission(context, "readHistory")
    if granularity != "day":
        raise HTTPException(status_code=422, detail="Поддерживается дневная детализация.")

    try:
        zone = ZoneInfo(context.organization.time_zone)
        today = datetime.now(zone).date()
        from_day = date.fromisoformat(date_from) if date_from else today - timedelta(days=29)
        to_day = date.fromisoformat(date_to) if date_to else today
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise HTTPException(status_code=422, detail="Некорректный период или часовой пояс.") from exc
    if from_day > to_day:
        raise HTTPException(status_code=422, detail="Начало периода не может быть позже окончания.")
    if (to_day - from_day).days > 365:
        raise HTTPException(status_code=422, detail="Период обзора не может превышать 366 дней.")
    start, end, _, _ = _date_range(from_day.isoformat(), to_day.isoformat(), context.organization.time_zone)
    records = _query_requests(db, context.organization.id, start, end)

    by_day: dict[str, dict[str, int]] = {}
    for day_offset in range((to_day - from_day).days + 1):
        item_day = from_day + timedelta(days=day_offset)
        by_day[item_day.isoformat()] = {"requests": 0, "explanations": 0, "errors": 0}
    for record in records:
        local_day = _aware(record.created_at).astimezone(zone).date().isoformat()
        if local_day not in by_day:
            continue
        by_day[local_day]["requests"] += 1
        if record.status == "completed":
            by_day[local_day]["explanations"] += 1
        elif record.status == "failed":
            by_day[local_day]["errors"] += 1

    summary = {
        "requests": len(records),
        "explanations": sum(1 for item in records if item.status == "completed"),
        "errors": sum(1 for item in records if item.status == "failed"),
        "expenses": {"amount": None, "currency": None},
    }
    return {
        "timezone": context.organization.time_zone,
        "empty": not records,
        "serviceStatus": {"status": "operational"},
        "permissions": {
            "canViewFinancials": False,
            "canViewHistory": context.permissions["readHistory"],
            "canViewRequestDetails": context.permissions["readHistory"],
        },
        "summary": summary,
        "series": [
            {"date": item_day, **counts, "expenses": {"amount": None, "currency": None}}
            for item_day, counts in by_day.items()
        ],
        "recentRequests": [
            {"id": str(item.id), "createdAt": _aware(item.created_at).isoformat().replace("+00:00", "Z"),
             "status": item.status, "responseTimeMs": item.response_time_ms}
            for item in records[:5]
        ],
    }


@router.get("/api-keys")
def list_api_keys(request: Request, environment: str | None = None,
                  status: str | None = None, db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _require_permission(context, "viewApiKeys")
    statement = select(ApiKeyCredential).where(
        ApiKeyCredential.organization_id == context.organization.id
    )
    if environment in {"test", "production"}:
        statement = statement.where(ApiKeyCredential.environment == environment)
    rows = list(db.scalars(statement.order_by(ApiKeyCredential.created_at.desc())))
    items = [_key_dto(row) for row in rows]
    if status:
        items = [item for item in items if item["status"] == status]
    return {"items": items, "totalCount": len(items)}


@router.get("/api-keys/options")
def api_key_options(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _require_permission(context, "manageApiKeys")
    return {
        "environments": [
            {"value": "test", "label": "Тестовая"},
            {"value": "production", "label": "Рабочая"},
        ],
        "scopes": [
            {"value": "explanations:create", "label": "Создание объяснений"},
            {"value": "explanations:read", "label": "Чтение объяснений"},
            {"value": "explanations:create,explanations:read", "label": "Создание и чтение объяснений"},
        ],
        "expiryDays": [30, 90, 180, 365],
        "defaultRequestsPerMinute": 120,
        "maxRequestsPerMinute": 10000,
    }


@router.post("/api-keys")
def create_api_key(payload: ApiKeyCreatePayload, request: Request,
                   db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _validate_csrf(request, context.session)
    _require_permission(context, "manageApiKeys")
    allowed_ips = _validate_ipv4_list(payload.allowedIps)
    key, secret = _new_api_key(
        db, context,
        name=payload.name,
        environment=payload.environment,
        scope=payload.scope,
        expires_in_days=payload.expiresInDays,
        requests_per_minute=payload.requestsPerMinute,
        allowed_ips=allowed_ips,
    )
    _record_audit(db, context, "api_key.created", target_type="api_key",
                  target_id=str(key.id), details={"publicId": key.public_id, "environment": key.environment})
    _notify_organization(
        db, context.organization.id, category="api-keys", title="Создан API-ключ",
        description=f"В организации создан ключ «{key.name}» ({key.environment}).",
        href="/api-keys", resource_id=key.public_id,
    )
    db.commit()
    return {"key": _key_dto(key), "secret": secret}


@router.patch("/api-keys/{key_id}")
def update_api_key(key_id: str, payload: ApiKeyUpdatePayload, request: Request,
                   db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _validate_csrf(request, context.session)
    _require_permission(context, "manageApiKeys")
    try:
        credential_id = uuid.UUID(key_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="API-ключ не найден.") from exc
    key = db.scalar(select(ApiKeyCredential).where(
        ApiKeyCredential.id == credential_id,
        ApiKeyCredential.organization_id == context.organization.id,
    ))
    if key is None:
        raise HTTPException(status_code=404, detail="API-ключ не найден.")
    if _key_status(key) in {"revoked", "expired"}:
        raise HTTPException(status_code=409, detail="Нельзя изменить отключённый или истёкший ключ.")
    key.name = payload.name.strip()
    key.requests_per_minute = payload.requestsPerMinute
    key.allowed_ips = _validate_ipv4_list(payload.allowedIps)
    _record_audit(db, context, "api_key.updated", target_type="api_key", target_id=str(key.id),
                  details={"publicId": key.public_id})
    db.commit()
    return {"key": _key_dto(key)}


@router.post("/api-keys/{key_id}/rotate")
def rotate_api_key(key_id: str, payload: ApiKeyRotatePayload, request: Request,
                   db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _validate_csrf(request, context.session)
    _require_permission(context, "manageApiKeys")
    try:
        credential_id = uuid.UUID(key_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="API-ключ не найден.") from exc
    old_key = db.scalar(select(ApiKeyCredential).where(
        ApiKeyCredential.id == credential_id,
        ApiKeyCredential.organization_id == context.organization.id,
    ))
    if old_key is None:
        raise HTTPException(status_code=404, detail="API-ключ не найден.")
    if _key_status(old_key) in {"revoked", "expired"}:
        raise HTTPException(status_code=409, detail="Нельзя ротировать отключённый или истёкший ключ.")
    remaining = max(1, int((_aware(old_key.expires_at) - utc_now()).total_seconds() // 86400) + 1)
    new_key, secret = _new_api_key(
        db, context, name=old_key.name, environment=old_key.environment, scope=old_key.scope,
        expires_in_days=min(365, remaining), requests_per_minute=old_key.requests_per_minute,
        allowed_ips=old_key.allowed_ips or [],
    )
    new_key.expires_at = old_key.expires_at
    disabled_at = utc_now() if payload.disableOldAfter == "immediately" else utc_now() + timedelta(hours=24)
    old_key.disable_at = disabled_at
    old_key.replacement_id = new_key.id
    if payload.disableOldAfter == "immediately":
        old_key.revoked_at = disabled_at
        old_key.status = "revoked"
    _record_audit(db, context, "api_key.rotated", target_type="api_key", target_id=str(old_key.id),
                  details={"oldPublicId": old_key.public_id, "newPublicId": new_key.public_id,
                           "disableOldAfter": payload.disableOldAfter})
    _notify_organization(
        db, context.organization.id, category="security", title="API-ключ ротирован",
        description=f"Ключ «{old_key.name}» заменён новым. Проверьте подключение интеграции.",
        href="/api-keys", resource_id=new_key.public_id,
    )
    db.commit()
    return {"key": _key_dto(new_key), "secret": secret,
            "rotation": {"disableOldAt": disabled_at.isoformat().replace("+00:00", "Z"),
                         "replacementPublicId": new_key.public_id}}


@router.post("/api-keys/{key_id}/revoke")
def revoke_api_key(key_id: str, payload: ApiKeyRevokePayload, request: Request,
                   db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _validate_csrf(request, context.session)
    _require_permission(context, "manageApiKeys")
    try:
        credential_id = uuid.UUID(key_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="API-ключ не найден.") from exc
    key = db.scalar(select(ApiKeyCredential).where(
        ApiKeyCredential.id == credential_id,
        ApiKeyCredential.organization_id == context.organization.id,
    ))
    if key is None:
        raise HTTPException(status_code=404, detail="API-ключ не найден.")
    if not hmac.compare_digest(payload.confirmationId.strip(), key.public_id):
        raise HTTPException(status_code=422, detail="Подтверждающий ID не совпадает с публичным ID ключа.")
    key.status = "revoked"
    key.revoked_at = utc_now()
    key.disable_at = key.revoked_at
    _record_audit(db, context, "api_key.revoked", target_type="api_key", target_id=str(key.id),
                  details={"publicId": key.public_id})
    _notify_organization(
        db, context.organization.id, category="security", title="API-ключ отозван",
        description=f"Ключ «{key.name}» отозван.", href="/api-keys", resource_id=key.public_id,
    )
    db.commit()
    return {"key": _key_dto(key)}


@router.get("/api-keys/{key_id}/usage")
def api_key_usage(key_id: str, request: Request, date_from: str | None = None,
                  date_to: str | None = None, period: str | None = None,
                  db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _require_permission(context, "viewApiKeys")
    try:
        credential_id = uuid.UUID(key_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="API-ключ не найден.") from exc
    key = db.scalar(select(ApiKeyCredential).where(
        ApiKeyCredential.id == credential_id,
        ApiKeyCredential.organization_id == context.organization.id,
    ))
    if key is None:
        raise HTTPException(status_code=404, detail="API-ключ не найден.")
    if period:
        period_durations = {
            "24h": timedelta(hours=24), "7d": timedelta(days=7),
            "30d": timedelta(days=30), "90d": timedelta(days=90),
        }
        duration = period_durations.get(period)
        if duration is None or date_from or date_to:
            raise HTTPException(status_code=422, detail="Период статистики не поддерживается.")
        end = utc_now()
        start = end - duration
        period_label = {"24h": "24 часа", "7d": "7 дней", "30d": "30 дней", "90d": "90 дней"}[period]
    else:
        start, end, _, _ = _date_range(date_from, date_to, context.organization.time_zone)
        period_label = f"{date_from or 'всё время'} — {date_to or 'сегодня'}"
    statement = select(ApiKeyUsage).where(ApiKeyUsage.api_key_id == key.id)
    if start is not None:
        statement = statement.where(ApiKeyUsage.created_at >= start)
    if end is not None:
        statement = statement.where(ApiKeyUsage.created_at < end)
    usage = list(db.scalars(statement))
    if not usage:
        return {"requests": 0, "errors": 0, "periodLabel": period_label}
    return {"requests": len(usage), "errors": sum(1 for item in usage if item.status_code >= 400),
            "periodLabel": period_label}


@router.get("/api-keys/events")
def api_key_events(request: Request, limit: int = Query(50, ge=1, le=200),
                   db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _require_permission(context, "viewApiKeys")
    rows = db.scalars(select(PortalAuditEvent).where(
        PortalAuditEvent.organization_id == context.organization.id,
        PortalAuditEvent.action.like("api_key.%"),
    ).order_by(PortalAuditEvent.created_at.desc()).limit(limit))
    events = [{
        "id": str(item.id), "action": item.action,
        "actionLabel": {
            "api_key.created": "Создан API-ключ", "api_key.updated": "Изменены настройки API-ключа",
            "api_key.rotated": "API-ключ ротирован", "api_key.revoked": "API-ключ отозван",
        }.get(item.action, "Действие с API-ключом"),
        "actor": context.user.full_name if item.actor_user_id == context.user.id else "Сотрудник организации",
        "createdAt": _aware(item.created_at).isoformat().replace("+00:00", "Z"),
        "result": item.result,
        "publicId": (item.details or {}).get("publicId") or (item.details or {}).get("newPublicId"),
    } for item in rows]
    return {"items": events}


def _role_label(role: str) -> str:
    return {"owner": "Владелец", "admin": "Администратор", "analyst": "Аналитик",
            "viewer": "Наблюдатель"}.get(role, "Сотрудник")


def _profile_snapshot(context: AuthContext) -> dict[str, Any]:
    parts = context.user.full_name.strip().split(maxsplit=1)
    first_name = parts[0] if parts else ""
    last_name = parts[1] if len(parts) > 1 else ""
    return {
        "id": str(context.user.id),
        "firstName": first_name,
        "lastName": last_name,
        "workEmail": context.user.email,
        "role": {"name": _role_label(context.membership.role), "code": context.membership.role},
        "organization": {"id": str(context.organization.id), "name": context.organization.display_name},
        "avatarUrl": None,
        "timezone": {
            "mode": context.user.time_zone_mode,
            "timeZone": context.user.personal_time_zone,
            "organizationTimeZone": context.organization.time_zone,
        },
        "version": str(context.user.profile_revision),
    }


def _safe_user_agent(value: str | None) -> str:
    if not value:
        return "Браузер"
    return " ".join(value.replace("\r", " ").replace("\n", " ").split())[:240] or "Браузер"


def _session_dto(item: PortalSession, current_id: uuid.UUID) -> dict[str, Any]:
    device = _safe_user_agent(item.user_agent)
    return {
        "id": str(item.id), "browser": device, "os": "Не определена", "device": device,
        "ip": None,
        "lastActiveAt": _aware(item.last_seen_at).isoformat().replace("+00:00", "Z"),
        "createdAt": _aware(item.created_at).isoformat().replace("+00:00", "Z"),
        "expiresAt": _aware(item.expires_at).isoformat().replace("+00:00", "Z"),
        "isCurrent": item.id == current_id,
    }


@router.get("/profile")
def get_profile(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    return _profile_snapshot(context)


@router.patch("/profile")
def update_profile(payload: ProfileUpdatePayload, request: Request,
                   db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _validate_csrf(request, context.session)
    if payload.expectedVersion != str(context.user.profile_revision):
        raise HTTPException(status_code=409, detail="Профиль изменён в другой сессии. Обновите страницу.")
    first_name = payload.firstName.strip()
    last_name = payload.lastName.strip()
    if not first_name or not last_name:
        raise HTTPException(status_code=422, detail="Имя и фамилия обязательны.")
    mode = payload.timezone.get("mode")
    time_zone = payload.timezone.get("timeZone")
    if mode == "organization":
        context.user.time_zone_mode = "organization"
        context.user.personal_time_zone = None
    elif mode == "personal":
        try:
            ZoneInfo(str(time_zone))
        except ZoneInfoNotFoundError as exc:
            raise HTTPException(status_code=422, detail="Укажите действующий часовой пояс IANA.") from exc
        context.user.time_zone_mode = "personal"
        context.user.personal_time_zone = str(time_zone)
    else:
        raise HTTPException(status_code=422, detail="Неизвестный режим часового пояса.")
    context.user.full_name = f"{first_name} {last_name}".strip()
    context.user.profile_revision += 1
    _record_audit(db, context, "profile.updated", target_type="user", target_id=str(context.user.id))
    db.commit()
    return _profile_snapshot(context)


@router.get("/security/overview")
def security_overview(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    events = db.scalars(select(PortalAuditEvent).where(
        PortalAuditEvent.organization_id == context.organization.id,
        PortalAuditEvent.actor_user_id == context.user.id,
    ).order_by(PortalAuditEvent.created_at.desc()).limit(10))
    return {
        "twoFactor": {"required": False, "enabled": False, "available": False},
        "recoveryCodesRemaining": None,
        "newDeviceAlerts": context.user.new_device_alerts,
        "auditEvents": [{
            "id": str(item.id), "title": item.action.replace("_", " ").replace(".", " · "),
            "occurredAt": _aware(item.created_at).isoformat().replace("+00:00", "Z"),
        } for item in events],
    }


@router.post("/security/password")
def change_password(payload: PasswordChangePayload, request: Request,
                    db: Session = Depends(get_db)) -> dict[str, bool]:
    context = _auth_context(request, db)
    assert context is not None
    _validate_csrf(request, context.session)
    if not verify_password(payload.currentPassword, context.user.password_hash):
        raise HTTPException(status_code=422, detail="Текущий пароль указан неверно.")
    if hmac.compare_digest(payload.currentPassword, payload.newPassword):
        raise HTTPException(status_code=422, detail="Новый пароль должен отличаться от текущего.")
    context.user.password_hash = hash_password(payload.newPassword)
    context.user.updated_at = utc_now()
    db.execute(
        PortalSession.__table__.update()
        .where(PortalSession.user_id == context.user.id, PortalSession.id != context.session.id,
               PortalSession.revoked_at.is_(None))
        .values(revoked_at=utc_now())
    )
    _record_audit(db, context, "security.password_changed", target_type="user", target_id=str(context.user.id))
    db.commit()
    return {"ok": True}


@router.post("/security/new-device-alerts")
def set_new_device_alerts(payload: dict[str, Any], request: Request,
                          db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _validate_csrf(request, context.session)
    enabled = payload.get("enabled")
    if not isinstance(enabled, bool):
        raise HTTPException(status_code=422, detail="Поле enabled должно быть логическим.")
    context.user.new_device_alerts = enabled
    db.commit()
    return {"ok": True, "enabled": enabled}


@router.get("/sessions")
def list_sessions(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    rows = db.scalars(select(PortalSession).where(
        PortalSession.user_id == context.user.id,
        PortalSession.revoked_at.is_(None),
        PortalSession.expires_at > utc_now(),
    ).order_by(PortalSession.last_seen_at.desc()))
    return {"sessions": [_session_dto(item, context.session.id) for item in rows]}


@router.delete("/sessions/{session_id}")
def revoke_session(session_id: str, request: Request,
                   db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _validate_csrf(request, context.session)
    try:
        target_id = uuid.UUID(session_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Сессия не найдена.") from exc
    target = db.scalar(select(PortalSession).where(
        PortalSession.id == target_id, PortalSession.user_id == context.user.id,
    ))
    if target is None:
        raise HTTPException(status_code=404, detail="Сессия не найдена.")
    if target.id == context.session.id:
        raise HTTPException(status_code=409, detail="Текущую сессию завершите через выход из кабинета.")
    target.revoked_at = utc_now()
    _record_audit(db, context, "security.session_revoked", target_type="session", target_id=str(target.id))
    db.commit()
    return {"ok": True, "session": {"id": str(target.id), "revoked": True}}


@router.post("/sessions/revoke-others")
def revoke_other_sessions(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _validate_csrf(request, context.session)
    result = db.execute(
        PortalSession.__table__.update()
        .where(PortalSession.user_id == context.user.id, PortalSession.id != context.session.id,
               PortalSession.revoked_at.is_(None))
        .values(revoked_at=utc_now())
    )
    _record_audit(db, context, "security.other_sessions_revoked", target_type="user", target_id=str(context.user.id))
    db.commit()
    return {"ok": True, "revokedCount": result.rowcount or 0}


def _organization_snapshot(context: AuthContext, db: Session) -> dict[str, Any]:
    org = context.organization
    employees_rows = db.execute(
        select(OrganizationMembership, PortalUser).join(
            PortalUser, PortalUser.id == OrganizationMembership.user_id
        ).where(OrganizationMembership.organization_id == org.id)
        .order_by(OrganizationMembership.created_at.asc())
    ).all()
    employees = [{
        "id": str(membership.id), "userId": str(user.id), "name": user.full_name,
        "email": user.email, "roleId": membership.role, "status": membership.status,
        "lastLoginAt": _aware(user.last_login_at).isoformat().replace("+00:00", "Z") if user.last_login_at else None,
    } for membership, user in employees_rows]
    roles = [
        {"id": "owner", "name": "Владелец", "code": "owner", "system": True, "isOwner": True,
         "editable": False, "permissions": ROLE_PERMISSIONS["owner"]},
        {"id": "admin", "name": "Администратор", "code": "admin", "system": True,
         "editable": False, "permissions": ROLE_PERMISSIONS["admin"]},
        {"id": "analyst", "name": "Аналитик", "code": "analyst", "system": True,
         "editable": False, "permissions": ROLE_PERMISSIONS["analyst"]},
        {"id": "viewer", "name": "Наблюдатель", "code": "viewer", "system": True,
         "editable": False, "permissions": ROLE_PERMISSIONS["viewer"]},
    ]
    sessions_rows = db.execute(
        select(PortalSession, PortalUser).join(PortalUser, PortalUser.id == PortalSession.user_id)
        .where(PortalSession.organization_id == org.id, PortalSession.revoked_at.is_(None),
               PortalSession.expires_at > utc_now())
        .order_by(PortalSession.last_seen_at.desc()).limit(100)
    ).all()
    sessions = [{
        "id": str(session.id), "employeeId": str(user.id), "employeeName": user.full_name,
        "device": _safe_user_agent(session.user_agent),
        "lastActiveAt": _aware(session.last_seen_at).isoformat().replace("+00:00", "Z"),
        "current": session.id == context.session.id,
    } for session, user in sessions_rows]
    legal_request = db.scalar(select(PortalLegalChangeRequest).where(
        PortalLegalChangeRequest.organization_id == org.id
    ).order_by(PortalLegalChangeRequest.created_at.desc()).limit(1))
    organization_data = {
        "id": str(org.id), "displayName": org.display_name, "legalName": org.legal_name,
        "taxId": org.tax_id, "kpp": org.kpp, "ogrn": org.ogrn,
        "legalAddress": org.legal_address, "legalVerified": org.legal_verified,
        "contactEmail": org.contact_email, "billingEmail": org.billing_email,
        "timezone": org.time_zone,
        "legalChangeRequest": ({"id": str(legal_request.id), "status": legal_request.status,
                                "reason": legal_request.description,
                                "updatedAt": _aware(legal_request.updated_at).isoformat().replace("+00:00", "Z")}
                               if legal_request else None),
    }
    return {
        "organization": organization_data,
        "permissions": {key: value for key, value in context.permissions.items()
                        if key in {"viewOrganization", "updateOrganization", "requestLegalChange",
                                   "viewEmployees", "manageEmployees", "inviteEmployee", "viewRoles",
                                   "createRoles", "editRoles", "viewSecurity", "manageSecurityPolicies",
                                   "terminateSessions", "viewAudit", "viewNotifications", "manageNotifications"}},
        "delegation": {"roleIds": ["analyst", "viewer"] if context.membership.role in {"owner", "admin"} else [],
                       "permissions": []},
        "employees": employees,
        "roles": roles,
        "security": {
            "mfaRequired": False,
            "ipRestriction": {"enabled": False, "required": False, "allowlist": []},
            "ipRestrictionRequired": False,
            "sessions": sessions,
            "mfaAvailable": False,
        },
        "notifications": {"events": [], "additionalRecipients": []},
        "timezones": [{"id": zone, "label": zone} for zone in sorted(available_timezones())],
        "revision": str(org.settings_revision),
    }


@router.get("/organizations/current/settings")
def get_organization_settings(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    if not any(context.permissions.get(key) for key in ("viewOrganization", "viewEmployees", "viewSecurity")):
        raise HTTPException(status_code=403, detail="Настройки организации недоступны для вашей роли.")
    return _organization_snapshot(context, db)


@router.patch("/organizations/current/settings")
def update_organization_settings(payload: OrganizationUpdatePayload, request: Request,
                                 db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _validate_csrf(request, context.session)
    _require_permission(context, "updateOrganization")
    org = context.organization
    if payload.expectedRevision != str(org.settings_revision):
        raise HTTPException(status_code=409, detail="Настройки организации уже изменены. Обновите страницу.")
    values = payload.organization
    legal_fields = {
        "legalName": org.legal_name,
        "taxId": org.tax_id,
        "kpp": org.kpp,
        "ogrn": org.ogrn,
        "legalAddress": org.legal_address,
    }
    for field_name, current_value in legal_fields.items():
        if field_name in values and values[field_name] != current_value:
            raise HTTPException(
                status_code=409,
                detail="Юридические реквизиты нельзя изменить напрямую. Создайте заявку на проверку изменений.",
            )
    display_name = str(values.get("displayName", org.display_name)).strip()
    if not display_name or len(display_name) > 200:
        raise HTTPException(status_code=422, detail="Укажите корректное название организации.")
    zone = str(values.get("timezone", org.time_zone))
    try:
        ZoneInfo(zone)
    except ZoneInfoNotFoundError as exc:
        raise HTTPException(status_code=422, detail="Укажите действующий часовой пояс IANA.") from exc
    contact_email = values.get("contactEmail", org.contact_email)
    billing_email = values.get("billingEmail", org.billing_email)
    for candidate in (contact_email, billing_email):
        if candidate is not None and (not isinstance(candidate, str) or "@" not in candidate or len(candidate) > 320):
            raise HTTPException(status_code=422, detail="Укажите корректный адрес электронной почты.")
    org.display_name = display_name
    org.time_zone = zone
    org.contact_email = contact_email or None
    org.billing_email = billing_email or None
    org.settings_revision += 1
    _record_audit(db, context, "organization.updated", target_type="organization", target_id=str(org.id))
    _notify_organization(db, org.id, category="organization", title="Настройки организации изменены",
                         description="Изменены название, часовой пояс или контактные адреса организации.",
                         href="/settings")
    db.commit()
    return {"ok": True, "organization": _organization_snapshot(context, db)["organization"]}


@router.post("/organizations/current/legal-change")
def request_legal_change(payload: LegalChangePayload, request: Request,
                         db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _validate_csrf(request, context.session)
    _require_permission(context, "requestLegalChange")
    item = PortalLegalChangeRequest(
        organization_id=context.organization.id,
        created_by_user_id=context.user.id,
        description=payload.description.strip(),
    )
    db.add(item)
    db.flush()
    _record_audit(db, context, "organization.legal_change_requested", target_type="legal_change",
                  target_id=str(item.id))
    _notify_organization(db, context.organization.id, category="organization",
                         title="Создана заявка на изменение реквизитов",
                         description="Заявка на изменение юридических реквизитов ожидает проверки.",
                         href="/settings")
    db.commit()
    return {"ok": True, "request": {"id": str(item.id), "status": item.status,
                                     "reason": item.description}}


@router.patch("/organizations/current/employees/{membership_id}")
def update_employee(membership_id: str, payload: EmployeeUpdatePayload, request: Request,
                    db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _validate_csrf(request, context.session)
    _require_permission(context, "manageEmployees")
    try:
        target_id = uuid.UUID(membership_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Сотрудник не найден.") from exc
    membership = db.scalar(select(OrganizationMembership).where(
        OrganizationMembership.id == target_id,
        OrganizationMembership.organization_id == context.organization.id,
    ))
    if membership is None:
        raise HTTPException(status_code=404, detail="Сотрудник не найден.")
    if payload.expectedRevision is not None and payload.expectedRevision != str(context.organization.settings_revision):
        raise HTTPException(status_code=409, detail="Состав организации изменился. Обновите страницу.")
    if payload.action == "change-role":
        if payload.roleId not in {"admin", "analyst", "viewer"}:
            raise HTTPException(status_code=422, detail="Назначение роли владельца или неизвестной роли запрещено.")
        if membership.role == "owner":
            owners = list(db.scalars(select(OrganizationMembership).where(
                OrganizationMembership.organization_id == context.organization.id,
                OrganizationMembership.role == "owner", OrganizationMembership.status == "active",
            ).with_for_update()))
            if len(owners) <= 1:
                raise HTTPException(status_code=409, detail="Нельзя изменить роль последнего действующего владельца.")
        membership.role = payload.roleId
    elif payload.action in {"block", "revoke"}:
        if membership.role == "owner":
            owners = list(db.scalars(select(OrganizationMembership).where(
                OrganizationMembership.organization_id == context.organization.id,
                OrganizationMembership.role == "owner", OrganizationMembership.status == "active",
            ).with_for_update()))
            if len(owners) <= 1:
                raise HTTPException(status_code=409, detail="Нельзя отключить последнего действующего владельца.")
        membership.status = "blocked" if payload.action == "block" else "revoked"
        user_sessions = db.execute(
            PortalSession.__table__.update()
            .where(PortalSession.user_id == membership.user_id,
                   PortalSession.organization_id == context.organization.id,
                   PortalSession.revoked_at.is_(None))
            .values(revoked_at=utc_now())
        )
    elif payload.action == "restore":
        if membership.status != "blocked":
            raise HTTPException(status_code=409, detail="Восстановить можно только заблокированного сотрудника.")
        membership.status = "active"
    context.organization.settings_revision += 1
    target_user = db.get(PortalUser, membership.user_id)
    _record_audit(db, context, f"organization.employee_{payload.action.replace('-', '_')}",
                  target_type="membership", target_id=str(membership.id))
    db.commit()
    return {"ok": True, "employee": {
        "id": str(membership.id), "name": target_user.full_name if target_user else "Сотрудник",
        "email": target_user.email if target_user else "", "roleId": membership.role,
        "status": membership.status,
    }}


@router.get("/organizations/current/audit")
def organization_audit(request: Request, limit: int = Query(50, ge=1, le=200),
                       db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _require_permission(context, "viewAudit")
    rows = db.scalars(select(PortalAuditEvent).where(
        PortalAuditEvent.organization_id == context.organization.id
    ).order_by(PortalAuditEvent.created_at.desc()).limit(limit))
    return {"items": [{
        "id": str(item.id), "action": item.action, "actionLabel": item.action.replace("_", " ").replace(".", " · "),
        "actor": (db.get(PortalUser, item.actor_user_id).full_name
                  if item.actor_user_id and db.get(PortalUser, item.actor_user_id) else "Система"),
        "createdAt": _aware(item.created_at).isoformat().replace("+00:00", "Z"),
        "result": item.result,
    } for item in rows]}


@router.post("/organizations/current/sessions/{session_id}/terminate")
def terminate_organization_session(session_id: str, request: Request,
                                   db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _validate_csrf(request, context.session)
    _require_permission(context, "terminateSessions")
    try:
        target_id = uuid.UUID(session_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Сессия не найдена.") from exc
    target = db.scalar(select(PortalSession).where(
        PortalSession.id == target_id,
        PortalSession.organization_id == context.organization.id,
    ))
    if target is None:
        raise HTTPException(status_code=404, detail="Сессия не найдена.")
    if target.id == context.session.id:
        raise HTTPException(status_code=409, detail="Текущую сессию завершите через выход из кабинета.")
    target.revoked_at = utc_now()
    _record_audit(db, context, "organization.session_terminated", target_type="session", target_id=str(target.id))
    db.commit()
    return {"ok": True, "session": {"id": str(target.id), "revoked": True}}


def _notification_dto(item: PortalNotification, time_zone: str) -> dict[str, Any]:
    created = _aware(item.created_at)
    return {
        "id": str(item.id), "category": item.category,
        "title": item.title, "description": item.description,
        "createdAt": created.isoformat().replace("+00:00", "Z"),
        "sequence": item.sequence, "isRead": item.is_read,
        "resourceId": item.related_resource_id,
        "href": item.href,
        "allowed": True,
    }


@router.get("/notifications")
def list_notifications(request: Request, cursor: str | None = None,
                       limit: int = Query(25, ge=1, le=100),
                       db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _require_permission(context, "viewNotifications")
    statement = select(PortalNotification).where(
        PortalNotification.organization_id == context.organization.id,
        PortalNotification.recipient_user_id == context.user.id,
    )
    if cursor:
        try:
            sequence = int(cursor)
            if sequence < 1:
                raise ValueError
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="Некорректный курсор уведомлений.") from exc
        statement = statement.where(PortalNotification.sequence < sequence)
    rows = list(db.scalars(
        statement.order_by(PortalNotification.sequence.desc()).limit(limit + 1)
    ))
    has_more = len(rows) > limit
    rows = rows[:limit]
    next_cursor = str(rows[-1].sequence) if has_more and rows else None
    return {
        "items": [_notification_dto(item, context.organization.time_zone) for item in rows],
        "nextCursor": next_cursor,
        "hasMore": has_more,
        "timezone": context.organization.time_zone,
    }


@router.get("/notifications/unread-count")
def unread_notifications_count(request: Request, db: Session = Depends(get_db)) -> dict[str, int]:
    context = _auth_context(request, db)
    assert context is not None
    _require_permission(context, "viewNotifications")
    count = db.scalar(select(func.count()).select_from(PortalNotification).where(
        PortalNotification.organization_id == context.organization.id,
        PortalNotification.recipient_user_id == context.user.id,
        PortalNotification.is_read.is_(False),
    )) or 0
    return {"unreadCount": int(count)}


@router.post("/notifications/{notification_id}/read")
def mark_notification_read(notification_id: str, request: Request,
                            db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _validate_csrf(request, context.session)
    _require_permission(context, "viewNotifications")
    try:
        item_id = uuid.UUID(notification_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Уведомление не найдено.") from exc
    item = db.scalar(select(PortalNotification).where(
        PortalNotification.id == item_id,
        PortalNotification.organization_id == context.organization.id,
        PortalNotification.recipient_user_id == context.user.id,
    ))
    if item is None:
        raise HTTPException(status_code=404, detail="Уведомление не найдено.")
    if not item.is_read:
        item.is_read = True
        item.read_at = utc_now()
        db.commit()
    unread_count = db.scalar(select(func.count()).select_from(PortalNotification).where(
        PortalNotification.organization_id == context.organization.id,
        PortalNotification.recipient_user_id == context.user.id,
        PortalNotification.is_read.is_(False),
    )) or 0
    return {"ok": True, "readAt": _aware(item.read_at or utc_now()).isoformat().replace("+00:00", "Z"),
            "unreadCount": int(unread_count)}


@router.post("/notifications/read-all")
def mark_all_notifications_read(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _validate_csrf(request, context.session)
    _require_permission(context, "viewNotifications")
    # Read-through sequence is captured and applied within this transaction.
    read_through = db.scalar(select(func.max(PortalNotification.sequence)).where(
        PortalNotification.organization_id == context.organization.id,
        PortalNotification.recipient_user_id == context.user.id,
    )) or 0
    now = utc_now()
    db.query(PortalNotification).filter(
        PortalNotification.organization_id == context.organization.id,
        PortalNotification.recipient_user_id == context.user.id,
        PortalNotification.sequence <= read_through,
        PortalNotification.is_read.is_(False),
    ).update({"is_read": True, "read_at": now}, synchronize_session=False)
    remaining = db.scalar(select(func.count()).select_from(PortalNotification).where(
        PortalNotification.organization_id == context.organization.id,
        PortalNotification.recipient_user_id == context.user.id,
        PortalNotification.is_read.is_(False),
    )) or 0
    db.commit()
    return {"ok": True, "unreadCount": int(remaining),
            "readAt": now.isoformat().replace("+00:00", "Z"),
            "readThroughSequence": int(read_through)}


@router.get("/notifications/stream")
async def notification_stream(request: Request):
    factory = getattr(request.app.state, "portal_session_factory", None)
    if factory is None:
        raise HTTPException(status_code=503, detail="Хранилище кабинета недоступно.")
    with factory() as db:
        context = _auth_context(request, db)
        assert context is not None
        _require_permission(context, "viewNotifications")
        user_id, organization_id = context.user.id, context.organization.id
        last_event_id = request.headers.get("last-event-id", "0")
        try:
            last_sequence = max(0, int(last_event_id))
        except ValueError:
            last_sequence = 0
        zone = context.organization.time_zone

    async def events():
        nonlocal last_sequence
        while not await request.is_disconnected():
            with factory() as db:
                rows = list(db.scalars(select(PortalNotification).where(
                    PortalNotification.organization_id == organization_id,
                    PortalNotification.recipient_user_id == user_id,
                    PortalNotification.sequence > last_sequence,
                ).order_by(PortalNotification.sequence.asc()).limit(100)))
                for item in rows:
                    last_sequence = item.sequence
                    payload = _notification_dto(item, zone)
                    yield f"id: {item.sequence}\nevent: notification.created\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
            yield ": keep-alive\n\n"
            await asyncio.sleep(10)

    import json
    return StreamingResponse(events(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no",
        "Connection": "keep-alive",
    })


def _month_bounds(month: str, time_zone: str) -> tuple[date, date, datetime, datetime]:
    try:
        year, month_number = (int(piece) for piece in month.split("-", 1))
        start_day = date(year, month_number, 1)
        end_day = date(year + (month_number == 12), 1 if month_number == 12 else month_number + 1, 1)
        zone = ZoneInfo(time_zone)
    except (ValueError, TypeError, ZoneInfoNotFoundError) as exc:
        raise HTTPException(status_code=422, detail="Месяц должен быть в формате YYYY-MM.") from exc
    start = datetime.combine(start_day, time.min, zone).astimezone(timezone.utc)
    end = datetime.combine(end_day, time.min, zone).astimezone(timezone.utc)
    return start_day, end_day, start, end


def _require_billing_read(context: AuthContext) -> None:
    _require_permission(context, "viewBilling")


@router.get("/billing/periods")
def billing_periods(request: Request, db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _require_billing_read(context)
    zone = ZoneInfo(context.organization.time_zone)
    rows = db.scalars(select(ExplanationRequest.created_at).where(
        ExplanationRequest.organization_id == context.organization.id
    ).order_by(ExplanationRequest.created_at.desc()))
    month_values = {_aware(created).astimezone(zone).strftime("%Y-%m") for created in rows}
    month_values.update(db.scalars(select(PlatformInvoice.billing_period).where(
        PlatformInvoice.organization_id == context.organization.id)))
    months = sorted(month_values, reverse=True)
    return {"periods": [{"month": item, "label": item} for item in months]}


@router.get("/billing/invoices")
def billing_invoices(request: Request, db: Session = Depends(get_db)) -> dict[str, list[Any]]:
    context = _auth_context(request, db)
    assert context is not None
    _require_billing_read(context)
    rows = list(db.scalars(select(PlatformInvoice).where(
        PlatformInvoice.organization_id == context.organization.id
    ).order_by(PlatformInvoice.issued_at.desc())))
    items = []
    for invoice in rows:
        paid = db.scalar(select(func.coalesce(func.sum(PlatformPayment.amount), 0)).where(
            PlatformPayment.invoice_id == invoice.id)) or Decimal("0")
        amount = Decimal(invoice.amount)
        items.append({
            "id": str(invoice.id), "number": invoice.invoice_number,
            "month": invoice.billing_period, "billableUnits": invoice.billable_requests,
            "requestCount": invoice.billable_requests, "amount": float(amount),
            "currency": invoice.currency, "balanceDue": float(max(Decimal("0"), amount - Decimal(paid))),
            "dueDate": _aware(invoice.due_at).isoformat().replace("+00:00", "Z") if invoice.due_at else None,
            "status": invoice.status, "documents": [],
        })
    return {"items": items}


@router.get("/billing/periods/{month}")
def billing_month_summary(month: str, request: Request,
                          db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _require_billing_read(context)
    _, _, start, end = _month_bounds(month, context.organization.time_zone)
    records = list(db.scalars(select(ExplanationRequest).where(
        ExplanationRequest.organization_id == context.organization.id,
        ExplanationRequest.created_at >= start,
        ExplanationRequest.created_at < end,
    )))
    assigned = db.get(OrganizationTariff, context.organization.id)
    plan = db.get(TariffPlan, assigned.plan_id) if assigned else None
    invoice = db.scalar(select(PlatformInvoice).where(
        PlatformInvoice.organization_id == context.organization.id,
        PlatformInvoice.billing_period == month,
    ))
    if invoice is not None:
        rate = Decimal(invoice.price_per_request)
        billable_units = invoice.billable_requests
        amount = Decimal(invoice.amount)
        currency = invoice.currency
        tariff_status = "Счёт выставлен" if invoice.status in {"issued", "overdue"} else "Счёт закрыт"
        effective_from = _aware(invoice.issued_at).isoformat().replace("+00:00", "Z")
        invoice_id = str(invoice.id)
        paid = db.scalar(select(func.coalesce(func.sum(PlatformPayment.amount), 0)).where(
            PlatformPayment.invoice_id == invoice.id)) or Decimal("0")
    elif plan is not None:
        rate = Decimal(assigned.custom_price_per_request if assigned.custom_price_per_request is not None
                       else plan.price_per_request)
        billable_units = max(0, len(records) - plan.included_requests)
        amount = (rate * Decimal(billable_units)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        currency = plan.currency
        tariff_status = "Действует" if plan.status == "active" else "Не действует"
        effective_from = _aware(assigned.effective_from).isoformat().replace("+00:00", "Z")
        invoice_id = None
        paid = Decimal("0")
    else:
        rate = None
        billable_units = len(records)
        amount = None
        currency = None
        tariff_status = None
        effective_from = None
        invoice_id = None
        paid = Decimal("0")
    return {
        "month": month,
        "tariff": {"amountPerUnit": float(rate) if rate is not None else None,
                   "currency": currency, "unitLabel": "одно объяснение",
                   "statusLabel": tariff_status, "effectiveFrom": effective_from,
                   "effectiveTo": None, "planName": plan.name if plan else None},
        "accrual": {"amount": float(amount) if amount is not None else None,
                    "currency": currency, "billableUnits": billable_units,
                    "paidAmount": float(paid),
                    "balanceDue": float(max(Decimal("0"), amount - Decimal(paid))) if amount is not None else None,
                    "invoiceId": invoice_id},
        "source": "platform_invoice" if invoice is not None else (
            "assigned_tariff_estimate" if plan is not None else "persisted_explanation_requests"),
    }


@router.get("/billing/periods/{month}/details")
def billing_accrual_details(month: str, request: Request,
                            db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _require_billing_read(context)
    _, _, start, end = _month_bounds(month, context.organization.time_zone)
    records = list(db.scalars(select(ExplanationRequest).where(
        ExplanationRequest.organization_id == context.organization.id,
        ExplanationRequest.created_at >= start,
        ExplanationRequest.created_at < end,
    ).order_by(ExplanationRequest.created_at.asc())))
    summary = billing_month_summary(month, request, db)
    tariff = summary["tariff"]
    accrual = summary["accrual"]
    rate = tariff["amountPerUnit"]
    currency = tariff["currency"]
    included = 0
    assigned = db.get(OrganizationTariff, context.organization.id)
    plan = db.get(TariffPlan, assigned.plan_id) if assigned else None
    if plan and accrual.get("invoiceId") is None:
        included = plan.included_requests
    elif plan and accrual.get("invoiceId"):
        included = max(0, len(records) - (accrual.get("billableUnits") or 0))
    items = []
    for index, record in enumerate(records):
        billable = index >= included and rate is not None
        items.append({
            "id": str(record.id), "requestId": str(record.id),
            "occurredAt": _aware(record.created_at).isoformat().replace("+00:00", "Z"),
            "status": record.status, "units": 1,
            "clarificationsCount": record.clarification_count,
            "amount": float(rate) if billable else (0.0 if rate is not None else None),
            "currency": currency,
        })
    return {"items": items, "totalRows": len(items), "totalAmount": accrual["amount"],
            "currency": currency, "month": month}


@router.get("/billing/periods/{month}/details.csv")
def export_billing_accrual_details(month: str, request: Request,
                                   db: Session = Depends(get_db)):
    context = _auth_context(request, db)
    assert context is not None
    _require_billing_read(context)
    _require_permission(context, "downloadDocuments")
    details = billing_accrual_details(month, request, db)
    output = io.StringIO(newline="")
    writer = csv.writer(output, delimiter=";", lineterminator="\r\n")
    writer.writerow([
        "ID обращения", "Дата и время", "Статус", "Уточнения",
        "Оплачиваемые единицы", "Начислено", "Валюта",
    ])
    status_labels = {
        "completed": "Готово", "ready": "Готово", "success": "Готово",
        "processing": "В обработке", "pending": "В обработке", "in_progress": "В обработке",
        "queued": "В обработке", "limited": "Ограниченный ответ", "partial": "Ограниченный ответ",
        "error": "Ошибка", "failed": "Ошибка", "failure": "Ошибка",
    }
    for item in details["items"]:
        raw_status = str(item.get("status") or "").strip().lower()
        writer.writerow([
            item.get("requestId") or item.get("id") or "",
            item.get("occurredAt") or "",
            status_labels.get(raw_status, "Неизвестен"),
            item.get("clarificationsCount") if item.get("clarificationsCount") is not None else "",
            item.get("units") if item.get("units") is not None else "",
            item.get("amount") if item.get("amount") is not None else "",
            item.get("currency") or "",
        ])
    filename = f"creditshield-billing-{month}.csv"
    return Response(
        content="\ufeff" + output.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/billing/contract")
def billing_contract(request: Request, month: str | None = None,
                     db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _require_billing_read(context)
    if month:
        _month_bounds(month, context.organization.time_zone)
    assigned = db.get(OrganizationTariff, context.organization.id)
    plan = db.get(TariffPlan, assigned.plan_id) if assigned else None
    if plan is None:
        return {"title": None, "version": None, "effectiveFrom": None,
                "effectiveTo": None, "text": None, "month": month}
    price = assigned.custom_price_per_request if assigned.custom_price_per_request is not None else plan.price_per_request
    return {"title": plan.name, "version": plan.code,
            "effectiveFrom": _aware(assigned.effective_from).isoformat().replace("+00:00", "Z"),
            "effectiveTo": None,
            "text": plan.description or f"Тариф: {price} {plan.currency} за одно объяснение. Включено обращений: {plan.included_requests}.",
            "month": month}


def _ticket_dto(
    ticket: SupportTicket,
    current_user_id: uuid.UUID,
    *,
    can_manage: bool = False,
) -> dict[str, Any]:
    status_label = {
        "new": "Новое", "in_progress": "В работе", "waiting_for_user": "Ожидает ответа",
        "answered": "Есть ответ", "resolved": "Решено", "closed": "Закрыто",
    }.get(ticket.status, "Неизвестно")
    return {
        "id": str(ticket.id), "number": ticket.ticket_number,
        "ticketNumber": ticket.ticket_number,
        "category": ticket.category, "priority": ticket.priority,
        "status": ticket.status, "statusLabel": status_label,
        "subject": ticket.subject,
        "createdAt": _aware(ticket.created_at).isoformat().replace("+00:00", "Z"),
        "updatedAt": _aware(ticket.updated_at).isoformat().replace("+00:00", "Z"),
        "author": {"id": str(ticket.created_by_user_id), "type": "employee"},
        "canReply": ticket.status not in {"closed", "resolved"},
        "canResolve": can_manage and ticket.status not in {"closed", "resolved"},
        "canRate": ticket.status in {"resolved", "closed"}
            and ticket.created_by_user_id == current_user_id and ticket.rating is None,
        "canReopen": ticket.status in {"resolved", "closed"} and ticket.created_by_user_id == current_user_id,
        "unread": False,
    }


def _support_ticket_for_user(
    db: Session, context: AuthContext, ticket_id: str
) -> SupportTicket:
    try:
        target_id = uuid.UUID(ticket_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Обращение не найдено.") from exc
    ticket = db.scalar(select(SupportTicket).where(
        SupportTicket.id == target_id,
        SupportTicket.organization_id == context.organization.id,
    ))
    if ticket is None:
        raise HTTPException(status_code=404, detail="Обращение не найдено.")
    if not context.permissions.get("manageSupport") and ticket.created_by_user_id != context.user.id:
        raise HTTPException(status_code=404, detail="Обращение не найдено.")
    return ticket


def _idempotency_key(value: str | None) -> str:
    if value is None or not 8 <= len(value) <= 120:
        raise HTTPException(status_code=400, detail="Для изменения требуется корректный Idempotency-Key.")
    return value


@router.get("/support")
def support_list(request: Request, query: str | None = None, status: str | None = None,
                 db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    if not context.permissions.get("readSupport"):
        raise HTTPException(status_code=403, detail="Поддержка недоступна для вашей роли.")
    statement = select(SupportTicket).where(SupportTicket.organization_id == context.organization.id)
    if not context.permissions.get("manageSupport"):
        statement = statement.where(SupportTicket.created_by_user_id == context.user.id)
    if status:
        statement = statement.where(SupportTicket.status == status)
    if query and query.strip():
        pattern = f"%{query.strip()}%"
        statement = statement.where(or_(SupportTicket.subject.ilike(pattern), SupportTicket.ticket_number.ilike(pattern)))
    rows = db.scalars(statement.order_by(SupportTicket.updated_at.desc()).limit(200))
    return {"items": [
        _ticket_dto(item, context.user.id, can_manage=context.permissions.get("manageSupport") is True)
        for item in rows
    ]}


@router.post("/support")
def support_create(payload: SupportCreatePayload, request: Request,
                   idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
                   db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _validate_csrf(request, context.session)
    if not context.permissions.get("readSupport"):
        raise HTTPException(status_code=403, detail="Создание обращений недоступно.")
    key = _idempotency_key(idempotency_key)
    existing = db.scalar(select(SupportTicket).where(
        SupportTicket.organization_id == context.organization.id,
        SupportTicket.idempotency_key == key,
    ))
    if existing is not None:
        return {"ticket": _ticket_dto(existing, context.user.id,
                                       can_manage=context.permissions.get("manageSupport") is True),
                "duplicate": True}
    ticket = SupportTicket(
        organization_id=context.organization.id,
        created_by_user_id=context.user.id,
        ticket_number=f"CS-{utc_now():%Y%m%d}-{uuid.uuid4().hex[:6].upper()}",
        idempotency_key=key,
        category=payload.category,
        priority=payload.priority,
        status="new",
        subject=payload.subject.strip(),
        description=payload.description.strip(),
    )
    db.add(ticket)
    db.flush()
    db.add(SupportMessage(
        ticket_id=ticket.id, organization_id=context.organization.id,
        author_user_id=context.user.id, author_type="employee", author_name=context.user.full_name,
        text=payload.description.strip(), idempotency_key=f"{key}:initial", user_visible=True,
    ))
    _record_audit(db, context, "support.ticket_created", target_type="support_ticket", target_id=str(ticket.id))
    _notify_organization(
        db, context.organization.id, category="support", title="Создано обращение в поддержку",
        description=f"Создано обращение {ticket.ticket_number}.", href="/support", resource_id=str(ticket.id),
    )
    db.commit()
    return {"ticket": _ticket_dto(ticket, context.user.id,
                                   can_manage=context.permissions.get("manageSupport") is True)}


@router.get("/support/{ticket_id}")
def support_get(ticket_id: str, request: Request,
                db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    if not context.permissions.get("readSupport"):
        raise HTTPException(status_code=403, detail="Поддержка недоступна для вашей роли.")
    ticket = _support_ticket_for_user(db, context, ticket_id)
    messages = db.scalars(select(SupportMessage).where(
        SupportMessage.ticket_id == ticket.id,
        SupportMessage.organization_id == context.organization.id,
        SupportMessage.user_visible.is_(True),
    ).order_by(SupportMessage.created_at.asc()))
    dto = _ticket_dto(ticket, context.user.id,
                      can_manage=context.permissions.get("manageSupport") is True)
    dto.update({
        "description": ticket.description,
        "messages": [{
            "id": str(item.id), "text": item.text, "body": item.text,
            "createdAt": _aware(item.created_at).isoformat().replace("+00:00", "Z"),
            "author": {"type": item.author_type, "displayName": item.author_name},
            "userVisible": True, "attachments": [],
        } for item in messages],
        "relatedRequest": None,
    })
    return {"ticket": dto}


@router.get("/support/{ticket_id}/messages")
def support_messages(ticket_id: str, request: Request,
                    db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    if not context.permissions.get("readSupport"):
        raise HTTPException(status_code=403, detail="Поддержка недоступна для вашей роли.")
    ticket = _support_ticket_for_user(db, context, ticket_id)
    rows = db.scalars(select(SupportMessage).where(
        SupportMessage.ticket_id == ticket.id,
        SupportMessage.organization_id == context.organization.id,
        SupportMessage.user_visible.is_(True),
    ).order_by(SupportMessage.created_at.asc()))
    return {"items": [{
        "id": str(item.id), "text": item.text, "body": item.text,
        "createdAt": _aware(item.created_at).isoformat().replace("+00:00", "Z"),
        "author": {"type": item.author_type, "displayName": item.author_name},
        "userVisible": True, "attachments": [],
    } for item in rows]}


@router.post("/support/{ticket_id}/messages")
def support_send_message(ticket_id: str, payload: SupportMessagePayload, request: Request,
                         idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
                         db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _validate_csrf(request, context.session)
    if not context.permissions.get("readSupport"):
        raise HTTPException(status_code=403, detail="Отправка сообщений недоступна.")
    ticket = _support_ticket_for_user(db, context, ticket_id)
    if ticket.status in {"closed", "resolved"} and not context.permissions.get("manageSupport"):
        raise HTTPException(status_code=409, detail="Обращение закрыто. Создайте новое или отправьте запрос на повторное открытие.")
    key = _idempotency_key(idempotency_key)
    duplicate = db.scalar(select(SupportMessage).where(
        SupportMessage.ticket_id == ticket.id, SupportMessage.idempotency_key == key,
    ))
    if duplicate is not None:
        return {"message": {"id": str(duplicate.id), "text": duplicate.text,
                             "userVisible": duplicate.user_visible}, "duplicate": True}
    message = SupportMessage(
        ticket_id=ticket.id, organization_id=context.organization.id,
        author_user_id=context.user.id, author_type="employee", author_name=context.user.full_name,
        text=payload.text.strip(), idempotency_key=key, user_visible=True,
    )
    db.add(message)
    ticket.status = "in_progress"
    ticket.updated_at = utc_now()
    db.flush()
    _record_audit(db, context, "support.message_sent", target_type="support_ticket", target_id=str(ticket.id))
    _notify_organization(
        db, context.organization.id, category="support", title="Новое сообщение в поддержке",
        description=f"В обращении {ticket.ticket_number} добавлено сообщение.",
        href=f"/support/{ticket.id}", resource_id=str(ticket.id),
    )
    db.commit()
    return {"message": {"id": str(message.id), "text": message.text,
                         "userVisible": True,
                         "createdAt": _aware(message.created_at).isoformat().replace("+00:00", "Z")}}


@router.post("/support/{ticket_id}/resolve")
def support_resolve(ticket_id: str, request: Request,
                    idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
                    db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _validate_csrf(request, context.session)
    if not context.permissions.get("manageSupport"):
        raise HTTPException(status_code=403, detail="Недостаточно прав для закрытия обращения.")
    _idempotency_key(idempotency_key)
    ticket = _support_ticket_for_user(db, context, ticket_id)
    if ticket.status in {"resolved", "closed"}:
        return {"ok": True, "status": ticket.status}
    ticket.status = "resolved"
    ticket.resolved_at = utc_now()
    ticket.updated_at = ticket.resolved_at
    _record_audit(db, context, "support.ticket_resolved", target_type="support_ticket", target_id=str(ticket.id))
    db.commit()
    return {"ok": True, "status": ticket.status}


@router.post("/support/{ticket_id}/rate")
def support_rate(ticket_id: str, payload: SupportRatePayload, request: Request,
                 idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
                 db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _validate_csrf(request, context.session)
    _idempotency_key(idempotency_key)
    ticket = _support_ticket_for_user(db, context, ticket_id)
    if ticket.created_by_user_id != context.user.id or ticket.status not in {"resolved", "closed"}:
        raise HTTPException(status_code=403, detail="Оценить можно только своё решённое обращение.")
    if ticket.rating is not None:
        if ticket.rating == payload.rating:
            return {"ok": True, "rating": ticket.rating, "duplicate": True}
        raise HTTPException(status_code=409, detail="Оценка уже отправлена.")
    ticket.rating = payload.rating
    db.commit()
    return {"ok": True, "rating": ticket.rating}


@router.post("/support/{ticket_id}/reopen")
def support_reopen(ticket_id: str, payload: SupportReopenPayload, request: Request,
                   idempotency_key: str | None = Header(None, alias="Idempotency-Key"),
                   db: Session = Depends(get_db)) -> dict[str, Any]:
    context = _auth_context(request, db)
    assert context is not None
    _validate_csrf(request, context.session)
    key = _idempotency_key(idempotency_key)
    ticket = _support_ticket_for_user(db, context, ticket_id)
    stored_key = f"{key}:reopen"
    duplicate = db.scalar(select(SupportMessage).where(
        SupportMessage.ticket_id == ticket.id,
        SupportMessage.idempotency_key == stored_key,
    ))
    if duplicate is not None:
        return {"ok": True, "status": ticket.status, "duplicate": True}
    if ticket.created_by_user_id != context.user.id or ticket.status not in {"resolved", "closed"}:
        raise HTTPException(status_code=403, detail="Повторно открыть можно только своё закрытое обращение.")
    message = SupportMessage(
        ticket_id=ticket.id, organization_id=context.organization.id,
        author_user_id=context.user.id, author_type="employee", author_name=context.user.full_name,
        text=payload.reason.strip(), idempotency_key=stored_key, user_visible=True,
    )
    db.add(message)
    ticket.status = "in_progress"
    ticket.resolved_at = None
    ticket.closed_at = None
    ticket.updated_at = utc_now()
    db.commit()
    return {"ok": True, "status": ticket.status}
