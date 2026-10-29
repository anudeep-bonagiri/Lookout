import json
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import DateTime, Float, Integer, String, Text, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.config import API_ROOT

engine = None
SessionLocal: async_sessionmaker[AsyncSession] | None = None


class Base(DeclarativeBase):
    pass


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    phone: Mapped[str] = mapped_column(String(40), default="")
    language: Mapped[str] = mapped_column(String(8), default="en")
    trusted_contact_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    home_id: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # The bank or credit union this member belongs to, and that institution's
    # own id for them. Every institution route is scoped by institution_id.
    institution_id: Mapped[str] = mapped_column(String(36), default="", index=True)
    member_ref: Mapped[str] = mapped_column(String(80), default="", index=True)


class Contact(Base):
    __tablename__ = "contacts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    phone: Mapped[str] = mapped_column(String(40), default="")
    token: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PaymentAttempt(Base):
    __tablename__ = "payment_attempts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True, default=utcnow)
    user_id: Mapped[str] = mapped_column(String(36), index=True)
    amount: Mapped[float] = mapped_column(Float)
    recipient: Mapped[str] = mapped_column(String(80))
    method: Mapped[str] = mapped_column(String(20))
    prompt_text: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="pending")
    outcome: Mapped[str] = mapped_column(String(20), default="allow")
    stage: Mapped[int] = mapped_column(Integer, default=0)
    score: Mapped[int] = mapped_column(Integer, default=0)


class RiskCheck(Base):
    __tablename__ = "risk_checks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True, default=utcnow)
    attempt_id: Mapped[str] = mapped_column(String(36), index=True)
    score: Mapped[int] = mapped_column(Integer)
    outcome: Mapped[str] = mapped_column(String(20))
    signals: Mapped[str] = mapped_column(Text, default="{}")
    reasons: Mapped[str] = mapped_column(Text, default="[]")
    stage: Mapped[int] = mapped_column(Integer, default=0)


class ApprovalRequest(Base):
    __tablename__ = "approval_requests"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    attempt_id: Mapped[str] = mapped_column(String(36), index=True)
    contact_id: Mapped[str] = mapped_column(String(36), index=True)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ReasonBelief(Base):
    __tablename__ = "reason_beliefs"

    reason_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    successes: Mapped[int] = mapped_column(Integer, default=0)
    disputes: Mapped[int] = mapped_column(Integer, default=0)


class ReasonObservation(Base):
    __tablename__ = "reason_observations"

    attempt_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    reason_id: Mapped[str] = mapped_column(String(40))
    target: Mapped[int] = mapped_column(Integer)


class Watcher(Base):
    __tablename__ = "watchers"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    name_en: Mapped[str] = mapped_column(String(80))
    name_es: Mapped[str] = mapped_column(String(80))
    signal: Mapped[str] = mapped_column(String(40))
    phrases: Mapped[str] = mapped_column(Text, default="[]")
    sentence_en: Mapped[str] = mapped_column(Text, default="")
    sentence_es: Mapped[str] = mapped_column(Text, default="")
    builtin: Mapped[int] = mapped_column(Integer, default=0)
    # The member who added it. A member's watcher only reads that member's
    # messages, so nobody can put words in front of anyone else.
    owner: Mapped[str] = mapped_column(String(36), default="", index=True)


class VitalsSample(Base):
    __tablename__ = "vitals_samples"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True, default=utcnow)
    user_id: Mapped[str] = mapped_column(String(36), index=True)
    pulse: Mapped[float] = mapped_column(Float)
    breathing: Mapped[float] = mapped_column(Float)


