"""The institution side of Lookout.

/v1/*      server-to-server API a bank or credit union calls with its API key.
/console/* the fraud team's console, behind a staff session.

Every query here is scoped to one institution. A key or a staff session for
one institution can never read or act on another institution's members."""

import asyncio
import hashlib
import ipaddress
import json
import logging
import socket
import uuid
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

import app.audit as audit
import app.reputation as reputation
import app.service as service
from app.config import API_ROOT, get_settings
from app.db import (
    ApiKey,
    ApprovalRequest,
    Contact,
    FlaggedNumber,
    IdempotentRequest,
    Institution,
    PaymentAttempt,
    User,
    WebhookDelivery,
    as_utc,
    dumps,
    loads,
    session_factory,
    utcnow,
)
from app.security import (
    check_passcode,
    hash_key,
    key_prefix,
    new_api_key,
    new_webhook_secret,
    staff_token,
    verify,
    webhook_signature,
)

log = logging.getLogger("lookout")

STAFF_COOKIE = "lk_staff"
SANDBOX_KEY_LIMIT = 5
METHODS = {"ach", "instant", "wire", "zelle", "gift_card", "crypto", "card", "check", "paypal"}
FINAL = {"allowed", "approved", "denied", "cancelled", "expired"}
EVAL_RESULTS = API_ROOT / "eval" / "results" / "latest.json"


async def db():
    async with session_factory()() as session:
        yield session


# ---------- Auth ----------


async def institution_from_key(
    authorization: str = Header(default=""),
    session: AsyncSession = Depends(db),
) -> Institution:
    scheme, _, key = authorization.partition(" ")
    if scheme.lower() != "bearer" or not key.startswith("lk_"):
        raise HTTPException(401, "Send your API key as: Authorization: Bearer lk_...")
    row = (await session.execute(select(ApiKey).where(ApiKey.key_hash == hash_key(key)))).scalar_one_or_none()
    if row is None or row.revoked_at is not None:
        raise HTTPException(401, "That API key is not valid.")
    institution = await session.get(Institution, row.institution_id)
    if institution is None:
        raise HTTPException(401, "That API key is not valid.")
    row.last_used_at = utcnow()
    await session.commit()
    return institution


async def staff_institution(request: Request, session: AsyncSession = Depends(db)) -> Institution:
    token = request.headers.get("x-lookout-staff") or request.cookies.get(STAFF_COOKIE)
    institution_id = verify(token, "s")
    if institution_id is None:
        raise HTTPException(401, "Sign in to the console.")
    # Cookie-authenticated writes must also carry a header a cross-site form
    # cannot set, which blocks CSRF on top of the SameSite cookie.
    if request.method not in {"GET", "HEAD"} and request.headers.get("x-lookout-console") != "1":
        raise HTTPException(403, "Missing console header.")
    institution = await session.get(Institution, institution_id)
    if institution is None:
        raise HTTPException(401, "Sign in to the console.")
    return institution


# ---------- Shared views ----------


async def _member(session: AsyncSession, institution: Institution, member_ref: str) -> User:
    query = select(User).where(User.institution_id == institution.id, User.member_ref == member_ref)
    user = (await session.execute(query)).scalar_one_or_none()
    if user is None:
        raise HTTPException(404, "No member with that member_ref. Enroll them with POST /v1/members first.")
    return user


async def _owned(session: AsyncSession, institution: Institution, attempt_id: str) -> tuple[PaymentAttempt, User]:
    attempt = (
        await session.execute(select(PaymentAttempt).where(PaymentAttempt.id == attempt_id))
    ).scalar_one_or_none()
    if attempt is None:
        raise HTTPException(404, "No check with that id.")
    user = await session.get(User, attempt.user_id)
    # Another institution's check reads as missing, never as forbidden.
    if user is None or user.institution_id != institution.id:
        raise HTTPException(404, "No check with that id.")
    return attempt, user


