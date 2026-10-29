import asyncio
import uuid
import weakref
from datetime import datetime, timedelta

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import (
    ApprovalRequest,
    Contact,
    FlaggedNumber,
    Institution,
    PaymentAttempt,
    PayPalOrder,
    ReasonBelief,
    ReasonObservation,
    RiskCheck,
    User,
    VitalsSample,
    Watcher,
    as_utc,
    dumps,
    loads,
    utcnow,
)
import app.paypal as paypal
import app.reputation as reputation
from app.labels import MESSAGE_SIGNALS, decode_image, label_message, normalize_recipient
from app.pressure import pressure_status
from app.reasons import ACTION, METHOD_LABELS, POINTS, UNKNOWN, warning_for
from app.security import member_token
from app.scoring import force_hold, score_signals, user_may_continue, wallet_signals
from app.watchers import DESKS, apply_watchers, ledger_line, load_desks, reader_line, reason_line
from app.why import apply as apply_why
from app.why import known as known_why
from app.why import rank as rank_reasons, reason_sentence, review_note, suggest

ROSA_ID = "11111111-1111-4111-8111-111111111111"
MAYA_ID = "22222222-2222-4222-8222-222222222222"
MAYA_TOKEN = "maya-demo"
DEMO_INSTITUTION_ID = "33333333-3333-4333-8333-333333333333"
DEMO_INSTITUTION_NAME = "Riverbend Credit Union (sandbox)"
# People who sign themselves up are not anyone's credit union members. They
# live in an institution with no console sign-in, so no shared demo login can
# see or release their payments.
DIRECT_INSTITUTION_ID = "44444444-4444-4444-8444-444444444444"
DIRECT_INSTITUTION_NAME = "Lookout Direct"
ROSA_MEMBER_REF = "RCU-10442"

HISTORY_STATUSES = ("allowed", "approved", "seed")


SEED_FLAGGED = [
    ("202-555-0147", 38, "community", "Caller claims to be the IRS and demands gift cards.", "Dice ser del IRS y exige tarjetas de regalo."),
    ("800-555-0111", 12, "credit_union", "Flagged by a credit union for a fake fraud-department call.", "Marcado por una cooperativa de crédito por una llamada falsa de 'fraude'."),
    ("210-555-0182", 6, "community", "Grandparent emergency scam, asks for a wire.", "Estafa de abuelos, pide un giro."),
]


async def ensure_demo_institution(session: AsyncSession) -> None:
    if await session.get(Institution, DEMO_INSTITUTION_ID) is None:
        session.add(Institution(id=DEMO_INSTITUTION_ID, name=DEMO_INSTITUTION_NAME, sandbox=1, created_at=utcnow()))
        await session.commit()
    if await session.get(Institution, DIRECT_INSTITUTION_ID) is None:
        session.add(Institution(id=DIRECT_INSTITUTION_ID, name=DIRECT_INSTITUTION_NAME, sandbox=0, created_at=utcnow()))
        await session.commit()
    # Self-signups made before this split move out of the shared sandbox.
    await session.execute(
        update(User)
        .where(User.institution_id == DEMO_INSTITUTION_ID, User.id != ROSA_ID, User.member_ref.like("self-%"))
        .values(institution_id=DIRECT_INSTITUTION_ID)
    )
    await session.commit()
    rosa = await session.get(User, ROSA_ID)
    if rosa is not None and not rosa.institution_id:
        rosa.institution_id = DEMO_INSTITUTION_ID
        rosa.member_ref = ROSA_MEMBER_REF
        await session.commit()


async def seed(session: AsyncSession) -> None:
    await ensure_watchers(session)
    await ensure_flagged(session)
    await ensure_demo_institution(session)
    existing = await session.get(Contact, MAYA_ID)
    if existing:
        return
    now = utcnow()
    contact = Contact(
        id=MAYA_ID,
        name="Maya",
        phone="210-555-0100",
        token=MAYA_TOKEN,
        created_at=now,
    )
    user = User(
        id=ROSA_ID,
        name="Rosa",
        phone="210-555-0199",
        language="en",
        trusted_contact_id=MAYA_ID,
        home_id="rosa",
        created_at=now,
        institution_id=DEMO_INSTITUTION_ID,
        member_ref=ROSA_MEMBER_REF,
    )
    session.add_all([contact, user])
    history = [
        ("Oak Apartments", 900, now - timedelta(days=3)),
        ("CPS Energy", 140, now - timedelta(days=2, hours=3)),
        ("H-E-B", 62, now - timedelta(days=1, hours=6)),
        ("Sofia", 50, now - timedelta(days=1, hours=1)),
        ("City Water", 48, now - timedelta(hours=20)),
    ]
    for recipient, amount, when in history:
        session.add(
            PaymentAttempt(
                id=str(uuid.uuid4()),
                created_at=when,
                user_id=ROSA_ID,
                amount=amount,
                recipient=recipient,
                method="ach",
                prompt_text="",
                status="seed",
                outcome="allow",
                stage=0,
                score=0,
            )
        )
    session.add(
        PaymentAttempt(
            id=str(uuid.uuid4()),
            created_at=now - timedelta(hours=6),
            user_id=ROSA_ID,
            amount=2000,
            recipient="IRS Collections",
            method="instant",
            prompt_text="Earlier practice hold.",
            status="denied",
            outcome="hold",
            stage=4,
            score=90,
        )
    )
    await session.commit()


async def ensure_flagged(session: AsyncSession) -> None:
    now = utcnow()
    for raw, reports, source, en, es in SEED_FLAGGED:
        number = reputation.normalize(raw)
        if not number or await session.get(FlaggedNumber, number) is not None:
            continue
        session.add(
            FlaggedNumber(
                number=number, reports=reports, source=source,
                reason_en=en, reason_es=es, first_seen=now, last_seen=now,
            )
        )
    await session.commit()


