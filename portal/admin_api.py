from __future__ import annotations

import hmac
import os
import re
import secrets
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Generator
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from portal.models import (
    ApiKeyCredential,
    ExplanationMessage,
    ExplanationRequest,
    LoginAttempt,
    Organization,
    OrganizationApplication,
    OrganizationMembership,
    OrganizationTariff,
    PlatformAdmin,
    PlatformAdminSession,
    PlatformApiEvent,
    PlatformAuditEvent,
    PlatformInvoice,
    PlatformPayment,
    PortalSession,
    PortalUser,
    SupportMessage,
    SupportTicket,
    TariffPlan,
    utc_now,
)
from portal.security import hash_password, hash_secret, new_token, verify_password


router = APIRouter(prefix="/_admin", tags=["platform-admin"], include_in_schema=False)
public_router = APIRouter(prefix="/_site", tags=["website"], include_in_schema=False)

ADMIN_COOKIE = "creditshield_admin_session"
ADMIN_CSRF_COOKIE = "creditshield_admin_csrf"
ADMIN_SESSION_TTL = timedelta(hours=8)
LOGIN_WINDOW = timedelta(minutes=15)
LOGIN_MAX_ATTEMPTS = 5
CENT = Decimal("0.01")


class AdminLoginPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=5, max_length=320)
    password: str = Field(min_length=1, max_length=256)


class PublicApplicationPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    organization: str = Field(min_length=2, max_length=200)
    organizationType: str = Field(pattern="^(bank|mfo)$")
    name: str = Field(min_length=2, max_length=200)
    email: str = Field(min_length=5, max_length=320)
    phone: str | None = Field(default=None, max_length=40)
    message: str | None = Field(default=None, max_length=3000)

    @field_validator("organization", "email", mode="before")
    @classmethod
    def trim_required_text(cls, value):
        value = value.strip() if isinstance(value, str) else value
        if isinstance(value, str) and len(value) < 2:
            raise ValueError("Укажите не менее двух символов.")
        return value

    @field_validator("email")
    @classmethod
    def validate_contact_email(cls, value: str) -> str:
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
            raise ValueError("Введите корректный адрес электронной почты.")
        return value.lower()

    @field_validator("name")
    @classmethod
    def validate_contact_name(cls, value: str) -> str:
        value = " ".join(value.split())
        letters = re.findall(r"[^\W\d_]", value, flags=re.UNICODE)
        if len(letters) < 2 or re.search(r"\d", value):
            raise ValueError("Укажите имя буквами; имя не может состоять только из цифр.")
        return value

    @field_validator("phone")
    @classmethod
    def normalize_optional_phone(cls, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        raw = value.strip()
        digits = "".join(character for character in raw if character.isdigit())
        if raw.startswith("00") and digits.startswith("00"):
            digits = digits[2:]
            prefix = "+"
        else:
            prefix = "+" if raw.startswith("+") else ""
        if not 10 <= len(digits) <= 15:
            raise ValueError("Введите телефон с 10–15 цифрами или оставьте поле пустым.")
        return prefix + digits


class ApplicationReviewPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(min_length=3, max_length=3000)


class ApplicationApprovePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slug: str | None = Field(default=None, max_length=80)
    timeZone: str = Field(default="Europe/Vienna", min_length=1, max_length=64)
    planId: str | None = None


class OrganizationCreatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=2, max_length=200)
    slug: str | None = Field(default=None, max_length=80)
    organizationType: str = Field(pattern="^(bank|mfo)$")
    timeZone: str = Field(default="Europe/Vienna", min_length=1, max_length=64)
    legalName: str | None = Field(default=None, max_length=240)
    taxId: str | None = Field(default=None, max_length=32)
    contactEmail: str = Field(min_length=5, max_length=320)
    ownerName: str = Field(min_length=2, max_length=200)
    planId: str | None = None


class OrganizationUpdatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str | None = Field(default=None, pattern="^(active|suspended)$")
    name: str | None = Field(default=None, min_length=2, max_length=200)
    legalName: str | None = Field(default=None, max_length=240)
    taxId: str | None = Field(default=None, max_length=32)
    contactEmail: str | None = Field(default=None, min_length=5, max_length=320)


class PlanPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=2, max_length=48, pattern="^[a-z0-9][a-z0-9_-]*$")
    name: str = Field(min_length=2, max_length=120)
    pricePerRequest: Decimal = Field(ge=0, le=Decimal("1000000"), max_digits=14, decimal_places=4)
    currency: str = Field(default="RUB", pattern="^[A-Z]{3}$")
    includedRequests: int = Field(default=0, ge=0, le=100000000)
    status: str = Field(default="active", pattern="^(draft|active|archived)$")
    description: str | None = Field(default=None, max_length=3000)


class AssignPlanPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    planId: str
    customPricePerRequest: Decimal | None = Field(default=None, ge=0, le=Decimal("1000000"), max_digits=14, decimal_places=4)


class InvoiceGeneratePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    organizationId: str
    billingPeriod: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    dueInDays: int = Field(default=14, ge=1, le=90)


class PaymentPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount: Decimal = Field(gt=0, le=Decimal("1000000000"), max_digits=14, decimal_places=2)
    paymentReference: str = Field(min_length=3, max_length=120)
    paymentMethod: str = Field(default="bank_transfer", pattern="^(bank_transfer|card|other)$")
    note: str | None = Field(default=None, max_length=2000)


class StaffUpdatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role: str | None = Field(default=None, pattern="^(owner|admin|analyst|viewer)$")
    status: str | None = Field(default=None, pattern="^(active|suspended)$")


class StaffCreatePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    organizationId: str
    email: str = Field(min_length=5, max_length=320)
    fullName: str = Field(min_length=2, max_length=200)
    role: str = Field(default="analyst", pattern="^(admin|analyst|viewer)$")


class SupportReplyPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=5000)
    userVisible: bool = True


class SupportStatusPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str = Field(pattern="^(new|in_progress|waiting_for_user|answered|resolved|closed)$")


def _session_factory(request: Request):
    factory = getattr(request.app.state, "portal_session_factory", None)
    if factory is None:
        raise HTTPException(status_code=503, detail="Хранилище CreditShield недоступно.")
    return factory


def _normalize_email(value: str) -> str:
    normalized = value.strip().casefold()
    if len(normalized) > 320 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", normalized):
        raise HTTPException(status_code=422, detail="Укажите корректный адрес электронной почты.")
    return normalized


def _client_ip(request: Request) -> str:
    remote = request.client.host if request.client else "unknown"
    forwarded = request.headers.get("x-forwarded-for", "").split(",", 1)[0].strip()
    if remote in {"127.0.0.1", "::1", "testclient"} and forwarded:
        return forwarded
    return remote


def _db(request: Request) -> Generator[Session, None, None]:
    with _session_factory(request)() as session:
        yield session


def _secure_cookie() -> bool:
    configured = os.environ.get("CREDITSHIELD_COOKIE_SECURE")
    if configured is not None:
        return configured.strip().lower() in {"1", "true", "yes", "on"}
    return os.environ.get("CREDITSHIELD_ENVIRONMENT", "local").lower() in {"staging", "production"}


def _allowed_origins() -> set[str]:
    raw = os.environ.get("CREDITSHIELD_ALLOWED_ORIGINS", "http://localhost:4173,http://127.0.0.1:4173")
    return {value.strip().rstrip("/") for value in raw.split(",") if value.strip()}


