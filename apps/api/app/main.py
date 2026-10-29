import asyncio
import hashlib
import hmac
import logging
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import configure, init_db, session_factory
from app.labels import load_sample
from app.speech import synthesize
import app.checkout as checkout
import app.paypal as paypal
import app.platform as platform
import app.security as security
import app.reputation as reputation
import app.service as service
import app.voice as voice

# Routes that carry their own proof instead of the shared key: PayPal and
# ElevenLabs sign their webhooks, Twilio drives the voice line, health is public.
OPEN_PATHS = {
    "/health",
    "/docs",
    "/openapi.json",
    "/voice/incoming",
    "/voice/turn",
    "/voice/audio",
    "/voice/transcript",
    "/paypal/webhooks",
}
# Institutions call /v1 directly with their own API keys.
OPEN_PREFIXES = ("/v1/",)
KEY_HEADER = "x-lookout-key"
MEMBER_HEADER = "x-lookout-member"
SECURITY_HEADERS = {
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "no-referrer",
    "cache-control": "no-store",
}
log = logging.getLogger("lookout")
ELEVENLABS_MAX_AGE = 30 * 60


class SetupIn(BaseModel):
    user_name: str = Field(min_length=1, max_length=80)
    user_phone: str = Field(min_length=7, max_length=40)
    contact_name: str = Field(min_length=1, max_length=80)
    contact_phone: str = Field(min_length=7, max_length=40)
    language: str = "en"


class LanguageIn(BaseModel):
    language: str


class CheckIn(BaseModel):
    user_id: str
    amount: float = Field(gt=0, lt=1_000_000)
    recipient: str = Field(min_length=1, max_length=80)
    method: str
    prompt_text: str | None = Field(default=None, max_length=4000)
    image_base64: str | None = None
    on_call: bool = False
    pressure_elevated: bool = False
    why: str | None = Field(default=None, max_length=40)


class WatcherIn(BaseModel):
    user_id: str = Field(min_length=1, max_length=36)
    name: str = Field(min_length=2, max_length=60)
    phrases: list[str] = Field(min_length=1, max_length=12)
    signal: str
    sentence: str = Field(default="", max_length=200)
    language: str = "en"


class MessageIn(BaseModel):
    user_id: str
    prompt_text: str | None = Field(default=None, max_length=4000)
    image_base64: str | None = None


class AttemptIn(BaseModel):
    user_id: str


class FrictionIn(BaseModel):
    user_id: str
    on_call: bool = False
    told_to_keep_secret: bool = False


class DecideIn(BaseModel):
    token: str
    decision: str


class ApprovalIn(BaseModel):
    user_id: str
    attempt_id: str


class SpeakIn(BaseModel):
    language: str = "en"


class VitalsIn(BaseModel):
    user_id: str
    pulse: float = Field(gt=20, lt=220)
    breathing: float = Field(gt=2, lt=60)


class ReportNumberIn(BaseModel):
    number: str = Field(min_length=3, max_length=40)
    source: str = "community"
    reason: str = Field(default="", max_length=200)


class ScanIn(BaseModel):
    text: str = Field(default="", max_length=4000)
    number: str = Field(default="", max_length=40)
    language: str = "en"


class CallMeIn(BaseModel):
    to: str = Field(min_length=7, max_length=40)


class PayPalOrderIn(BaseModel):
    user_id: str
    amount: float = Field(gt=0, lt=1_000_000)
    recipient: str = Field(min_length=1, max_length=80)
    payee_email: str = Field(default="", max_length=120)
    prompt_text: str | None = Field(default=None, max_length=4000)
    page_hash: str = Field(default="", max_length=64)
    source_url: str = Field(default="", max_length=500)
    currency: str = Field(default="", max_length=3)
    vault_id: str = Field(default="", max_length=80)
    store_in_vault: bool = False
    return_url: str = Field(default="", max_length=500)
    cancel_url: str = Field(default="", max_length=500)


class PayPalAuthorizeIn(BaseModel):
    user_id: str
    on_call: bool = False