async def check_view(session: AsyncSession, attempt: PaymentAttempt, user: User) -> dict:
    approval = await service._latest_approval(session, attempt.id)
    await service._expire(session, approval, attempt)
    reasons, source = await service._latest_reasons(session, attempt.id)
    raw = await service._raw_signals(session, attempt.id)
    signals = {key: bool(raw.get(key)) for key in service.POINTS}
    expires = None
    if approval is not None and approval.status == "pending":
        expires = (as_utc(approval.created_at) + timedelta(seconds=get_settings().hold_timeout_seconds)).isoformat()
    return {
        "id": attempt.id,
        "member_ref": user.member_ref,
        "amount": attempt.amount,
        "payee": attempt.recipient,
        "method": attempt.method,
        "decision": attempt.outcome,
        "status": attempt.status,
        "release": attempt.status in {"allowed", "approved"},
        "final": attempt.status in FINAL,
        "score": attempt.score,
        "stage": attempt.stage,
        "reasons": reasons,
        "signals": signals,
        "label_source": source,
        "approval": None
        if approval is None
        else {"status": approval.status, "expires_at": expires, "decided_at": as_utc(approval.decided_at).isoformat() if approval.decided_at else None},
        "created_at": as_utc(attempt.created_at).isoformat(),
    }


# ---------- Outbound webhooks ----------


# Ranges is_global gets wrong on some Python versions: IPv4-compatible IPv6
# and NAT64 can both wrap a private IPv4 address.
_BLOCKED_V6 = (ipaddress.ip_network("::/96"), ipaddress.ip_network("64:ff9b::/96"), ipaddress.ip_network("64:ff9b:1::/48"))


def _public_address(url: str) -> str | None:
    """The address to connect to for an https webhook URL, or None when the
    URL is not https or any address it resolves to is not public. The caller
    connects to exactly this address, so a DNS answer that changes between
    the check and the request (rebinding) cannot reach the server's network."""
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        return None
    try:
        infos = socket.getaddrinfo(parsed.hostname, parsed.port or 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        return None
    chosen = None
    for info in infos:
        address = ipaddress.ip_address(info[4][0])
        if address.version == 6 and (address.ipv4_mapped or any(address in net for net in _BLOCKED_V6)):
            return None
        if not address.is_global:
            return None
        chosen = chosen or str(address)
    return chosen


def _public_https(url: str) -> bool:
    return _public_address(url) is not None


async def deliver(institution_id: str, event: str, payload: dict) -> None:
    async with session_factory()() as session:
        institution = await session.get(Institution, institution_id)
        if institution is None or not institution.webhook_url or not institution.webhook_secret:
            return
        body = json.dumps({"id": str(uuid.uuid4()), "type": event, "created_at": utcnow().isoformat(), "data": payload}).encode()
        row = WebhookDelivery(id=str(uuid.uuid4()), institution_id=institution_id, event=event, url=institution.webhook_url)
        try:
            address = await asyncio.to_thread(_public_address, institution.webhook_url)
            if address is None:
                raise ValueError("not a public https address")
            parsed = urlparse(institution.webhook_url)
            host = parsed.hostname or ""
            netloc = f"[{address}]" if ":" in address else address
            if parsed.port:
                netloc += f":{parsed.port}"
            target = parsed._replace(netloc=netloc).geturl()
            import httpx

            async with httpx.AsyncClient(timeout=5, follow_redirects=False) as client:
                response = await client.post(
                    target,
                    content=body,
                    headers={
                        "host": host if not parsed.port else f"{host}:{parsed.port}",
                        "content-type": "application/json",
                        "lookout-signature": webhook_signature(institution.webhook_secret, body),
                        "user-agent": "Lookout-Webhooks/1",
                    },
                    # TLS still verifies the certificate against the real host name.
                    extensions={"sni_hostname": host},
                )
            row.status_code = response.status_code
        except ValueError:
            row.error = "Refused: the URL is not https on a public address."
        except Exception as exc:  # a failing receiver never breaks a decision
            # Only a category goes back to the console, never the raw error,
            # so delivery cannot be used to probe other machines.
            import httpx

            if isinstance(exc, httpx.TimeoutException):
                row.error = "Timed out."
            elif isinstance(exc, httpx.ConnectError):
                row.error = "Could not connect."
            else:
                row.error = "Delivery failed."
        session.add(row)
        await session.commit()


async def emit(session: AsyncSession, attempt_id: str, event: str, actor: str) -> None:
    """Audit a change to a check and tell its institution. Called after the
    service has committed the change."""
    attempt = (
        await session.execute(select(PaymentAttempt).where(PaymentAttempt.id == attempt_id))
    ).scalar_one_or_none()
    if attempt is None:
        return
    user = await session.get(User, attempt.user_id)
    institution_id = user.institution_id if user else ""
    view = await check_view(session, attempt, user) if user else {}
    await audit.append(
        session,
        event,
        institution_id=institution_id,
        actor=actor,
        subject=attempt.id,
        data={
            "decision": attempt.outcome,
            "status": attempt.status,
            "score": attempt.score,
            "amount": attempt.amount,
            "reasons": len(view.get("reasons", [])),
        },
    )
    if institution_id:
        asyncio.get_running_loop().create_task(deliver(institution_id, event, view))


# ---------- /v1 ----------

v1 = APIRouter(prefix="/v1", tags=["institution API"])


class ContactIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    phone: str = Field(min_length=7, max_length=40)


class MemberIn(BaseModel):
    member_ref: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9_.:-]+$")
    name: str = Field(min_length=1, max_length=80)
    phone: str = Field(default="", max_length=40)
    language: str = Field(default="en", pattern="^(en|es)$")
    trusted_contact: ContactIn