def _validate_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if origin and origin.rstrip("/") not in _allowed_origins():
        raise HTTPException(status_code=403, detail="Источник запроса не разрешён.")
    if not origin and os.environ.get("CREDITSHIELD_ENVIRONMENT", "local").lower() == "production":
        raise HTTPException(status_code=403, detail="Для операции требуется same-origin запрос.")


def _check_csrf(request: Request, session: PlatformAdminSession | None = None) -> str:
    _validate_origin(request)
    cookie = request.cookies.get(ADMIN_CSRF_COOKIE, "")
    header = request.headers.get("x-csrf-token", "")
    if not cookie or not header or not hmac.compare_digest(cookie, header):
        raise HTTPException(status_code=403, detail="Проверка CSRF не пройдена.")
    if session and not hmac.compare_digest(hash_secret(header), session.csrf_token_hash):
        raise HTTPException(status_code=403, detail="Проверка CSRF не пройдена.")
    return header


def _set_admin_cookies(response: Response, token: str, csrf: str) -> None:
    response.set_cookie(ADMIN_COOKIE, token, max_age=int(ADMIN_SESSION_TTL.total_seconds()),
                        path="/", secure=_secure_cookie(), httponly=True, samesite="lax")
    response.set_cookie(ADMIN_CSRF_COOKIE, csrf, max_age=int(ADMIN_SESSION_TTL.total_seconds()),
                        path="/", secure=_secure_cookie(), httponly=False, samesite="lax")


def _clear_admin_cookies(response: Response) -> None:
    response.delete_cookie(ADMIN_COOKIE, path="/", secure=_secure_cookie(), httponly=True, samesite="lax")
    response.delete_cookie(ADMIN_CSRF_COOKIE, path="/", secure=_secure_cookie(), httponly=False, samesite="lax")


def _admin_context(request: Request, db: Session, *, required: bool = True) -> tuple[PlatformAdmin, PlatformAdminSession] | None:
    raw = request.cookies.get(ADMIN_COOKIE, "")
    if not raw:
        if required:
            raise HTTPException(status_code=401, detail="Требуется вход администратора.")
        return None
    session = db.scalar(select(PlatformAdminSession).where(PlatformAdminSession.token_hash == hash_secret(raw)))
    now = utc_now()
    if session is None or session.revoked_at is not None or _aware(session.expires_at) <= now:
        if required:
            raise HTTPException(status_code=401, detail="Сессия администратора завершена.")
        return None
    admin = db.get(PlatformAdmin, session.admin_user_id)
    if admin is None or admin.status != "active":
        session.revoked_at = now
        db.commit()
        if required:
            raise HTTPException(status_code=401, detail="Учётная запись администратора отключена.")
        return None
    if (now - _aware(session.last_seen_at)).total_seconds() >= 300:
        session.last_seen_at = now
        db.commit()
    return admin, session


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _require_admin(request: Request, db: Session, *, csrf: bool = False) -> PlatformAdmin:
    context = _admin_context(request, db)
    assert context is not None
    admin, session = context
    if csrf:
        _check_csrf(request, session)
    return admin


def _audit(db: Session, admin: PlatformAdmin, action: str, *, target_type: str | None = None,
           target_id: str | None = None, organization_id: uuid.UUID | None = None,
           details: dict[str, Any] | None = None) -> None:
    db.add(PlatformAuditEvent(admin_user_id=admin.id, organization_id=organization_id,
                             action=action, target_type=target_type, target_id=target_id,
                             details=details or {}))


def _dt(value: datetime | None) -> str | None:
    if value is None:
        return None
    instant = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    return instant.isoformat().replace("+00:00", "Z")