def create_app(database_url: str | None = None) -> FastAPI:
    settings = get_settings()
    configure(database_url or settings.database_url)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await init_db()
        factory = session_factory()
        async with factory() as session:
            await service.seed(session)
        purger = asyncio.create_task(_purge_forever())
        yield
        purger.cancel()

    async def _purge_forever():
        while True:
            try:
                async with session_factory()() as session:
                    count = await service.purge_old_text(session, get_settings().retention_days)
                    if count:
                        log.info("Retention: blanked message text on %s finished payments.", count)
            except Exception:
                log.exception("Retention purge failed.")
            await asyncio.sleep(6 * 60 * 60)

    app = FastAPI(title="Lookout", lifespan=lifespan)
    origins = [o.strip() for o in settings.allowed_origins.split(",") if o.strip()]
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_methods=["GET", "POST", "PATCH"],
            allow_headers=["Content-Type", KEY_HEADER],
        )

    @app.middleware("http")
    async def require_key(request: Request, call_next):
        key = get_settings().lookout_api_key
        path = request.url.path
        is_open = path in OPEN_PATHS or path.startswith(OPEN_PREFIXES)
        if key and not is_open and request.method != "OPTIONS":
            sent = request.headers.get(KEY_HEADER, "")
            if not hmac.compare_digest(sent.encode(), key.encode()):
                return JSONResponse(status_code=401, content={"detail": "This API needs the Lookout key."})
        return await call_next(request)

    @app.middleware("http")
    async def limit_and_harden(request: Request, call_next):
        if get_settings().lookout_rate_limit != "off":
            rule = security.limit_for(request.url.path, request.method)
            if rule is not None:
                bucket, limit, window = rule
                allowed, retry = security.limiter.allow(bucket, client_id(request), limit, window)
                if not allowed:
                    return JSONResponse(
                        status_code=429,
                        content={"detail": "Too many requests. Try again shortly."},
                        headers={"retry-after": str(retry)},
                    )
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        return response

    def client_id(request: Request) -> str:
        """The caller's address. Never anything the caller chooses, such as a
        bearer value, or rotating it would dodge every limit. Caddy replaces
        any X-Forwarded-For a client sends, so its first entry is the real
        address by the time it gets here."""
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return forwarded.split(",")[0].strip()
        return request.client.host if request.client else "unknown"

    def own(request: Request, user_id: str) -> None:
        """A member route only acts for the member whose session token it
        carries. Without this, anyone who learned a user_id could read or
        release that person's payments."""
        if not security.sessions_enforced():
            return
        subject = security.verify(request.headers.get(MEMBER_HEADER), "m")
        if subject is None or not hmac.compare_digest(subject.encode(), user_id.encode()):
            raise HTTPException(status_code=403, detail="This session cannot act for that member.")

    async def emit(session: AsyncSession, attempt_id: str, event: str, actor: str) -> None:
        try:
            await platform.emit(session, attempt_id, event, actor)
        except Exception:
            log.exception("Could not record %s for %s", event, attempt_id)

    async def db() -> AsyncSession:
        factory = session_factory()
        async with factory() as session:
            yield session

    def fail(exc: Exception) -> HTTPException:
        if isinstance(exc, LookupError):
            return HTTPException(status_code=404, detail=str(exc))
        if isinstance(exc, PermissionError):
            return HTTPException(status_code=400, detail=str(exc))
        if isinstance(exc, ValueError):
            return HTTPException(status_code=400, detail=str(exc))
        if isinstance(exc, paypal.PayPalUnavailable):
            return HTTPException(status_code=503, detail=str(exc))
        if isinstance(exc, paypal.PayPalError):
            return HTTPException(status_code=502, detail=str(exc))
        return HTTPException(status_code=500, detail="The alarm could not finish that step.")

    PAYPAL_FAILURES = (LookupError, ValueError, PermissionError, paypal.PayPalUnavailable, paypal.PayPalError)

    @app.get("/health")
    async def health(session: AsyncSession = Depends(db)):
        return await service.health(session)

    @app.get("/demo/rosa")
    async def demo_rosa(session: AsyncSession = Depends(db)):
        return await service.rosa_session(session)

    @app.get("/eval")
    async def evaluation():
        """The measured results from eval/run_eval.py. Public on purpose."""
        if not platform.EVAL_RESULTS.exists():
            raise HTTPException(status_code=404, detail="No evaluation results yet.")
        import json

        return json.loads(platform.EVAL_RESULTS.read_text(encoding="utf-8"))

    @app.get("/samples/irs")
    async def irs_sample(language: str = "en"):
        lang = "es" if language == "es" else "en"
        return {"language": lang, "text": load_sample(lang)}

    @app.post("/setup")
    async def setup(body: SetupIn, session: AsyncSession = Depends(db)):
        if body.language not in {"en", "es"}:
            raise HTTPException(status_code=400, detail="Choose English or Spanish.")
        return await service.setup_pair(
            session,
            body.user_name,
            body.user_phone,
            body.contact_name,
            body.contact_phone,
            body.language,
        )

    @app.patch("/users/{user_id}/language")
    async def language(user_id: str, body: LanguageIn, request: Request, session: AsyncSession = Depends(db)):
        own(request, user_id)
        if body.language not in {"en", "es"}:
            raise HTTPException(status_code=400, detail="Choose English or Spanish.")
        try:
            return await service.set_language(session, user_id, body.language)
        except LookupError as exc:
            raise fail(exc) from exc

    @app.get("/reasons")
    async def reasons(language: str = "en", session: AsyncSession = Depends(db)):
        lang = "es" if language == "es" else "en"
        return await service.list_reasons(session, lang)

    @app.get("/watchers")
    async def watchers(request: Request, language: str = "en", user_id: str = "", session: AsyncSession = Depends(db)):
        if user_id:
            own(request, user_id)
        lang = "es" if language == "es" else "en"
        return await service.list_watchers(session, lang, user_id)

    @app.post("/watchers")
    async def add_watcher(body: WatcherIn, request: Request, session: AsyncSession = Depends(db)):
        own(request, body.user_id)
        lang = "es" if body.language == "es" else "en"
        try:
            return await service.add_watcher(session, body.user_id, body.name, body.phrases, body.signal, body.sentence, lang)
        except ValueError as exc:
            raise fail(exc) from exc

    @app.post("/check")
    async def check(body: CheckIn, request: Request, session: AsyncSession = Depends(db)):
        own(request, body.user_id)
        _method(body.method)
        try:
            result = await service.check_payment(
                session,
                body.user_id,
                body.amount,
                body.recipient,
                body.method,
                body.prompt_text,
                body.image_base64,
                body.on_call,
                body.pressure_elevated,
                body.why,
            )
        except (LookupError, ValueError, PermissionError) as exc:
            raise fail(exc) from exc
        await emit(session, result["attempt_id"], "check.created", "member")
        return result

    @app.post("/message-check")
    async def message_check(body: MessageIn, request: Request, session: AsyncSession = Depends(db)):
        own(request, body.user_id)
        try:
            return await service.check_message(session, body.user_id, body.prompt_text, body.image_base64)
        except (LookupError, ValueError) as exc:
            raise fail(exc) from exc

    @app.post("/attempts/{attempt_id}/friction")
    async def friction(attempt_id: str, body: FrictionIn, request: Request, session: AsyncSession = Depends(db)):
        own(request, body.user_id)
        try:
            return await service.apply_friction(
                session, attempt_id, body.user_id, body.on_call, body.told_to_keep_secret
            )
        except (LookupError, PermissionError) as exc:
            raise fail(exc) from exc

    @app.post("/attempts/{attempt_id}/ask")
    async def ask(attempt_id: str, body: AttemptIn, request: Request, session: AsyncSession = Depends(db)):
        own(request, body.user_id)
        try:
            return await service.ask_contact(session, attempt_id, body.user_id)
        except (LookupError, PermissionError) as exc:
            raise fail(exc) from exc

    @app.post("/attempts/{attempt_id}/continue")
    async def continue_payment(attempt_id: str, body: AttemptIn, request: Request, session: AsyncSession = Depends(db)):
        own(request, body.user_id)
        try:
            result = await service.continue_payment(session, attempt_id, body.user_id)
        except (LookupError, PermissionError) as exc:
            raise fail(exc) from exc
        await emit(session, attempt_id, "check.decided", "member")
        return result

    @app.post("/attempts/{attempt_id}/cancel")
    async def cancel(attempt_id: str, body: AttemptIn, request: Request, session: AsyncSession = Depends(db)):
        own(request, body.user_id)
        try:
            result = await service.cancel_payment(session, attempt_id, body.user_id)
        except (LookupError, PermissionError) as exc:
            raise fail(exc) from exc
        await emit(session, attempt_id, "check.decided", "member")
        return result

    @app.get("/attempts/{attempt_id}")
    async def attempt(attempt_id: str, user_id: str, request: Request, session: AsyncSession = Depends(db)):
        own(request, user_id)
        try:
            return await service.get_attempt(session, attempt_id, user_id)
        except (LookupError, PermissionError) as exc:
            raise fail(exc) from exc

    @app.post("/approvals")
    async def create_approval(body: ApprovalIn, request: Request, session: AsyncSession = Depends(db)):
        own(request, body.user_id)
        try:
            return await service.ask_contact(session, body.attempt_id, body.user_id)
        except (LookupError, PermissionError) as exc:
            raise fail(exc) from exc

    @app.get("/trusted/{token}")
    async def trusted(token: str, session: AsyncSession = Depends(db)):
        try:
            return await service.crew_view(session, token)
        except LookupError as exc:
            raise fail(exc) from exc

    @app.post("/approvals/{approval_id}/decide")
    async def decide(approval_id: str, body: DecideIn, session: AsyncSession = Depends(db)):
        if body.decision not in {"approved", "denied"}:
            raise HTTPException(status_code=400, detail="Choose approve or deny.")
        try:
            result = await service.decide(session, approval_id, body.token, body.decision)
        except (LookupError, PermissionError) as exc:
            raise fail(exc) from exc
        await emit(session, result["attempt_id"], "check.decided", "trusted_contact")
        return result

    @app.get("/history")
    async def history(token: str, session: AsyncSession = Depends(db)):
        try:
            return await service.history(session, token)
        except LookupError as exc:
            raise fail(exc) from exc

    @app.get("/history/chart")
    async def chart(token: str, session: AsyncSession = Depends(db)):
        try:
            return await service.history_chart(session, token)
        except LookupError as exc:
            raise fail(exc) from exc

    @app.post("/speak")
    async def speak(body: SpeakIn):
        language = "es" if body.language == "es" else "en"
        try:
            audio, transcript = await synthesize(language)
        except Exception as exc:
            raise HTTPException(status_code=503, detail="The spoken warning is unavailable.") from exc
        if audio is None:
            return {"fallback": True, "text": transcript, "language": language}
        return Response(content=audio, media_type="audio/mpeg")

    @app.post("/vitals")
    async def vitals(body: VitalsIn, request: Request, session: AsyncSession = Depends(db)):
        own(request, body.user_id)
        try:
            return await service.record_vitals(session, body.user_id, body.pulse, body.breathing)
        except LookupError as exc:
            raise fail(exc) from exc

    @app.get("/vitals/status")
    async def vitals_status(user_id: str, request: Request, session: AsyncSession = Depends(db)):
        own(request, user_id)
        try:
            return await service.vitals_status(session, user_id)
        except LookupError as exc:
            raise fail(exc) from exc

    @app.get("/alarms/active")
    async def alarms(home_id: str, session: AsyncSession = Depends(db)):
        return await service.alarm_active(session, home_id)

    @app.post("/voice/incoming")
    async def voice_incoming():
        return Response(content=voice.incoming_twiml(), media_type="application/xml")

    @app.post("/voice/turn")
    async def voice_turn(request: Request, step: int = 1, session: AsyncSession = Depends(db)):
        form = await request.form()
        call_sid = str(form.get("CallSid") or "demo")
        speech = str(form.get("SpeechResult") or "")
        from_number = str(form.get("From") or "")
        xml = await voice.turn_twiml(session, call_sid, speech, step, from_number)
        return Response(content=xml, media_type="application/xml")

    @app.get("/voice/audio")
    async def voice_audio(t: str):
        data = await voice.audio_for(t)
        if data is None:
            raise HTTPException(status_code=404, detail="No audio for that line.")
        return Response(content=data, media_type="audio/mpeg")

    @app.post("/voice/transcript")
    async def voice_transcript(request: Request, session: AsyncSession = Depends(db)):
        raw = await request.body()
        secret = get_settings().elevenlabs_webhook_secret
        if secret and not elevenlabs_signed(request.headers.get("elevenlabs-signature", ""), raw, secret):
            raise HTTPException(status_code=401, detail="That transcript was not signed by ElevenLabs.")
        try:
            import json

            payload = json.loads(raw or b"{}")
        except ValueError:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        return await voice.ingest_transcript(session, payload)

    @app.get("/numbers/{number}")
    async def number_lookup(number: str, session: AsyncSession = Depends(db)):
        return await service.lookup_number(session, number)

    @app.post("/numbers/report")
    async def number_report(body: ReportNumberIn, request: Request, session: AsyncSession = Depends(db)):
        # The public can only file a crowd report, counted once per caller.
        # Institution reports go through /v1 with an API key.
        reporter = "ip:" + security.hash_key(client_id(request))[:24]
        return await reputation.report(
            session, body.number, source="community", reporter=reporter,
            reason_en=body.reason, reason_es=body.reason,
        )

    @app.post("/scan")
    async def scan(body: ScanIn, session: AsyncSession = Depends(db)):
        language = "es" if body.language == "es" else "en"
        return await service.scan(session, body.text, body.number, language)

    @app.post("/voice/call")
    async def voice_call(body: CallMeIn, request: Request):
        import app.calls as calls

        return await calls.place_call(body.to, str(request.base_url))

    @app.post("/paypal/orders")
    async def paypal_create(body: PayPalOrderIn, request: Request, session: AsyncSession = Depends(db)):
        own(request, body.user_id)
        try:
            return await checkout.create_order(
                session,
                body.user_id,
                body.amount,
                body.recipient,
                body.payee_email,
                body.prompt_text,
                body.page_hash,
                body.source_url,
                body.currency,
                body.vault_id,
                body.store_in_vault,
                body.return_url,
                body.cancel_url,
            )
        except PAYPAL_FAILURES as exc:
            raise fail(exc) from exc

    @app.post("/paypal/orders/{order_id}/authorize")
    async def paypal_authorize(order_id: str, body: PayPalAuthorizeIn, request: Request, session: AsyncSession = Depends(db)):
        own(request, body.user_id)
        try:
            return await checkout.authorize(session, order_id, body.user_id, body.on_call)
        except PAYPAL_FAILURES as exc:
            raise fail(exc) from exc

    @app.get("/paypal/orders/{order_id}")
    async def paypal_order(order_id: str, user_id: str, request: Request, session: AsyncSession = Depends(db)):
        own(request, user_id)
        try:
            return await checkout.view(session, order_id, user_id)
        except PAYPAL_FAILURES as exc:
            raise fail(exc) from exc

    @app.post("/paypal/webhooks")
    async def paypal_webhook(request: Request, session: AsyncSession = Depends(db)):
        raw = await request.body()
        ok = await paypal.verify_webhook(dict(request.headers), raw, get_settings().paypal_webhook_id)
        if not ok:
            raise HTTPException(status_code=400, detail="That event was not signed by PayPal.")
        try:
            import json

            event = json.loads(raw or b"{}")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="That event is not JSON.") from exc
        if not isinstance(event, dict):
            raise HTTPException(status_code=400, detail="That event is not JSON.")
        return await checkout.apply_webhook(session, event)

    app.include_router(platform.v1)
    app.include_router(platform.console)
    return app


def _method(method: str) -> None:
    if method not in {"ach", "instant", "wire", "gift_card", "crypto"}:
        raise HTTPException(status_code=400, detail="Choose a payment method.")


def elevenlabs_signed(header: str, body: bytes, secret: str) -> bool:
    """ElevenLabs sends `t=<unix>,v0=<hex hmac-sha256 of "<unix>.<body>">`."""
    parts = dict(part.split("=", 1) for part in header.split(",") if "=" in part)
    stamp = parts.get("t", "")
    given = parts.get("v0", "")
    if not stamp.isdigit() or not given:
        return False
    if abs(time.time() - int(stamp)) > ELEVENLABS_MAX_AGE:
        return False
    expected = hmac.new(secret.encode(), f"{stamp}.".encode() + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, given)


app = create_app()