async def report_number(session: AsyncSession, number: str, source: str = "community", reason: str = "") -> dict:
    return await reputation.report(session, number, source=source or "community", reason_en=reason, reason_es=reason)


async def lookup_number(session: AsyncSession, number: str) -> dict:
    rep = await reputation.lookup(session, number)
    rep["enrichment"] = await reputation.enrich(number)
    return rep


async def list_transcripts(session: AsyncSession) -> dict:
    from app.db import CallTranscript

    rows = (
        await session.scalars(
            select(CallTranscript).order_by(CallTranscript.created_at.desc()).limit(50)
        )
    ).all()
    return {"transcripts": [
        {"conversation_id": r.conversation_id, "caller": r.caller, "text": r.text,
         "score": r.score, "outcome": r.outcome, "created_at": as_utc(r.created_at).isoformat()}
        for r in rows
    ]}


async def ensure_watchers(session: AsyncSession) -> None:
    load_desks()
    for spec in DESKS:
        if await session.get(Watcher, spec["id"]) is not None:
            continue
        session.add(
            Watcher(
                id=spec["id"],
                name_en=spec["name_en"],
                name_es=spec["name_es"],
                signal=spec["signal"],
                phrases=dumps(list(spec["phrases"])),
                sentence_en=spec["sentence_en"],
                sentence_es=spec["sentence_es"],
                builtin=1,
            )
        )
    await session.commit()


def _visible_watchers(owner: str):
    query = select(Watcher)
    if owner:
        return query.where((Watcher.builtin == 1) | (Watcher.owner == owner))
    return query.where(Watcher.builtin == 1)


async def list_watchers(session: AsyncSession, language: str, owner: str = "") -> dict:
    rows = (await session.scalars(_visible_watchers(owner).order_by(Watcher.builtin.desc(), Watcher.name_en))).all()
    return {"watchers": [_watcher_public(row, language) for row in rows]}


async def add_watcher(
    session: AsyncSession, owner: str, name: str, phrases: list[str], signal: str, sentence: str, language: str
) -> dict:
    await _user(session, owner)
    if signal not in MESSAGE_SIGNALS:
        raise ValueError("Choose a pattern the alarm already knows.")
    clean = []
    for phrase in phrases:
        item = phrase.strip().lower()
        if len(item) >= 3:
            clean.append(item[:80])
    if not clean or len(clean) > 12:
        raise ValueError("Add between 1 and 12 phrases, each at least 3 letters.")
    title = name.strip()[:60]
    if len(title) < 2:
        raise ValueError("Name the watcher.")
    note = sentence.strip()[:200] or title
    row = Watcher(
        id=uuid.uuid4().hex[:12],
        name_en=title,
        name_es=title,
        signal=signal,
        phrases=dumps(clean),
        sentence_en=note,
        sentence_es=note,
        builtin=0,
        owner=owner,
    )
    session.add(row)
    await session.commit()
    return _watcher_public(row, language)


def _watcher_public(row: Watcher, language: str) -> dict:
    spanish = language == "es"
    phrases = loads(row.phrases, [])
    return {
        "id": row.id,
        "name": row.name_es if spanish else row.name_en,
        "signal": row.signal,
        "phrases": phrases if isinstance(phrases, list) else [],
        "sentence": row.sentence_es if spanish else row.sentence_en,
        "builtin": bool(row.builtin),
    }


async def _watch(
    session: AsyncSession, text: str, signals: dict, language: str, owner: str = ""
) -> tuple[dict, list[dict], dict[str, str]]:
    rows = (await session.scalars(_visible_watchers(owner))).all()
    watchers = []
    for row in rows:
        phrases = loads(row.phrases, [])
        watchers.append(
            {
                "id": row.id,
                "name_en": row.name_en,
                "name_es": row.name_es,
                "signal": row.signal,
                "phrases": phrases if isinstance(phrases, list) else [],
                "sentence_en": row.sentence_en,
                "sentence_es": row.sentence_es,
            }
        )
    signals, hits = apply_watchers(text, signals, watchers, language)
    overrides = {hit["signal"]: hit["sentence"] for hit in hits if hit["heat"] > 0}
    return signals, hits, overrides


async def scan(session: AsyncSession, text: str, number: str, language: str) -> dict:
    """Anyone can paste a message or a number they were sent. Nothing is
    stored: no member, no attempt, and the text is redacted before the model
    reads it."""
    from app.redact import redact

    clean = redact(text)
    # No member said why they are paying, so the stated-reason line does not apply.
    verdict = await message_verdict(session, clean, None, language, suggest_reason=False) if clean.strip() else None
    rep = await reputation.lookup(session, number) if number else None
    found = [number] if number else []
    found += [raw for raw in _numbers_in(clean) if raw not in found]
    numbers = []
    for raw in found[:5]:
        hit = rep if raw == number and rep is not None else await reputation.lookup(session, raw)
        if hit["number"]:
            numbers.append({
                "number": hit["number"],
                "flagged": hit["flagged"],
                "reports": hit["reports"],
                "line": reputation.reason_line(hit, language) if hit["flagged"] else None,
            })
    score = verdict["score"] if verdict else 0
    if any(item["flagged"] for item in numbers):
        score = min(100, score + POINTS["flagged_number"])
    outcome = "scam" if score >= 40 else "caution" if score >= 15 else "clear"
    return {
        "outcome": outcome,
        "score": score,
        "reasons": verdict["reasons"] if verdict else [],
        "signals": verdict["signals"] if verdict else {},
        "label_source": verdict["label_source"] if verdict else "none",
        "numbers": numbers,
        "stored": False,
    }