def _uuid(value: str, label: str = "Запись") -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except (ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(status_code=404, detail=f"{label} не найдена.") from exc


def _unique_slug(db: Session, requested: str | None, name: str) -> str:
    translit = str.maketrans({
        "а":"a","б":"b","в":"v","г":"g","д":"d","е":"e","ё":"e","ж":"zh","з":"z","и":"i","й":"i","к":"k","л":"l","м":"m","н":"n","о":"o","п":"p","р":"r","с":"s","т":"t","у":"u","ф":"f","х":"kh","ц":"ts","ч":"ch","ш":"sh","щ":"shch","ы":"y","э":"e","ю":"yu","я":"ya","ъ":"","ь":""
    })
    base = (requested or unicodedata.normalize("NFKD", name.casefold()).translate(translit)).strip().lower()
    base = re.sub(r"[^a-z0-9-]+", "-", base).strip("-")[:70] or "organization"
    candidate, suffix = base, 2
    while db.scalar(select(Organization.id).where(Organization.slug == candidate)) is not None:
        candidate = f"{base[:70]}-{suffix}"
        suffix += 1
    return candidate


def _organization_dto(db: Session, organization: Organization) -> dict[str, Any]:
    count = db.scalar(select(func.count()).select_from(ExplanationRequest).where(
        ExplanationRequest.organization_id == organization.id)) or 0
    org_keys = list(db.scalars(select(ApiKeyCredential).where(ApiKeyCredential.organization_id == organization.id)))
    key_count = sum(1 for key in org_keys if _api_key_status(key) == "active")
    tariff = db.scalar(select(OrganizationTariff).where(OrganizationTariff.organization_id == organization.id))
    plan = db.get(TariffPlan, tariff.plan_id) if tariff else None
    return {
        "id": str(organization.id), "slug": organization.slug, "name": organization.display_name,
        "type": organization.organization_type, "status": organization.status,
        "timeZone": organization.time_zone, "legalName": organization.legal_name,
        "taxId": organization.tax_id, "kpp": organization.kpp, "ogrn": organization.ogrn,
        "legalAddress": organization.legal_address, "legalVerified": organization.legal_verified,
        "contactEmail": organization.contact_email, "billingEmail": organization.billing_email,
        "createdAt": _dt(organization.created_at), "requests": count, "activeApiKeys": key_count,
        "plan": ({"id": str(plan.id), "name": plan.name, "pricePerRequest": str(tariff.custom_price_per_request if tariff.custom_price_per_request is not None else plan.price_per_request),
                  "currency": plan.currency} if plan else None),
    }


def _api_key_status(key: ApiKeyCredential) -> str:
    now = utc_now()
    if key.revoked_at is not None or key.status == "revoked":
        return "revoked"
    if _aware(key.expires_at) <= now or (key.disable_at and _aware(key.disable_at) <= now):
        return "expired"
    if (_aware(key.expires_at) - now).total_seconds() <= 7 * 86400:
        return "expiring"
    return "active"


def _application_dto(item: OrganizationApplication) -> dict[str, Any]:
    return {
        "id": str(item.id), "number": item.application_number, "organization": item.organization_name,
        "organizationType": item.organization_type, "legalName": item.legal_name, "taxId": item.tax_id,
        "kpp": item.kpp, "ogrn": item.ogrn, "legalAddress": item.legal_address,
        "contactName": item.contact_name, "email": item.contact_email, "phone": item.contact_phone,
        "message": item.message, "status": item.status, "adminNote": item.admin_note,
        "organizationId": str(item.organization_id) if item.organization_id else None,
        "createdAt": _dt(item.created_at), "updatedAt": _dt(item.updated_at),
    }


def _create_org_and_owner(db: Session, *, name: str, organization_type: str, time_zone: str,
                          owner_name: str, owner_email: str, slug: str | None = None,
                          legal_name: str | None = None, tax_id: str | None = None,
                          plan_id: str | None = None) -> tuple[Organization, PortalUser, str]:
    normalized_email = _normalize_email(owner_email)
    if db.scalar(select(PortalUser.id).where(PortalUser.email == normalized_email)) is not None:
        raise HTTPException(status_code=409, detail="Пользователь с этой почтой уже зарегистрирован. Назначьте существующему пользователю доступ отдельно.")
    organization = Organization(
        slug=_unique_slug(db, slug, name), display_name=name.strip(), organization_type=organization_type,
        time_zone=time_zone, legal_name=legal_name, tax_id=tax_id, contact_email=normalized_email,
    )
    password = "CS-" + secrets.token_urlsafe(18)
    owner = PortalUser(email=normalized_email, full_name=owner_name.strip(), password_hash=hash_password(password))
    db.add_all([organization, owner])
    db.flush()
    db.add(OrganizationMembership(organization_id=organization.id, user_id=owner.id,
                                  role="owner", status="active"))
    if plan_id:
        plan = db.get(TariffPlan, _uuid(plan_id, "Тариф"))
        if plan is None or plan.status != "active":
            raise HTTPException(status_code=422, detail="Выбранный тариф недоступен.")
        db.add(OrganizationTariff(organization_id=organization.id, plan_id=plan.id))
    db.flush()
    return organization, owner, password


@public_router.post("/public/applications", status_code=201)
def submit_organization_application(payload: PublicApplicationPayload, request: Request,
                                     db: Session = Depends(_db)):
    _validate_origin(request)
    cookie = request.cookies.get("creditshield_csrf", "")
    header = request.headers.get("x-csrf-token", "")
    if not cookie or not header or not hmac.compare_digest(cookie, header):
        raise HTTPException(status_code=403, detail="Проверка CSRF не пройдена.")
    ip = _client_ip(request)
    pepper = os.environ.get("CREDITSHIELD_AUTH_RATE_LIMIT_PEPPER", "local-rate-limit-pepper")
    ip_hash = hash_secret(f"{pepper}:{ip}")
    cutoff = utc_now() - timedelta(minutes=30)
    email = _normalize_email(payload.email)
    recent = db.scalar(select(func.count()).select_from(OrganizationApplication).where(
        OrganizationApplication.contact_email == email,
        OrganizationApplication.created_at >= cutoff)) or 0
    recent_from_ip = db.scalar(select(func.count()).select_from(OrganizationApplication).where(
        OrganizationApplication.submission_ip_hash == ip_hash,
        OrganizationApplication.created_at >= cutoff)) or 0
    if recent >= 3 or recent_from_ip >= 5:
        raise HTTPException(status_code=429, detail="Для этой почты уже отправлено несколько заявок. Повторите позже.",
                            headers={"Retry-After": "1800"})
    if not ip_hash:  # No raw client address is persisted.
        raise HTTPException(status_code=400, detail="Некорректный запрос.")
    item = OrganizationApplication(
        application_number=f"APP-{uuid.uuid4().hex[:8].upper()}",
        organization_name=payload.organization.strip(), organization_type=payload.organizationType,
        contact_name=payload.name.strip(), contact_email=email,
        submission_ip_hash=ip_hash,
        contact_phone=payload.phone.strip() if payload.phone else None,
        message=payload.message.strip() if payload.message else None, status="new",
    )
    db.add(item)
    db.commit()
    return {"accepted": True, "applicationNumber": item.application_number,
            "message": "Заявка принята. Специалист CreditShield свяжется с вами."}


@router.get("/auth/csrf")
def admin_issue_csrf(request: Request, response: Response, db: Session = Depends(_db)):
    token = new_token()
    context = _admin_context(request, db, required=False)
    if context is not None:
        _admin, session = context
        session.csrf_token_hash = hash_secret(token)
        db.commit()
    response.set_cookie(ADMIN_CSRF_COOKIE, token, max_age=int(ADMIN_SESSION_TTL.total_seconds()),
                        path="/", secure=_secure_cookie(), httponly=False, samesite="lax")
    return {"csrfToken": token}


@router.post("/auth/login")
def admin_login(payload: AdminLoginPayload, request: Request, response: Response,
                db: Session = Depends(_db)):
    csrf = _check_csrf(request)
    email = _normalize_email(payload.email)
    ip = _client_ip(request)
    pepper = os.environ.get("CREDITSHIELD_AUTH_RATE_LIMIT_PEPPER", "local-rate-limit-pepper")
    email_hash = hash_secret(f"{pepper}:{email}")
    ip_hash = hash_secret(f"{pepper}:{ip}")
    cutoff = utc_now() - LOGIN_WINDOW
    attempts = db.scalar(select(func.count()).select_from(LoginAttempt).where(
        LoginAttempt.attempted_at >= cutoff,
        or_(LoginAttempt.email_hash == email_hash, LoginAttempt.ip_hash == ip_hash))) or 0
    if attempts >= LOGIN_MAX_ATTEMPTS:
        raise HTTPException(status_code=429, detail="Слишком много попыток входа. Повторите позже.",
                            headers={"Retry-After": str(int(LOGIN_WINDOW.total_seconds()))})
    admin = db.scalar(select(PlatformAdmin).where(PlatformAdmin.email == email))
    if admin is None or admin.status != "active" or not verify_password(payload.password, admin.password_hash):
        db.add(LoginAttempt(email_hash=email_hash, ip_hash=ip_hash))
        db.commit()
        raise HTTPException(status_code=401, detail="Неверная почта или пароль администратора.")
    db.execute(delete(LoginAttempt).where(LoginAttempt.email_hash == email_hash))
    raw_token = new_token()
    now = utc_now()
    session = PlatformAdminSession(
        token_hash=hash_secret(raw_token), csrf_token_hash=hash_secret(csrf), admin_user_id=admin.id,
        expires_at=now + ADMIN_SESSION_TTL,
        user_agent=(request.headers.get("user-agent") or "")[:240] or None,
    )
    admin.last_login_at = now
    db.add(session)
    db.flush()
    _audit(db, admin, "admin.session.login", target_type="admin_session", target_id=str(session.id))
    db.commit()
    _set_admin_cookies(response, raw_token, csrf)
    return {"authenticated": True, "admin": {"id": str(admin.id), "email": admin.email,
                                               "fullName": admin.full_name}}


@router.get("/auth/session")
def admin_session(request: Request, db: Session = Depends(_db)):
    context = _admin_context(request, db, required=False)
    if context is None:
        return {"authenticated": False}
    admin, session = context
    return {"authenticated": True, "expiresAt": _dt(session.expires_at),
            "admin": {"id": str(admin.id), "email": admin.email, "fullName": admin.full_name}}


@router.post("/auth/logout")
def admin_logout(request: Request, response: Response, db: Session = Depends(_db)):
    context = _admin_context(request, db, required=False)
    if context:
        admin, session = context
        _check_csrf(request, session)
        session.revoked_at = utc_now()
        _audit(db, admin, "admin.session.logout", target_type="admin_session", target_id=str(session.id))
        db.commit()
    else:
        _check_csrf(request)
    _clear_admin_cookies(response)
    return {"status": "logged_out"}


@router.get("/overview")
def admin_overview(request: Request, period: str = Query("30d", pattern="^(7d|30d|90d)$"),
                   db: Session = Depends(_db)):
    _require_admin(request, db)
    days = {"7d": 7, "30d": 30, "90d": 90}[period]
    end = utc_now()
    start = end - timedelta(days=days)
    active_orgs = db.scalar(select(func.count()).select_from(Organization).where(Organization.status == "active")) or 0
    pending = db.scalar(select(func.count()).select_from(OrganizationApplication).where(
        OrganizationApplication.status.in_(["new", "awaiting_info"]))) or 0
    request_count = db.scalar(select(func.count()).select_from(ExplanationRequest).where(
        ExplanationRequest.created_at >= start, ExplanationRequest.created_at < end)) or 0
    events = list(db.scalars(select(PlatformApiEvent).where(
        PlatformApiEvent.created_at >= start, PlatformApiEvent.created_at < end)))
    errors = sum(1 for event in events if event.status_code >= 400)
    open_invoices = list(db.scalars(select(PlatformInvoice).where(
        PlatformInvoice.status.in_(["issued", "overdue"]))))
    invoice_total = Decimal("0")
    for invoice in open_invoices:
        paid = db.scalar(select(func.coalesce(func.sum(PlatformPayment.amount), 0)).where(
            PlatformPayment.invoice_id == invoice.id)) or Decimal("0")
        invoice_total += max(Decimal("0"), Decimal(invoice.amount) - Decimal(paid))
    paid_total = db.scalar(select(func.coalesce(func.sum(PlatformPayment.amount), 0))) or Decimal("0")
    today = end.date()
    chart = []
    daily = {}
    for event in events:
        day = _aware(event.created_at).date().isoformat()
        daily[day] = daily.get(day, 0) + 1
    for offset in range(days - 1, -1, -1):
        day = (today - timedelta(days=offset)).isoformat()
        chart.append({"date": day, "requests": daily.get(day, 0)})
    recent_events = list(db.scalars(select(PlatformApiEvent).order_by(
        PlatformApiEvent.created_at.desc()).limit(8)))
    recent_apps = list(db.scalars(select(OrganizationApplication).where(
        OrganizationApplication.status.in_(["new", "awaiting_info"])).order_by(
            OrganizationApplication.created_at.desc()).limit(5)))
    # SQLite drops tzinfo for DateTime(timezone=True) columns on read. Normalize
    # before subtracting from the aware UTC clock, otherwise the dashboard 500s
    # as soon as at least one API event has been recorded.
    latest = _aware(recent_events[0].created_at) if recent_events else None
    return {
        "period": period, "activeOrganizations": active_orgs,
        "pendingApplications": pending, "explanations": request_count,
        "apiRequests": len(events), "apiErrors": errors,
        "errorRate": round(errors / len(events) * 100, 2) if events else None,
        "outstandingInvoices": str(invoice_total), "recordedPayments": str(paid_total),
        "apiState": "active" if latest and (end - latest).total_seconds() < 900 else "no_recent_traffic",
        "lastApiEventAt": _dt(latest), "chart": chart,
        "recentEvents": [{"id": str(row.id), "method": row.http_method, "path": row.path,
                          "statusCode": row.status_code, "durationMs": row.duration_ms,
                          "createdAt": _dt(row.created_at)} for row in recent_events],
        "applications": [_application_dto(row) for row in recent_apps],
    }


@router.get("/applications")
def admin_list_applications(request: Request, status: str | None = None,
                            q: str | None = None, db: Session = Depends(_db)):
    _require_admin(request, db)
    statement = select(OrganizationApplication)
    if status in {"new", "awaiting_info", "approved", "rejected"}:
        statement = statement.where(OrganizationApplication.status == status)
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        statement = statement.where(or_(OrganizationApplication.organization_name.ilike(pattern),
                                        OrganizationApplication.contact_email.ilike(pattern),
                                        OrganizationApplication.application_number.ilike(pattern)))
    rows = list(db.scalars(statement.order_by(OrganizationApplication.created_at.desc()).limit(500)))
    return {"items": [_application_dto(row) for row in rows], "totalCount": len(rows)}


@router.get("/applications/{application_id}")
def admin_get_application(application_id: str, request: Request, db: Session = Depends(_db)):
    _require_admin(request, db)
    item = db.get(OrganizationApplication, _uuid(application_id, "Заявка"))
    if item is None:
        raise HTTPException(status_code=404, detail="Заявка не найдена.")
    return {"application": _application_dto(item)}


@router.post("/applications/{application_id}/request-info")
def admin_request_application_info(application_id: str, payload: ApplicationReviewPayload,
                                   request: Request, db: Session = Depends(_db)):
    admin = _require_admin(request, db, csrf=True)
    item = db.get(OrganizationApplication, _uuid(application_id, "Заявка"))
    if item is None or item.status in {"approved", "rejected"}:
        raise HTTPException(status_code=404, detail="Открытая заявка не найдена.")
    item.status = "awaiting_info"
    item.admin_note = payload.note.strip()
    item.reviewed_by_admin_id = admin.id
    item.updated_at = utc_now()
    _audit(db, admin, "application.request_info", target_type="application", target_id=str(item.id),
           details={"applicationNumber": item.application_number})
    db.commit()
    return {"application": _application_dto(item)}


@router.post("/applications/{application_id}/reject")
def admin_reject_application(application_id: str, payload: ApplicationReviewPayload,
                             request: Request, db: Session = Depends(_db)):
    admin = _require_admin(request, db, csrf=True)
    item = db.get(OrganizationApplication, _uuid(application_id, "Заявка"))
    if item is None or item.status == "approved":
        raise HTTPException(status_code=404, detail="Заявка не найдена или уже одобрена.")
    item.status = "rejected"
    item.admin_note = payload.note.strip()
    item.reviewed_by_admin_id = admin.id
    item.updated_at = utc_now()
    _audit(db, admin, "application.rejected", target_type="application", target_id=str(item.id),
           details={"applicationNumber": item.application_number, "reason": item.admin_note})
    db.commit()
    return {"application": _application_dto(item)}


@router.post("/applications/{application_id}/approve", status_code=201)
def admin_approve_application(application_id: str, payload: ApplicationApprovePayload,
                              request: Request, db: Session = Depends(_db)):
    admin = _require_admin(request, db, csrf=True)
    item = db.get(OrganizationApplication, _uuid(application_id, "Заявка"))
    if item is None or item.status in {"approved", "rejected"}:
        raise HTTPException(status_code=409, detail="Заявку нельзя одобрить в текущем статусе.")
    try:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
        ZoneInfo(payload.timeZone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="Некорректный часовой пояс.") from exc
    organization, owner, password = _create_org_and_owner(
        db, name=item.organization_name, organization_type=item.organization_type,
        time_zone=payload.timeZone, owner_name=item.contact_name, owner_email=item.contact_email,
        slug=payload.slug, legal_name=item.legal_name, tax_id=item.tax_id, plan_id=payload.planId,
    )
    organization.contact_email = item.contact_email
    organization.kpp, organization.ogrn = item.kpp, item.ogrn
    organization.legal_address = item.legal_address
    item.status = "approved"
    item.organization_id = organization.id
    item.reviewed_by_admin_id = admin.id
    item.updated_at = utc_now()
    _audit(db, admin, "application.approved", target_type="application", target_id=str(item.id),
           organization_id=organization.id,
           details={"applicationNumber": item.application_number, "ownerEmail": owner.email})
    db.commit()
    return {"application": _application_dto(item), "organization": _organization_dto(db, organization),
            "owner": {"id": str(owner.id), "email": owner.email, "fullName": owner.full_name},
            "credentials": {"email": owner.email, "temporaryPassword": password,
                            "notice": "Пароль показан один раз. Скопируйте и передайте его владельцу по защищённому каналу."}}


@router.get("/organizations")
def admin_list_organizations(request: Request, status: str | None = None, q: str | None = None,
                             db: Session = Depends(_db)):
    _require_admin(request, db)
    statement = select(Organization)
    if status in {"active", "suspended"}:
        statement = statement.where(Organization.status == status)
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        statement = statement.where(or_(Organization.display_name.ilike(pattern),
                                        Organization.slug.ilike(pattern),
                                        Organization.contact_email.ilike(pattern)))
    rows = list(db.scalars(statement.order_by(Organization.created_at.desc()).limit(500)))
    return {"items": [_organization_dto(db, row) for row in rows], "totalCount": len(rows)}


@router.post("/organizations", status_code=201)
def admin_create_organization(payload: OrganizationCreatePayload, request: Request,
                              db: Session = Depends(_db)):
    admin = _require_admin(request, db, csrf=True)
    try:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
        ZoneInfo(payload.timeZone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="Некорректный часовой пояс.") from exc
    organization, owner, password = _create_org_and_owner(
        db, name=payload.name, organization_type=payload.organizationType, time_zone=payload.timeZone,
        owner_name=payload.ownerName, owner_email=payload.contactEmail,
        slug=payload.slug, legal_name=payload.legalName, tax_id=payload.taxId, plan_id=payload.planId,
    )
    _audit(db, admin, "organization.created", target_type="organization", target_id=str(organization.id),
           organization_id=organization.id, details={"ownerEmail": owner.email})
    db.commit()
    return {"organization": _organization_dto(db, organization),
            "owner": {"id": str(owner.id), "email": owner.email, "fullName": owner.full_name},
            "credentials": {"email": owner.email, "temporaryPassword": password,
                            "notice": "Пароль показан один раз. Передайте его владельцу по защищённому каналу."}}


@router.get("/organizations/{organization_id}")
def admin_get_organization(organization_id: str, request: Request, db: Session = Depends(_db)):
    _require_admin(request, db)
    organization = db.get(Organization, _uuid(organization_id, "Организация"))
    if organization is None:
        raise HTTPException(status_code=404, detail="Организация не найдена.")
    members = list(db.execute(select(OrganizationMembership, PortalUser).join(
        PortalUser, PortalUser.id == OrganizationMembership.user_id).where(
            OrganizationMembership.organization_id == organization.id).order_by(PortalUser.email)))
    keys = list(db.scalars(select(ApiKeyCredential).where(
        ApiKeyCredential.organization_id == organization.id).order_by(ApiKeyCredential.created_at.desc())))
    return {"organization": _organization_dto(db, organization),
            "members": [{"membershipId": str(m.id), "userId": str(user.id), "email": user.email,
                         "fullName": user.full_name, "role": m.role, "status": m.status,
                         "userStatus": user.status, "lastLoginAt": _dt(user.last_login_at)}
                        for m, user in members],
            "apiKeys": [{"id": str(k.id), "publicId": k.public_id, "name": k.name,
                         "environment": k.environment,
                         "expiresAt": _dt(k.expires_at), "requestsPerMinute": k.requests_per_minute,
                         "status": _api_key_status(k)}
                        for k in keys]}


@router.patch("/organizations/{organization_id}")
def admin_update_organization(organization_id: str, payload: OrganizationUpdatePayload,
                              request: Request, db: Session = Depends(_db)):
    admin = _require_admin(request, db, csrf=True)
    organization = db.get(Organization, _uuid(organization_id, "Организация"))
    if organization is None:
        raise HTTPException(status_code=404, detail="Организация не найдена.")
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status_code=422, detail="Не передано ни одного изменения.")
    for source, target in (("status", "status"), ("name", "display_name"),
                           ("legalName", "legal_name"), ("taxId", "tax_id"),
                           ("contactEmail", "contact_email")):
        if source in changes and changes[source] is not None:
            value = _normalize_email(changes[source]) if source == "contactEmail" else changes[source]
            setattr(organization, target, value)
    organization.settings_revision += 1
    _audit(db, admin, "organization.updated", target_type="organization", target_id=str(organization.id),
           organization_id=organization.id, details={"fields": sorted(changes)})
    db.commit()
    return {"organization": _organization_dto(db, organization)}