class CheckIn(BaseModel):
    member_ref: str = Field(min_length=1, max_length=80)
    amount: float = Field(gt=0, lt=1_000_000)
    payee: str = Field(min_length=1, max_length=80)
    method: str
    message: str | None = Field(default=None, max_length=4000)
    on_call: bool = False


class OutcomeIn(BaseModel):
    outcome: str = Field(pattern="^(completed|confirmed_scam|false_alarm)$")
    payee_phone: str = Field(default="", max_length=40)
    note: str = Field(default="", max_length=300)


class ScanIn(BaseModel):
    text: str = Field(default="", max_length=4000)
    number: str = Field(default="", max_length=40)
    language: str = Field(default="en", pattern="^(en|es)$")


class NumberIn(BaseModel):
    number: str = Field(min_length=7, max_length=40)
    reason: str = Field(default="", max_length=200)


@v1.post("/members")
async def enroll(body: MemberIn, institution: Institution = Depends(institution_from_key), session: AsyncSession = Depends(db)):
    query = select(User).where(User.institution_id == institution.id, User.member_ref == body.member_ref)
    if (await session.execute(query)).scalar_one_or_none() is not None:
        raise HTTPException(409, "That member_ref is already enrolled.")
    now = utcnow()
    contact = Contact(
        id=str(uuid.uuid4()),
        name=body.trusted_contact.name.strip(),
        phone=body.trusted_contact.phone.strip(),
        token=uuid.uuid4().hex + uuid.uuid4().hex,
        created_at=now,
    )
    user = User(
        id=str(uuid.uuid4()),
        name=body.name.strip(),
        phone=body.phone.strip(),
        language=body.language,
        trusted_contact_id=contact.id,
        home_id=uuid.uuid4().hex[:12],
        created_at=now,
        institution_id=institution.id,
        member_ref=body.member_ref,
    )
    session.add_all([contact, user])
    await session.commit()
    await audit.append(session, "member.enrolled", institution_id=institution.id, actor="api", subject=body.member_ref)
    base = get_settings().public_base_url.rstrip("/")
    return {
        "member_ref": user.member_ref,
        # Deliver this link only to the trusted contact's own phone. Anyone
        # holding it can release this member's held payments.
        "trusted_contact_link": f"{base}/trusted/{contact.token}",
    }


@v1.post("/checks")
async def create_check(
    body: CheckIn,
    idempotency_key: str = Header(default="", max_length=120),
    institution: Institution = Depends(institution_from_key),
    session: AsyncSession = Depends(db),
):
    if body.method not in METHODS:
        raise HTTPException(422, f"method must be one of {sorted(METHODS)}")
    body_hash = hashlib.sha256(body.model_dump_json().encode()).hexdigest()
    user = await _member(session, institution, body.member_ref)
    if idempotency_key:
        # Claim the key before scoring. A concurrent retry hits the primary
        # key, so only one request ever creates the check.
        # Its own session, so a conflict's rollback leaves this request's
        # objects alone.
        async with session_factory()() as claim:
            claim.add(IdempotentRequest(key=idempotency_key, institution_id=institution.id, body_hash=body_hash, response=""))
            try:
                await claim.commit()
            except IntegrityError:
                await claim.rollback()
                seen = await claim.get(IdempotentRequest, (idempotency_key, institution.id))
                if seen is None or seen.body_hash != body_hash:
                    raise HTTPException(409, "That Idempotency-Key was already used with a different request.")
                if not seen.response:
                    raise HTTPException(409, "A request with that Idempotency-Key is still running. Retry shortly.")
                return loads(seen.response, {})
    result = await service.check_payment(
        session, user.id, body.amount, body.payee, body.method, body.message, None, body.on_call, False
    )
    attempt, _user = await _owned(session, institution, result["attempt_id"])
    view = await check_view(session, attempt, user)
    if idempotency_key:
        claimed = await session.get(IdempotentRequest, (idempotency_key, institution.id))
        if claimed is not None:
            claimed.response = dumps(view)
            await session.commit()
    await emit(session, attempt.id, "check.created", "api")
    return view