def _numbers_in(text: str) -> list[str]:
    import re

    return [match.strip() for match in re.findall(r"\+?1?[\s.-]?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}", text or "")]


async def purge_old_text(session: AsyncSession, days: int) -> int:
    """Blank the message text on finished payments older than the retention
    window. Scores, reasons, and the audit trail stay; the words do not."""
    cutoff = utcnow() - timedelta(days=days)
    finished = ("allowed", "approved", "denied", "cancelled", "expired", "continued", "released", "voided")
    result = await session.execute(
        update(PaymentAttempt)
        .where(PaymentAttempt.created_at < cutoff, PaymentAttempt.status.in_(finished), PaymentAttempt.prompt_text != "")
        .values(prompt_text="")
    )
    await session.commit()
    return result.rowcount or 0


async def setup_pair(
    session: AsyncSession,
    user_name: str,
    user_phone: str,
    contact_name: str,
    contact_phone: str,
    language: str,
) -> dict:
    now = utcnow()
    contact = Contact(
        id=str(uuid.uuid4()),
        name=contact_name.strip(),
        phone=contact_phone.strip(),
        token=uuid.uuid4().hex,
        created_at=now,
    )
    user = User(
        id=str(uuid.uuid4()),
        name=user_name.strip(),
        phone=user_phone.strip(),
        language=language,
        trusted_contact_id=contact.id,
        home_id=uuid.uuid4().hex[:12],
        created_at=now,
        institution_id=DIRECT_INSTITUTION_ID,
        member_ref="self-" + uuid.uuid4().hex[:8],
    )
    session.add_all([contact, user])
    await session.commit()
    return await _session_payload(session, user, contact)


async def rosa_session(session: AsyncSession) -> dict:
    user = await _user(session, ROSA_ID)
    contact = await _contact_for_user(session, user)
    return await _session_payload(session, user, contact)


async def _session_payload(session: AsyncSession, user: User, contact: Contact) -> dict:
    """What the member's own app receives. The trusted contact's link is a
    credential: whoever holds it can release a held payment, and a scammer
    coaching the member can ask them to read it out. So no member's app gets
    it, except Rosa, the seeded demo persona, whose contact is fictional."""
    institution = await session.get(Institution, user.institution_id) if user.institution_id else None
    sandbox = user.id == ROSA_ID
    return {
        "user_id": user.id,
        "name": user.name,
        "phone": user.phone,
        "language": user.language,
        "contact_name": contact.name,
        "contact_phone": contact.phone,
        "crew_path": f"/trusted/{contact.token}" if sandbox else None,
        "token": contact.token if sandbox else None,
        "home_id": user.home_id,
        "sandbox": sandbox,
        "institution": institution.name if institution else None,
        "session_token": member_token(user.id),
    }


async def set_language(session: AsyncSession, user_id: str, language: str) -> dict:
    user = await _user(session, user_id)
    user.language = language
    await session.commit()
    contact = await _contact_for_user(session, user)
    return await _session_payload(session, user, contact)


async def list_reasons(session: AsyncSession, language: str) -> dict:
    return {"reasons": await _ranked(session, language)}


async def check_payment(
    session: AsyncSession,
    user_id: str,
    amount: float,
    recipient: str,
    method: str,
    prompt_text: str | None,
    image_base64: str | None,
    on_call: bool,
    pressure_elevated: bool,
    why: str | None = None,
    extra_signals: dict[str, bool] | None = None,
) -> dict:
    user = await _user(session, user_id)
    from app.redact import redact

    text = redact(prompt_text)
    image = decode_image(image_base64) if image_base64 else None
    labels = await label_message(text, image, user.language)
    known, amounts = await _history(session, user.id)
    signals = wallet_signals(amount, recipient, method, known, amounts)
    signals.update(labels.signals)
    if on_call:
        signals["on_call"] = True
    if pressure_elevated and await _pressure_counts(session, user.id):
        signals["pressure_elevated"] = True
    for key, value in (extra_signals or {}).items():
        if key in POINTS and value:
            signals[key] = True
    reader_heat = sum(POINTS[key] for key in MESSAGE_SIGNALS if signals.get(key))
    signals, watcher_hits, watcher_overrides = await _watch(session, text or "", signals, user.language, user.id)
    looked = [ledger_line(signals, user.language), reader_line(labels.source, user.language, reader_heat), *watcher_hits]
    rep = await reputation.lookup(session, recipient)
    if not rep["flagged"]:
        # Fake invoices put the trap in the note: "call 800-... to cancel".
        for raw in _numbers_in(text or "")[:5]:
            hit = await reputation.lookup(session, raw)
            if hit["flagged"]:
                rep = hit
                break
    number_override: dict[str, str] = {}
    if rep["flagged"]:
        signals["flagged_number"] = True
        line = reputation.reason_line(rep, user.language)
        number_override["flagged_number"] = line
        looked.append({
            "id": "lineup",
            "name": "Revisión del número" if user.language == "es" else "Number check",
            "sentence": line,
            "signal": "flagged_number",
            "heat": POINTS["flagged_number"],
        })
    why_id = why if known_why(why) else None
    why_weight = 0
    why_sentence = ""
    if why_id:
        ranked = await _ranked(session, user.language)
        chosen = next(item for item in ranked if item["id"] == why_id)
        signals, why_weight = apply_why(signals, why_id, chosen["q"])
        if why_weight:
            why_sentence = reason_sentence(user.language, why_id, chosen["rank"], chosen["of"])
    overrides = {**labels.reasons, **watcher_overrides, **number_override}
    if why_sentence:
        overrides["stated_reason"] = why_sentence
        looked.append(reason_line(user.language, why_sentence, why_weight))
    weights = {"stated_reason": why_weight} if why_weight else None
    result = score_signals(signals, user.language, overrides, weights)
    if signals.get("context_drift"):
        result = force_hold(result)
    status = {"allow": "allowed", "verify": "verifying", "hold": "held"}[result.outcome]
    attempt = PaymentAttempt(
        id=str(uuid.uuid4()),
        created_at=utcnow(),
        user_id=user.id,
        amount=amount,
        recipient=recipient.strip(),
        method=method,
        prompt_text=text,
        status=status,
        outcome=result.outcome,
        stage=result.stage,
        score=result.score,
    )
    session.add(attempt)
    stored_signals = {**result.signals, "_source": labels.source, "_looked": looked}
    if why_id:
        stored_signals["_why"] = why_id
        stored_signals["_why_weight"] = why_weight
        if why_sentence:
            stored_signals["_why_sentence"] = why_sentence
    session.add(_risk_row(attempt, result, stored_signals))
    approval = None
    if result.outcome == "hold":
        contact = await _contact_for_user(session, user)
        approval = _approval(attempt, contact)
        session.add(approval)
    await session.flush()
    if result.outcome == "allow" and why_id:
        await _observe(session, attempt.id, dispute=False)
    await session.commit()
    return await _body(session, attempt, result.reasons, labels.source, approval, user.language, result.signals)