@router.get("/staff")
def admin_staff(request: Request, q: str | None = None, status: str | None = None,
                db: Session = Depends(_db)):
    _require_admin(request, db)
    statement = select(OrganizationMembership, PortalUser, Organization).join(
        PortalUser, PortalUser.id == OrganizationMembership.user_id).join(
        Organization, Organization.id == OrganizationMembership.organization_id)
    if status in {"active", "suspended"}:
        statement = statement.where(OrganizationMembership.status == status)
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        statement = statement.where(or_(PortalUser.email.ilike(pattern), PortalUser.full_name.ilike(pattern),
                                        Organization.display_name.ilike(pattern)))
    rows = list(db.execute(statement.order_by(PortalUser.created_at.desc()).limit(1000)))
    return {"items": [{"membershipId": str(m.id), "userId": str(user.id), "organizationId": str(org.id),
                        "organization": org.display_name, "email": user.email, "fullName": user.full_name,
                        "role": m.role, "status": m.status, "userStatus": user.status,
                        "lastLoginAt": _dt(user.last_login_at), "createdAt": _dt(user.created_at)}
                       for m, user, org in rows], "totalCount": len(rows)}


@router.post("/staff", status_code=201)
def admin_create_staff(payload: StaffCreatePayload, request: Request,
                       db: Session = Depends(_db)):
    admin = _require_admin(request, db, csrf=True)
    organization_id = _uuid(payload.organizationId, "Организация")
    organization = db.get(Organization, organization_id)
    if organization is None or organization.status != "active":
        raise HTTPException(status_code=404, detail="Активная организация не найдена.")
    email = _normalize_email(payload.email)
    existing_user = db.scalar(select(PortalUser).where(PortalUser.email == email))
    if existing_user is not None:
        existing_membership = db.scalar(select(OrganizationMembership).where(
            OrganizationMembership.user_id == existing_user.id,
            OrganizationMembership.organization_id == organization_id,
        ))
        if existing_membership:
            raise HTTPException(status_code=409, detail="Этот пользователь уже добавлен в организацию.")
        raise HTTPException(status_code=409, detail="Пользователь с этой почтой уже существует в CreditShield. Используйте отдельную процедуру приглашения.")
    password = "CS-" + secrets.token_urlsafe(18)
    user = PortalUser(email=email, full_name=payload.fullName.strip(), password_hash=hash_password(password))
    db.add(user)
    db.flush()
    membership = OrganizationMembership(
        organization_id=organization_id, user_id=user.id, role=payload.role, status="active",
    )
    db.add(membership)
    _audit(db, admin, "staff.created", target_type="membership", target_id=str(membership.id),
           organization_id=organization_id, details={"email": email, "role": payload.role})
    db.commit()
    return {
        "membershipId": str(membership.id), "userId": str(user.id),
        "organizationId": str(organization_id), "email": email,
        "fullName": user.full_name, "role": membership.role,
        "credentials": {"email": email, "temporaryPassword": password,
                        "notice": "Пароль показан один раз. Передайте сотруднику по защищённому каналу."},
    }