@v1.get("/checks/{check_id}")
async def read_check(check_id: str, institution: Institution = Depends(institution_from_key), session: AsyncSession = Depends(db)):
    attempt, user = await _owned(session, institution, check_id)
    return await check_view(session, attempt, user)


@v1.post("/checks/{check_id}/confirm")
async def confirm_check(check_id: str, institution: Institution = Depends(institution_from_key), session: AsyncSession = Depends(db)):
    """The member saw the reasons in your app and chose to go ahead. Only for
    a verify decision; a hold waits for the trusted contact."""
    attempt, user = await _owned(session, institution, check_id)
    try:
        await service.continue_payment(session, attempt.id, user.id)
    except PermissionError as exc:
        raise HTTPException(409, str(exc)) from exc
    await emit(session, attempt.id, "check.decided", "member")
    return await check_view(session, attempt, user)


@v1.post("/checks/{check_id}/cancel")
async def cancel_check(check_id: str, institution: Institution = Depends(institution_from_key), session: AsyncSession = Depends(db)):
    attempt, user = await _owned(session, institution, check_id)
    try:
        await service.cancel_payment(session, attempt.id, user.id)
    except PermissionError as exc:
        raise HTTPException(409, str(exc)) from exc
    await emit(session, attempt.id, "check.decided", "member")
    return await check_view(session, attempt, user)


@v1.post("/checks/{check_id}/outcome")
async def report_outcome(
    check_id: str, body: OutcomeIn, institution: Institution = Depends(institution_from_key), session: AsyncSession = Depends(db)
):
    """What really happened, reported later. A confirmed scam flags the payee's
    number for every institution on the network."""
    attempt, _user = await _owned(session, institution, check_id)
    return await _record_outcome(session, institution, attempt, body.outcome, body.payee_phone, body.note, "api")


async def _record_outcome(
    session: AsyncSession, institution: Institution, attempt: PaymentAttempt, outcome: str, phone: str, note: str, actor: str
) -> dict:
    flagged = None
    if outcome == "confirmed_scam":
        # A sandbox anyone can open counts as one crowd voice, and only for the
        # payee on this check, so it cannot flag an arbitrary number.
        number = attempt.recipient if institution.sandbox else (phone or attempt.recipient)
        if reputation.looks_like_number(number):
            flagged = await reputation.report(
                session, number, source=_report_source(institution), reporter=f"inst:{institution.id}",
                reason_en=f"Confirmed scam reported by {institution.name}.",
                reason_es=f"Estafa confirmada por {institution.name}.",
            )
    if outcome in {"confirmed_scam", "false_alarm"}:
        await service._observe(session, attempt.id, dispute=outcome == "false_alarm")
        await session.commit()
    await audit.append(
        session, f"outcome.{outcome}", institution_id=institution.id, actor=actor, subject=attempt.id,
        data={"note": note[:300], "flagged_number": bool(flagged and flagged.get("flagged"))},
    )
    return {"id": attempt.id, "outcome": outcome, "number": flagged}


def _report_source(institution: Institution) -> str:
    return "community" if institution.sandbox else "credit_union"


@v1.post("/messages/scan")
async def scan_message(body: ScanIn, institution: Institution = Depends(institution_from_key), session: AsyncSession = Depends(db)):
    return await service.scan(session, body.text, body.number, body.language)