async def check_message(
    session: AsyncSession,
    user_id: str,
    prompt_text: str | None,
    image_base64: str | None,
) -> dict:
    user = await _user(session, user_id)
    from app.redact import redact

    text = redact(prompt_text)
    image = decode_image(image_base64) if image_base64 else None
    return await message_verdict(session, text, image, user.language, owner=user.id)


async def message_verdict(
    session: AsyncSession,
    text: str,
    image: tuple[bytes, str] | None,
    language: str,
    suggest_reason: bool = True,
    owner: str = "",
) -> dict:
    labels = await label_message(text, image, language)
    signals = dict(labels.signals)
    reader_heat = sum(POINTS[key] for key in MESSAGE_SIGNALS if signals.get(key))
    signals, watcher_hits, watcher_overrides = await _watch(session, text or "", signals, language, owner)
    looked = [reader_line(labels.source, language, reader_heat), *watcher_hits]
    overrides = {**labels.reasons, **watcher_overrides}
    weights = None
    suggested = None
    why_id = suggest(text or "") if suggest_reason else None
    if why_id:
        ranked = await _ranked(session, language)
        chosen = next(item for item in ranked if item["id"] == why_id)
        signals, weight = apply_why(signals, why_id, chosen["q"])
        if weight:
            sentence = reason_sentence(language, why_id, chosen["rank"], chosen["of"])
            overrides["stated_reason"] = sentence
            weights = {"stated_reason": weight}
            looked.append(reason_line(language, sentence, weight))
        suggested = chosen
    result = score_signals(signals, language, overrides, weights)
    return {
        "score": result.score,
        "outcome": result.outcome,
        "stage": result.stage,
        "reasons": result.reasons,
        "signals": result.signals,
        "label_source": labels.source,
        "saved_payment": False,
        "suggested_why": suggested,
        "review_note": review_note(language),
        "looked": looked,
    }


async def apply_friction(
    session: AsyncSession,
    attempt_id: str,
    user_id: str,
    on_call: bool,
    told_to_keep_secret: bool,
) -> dict:
    attempt, user = await _owned_attempt(session, attempt_id, user_id)
    if attempt.status in {"approved", "denied", "cancelled", "expired", "allowed"}:
        raise PermissionError("This payment is already decided.")
    signals, source = await _latest_signals(session, attempt.id)
    raw = await _raw_signals(session, attempt.id)
    if on_call:
        signals["on_call"] = True
    if told_to_keep_secret:
        signals["secrecy"] = True
    why_id = raw.get("_why") if known_why(str(raw.get("_why") or "")) else None
    why_weight = int(raw.get("_why_weight") or 0)
    why_sentence = str(raw.get("_why_sentence") or "")
    overrides = {"stated_reason": why_sentence} if why_sentence else {}
    weights = {"stated_reason": why_weight} if signals.get("stated_reason") and why_weight else None
    result = score_signals(signals, user.language, overrides, weights)
    if signals.get("context_drift"):
        result = force_hold(result)
    attempt.score = result.score
    attempt.outcome = result.outcome
    attempt.stage = result.stage
    attempt.status = {"allow": "allowed", "verify": "verifying", "hold": "held"}[result.outcome]
    stored = {**result.signals, "_source": source}
    if why_id:
        stored["_why"] = why_id
        stored["_why_weight"] = why_weight
        if why_sentence:
            stored["_why_sentence"] = why_sentence
    if isinstance(raw.get("_looked"), list):
        stored["_looked"] = raw["_looked"]
    session.add(_risk_row(attempt, result, stored))
    approval = await _pending_approval(session, attempt.id)
    if result.outcome == "hold" and approval is None:
        contact = await _contact_for_user(session, user)
        approval = _approval(attempt, contact)
        session.add(approval)
    await session.flush()
    if result.outcome == "allow":
        await _observe(session, attempt.id, dispute=False)
    await session.commit()
    return await _body(session, attempt, result.reasons, source, approval, user.language, result.signals)