@router.patch("/staff/{membership_id}")
def admin_update_staff(membership_id: str, payload: StaffUpdatePayload, request: Request,
                       db: Session = Depends(_db)):
    admin = _require_admin(request, db, csrf=True)
    membership = db.get(OrganizationMembership, _uuid(membership_id, "Участник"))
    if membership is None:
        raise HTTPException(status_code=404, detail="Участник не найден.")
    if payload.role is None and payload.status is None:
        raise HTTPException(status_code=422, detail="Укажите новую роль или статус.")
    if payload.role is not None and membership.role == "owner" and payload.role != "owner":
        other_owners = db.scalar(select(func.count()).select_from(OrganizationMembership).where(
            OrganizationMembership.organization_id == membership.organization_id,
            OrganizationMembership.role == "owner", OrganizationMembership.status == "active",
            OrganizationMembership.id != membership.id)) or 0
        if not other_owners:
            raise HTTPException(status_code=409, detail="Нельзя снять роль последнего активного владельца организации.")
    if payload.status == "suspended" and membership.role == "owner":
        other_owners = db.scalar(select(func.count()).select_from(OrganizationMembership).where(
            OrganizationMembership.organization_id == membership.organization_id,
            OrganizationMembership.role == "owner", OrganizationMembership.status == "active",
            OrganizationMembership.id != membership.id)) or 0
        if not other_owners:
            raise HTTPException(status_code=409, detail="Нельзя отключить последнего активного владельца организации.")
    if payload.role is not None:
        membership.role = payload.role
    if payload.status is not None:
        membership.status = payload.status
        if payload.status == "suspended":
            db.execute(delete(PortalSession).where(PortalSession.user_id == membership.user_id,
                                                    PortalSession.organization_id == membership.organization_id))
    _audit(db, admin, "staff.updated", target_type="membership", target_id=str(membership.id),
           organization_id=membership.organization_id,
           details={"role": membership.role, "status": membership.status})
    db.commit()
    return {"ok": True, "membershipId": str(membership.id), "role": membership.role, "status": membership.status}