@v1.post("/numbers/report")
async def report_number(body: NumberIn, institution: Institution = Depends(institution_from_key), session: AsyncSession = Depends(db)):
    result = await reputation.report(
        session, body.number, source=_report_source(institution), reporter=f"inst:{institution.id}",
        reason_en=body.reason or f"Reported by {institution.name}.", reason_es=body.reason or f"Reportado por {institution.name}.",
    )
    await audit.append(session, "number.reported", institution_id=institution.id, actor="api", subject=result.get("number", ""))
    return result


@v1.get("/audit/verify")
async def verify_audit(institution: Institution = Depends(institution_from_key), session: AsyncSession = Depends(db)):
    return await audit.verify(session)


# ---------- /console ----------

console = APIRouter(prefix="/console", tags=["fraud team console"])


class LoginIn(BaseModel):
    demo: bool = False
    institution_id: str = Field(default="", max_length=36)
    passcode: str = Field(default="", max_length=200)


class ActionIn(BaseModel):
    action: str = Field(pattern="^(release|block|confirmed_scam|false_alarm)$")
    note: str = Field(default="", max_length=300)
    payee_phone: str = Field(default="", max_length=40)


class KeyIn(BaseModel):
    name: str = Field(default="", max_length=80)


class WebhookIn(BaseModel):
    url: str = Field(default="", max_length=500)


def _set_staff_cookie(request: Request, response: Response, token: str) -> None:
    secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    response.set_cookie(
        STAFF_COOKIE, token, max_age=8 * 60 * 60, httponly=True, secure=secure, samesite="strict", path="/"
    )


@console.post("/login")
async def login(body: LoginIn, request: Request, response: Response, session: AsyncSession = Depends(db)):
    if body.demo:
        if not get_settings().demo_console:
            raise HTTPException(403, "The demo console is turned off.")
        institution = await session.get(Institution, service.DEMO_INSTITUTION_ID)
    else:
        institution = await session.get(Institution, body.institution_id) if body.institution_id else None
        if institution is None or not institution.passcode_hash or not check_passcode(body.passcode, institution.passcode_hash):
            raise HTTPException(401, "That institution and passcode do not match.")
    if institution is None:
        raise HTTPException(404, "No institution.")
    token = staff_token(institution.id)
    _set_staff_cookie(request, response, token)
    await audit.append(session, "console.login", institution_id=institution.id, actor="staff", data={"demo": body.demo})
    return {"institution": {"id": institution.id, "name": institution.name, "sandbox": bool(institution.sandbox)}}


@console.post("/logout")
async def logout(response: Response):
    response.delete_cookie(STAFF_COOKIE, path="/")
    return {"ok": True}


@console.get("/me")
async def me(institution: Institution = Depends(staff_institution)):
    return {"id": institution.id, "name": institution.name, "sandbox": bool(institution.sandbox)}


async def _institution_attempts(session: AsyncSession, institution: Institution, limit: int, open_only: bool):
    query = (
        select(PaymentAttempt, User)
        .join(User, User.id == PaymentAttempt.user_id)
        .where(User.institution_id == institution.id, PaymentAttempt.status != "seed")
        .order_by(PaymentAttempt.created_at.desc())
        .limit(limit)
    )
    if open_only:
        query = query.where(PaymentAttempt.status.in_(("held", "verifying")))
    return (await session.execute(query)).all()


@console.get("/queue")
async def queue(
    status: str = "open",
    institution: Institution = Depends(staff_institution),
    session: AsyncSession = Depends(db),
):
    rows = await _institution_attempts(session, institution, 200, open_only=status == "open")
    items = []
    for attempt, user in rows:
        view = await check_view(session, attempt, user)
        view["member_name"] = user.name
        items.append(view)
    if status == "open":
        items = [item for item in items if not item["final"]]
    return {"items": items}


@console.get("/cases/{check_id}")
async def case(check_id: str, institution: Institution = Depends(staff_institution), session: AsyncSession = Depends(db)):
    attempt, user = await _owned(session, institution, check_id)
    view = await check_view(session, attempt, user)
    raw = await service._raw_signals(session, attempt.id)
    contact = await session.get(Contact, user.trusted_contact_id) if user.trusted_contact_id else None
    trail = [event for event in await audit.recent(session, institution.id, 500) if event["subject"] == attempt.id]
    view.update(
        {
            "member_name": user.name,
            "message": attempt.prompt_text,
            "looked": raw.get("_looked") if isinstance(raw.get("_looked"), list) else [],
            "trusted_contact": None if contact is None else {"name": contact.name, "phone": _mask(contact.phone)},
            "trail": list(reversed(trail)),
        }
    )
    return view