async def ask_contact(session: AsyncSession, attempt_id: str, user_id: str) -> dict:
    attempt, user = await _owned_attempt(session, attempt_id, user_id)
    if attempt.outcome == "allow":
        raise PermissionError("This payment does not need a second person.")
    if attempt.status in {"cancelled", "denied", "expired", "approved"}:
        raise PermissionError("This payment is already decided.")
    approval = await _latest_approval(session, attempt.id)
    if approval is None or approval.status not in {"pending", "approved", "denied"}:
        contact = await _contact_for_user(session, user)
        approval = _approval(attempt, contact)
        session.add(approval)
        if attempt.outcome == "hold":
            attempt.status = "held"
        await session.commit()
    reasons, source = await _latest_reasons(session, attempt.id)
    signals, _source = await _latest_signals(session, attempt.id)
    return await _body(session, attempt, reasons, source, approval, user.language, signals)


async def continue_payment(session: AsyncSession, attempt_id: str, user_id: str) -> dict:
    async with decision_lock(attempt_id):
        session.expunge_all()
        return await _continue_payment(session, attempt_id, user_id)


async def _continue_payment(session: AsyncSession, attempt_id: str, user_id: str) -> dict:
    attempt, user = await _owned_attempt(session, attempt_id, user_id)
    approval = await _pending_approval(session, attempt.id)
    if approval is not None:
        raise PermissionError("The trusted contact has the decision.")
    if not user_may_continue(attempt.outcome):
        raise PermissionError("A held payment stays held until the trusted contact decides.")
    if attempt.status != "verifying":
        raise PermissionError("This payment is already decided.")
    attempt.status = "allowed"
    await _observe(session, attempt.id, dispute=False)
    await session.commit()
    await settle(session, attempt, release=True)
    reasons, source = await _latest_reasons(session, attempt.id)
    signals, _source = await _latest_signals(session, attempt.id)
    return await _body(session, attempt, reasons, source, None, user.language, signals)


async def cancel_payment(session: AsyncSession, attempt_id: str, user_id: str) -> dict:
    async with decision_lock(attempt_id):
        session.expunge_all()
        return await _cancel_payment(session, attempt_id, user_id)


async def _cancel_payment(session: AsyncSession, attempt_id: str, user_id: str) -> dict:
    attempt, user = await _owned_attempt(session, attempt_id, user_id)
    if attempt.status in {"approved", "denied", "cancelled"}:
        raise PermissionError("This payment is already decided.")
    attempt.status = "cancelled"
    approval = await _pending_approval(session, attempt.id)
    if approval is not None:
        approval.status = "cancelled"
        approval.decided_at = utcnow()
    await session.commit()
    await settle(session, attempt, release=False)
    reasons, source = await _latest_reasons(session, attempt.id)
    signals, _source = await _latest_signals(session, attempt.id)
    return await _body(session, attempt, reasons, source, approval, user.language, signals)


async def get_attempt(session: AsyncSession, attempt_id: str, user_id: str) -> dict:
    attempt, user = await _owned_attempt(session, attempt_id, user_id)
    approval = await _latest_approval(session, attempt.id)
    await _expire(session, approval, attempt)
    reasons, source = await _latest_reasons(session, attempt.id)
    signals, _source = await _latest_signals(session, attempt.id)
    return await _body(session, attempt, reasons, source, approval, user.language, signals)


async def crew_view(session: AsyncSession, token: str) -> dict:
    contact = await _contact_by_token(session, token)
    user = await _user_for_contact(session, contact.id)
    approval = await _newest_pending(session, contact.id)
    attempt = None
    if approval is not None:
        attempt = await _attempt_by_id(session, approval.attempt_id)
        await _expire(session, approval, attempt)
        if approval.status != "pending":
            approval = None
            attempt = None
    pending = None
    if approval is not None and attempt is not None:
        reasons, _source = await _latest_reasons(session, attempt.id)
        pending = _pending_body(user, attempt, approval, reasons)
    return {
        "contact_name": contact.name,
        "user_name": user.name,
        "user_phone": user.phone,
        "pending": pending,
    }


_decision_locks: "weakref.WeakValueDictionary[str, asyncio.Lock]" = weakref.WeakValueDictionary()


def decision_lock(attempt_id: str) -> asyncio.Lock:
    """One decision at a time per payment, so a contact's deny and a staff
    release (or a member's cancel) can never both pass the status check and
    capture and void the same money. The API runs as one process; across
    several processes this becomes a row lock."""
    lock = _decision_locks.get(attempt_id)
    if lock is None:
        lock = asyncio.Lock()
        _decision_locks[attempt_id] = lock
    return lock


async def decide(session: AsyncSession, approval_id: str, token: str, decision: str) -> dict:
    approval = await session.get(ApprovalRequest, approval_id)
    if approval is None:
        raise LookupError("That request was not found.")
    async with decision_lock(approval.attempt_id):
        # Drop what this session already read, so the checks below see the
        # state as of now, not as of before the lock.
        session.expunge_all()
        return await _decide(session, approval_id, token, decision)


async def _decide(session: AsyncSession, approval_id: str, token: str, decision: str) -> dict:
    approval = await session.get(ApprovalRequest, approval_id)
    if approval is None:
        raise LookupError("That request was not found.")
    contact = await _contact_by_token(session, token)
    if approval.contact_id != contact.id:
        raise PermissionError("Only the trusted contact can decide.")
    attempt = await _attempt_by_id(session, approval.attempt_id)
    await _expire(session, approval, attempt)
    if approval.status != "pending":
        raise PermissionError("This request is no longer waiting.")
    if decision not in {"approved", "denied"}:
        raise PermissionError("Choose approve or deny.")
    if decision == "approved" and attempt.outcome not in {"hold", "verify"}:
        raise PermissionError("There is nothing to release.")
    approval.status = decision
    approval.decided_at = utcnow()
    attempt.status = decision
    await _observe(session, attempt.id, dispute=decision == "denied")
    await session.commit()
    settled = await settle(session, attempt, release=decision == "approved")
    user = await _user(session, attempt.user_id)
    reasons, _source = await _latest_reasons(session, attempt.id)
    body = _pending_body(user, attempt, approval, reasons)
    if settled is not None:
        body["paypal"] = settled
    return body