@router.post("/staff/{user_id}/reset-password")
def admin_reset_staff_password(user_id: str, request: Request, db: Session = Depends(_db)):
    admin = _require_admin(request, db, csrf=True)
    user = db.get(PortalUser, _uuid(user_id, "Пользователь"))
    if user is None:
        raise HTTPException(status_code=404, detail="Пользователь не найден.")
    password = "CS-" + secrets.token_urlsafe(18)
    user.password_hash = hash_password(password)
    user.profile_revision += 1
    db.execute(delete(PortalSession).where(PortalSession.user_id == user.id))
    _audit(db, admin, "staff.password_reset", target_type="user", target_id=str(user.id),
           details={"email": user.email})
    db.commit()
    return {"email": user.email, "temporaryPassword": password,
            "notice": "Пароль показан один раз. Все прежние сессии завершены."}


@router.get("/api-keys")
def admin_list_api_keys(request: Request, organization_id: str | None = None,
                        status: str | None = None, db: Session = Depends(_db)):
    _require_admin(request, db)
    statement = select(ApiKeyCredential, Organization).join(
        Organization, Organization.id == ApiKeyCredential.organization_id)
    if organization_id:
        statement = statement.where(ApiKeyCredential.organization_id == _uuid(organization_id, "Организация"))
    if status in {"active", "revoked"}:
        statement = statement.where(ApiKeyCredential.status == status)
    rows = list(db.execute(statement.order_by(ApiKeyCredential.created_at.desc()).limit(1000)))
    return {"items": [{"id": str(key.id), "publicId": key.public_id, "name": key.name,
                        "organizationId": str(org.id), "organization": org.display_name,
                        "environment": key.environment, "scope": key.scope, "status": _api_key_status(key),
                        "expiresAt": _dt(key.expires_at), "lastUsedAt": _dt(key.last_used_at),
                        "requestsPerMinute": key.requests_per_minute}
                       for key, org in rows]}


@router.post("/api-keys/{key_id}/revoke")
def admin_revoke_api_key(key_id: str, request: Request, db: Session = Depends(_db)):
    admin = _require_admin(request, db, csrf=True)
    key = db.get(ApiKeyCredential, _uuid(key_id, "API-ключ"))
    if key is None:
        raise HTTPException(status_code=404, detail="API-ключ не найден.")
    key.status = "revoked"
    key.revoked_at = utc_now()
    key.disable_at = key.revoked_at
    _audit(db, admin, "api_key.revoked_by_platform", target_type="api_key", target_id=str(key.id),
           organization_id=key.organization_id, details={"publicId": key.public_id})
    db.commit()
    return {"ok": True}


def _plan_dto(plan: TariffPlan) -> dict[str, Any]:
    return {"id": str(plan.id), "code": plan.code, "name": plan.name,
            "pricePerRequest": str(plan.price_per_request), "currency": plan.currency,
            "includedRequests": plan.included_requests, "status": plan.status,
            "effectiveFrom": _dt(plan.effective_from), "description": plan.description}


@router.get("/plans")
def admin_list_plans(request: Request, db: Session = Depends(_db)):
    _require_admin(request, db)
    rows = list(db.scalars(select(TariffPlan).order_by(TariffPlan.created_at.desc())))
    return {"items": [_plan_dto(row) for row in rows]}


@router.post("/plans", status_code=201)
def admin_create_plan(payload: PlanPayload, request: Request, db: Session = Depends(_db)):
    admin = _require_admin(request, db, csrf=True)
    if db.scalar(select(TariffPlan.id).where(TariffPlan.code == payload.code)) is not None:
        raise HTTPException(status_code=409, detail="Тариф с таким кодом уже существует.")
    plan = TariffPlan(code=payload.code, name=payload.name.strip(),
                      price_per_request=payload.pricePerRequest, currency=payload.currency,
                      included_requests=payload.includedRequests, status=payload.status,
                      description=payload.description)
    db.add(plan)
    db.flush()
    _audit(db, admin, "tariff.created", target_type="tariff", target_id=str(plan.id),
           details={"code": plan.code, "name": plan.name})
    db.commit()
    return {"plan": _plan_dto(plan)}


@router.patch("/plans/{plan_id}")
def admin_update_plan(plan_id: str, payload: PlanPayload, request: Request, db: Session = Depends(_db)):
    admin = _require_admin(request, db, csrf=True)
    plan = db.get(TariffPlan, _uuid(plan_id, "Тариф"))
    if plan is None:
        raise HTTPException(status_code=404, detail="Тариф не найден.")
    duplicate = db.scalar(select(TariffPlan.id).where(TariffPlan.code == payload.code, TariffPlan.id != plan.id))
    if duplicate:
        raise HTTPException(status_code=409, detail="Тариф с таким кодом уже существует.")
    for field, attr in (("code", "code"), ("name", "name"), ("pricePerRequest", "price_per_request"),
                        ("currency", "currency"), ("includedRequests", "included_requests"),
                        ("status", "status"), ("description", "description")):
        setattr(plan, attr, getattr(payload, field))
    _audit(db, admin, "tariff.updated", target_type="tariff", target_id=str(plan.id), details={"code": plan.code})
    db.commit()
    return {"plan": _plan_dto(plan)}


@router.put("/organizations/{organization_id}/plan")
def admin_assign_plan(organization_id: str, payload: AssignPlanPayload,
                      request: Request, db: Session = Depends(_db)):
    admin = _require_admin(request, db, csrf=True)
    org_id = _uuid(organization_id, "Организация")
    organization = db.get(Organization, org_id)
    plan = db.get(TariffPlan, _uuid(payload.planId, "Тариф"))
    if organization is None:
        raise HTTPException(status_code=404, detail="Организация не найдена.")
    if plan is None or plan.status != "active":
        raise HTTPException(status_code=422, detail="Выбранный тариф недоступен.")
    assigned = db.get(OrganizationTariff, org_id)
    if assigned is None:
        assigned = OrganizationTariff(organization_id=org_id, plan_id=plan.id,
                                      custom_price_per_request=payload.customPricePerRequest)
        db.add(assigned)
    else:
        assigned.plan_id = plan.id
        assigned.custom_price_per_request = payload.customPricePerRequest
        assigned.effective_from = utc_now()
    _audit(db, admin, "organization.tariff_assigned", target_type="organization", target_id=str(org_id),
           organization_id=org_id, details={"planId": str(plan.id), "planCode": plan.code})
    db.commit()
    return {"organization": _organization_dto(db, organization)}