class CallTranscript(Base):
    """What the ElevenLabs agent heard on a call, written down and scored."""

    __tablename__ = "call_transcripts"

    conversation_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    caller: Mapped[str] = mapped_column(String(40), default="")
    text: Mapped[str] = mapped_column(Text, default="")
    score: Mapped[int] = mapped_column(Integer, default=0)
    outcome: Mapped[str] = mapped_column(String(20), default="clear")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PayPalOrder(Base):
    """One PayPal AUTHORIZE order and what Lookout knew before it was approved.

    The order is created first, the buyer approves it on PayPal's page, then
    Lookout authorizes it (money held), scores the attempt against what was
    shown before the payment, and captures or voids. The attestation columns
    (expected_amount, page_hash, source_url) are the context the agent or the
    person saw; drift between them and the authorization forces a hold."""

    __tablename__ = "paypal_orders"

    order_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(36), index=True)
    attempt_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    recipient: Mapped[str] = mapped_column(String(80), default="")
    payee_email: Mapped[str] = mapped_column(String(120), default="")
    prompt_text: Mapped[str] = mapped_column(Text, default="")
    expected_amount: Mapped[float] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    page_hash: Mapped[str] = mapped_column(String(64), default="")
    source_url: Mapped[str] = mapped_column(String(500), default="")
    authorization_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    capture_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    authorized_amount: Mapped[float | None] = mapped_column(Float, nullable=True)
    authorized_payee: Mapped[str] = mapped_column(String(120), default="")
    vault_id: Mapped[str] = mapped_column(String(80), default="")
    drift: Mapped[str] = mapped_column(Text, default="[]")
    status: Mapped[str] = mapped_column(String(20), default="created")
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class FlaggedNumber(Base):
    """A phone number reported as a scam. Shared across every wallet, carrier,
    and credit union that reports into the same list."""

    __tablename__ = "flagged_numbers"

    number: Mapped[str] = mapped_column(String(32), primary_key=True)
    reports: Mapped[int] = mapped_column(Integer, default=1)
    source: Mapped[str] = mapped_column(String(32), default="community")
    reason_en: Mapped[str] = mapped_column(Text, default="")
    reason_es: Mapped[str] = mapped_column(Text, default="")
    first_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Institution(Base):
    """A bank, credit union, or wallet that sends Lookout its payments."""

    __tablename__ = "institutions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    sandbox: Mapped[int] = mapped_column(Integer, default=0)
    # Staff console passcode, stored as a salted scrypt hash.
    passcode_hash: Mapped[str] = mapped_column(String(200), default="")
    webhook_url: Mapped[str] = mapped_column(String(500), default="")
    webhook_secret: Mapped[str] = mapped_column(String(80), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ApiKey(Base):
    """An institution's API key. Only the SHA-256 of the key is stored; the
    key itself is shown once, when it is created."""

    __tablename__ = "api_keys"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    institution_id: Mapped[str] = mapped_column(String(36), index=True)
    name: Mapped[str] = mapped_column(String(80), default="")
    prefix: Mapped[str] = mapped_column(String(24))
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AuditEvent(Base):
    """Append-only, hash-chained record of every decision. Each row's hash
    covers the previous row's hash, so editing or deleting any past row breaks
    every hash after it."""

    __tablename__ = "audit_events"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    institution_id: Mapped[str] = mapped_column(String(36), default="", index=True)
    actor: Mapped[str] = mapped_column(String(80), default="")
    action: Mapped[str] = mapped_column(String(40))
    subject: Mapped[str] = mapped_column(String(80), default="")
    data: Mapped[str] = mapped_column(Text, default="{}")
    prev_hash: Mapped[str] = mapped_column(String(64), default="")
    hash: Mapped[str] = mapped_column(String(64))


class IdempotentRequest(Base):
    """The first answer to a request carrying an Idempotency-Key, replayed for
    retries so a network retry can never create a second check."""

    __tablename__ = "idempotent_requests"

    key: Mapped[str] = mapped_column(String(120), primary_key=True)
    institution_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    body_hash: Mapped[str] = mapped_column(String(64))
    response: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class WebhookDelivery(Base):
    __tablename__ = "webhook_deliveries"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    institution_id: Mapped[str] = mapped_column(String(36), index=True)
    event: Mapped[str] = mapped_column(String(40))
    url: Mapped[str] = mapped_column(String(500))
    status_code: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class NumberReport(Base):
    """Who reported a number. A crowd report only counts once per reporter, and
    a number needs reports from two different reporters (or one institution)
    before it is treated as flagged, so one person cannot poison the list."""

    __tablename__ = "number_reports"

    number: Mapped[str] = mapped_column(String(32), primary_key=True)
    reporter: Mapped[str] = mapped_column(String(64), primary_key=True)
    source: Mapped[str] = mapped_column(String(32), default="community")
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


def configure(url: str) -> None:
    global engine, SessionLocal
    if url.startswith("sqlite") and ":memory:" not in url:
        path = url.split("///", 1)[-1]
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    if engine is not None:
        engine.sync_engine.dispose()
    engine = create_async_engine(url)
    SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def init_db() -> None:
    assert engine is not None
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_add_missing_columns)
        if engine.dialect.name == "postgresql":
            await _enable_tiger(conn)


def _add_missing_columns(conn) -> None:
    """create_all makes new tables but never alters old ones. Add any column a
    model gained since the database was first made, with its default."""
    from sqlalchemy import inspect

    inspector = inspect(conn)
    existing_tables = set(inspector.get_table_names())
    for table in Base.metadata.sorted_tables:
        if table.name not in existing_tables:
            continue
        present = {column["name"] for column in inspector.get_columns(table.name)}
        for column in table.columns:
            if column.name in present or column.primary_key:
                continue
            kind = column.type.compile(dialect=conn.dialect)
            default = column.default.arg if column.default is not None and not callable(column.default.arg) else None
            clause = ""
            if isinstance(default, str):
                clause = " DEFAULT '" + default.replace("'", "''") + "'"
            elif isinstance(default, (int, float)):
                clause = f" DEFAULT {default}"
            conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN {column.name} {kind}{clause}'))


async def _enable_tiger(conn) -> None:
    schema = (API_ROOT / "schema.sql").read_text(encoding="utf-8")
    statements = []
    for chunk in schema.split(";"):
        lines = [line for line in chunk.splitlines() if not line.strip().startswith("--")]
        statement = "\n".join(lines).strip()
        if statement:
            statements.append(statement)
    for statement in statements:
        try:
            await conn.execute(text(statement))
        except Exception:
            continue


def dumps(value: object) -> str:
    return json.dumps(value, ensure_ascii=False)


def loads(value: str, fallback: object) -> object:
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return fallback


def as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def session_factory() -> async_sessionmaker[AsyncSession]:
    if SessionLocal is None:
        raise RuntimeError("Database is not configured")
    return SessionLocal