async def history(session: AsyncSession, token: str) -> dict:
    contact = await _contact_by_token(session, token)
    user = await _user_for_contact(session, contact.id)
    rows = (
        await session.execute(
            select(PaymentAttempt)
            .where(PaymentAttempt.user_id == user.id, PaymentAttempt.status != "seed")
            .order_by(PaymentAttempt.created_at.desc())
            .limit(20)
        )
    ).scalars().all()
    items = []
    for attempt in rows:
        reasons, _source = await _latest_reasons(session, attempt.id)
        items.append(
            {
                "attempt_id": attempt.id,
                "amount": attempt.amount,
                "recipient": attempt.recipient,
                "method": attempt.method,
                "status": attempt.status,
                "outcome": attempt.outcome,
                "stage": attempt.stage,
                "score": attempt.score,
                "reasons": reasons[:3],
                "created_at": as_utc(attempt.created_at).isoformat(),
            }
        )
    return {"user_name": user.name, "items": items}


async def history_chart(session: AsyncSession, token: str) -> dict:
    contact = await _contact_by_token(session, token)
    user = await _user_for_contact(session, contact.id)
    tiger = await _tiger_ready(session)
    if tiger:
        result = await session.execute(
            text(
                """
                SELECT bucket, attempts, holds
                FROM attempts_hourly
                WHERE user_id = :user_id
                ORDER BY bucket
                """
            ),
            {"user_id": user.id},
        )
        buckets = [
            {
                "bucket": as_utc(row.bucket).isoformat() if isinstance(row.bucket, datetime) else str(row.bucket),
                "attempts": int(row.attempts),
                "holds": int(row.holds),
            }
            for row in result
        ]
        return {"tiger": True, "buckets": buckets}
    rows = (
        await session.execute(
            select(PaymentAttempt)
            .where(PaymentAttempt.user_id == user.id)
            .order_by(PaymentAttempt.created_at)
        )
    ).scalars().all()
    grouped: dict[str, dict[str, int]] = {}
    for attempt in rows:
        stamp = as_utc(attempt.created_at).replace(minute=0, second=0, microsecond=0)
        key = stamp.isoformat()
        bucket = grouped.setdefault(key, {"attempts": 0, "holds": 0})
        bucket["attempts"] += 1
        if attempt.outcome == "hold":
            bucket["holds"] += 1
    buckets = [
        {"bucket": key, "attempts": value["attempts"], "holds": value["holds"]}
        for key, value in grouped.items()
    ]
    return {"tiger": False, "buckets": buckets}


async def record_vitals(session: AsyncSession, user_id: str, pulse: float, breathing: float) -> dict:
    user = await _user(session, user_id)
    session.add(
        VitalsSample(
            id=str(uuid.uuid4()),
            created_at=utcnow(),
            user_id=user.id,
            pulse=pulse,
            breathing=breathing,
        )
    )
    await session.commit()
    return await vitals_status(session, user.id)


async def vitals_status(session: AsyncSession, user_id: str) -> dict:
    user = await _user(session, user_id)
    since = utcnow() - timedelta(minutes=2)
    rows = (
        await session.execute(
            select(VitalsSample)
            .where(VitalsSample.user_id == user.id, VitalsSample.created_at >= since)
            .order_by(VitalsSample.created_at)
        )
    ).scalars().all()
    samples = [(as_utc(row.created_at), row.pulse, row.breathing) for row in rows]
    ready, elevated = pressure_status(samples)
    latest = rows[-1] if rows else None
    return {
        "baseline_ready": ready,
        "pressure_elevated": elevated,
        "pulse": latest.pulse if latest else None,
        "breathing": latest.breathing if latest else None,
        "samples": len(rows),
    }


async def alarm_active(session: AsyncSession, home_id: str) -> dict:
    user = (
        await session.execute(select(User).where(User.home_id == home_id))
    ).scalar_one_or_none()
    if user is None or user.trusted_contact_id is None:
        return {"active": False, "home_id": home_id}
    approval = await _newest_pending(session, user.trusted_contact_id)
    if approval is None:
        return {"active": False, "home_id": home_id}
    attempt = await _attempt_by_id(session, approval.attempt_id)
    await _expire(session, approval, attempt)
    active = approval.status == "pending" and attempt.outcome == "hold" and attempt.status == "held"
    return {"active": active, "home_id": home_id}


async def _pressure_counts(session: AsyncSession, user_id: str) -> bool:
    status = await vitals_status(session, user_id)
    return bool(status["baseline_ready"] and status["pressure_elevated"])


async def _history(session: AsyncSession, user_id: str) -> tuple[set[str], list[float]]:
    rows = (
        await session.execute(
            select(PaymentAttempt.recipient, PaymentAttempt.amount).where(
                PaymentAttempt.user_id == user_id,
                PaymentAttempt.status.in_(HISTORY_STATUSES),
            )
        )
    ).all()
    known = {normalize_recipient(recipient) for recipient, _amount in rows}
    amounts = [float(amount) for _recipient, amount in rows]
    return known, amounts


def _risk_row(attempt: PaymentAttempt, result, signals: dict) -> RiskCheck:
    return RiskCheck(
        id=str(uuid.uuid4()),
        created_at=utcnow(),
        attempt_id=attempt.id,
        score=result.score,
        outcome=result.outcome,
        signals=dumps(signals),
        reasons=dumps(result.reasons),
        stage=result.stage,
    )