def _invoice_dto(db: Session, invoice: PlatformInvoice, organization: Organization) -> dict[str, Any]:
    paid = db.scalar(select(func.coalesce(func.sum(PlatformPayment.amount), 0)).where(
        PlatformPayment.invoice_id == invoice.id)) or Decimal("0")
    return {"id": str(invoice.id), "number": invoice.invoice_number,
            "organizationId": str(organization.id), "organization": organization.display_name,
            "billingPeriod": invoice.billing_period, "billableRequests": invoice.billable_requests,
            "pricePerRequest": str(invoice.price_per_request), "amount": str(invoice.amount),
            "paidAmount": str(paid), "currency": invoice.currency, "status": invoice.status,
            "issuedAt": _dt(invoice.issued_at), "dueAt": _dt(invoice.due_at), "paidAt": _dt(invoice.paid_at),
            "note": invoice.note}


@router.get("/finance/invoices")
def admin_list_invoices(request: Request, status: str | None = None,
                        organization_id: str | None = None, db: Session = Depends(_db)):
    _require_admin(request, db)
    statement = select(PlatformInvoice, Organization).join(
        Organization, Organization.id == PlatformInvoice.organization_id)
    if status in {"issued", "overdue", "paid", "void"}:
        statement = statement.where(PlatformInvoice.status == status)
    if organization_id:
        statement = statement.where(PlatformInvoice.organization_id == _uuid(organization_id, "Организация"))
    rows = list(db.execute(statement.order_by(PlatformInvoice.issued_at.desc()).limit(1000)))
    for invoice, _org in rows:
        if invoice.status == "issued" and invoice.due_at and _aware(invoice.due_at) < utc_now():
            invoice.status = "overdue"
    if rows:
        db.commit()
    return {"items": [_invoice_dto(db, invoice, org) for invoice, org in rows]}


@router.post("/finance/invoices/generate", status_code=201)
def admin_generate_invoice(payload: InvoiceGeneratePayload, request: Request,
                           db: Session = Depends(_db)):
    admin = _require_admin(request, db, csrf=True)
    org_id = _uuid(payload.organizationId, "Организация")
    organization = db.get(Organization, org_id)
    if organization is None:
        raise HTTPException(status_code=404, detail="Организация не найдена.")
    existing = db.scalar(select(PlatformInvoice).where(
        PlatformInvoice.organization_id == org_id, PlatformInvoice.billing_period == payload.billingPeriod))
    if existing is not None:
        raise HTTPException(status_code=409, detail="Счёт за этот период уже создан.")
    tariff = db.get(OrganizationTariff, org_id)
    plan = db.get(TariffPlan, tariff.plan_id) if tariff else None
    if plan is None:
        raise HTTPException(status_code=409, detail="Сначала назначьте организации действующий тариф.")
    year, month = map(int, payload.billingPeriod.split("-"))
    try:
        zone = ZoneInfo(organization.time_zone)
    except ZoneInfoNotFoundError as exc:
        raise HTTPException(status_code=503, detail="У организации задан некорректный часовой пояс.") from exc
    start = datetime(year, month, 1, tzinfo=zone).astimezone(timezone.utc)
    end = datetime(year + (month == 12), month % 12 + 1, 1, tzinfo=zone).astimezone(timezone.utc)
    count = db.scalar(select(func.count()).select_from(ExplanationRequest).where(
        ExplanationRequest.organization_id == org_id,
        ExplanationRequest.created_at >= start, ExplanationRequest.created_at < end)) or 0
    billable = max(0, count - plan.included_requests)
    price = tariff.custom_price_per_request if tariff.custom_price_per_request is not None else plan.price_per_request
    amount = (Decimal(price) * Decimal(billable)).quantize(CENT, rounding=ROUND_HALF_UP)
    invoice = PlatformInvoice(
        invoice_number=f"CS-{year}{month:02d}-{uuid.uuid4().hex[:6].upper()}",
        organization_id=org_id, billing_period=payload.billingPeriod, billable_requests=billable,
        price_per_request=price, amount=amount, currency=plan.currency, status="issued",
        issued_at=utc_now(), due_at=utc_now() + timedelta(days=payload.dueInDays),
        created_by_admin_id=admin.id,
    )
    db.add(invoice)
    db.flush()
    _audit(db, admin, "invoice.created", target_type="invoice", target_id=str(invoice.id),
           organization_id=org_id, details={"number": invoice.invoice_number, "period": payload.billingPeriod,
                                           "amount": str(amount)})
    db.commit()
    return {"invoice": _invoice_dto(db, invoice, organization)}


@router.post("/finance/invoices/{invoice_id}/payments", status_code=201)
def admin_record_payment(invoice_id: str, payload: PaymentPayload, request: Request,
                         db: Session = Depends(_db)):
    admin = _require_admin(request, db, csrf=True)
    invoice = db.get(PlatformInvoice, _uuid(invoice_id, "Счёт"))
    if invoice is None or invoice.status == "void":
        raise HTTPException(status_code=404, detail="Открытый счёт не найден.")
    if invoice.status == "paid":
        raise HTTPException(status_code=409, detail="Счёт уже оплачен полностью.")
    paid = db.scalar(select(func.coalesce(func.sum(PlatformPayment.amount), 0)).where(
        PlatformPayment.invoice_id == invoice.id)) or Decimal("0")
    outstanding = Decimal(invoice.amount) - Decimal(paid)
    if payload.amount > outstanding:
        raise HTTPException(status_code=422, detail="Сумма платежа превышает остаток по счёту.")
    if db.scalar(select(PlatformPayment.id).where(
        PlatformPayment.payment_reference == payload.paymentReference.strip())):
        raise HTTPException(status_code=409, detail="Платёж с таким референсом уже зарегистрирован.")
    payment = PlatformPayment(invoice_id=invoice.id, amount=payload.amount,
                              payment_reference=payload.paymentReference.strip(),
                              payment_method=payload.paymentMethod, note=payload.note,
                              created_by_admin_id=admin.id)
    db.add(payment)
    db.flush()
    if payload.amount == outstanding:
        invoice.status = "paid"
        invoice.paid_at = utc_now()
    _audit(db, admin, "payment.recorded", target_type="payment", target_id=str(payment.id),
           organization_id=invoice.organization_id,
           details={"invoiceId": str(invoice.id), "amount": str(payload.amount),
                    "reference": payload.paymentReference})
    db.commit()
    organization = db.get(Organization, invoice.organization_id)
    return {"invoice": _invoice_dto(db, invoice, organization), "paymentId": str(payment.id)}