def _mask(phone: str) -> str:
    digits = [c for c in phone if c.isdigit()]
    return "***-***-" + "".join(digits[-4:]) if len(digits) >= 4 else "***"


@console.post("/cases/{check_id}/action")
async def act(
    check_id: str, body: ActionIn, institution: Institution = Depends(staff_institution), session: AsyncSession = Depends(db)
):
    attempt, user = await _owned(session, institution, check_id)
    if body.action in {"release", "block"}:
        async with service.decision_lock(attempt.id):
            session.expunge_all()
            attempt, user = await _owned(session, institution, check_id)
            await _staff_decide(session, institution, attempt, body)
        await emit(session, attempt.id, "check.decided", "staff")
    else:
        await _record_outcome(session, institution, attempt, body.action, body.payee_phone, body.note, "staff")
    return await case(check_id, institution, session)


async def _staff_decide(session: AsyncSession, institution: Institution, attempt: PaymentAttempt, body: ActionIn) -> None:
    if attempt.status not in {"held", "verifying"}:
        raise HTTPException(409, "This payment is already decided.")
    approval = await service._pending_approval(session, attempt.id)
    decision = "approved" if body.action == "release" else "denied"
    if approval is not None:
        approval.status = decision
        approval.decided_at = utcnow()
    attempt.status = decision
    await service._observe(session, attempt.id, dispute=decision == "denied")
    await session.commit()
    await service.settle(session, attempt, release=decision == "approved")
    await audit.append(
        session, f"staff.{body.action}", institution_id=institution.id, actor="staff", subject=attempt.id,
        data={"note": body.note[:300]},
    )