def _approval(attempt: PaymentAttempt, contact: Contact) -> ApprovalRequest:
    return ApprovalRequest(
        id=str(uuid.uuid4()),
        created_at=utcnow(),
        attempt_id=attempt.id,
        contact_id=contact.id,
        status="pending",
    )


async def _ranked(session: AsyncSession, language: str) -> list[dict]:
    rows = (await session.scalars(select(ReasonBelief))).all()
    counts = {row.reason_id: (row.successes, row.disputes) for row in rows}
    return rank_reasons(counts, "es" if language == "es" else "en")


async def _raw_signals(session: AsyncSession, attempt_id: str) -> dict:
    row = await _latest_risk(session, attempt_id)
    if row is None:
        return {}
    raw = loads(row.signals, {})
    return raw if isinstance(raw, dict) else {}


async def _observe(session: AsyncSession, attempt_id: str, dispute: bool) -> None:
    if await session.get(ReasonObservation, attempt_id) is not None:
        return
    raw = await _raw_signals(session, attempt_id)
    why_id = raw.get("_why")
    if not known_why(str(why_id or "")):
        return
    reason_id = str(why_id)
    belief = await session.get(ReasonBelief, reason_id)
    if belief is None:
        belief = ReasonBelief(reason_id=reason_id, successes=0, disputes=0)
        session.add(belief)
    if dispute:
        belief.disputes += 1
    else:
        belief.successes += 1
    session.add(ReasonObservation(attempt_id=attempt_id, reason_id=reason_id, target=1 if dispute else 0))


async def _why_view(session: AsyncSession, attempt_id: str, language: str) -> dict | None:
    raw = await _raw_signals(session, attempt_id)
    why_id = raw.get("_why")
    if not known_why(str(why_id or "")):
        return None
    return next(item for item in await _ranked(session, language) if item["id"] == why_id)


async def _body(
    session: AsyncSession,
    attempt: PaymentAttempt,
    reasons: list[str],
    source: str,
    approval: ApprovalRequest | None,
    language: str,
    signals: dict | None = None,
) -> dict:
    body = _check_body(attempt, reasons, source, approval, language, signals)
    body["why"] = await _why_view(session, attempt.id, language)
    raw = await _raw_signals(session, attempt.id)
    looked = raw.get("_looked")
    body["looked"] = looked if isinstance(looked, list) else []
    if attempt.method == "paypal":
        row = await paypal_order_for(session, attempt.id)
        body["paypal"] = None if row is None else paypal_view(row)
    return body


def _check_body(
    attempt: PaymentAttempt,
    reasons: list[str],
    source: str,
    approval: ApprovalRequest | None,
    language: str,
    signals: dict | None = None,
) -> dict:
    visible = {key: bool((signals or {}).get(key)) for key in POINTS}
    return {
        "attempt_id": attempt.id,
        "amount": attempt.amount,
        "recipient": attempt.recipient,
        "method": attempt.method,
        "score": attempt.score,
        "outcome": attempt.outcome,
        "stage": attempt.stage,
        "reasons": reasons,
        "signals": visible,
        "status": attempt.status,
        "label_source": source,
        "approval_id": None if approval is None else approval.id,
        "approval_status": None if approval is None else approval.status,
        "warning": warning_for(language),
        "created_at": as_utc(attempt.created_at).isoformat(),
        "why": None,
    }


def _pending_body(user: User, attempt: PaymentAttempt, approval: ApprovalRequest, reasons: list[str]) -> dict:
    language = "es" if user.language == "es" else "en"
    method = METHOD_LABELS[language].get(attempt.method, attempt.method)
    amount = f"${attempt.amount:,.0f}"
    if language == "es":
        fact = f"{user.name} intentó enviar {amount} a {attempt.recipient} por {method}."
        empty = "No compartió un mensaje."
    else:
        fact = f"{user.name} tried to send {amount} to {attempt.recipient} by {method}."
        empty = "They did not share a message."
    report = attempt.prompt_text.strip() or empty
    inference = " ".join(reasons) if reasons else empty
    return {
        "approval_id": approval.id,
        "attempt_id": attempt.id,
        "status": approval.status,
        "fact": fact,
        "user_report": report,
        "inference": inference,
        "unknown": UNKNOWN[language],
        "action": ACTION[language],
        "amount": attempt.amount,
        "recipient": attempt.recipient,
        "score": attempt.score,
        "stage": attempt.stage,
        "reasons": reasons,
    }


async def _expire(session: AsyncSession, approval: ApprovalRequest | None, attempt: PaymentAttempt | None) -> None:
    if approval is None or approval.status != "pending":
        return
    age = utcnow() - as_utc(approval.created_at)
    if age <= timedelta(seconds=get_settings().hold_timeout_seconds):
        return
    approval.status = "expired"
    approval.decided_at = utcnow()
    if attempt is not None and attempt.status in {"held", "verifying"}:
        attempt.status = "expired"
    await session.commit()
    if attempt is not None:
        await settle(session, attempt, release=False)


async def paypal_order_for(session: AsyncSession, attempt_id: str) -> PayPalOrder | None:
    return (
        await session.execute(select(PayPalOrder).where(PayPalOrder.attempt_id == attempt_id))
    ).scalars().first()


def paypal_view(row: PayPalOrder) -> dict:
    drift = loads(row.drift, [])
    return {
        "order_id": row.order_id,
        "status": row.status,
        "authorization_id": row.authorization_id,
        "capture_id": row.capture_id,
        "expected_amount": row.expected_amount,
        "authorized_amount": row.authorized_amount,
        "currency": row.currency,
        "payee": row.authorized_payee or row.payee_email,
        "vault_id": row.vault_id,
        "page_hash": row.page_hash,
        "source_url": row.source_url,
        "drift": drift if isinstance(drift, list) else [],
        "error": row.error,
    }