@router.get("/api-monitor")
def admin_api_monitor(request: Request, period: str = Query("24h", pattern="^(1h|24h|7d|30d)$"),
                      status: str | None = None, db: Session = Depends(_db)):
    _require_admin(request, db)
    duration = {"1h": timedelta(hours=1), "24h": timedelta(hours=24),
                "7d": timedelta(days=7), "30d": timedelta(days=30)}[period]
    start = utc_now() - duration
    statement = select(PlatformApiEvent, Organization).outerjoin(
        Organization, Organization.id == PlatformApiEvent.organization_id).where(PlatformApiEvent.created_at >= start)
    if status == "errors":
        statement = statement.where(PlatformApiEvent.status_code >= 400)
    rows = list(db.execute(statement.order_by(PlatformApiEvent.created_at.desc()).limit(1000)))
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for event, org in rows:
        key = (event.http_method, event.path)
        aggregate = groups.setdefault(key, {"method": event.http_method, "path": event.path,
                                             "requests": 0, "errors": 0, "lastStatus": event.status_code,
                                             "lastSeenAt": _dt(event.created_at), "totalDurationMs": 0})
        aggregate["requests"] += 1
        aggregate["errors"] += int(event.status_code >= 400)
        aggregate["totalDurationMs"] += event.duration_ms
    metrics = []
    for item in groups.values():
        item["errorRate"] = round(item["errors"] / item["requests"] * 100, 2)
        item["averageDurationMs"] = round(item.pop("totalDurationMs") / item["requests"])
        item["state"] = "degraded" if item["errorRate"] >= 3 else "ok"
        metrics.append(item)
    metrics.sort(key=lambda item: (-item["errors"], -item["requests"]))
    recent = [{"id": str(event.id), "organization": org.display_name if org else "Не определена",
               "method": event.http_method, "path": event.path, "statusCode": event.status_code,
               "durationMs": event.duration_ms, "createdAt": _dt(event.created_at)} for event, org in rows[:200]]
    return {"period": period, "totalRequests": len(rows),
            "totalErrors": sum(1 for event, _org in rows if event.status_code >= 400),
            "methods": metrics, "events": recent}


def _support_dto(ticket: SupportTicket, organization: Organization) -> dict[str, Any]:
    return {"id": str(ticket.id), "number": ticket.ticket_number, "organizationId": str(organization.id),
            "organization": organization.display_name, "subject": ticket.subject,
            "description": ticket.description, "category": ticket.category, "priority": ticket.priority,
            "status": ticket.status, "createdAt": _dt(ticket.created_at), "updatedAt": _dt(ticket.updated_at),
            "createdByUserId": str(ticket.created_by_user_id)}


@router.get("/support")
def admin_support_list(request: Request, status: str | None = None, q: str | None = None,
                       db: Session = Depends(_db)):
    _require_admin(request, db)
    statement = select(SupportTicket, Organization).join(
        Organization, Organization.id == SupportTicket.organization_id)
    if status in {"new", "in_progress", "waiting_for_user", "answered", "resolved", "closed"}:
        statement = statement.where(SupportTicket.status == status)
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        statement = statement.where(or_(SupportTicket.subject.ilike(pattern), SupportTicket.ticket_number.ilike(pattern),
                                        Organization.display_name.ilike(pattern)))
    rows = list(db.execute(statement.order_by(SupportTicket.updated_at.desc()).limit(500)))
    return {"items": [_support_dto(ticket, org) for ticket, org in rows]}


@router.get("/support/{ticket_id}")
def admin_support_detail(ticket_id: str, request: Request, db: Session = Depends(_db)):
    _require_admin(request, db)
    ticket = db.get(SupportTicket, _uuid(ticket_id, "Обращение"))
    if ticket is None:
        raise HTTPException(status_code=404, detail="Обращение не найдено.")
    organization = db.get(Organization, ticket.organization_id)
    messages = list(db.scalars(select(SupportMessage).where(
        SupportMessage.ticket_id == ticket.id).order_by(SupportMessage.created_at.asc())))
    return {"ticket": _support_dto(ticket, organization), "messages": [
        {"id": str(m.id), "authorType": m.author_type, "authorName": m.author_name,
         "text": m.text, "userVisible": m.user_visible, "createdAt": _dt(m.created_at)} for m in messages]}


@router.post("/support/{ticket_id}/reply", status_code=201)
def admin_support_reply(ticket_id: str, payload: SupportReplyPayload, request: Request,
                        db: Session = Depends(_db)):
    admin = _require_admin(request, db, csrf=True)
    ticket = db.get(SupportTicket, _uuid(ticket_id, "Обращение"))
    if ticket is None:
        raise HTTPException(status_code=404, detail="Обращение не найдено.")
    message = SupportMessage(ticket_id=ticket.id, organization_id=ticket.organization_id,
                             author_user_id=None, author_type="support", author_name=admin.full_name,
                             text=payload.text.strip(), user_visible=payload.userVisible)
    db.add(message)
    ticket.status = "waiting_for_user" if payload.userVisible else ticket.status
    ticket.updated_at = utc_now()
    if payload.userVisible:
        members = db.scalars(select(OrganizationMembership.user_id).where(
            OrganizationMembership.organization_id == ticket.organization_id,
            OrganizationMembership.status == "active"))
        from portal.models import PortalNotification
        for user_id in members:
            db.add(PortalNotification(organization_id=ticket.organization_id, recipient_user_id=user_id,
                                      category="support", title="Ответ службы поддержки",
                                      description=f"В обращении {ticket.ticket_number} появился ответ.",
                                      href=f"/support/{ticket.id}", related_resource_id=str(ticket.id)))
    _audit(db, admin, "support.reply", target_type="support_ticket", target_id=str(ticket.id),
           organization_id=ticket.organization_id, details={"userVisible": payload.userVisible})
    db.commit()
    return {"messageId": str(message.id), "status": ticket.status}


@router.patch("/support/{ticket_id}")
def admin_support_status(ticket_id: str, payload: SupportStatusPayload, request: Request,
                         db: Session = Depends(_db)):
    admin = _require_admin(request, db, csrf=True)
    ticket = db.get(SupportTicket, _uuid(ticket_id, "Обращение"))
    if ticket is None:
        raise HTTPException(status_code=404, detail="Обращение не найдено.")
    ticket.status = payload.status
    ticket.updated_at = utc_now()
    if payload.status in {"resolved", "closed"}:
        ticket.resolved_at = utc_now()
        if payload.status == "closed":
            ticket.closed_at = utc_now()
    else:
        ticket.resolved_at = None
        ticket.closed_at = None
    _audit(db, admin, "support.status_updated", target_type="support_ticket", target_id=str(ticket.id),
           organization_id=ticket.organization_id, details={"status": ticket.status})
    db.commit()
    return {"ok": True, "status": ticket.status}


@router.get("/audit")
def admin_audit(request: Request, q: str | None = None, limit: int = Query(200, ge=1, le=500),
                db: Session = Depends(_db)):
    _require_admin(request, db)
    statement = select(PlatformAuditEvent, PlatformAdmin, Organization).outerjoin(
        PlatformAdmin, PlatformAdmin.id == PlatformAuditEvent.admin_user_id).outerjoin(
        Organization, Organization.id == PlatformAuditEvent.organization_id)
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        statement = statement.where(or_(PlatformAuditEvent.action.ilike(pattern),
                                        PlatformAuditEvent.target_id.ilike(pattern),
                                        PlatformAdmin.email.ilike(pattern), Organization.display_name.ilike(pattern)))
    rows = list(db.execute(statement.order_by(PlatformAuditEvent.created_at.desc()).limit(limit)))
    return {"items": [{"id": str(event.id), "createdAt": _dt(event.created_at),
                        "actor": admin.full_name if admin else "Системное событие",
                        "email": admin.email if admin else None,
                        "organization": org.display_name if org else None,
                        "action": event.action, "targetType": event.target_type,
                        "targetId": event.target_id, "details": event.details}
                       for event, admin, org in rows]}