@console.get("/stats")
async def stats(institution: Institution = Depends(staff_institution), session: AsyncSession = Depends(db)):
    since = utcnow() - timedelta(days=30)
    query = (
        select(PaymentAttempt.outcome, PaymentAttempt.status, func.count(), func.sum(PaymentAttempt.amount))
        .join(User, User.id == PaymentAttempt.user_id)
        .where(User.institution_id == institution.id, PaymentAttempt.created_at >= since, PaymentAttempt.status != "seed")
        .group_by(PaymentAttempt.outcome, PaymentAttempt.status)
    )
    outcomes = {"allow": 0, "verify": 0, "hold": 0}
    stopped = 0
    stopped_amount = 0.0
    total = 0
    for outcome, status, count, amount in (await session.execute(query)).all():
        outcomes[outcome] = outcomes.get(outcome, 0) + count
        total += count
        if status in {"denied", "cancelled", "expired"}:
            stopped += count
            stopped_amount += float(amount or 0)
    members = (
        await session.execute(select(func.count()).select_from(User).where(User.institution_id == institution.id))
    ).scalar_one()
    decided = (
        await session.execute(
            select(ApprovalRequest.created_at, ApprovalRequest.decided_at)
            .join(PaymentAttempt, PaymentAttempt.id == ApprovalRequest.attempt_id)
            .join(User, User.id == PaymentAttempt.user_id)
            .where(User.institution_id == institution.id, ApprovalRequest.decided_at.is_not(None), ApprovalRequest.status.in_(("approved", "denied")))
        )
    ).all()
    minutes = sorted((as_utc(done) - as_utc(made)).total_seconds() / 60 for made, done in decided)
    median = minutes[len(minutes) // 2] if minutes else None
    return {
        "window_days": 30,
        "checks": total,
        "outcomes": outcomes,
        "stopped": stopped,
        "stopped_amount": round(stopped_amount, 2),
        "members": members,
        "median_decision_minutes": None if median is None else round(median, 1),
    }


@console.get("/numbers")
async def numbers(institution: Institution = Depends(staff_institution), session: AsyncSession = Depends(db)):
    rows = (await session.execute(select(FlaggedNumber).order_by(FlaggedNumber.last_seen.desc()).limit(100))).scalars().all()
    return {
        "items": [
            {
                "number": row.number,
                "reports": row.reports,
                "source": row.source,
                "flagged": reputation.counts(row),
                "reason": row.reason_en,
                "last_seen": as_utc(row.last_seen).isoformat(),
            }
            for row in rows
        ]
    }


@console.get("/audit")
async def audit_log(institution: Institution = Depends(staff_institution), session: AsyncSession = Depends(db)):
    return {"events": await audit.recent(session, institution.id, 100), "chain": await audit.verify(session)}


@console.get("/keys")
async def keys(institution: Institution = Depends(staff_institution), session: AsyncSession = Depends(db)):
    rows = (
        await session.execute(select(ApiKey).where(ApiKey.institution_id == institution.id).order_by(ApiKey.created_at.desc()))
    ).scalars().all()
    return {
        "items": [
            {
                "id": row.id,
                "name": row.name,
                "prefix": row.prefix,
                "created_at": as_utc(row.created_at).isoformat(),
                "last_used_at": as_utc(row.last_used_at).isoformat() if row.last_used_at else None,
                "revoked": row.revoked_at is not None,
            }
            for row in rows
        ]
    }


@console.post("/keys")
async def create_key(body: KeyIn, institution: Institution = Depends(staff_institution), session: AsyncSession = Depends(db)):
    if institution.sandbox:
        active = (
            await session.execute(
                select(func.count()).select_from(ApiKey).where(ApiKey.institution_id == institution.id, ApiKey.revoked_at.is_(None))
            )
        ).scalar_one()
        if active >= SANDBOX_KEY_LIMIT:
            raise HTTPException(409, f"The sandbox allows {SANDBOX_KEY_LIMIT} active keys. Revoke one first.")
    key = new_api_key("test" if institution.sandbox else "live")
    row = ApiKey(
        id=str(uuid.uuid4()), institution_id=institution.id, name=body.name.strip() or "Unnamed key",
        prefix=key_prefix(key), key_hash=hash_key(key), created_at=utcnow(),
    )
    session.add(row)
    await session.commit()
    await audit.append(session, "key.created", institution_id=institution.id, actor="staff", subject=row.prefix)
    return {"id": row.id, "name": row.name, "prefix": row.prefix, "key": key}


@console.delete("/keys/{key_id}")
async def revoke_key(key_id: str, institution: Institution = Depends(staff_institution), session: AsyncSession = Depends(db)):
    row = await session.get(ApiKey, key_id)
    if row is None or row.institution_id != institution.id:
        raise HTTPException(404, "No key with that id.")
    if row.revoked_at is None:
        row.revoked_at = utcnow()
        await session.commit()
        await audit.append(session, "key.revoked", institution_id=institution.id, actor="staff", subject=row.prefix)
    return {"id": row.id, "revoked": True}


@console.get("/webhook")
async def webhook(institution: Institution = Depends(staff_institution), session: AsyncSession = Depends(db)):
    rows = (
        await session.execute(
            select(WebhookDelivery).where(WebhookDelivery.institution_id == institution.id).order_by(WebhookDelivery.created_at.desc()).limit(20)
        )
    ).scalars().all()
    return {
        "url": institution.webhook_url,
        "has_secret": bool(institution.webhook_secret),
        "deliveries": [
            {"event": r.event, "status_code": r.status_code, "error": r.error, "at": as_utc(r.created_at).isoformat()} for r in rows
        ],
    }


@console.put("/webhook")
async def set_webhook(body: WebhookIn, institution: Institution = Depends(staff_institution), session: AsyncSession = Depends(db)):
    url = body.url.strip()
    if url and not await asyncio.to_thread(_public_https, url):
        raise HTTPException(422, "Use an https URL on a public address.")
    institution.webhook_url = url
    secret = new_webhook_secret() if url else ""
    institution.webhook_secret = secret
    await session.commit()
    await audit.append(session, "webhook.set", institution_id=institution.id, actor="staff", data={"url": url})
    return {"url": url, "secret": secret or None}


@console.post("/webhook/test")
async def test_webhook(institution: Institution = Depends(staff_institution)):
    if not institution.webhook_url:
        raise HTTPException(409, "Set a webhook URL first.")
    await deliver(institution.id, "ping", {"institution": institution.name})
    return {"sent": True}


@console.get("/eval")
async def evaluation(institution: Institution = Depends(staff_institution)):
    path = Path(EVAL_RESULTS)
    if not path.exists():
        raise HTTPException(404, "No evaluation results yet.")
    return json.loads(path.read_text(encoding="utf-8"))