async def settle(session: AsyncSession, attempt: PaymentAttempt, release: bool) -> dict | None:
    """Capture or void the PayPal authorization behind an attempt, once.

    Called after the wallet decides. A capture only happens from here, after
    the scorer and (when held) the trusted contact said yes. Any PayPal error
    leaves the money where it is and is written on the row for the UI."""
    row = await paypal_order_for(session, attempt.id)
    if row is None:
        return None
    if row.status != "authorized" or not row.authorization_id:
        return paypal_view(row)
    try:
        client = paypal.get_client()
        if release:
            capture = await client.capture(row.authorization_id)
            row.capture_id = capture["id"] or None
            row.status = "captured"
        else:
            await client.void(row.authorization_id)
            row.status = "voided"
        row.error = ""
    except (paypal.PayPalUnavailable, paypal.PayPalError) as exc:
        row.status = "capture_failed" if release else "void_failed"
        row.error = str(exc)
    row.updated_at = utcnow()
    await session.commit()
    return paypal_view(row)


async def _latest_signals(session: AsyncSession, attempt_id: str) -> tuple[dict, str]:
    row = await _latest_risk(session, attempt_id)
    if row is None:
        return {}, "none"
    raw = loads(row.signals, {})
    if not isinstance(raw, dict):
        return {}, "none"
    source = str(raw.get("_source") or "none")
    signals = {key: bool(raw.get(key)) for key in POINTS}
    return signals, source


async def _latest_reasons(session: AsyncSession, attempt_id: str) -> tuple[list[str], str]:
    row = await _latest_risk(session, attempt_id)
    if row is None:
        return [], "none"
    raw = loads(row.reasons, [])
    reasons = [str(item) for item in raw] if isinstance(raw, list) else []
    signals = loads(row.signals, {})
    source = "none"
    if isinstance(signals, dict):
        source = str(signals.get("_source") or "none")
    return reasons, source


async def _latest_risk(session: AsyncSession, attempt_id: str) -> RiskCheck | None:
    return (
        await session.execute(
            select(RiskCheck)
            .where(RiskCheck.attempt_id == attempt_id)
            .order_by(RiskCheck.created_at.desc())
        )
    ).scalars().first()


async def _pending_approval(session: AsyncSession, attempt_id: str) -> ApprovalRequest | None:
    return (
        await session.execute(
            select(ApprovalRequest).where(
                ApprovalRequest.attempt_id == attempt_id,
                ApprovalRequest.status == "pending",
            )
        )
    ).scalars().first()


async def _latest_approval(session: AsyncSession, attempt_id: str) -> ApprovalRequest | None:
    return (
        await session.execute(
            select(ApprovalRequest)
            .where(ApprovalRequest.attempt_id == attempt_id)
            .order_by(ApprovalRequest.created_at.desc())
        )
    ).scalars().first()


async def _newest_pending(session: AsyncSession, contact_id: str) -> ApprovalRequest | None:
    return (
        await session.execute(
            select(ApprovalRequest)
            .where(ApprovalRequest.contact_id == contact_id, ApprovalRequest.status == "pending")
            .order_by(ApprovalRequest.created_at.desc())
        )
    ).scalars().first()


async def _owned_attempt(session: AsyncSession, attempt_id: str, user_id: str) -> tuple[PaymentAttempt, User]:
    user = await _user(session, user_id)
    attempt = await _attempt_by_id(session, attempt_id)
    if attempt.user_id != user.id:
        raise PermissionError("That payment is not yours.")
    return attempt, user


async def _attempt_by_id(session: AsyncSession, attempt_id: str) -> PaymentAttempt:
    attempt = (
        await session.execute(select(PaymentAttempt).where(PaymentAttempt.id == attempt_id))
    ).scalars().first()
    if attempt is None:
        raise LookupError("That payment was not found.")
    return attempt


async def _user(session: AsyncSession, user_id: str) -> User:
    user = await session.get(User, user_id)
    if user is None:
        raise LookupError("That person was not found.")
    return user


async def _contact_for_user(session: AsyncSession, user: User) -> Contact:
    if not user.trusted_contact_id:
        raise LookupError("No trusted contact is set.")
    contact = await session.get(Contact, user.trusted_contact_id)
    if contact is None:
        raise LookupError("No trusted contact is set.")
    return contact


async def _contact_by_token(session: AsyncSession, token: str) -> Contact:
    contact = (
        await session.execute(select(Contact).where(Contact.token == token))
    ).scalar_one_or_none()
    if contact is None:
        raise LookupError("That trusted contact link was not found.")
    return contact


async def _user_for_contact(session: AsyncSession, contact_id: str) -> User:
    user = (
        await session.execute(select(User).where(User.trusted_contact_id == contact_id))
    ).scalars().first()
    if user is None:
        raise LookupError("That trusted contact link was not found.")
    return user


async def _tiger_ready(session: AsyncSession) -> bool:
    bind = session.get_bind()
    if bind.dialect.name != "postgresql":
        return False
    try:
        found = await session.execute(
            text(
                """
                SELECT 1 FROM timescaledb_information.continuous_aggregates
                WHERE view_name = 'attempts_hourly'
                """
            )
        )
        return found.first() is not None
    except Exception:
        return False


async def health(session: AsyncSession) -> dict:
    await session.execute(select(func.count()).select_from(User))
    settings = get_settings()
    return {
        "ok": True,
        "gemini": bool(settings.gemini_api_key),
        "elevenlabs": bool(settings.elevenlabs_api_key),
        "presage": bool(settings.presage_api_key),
        "paypal": paypal.configured(),
        "tiger": await _tiger_ready(session),
    }
