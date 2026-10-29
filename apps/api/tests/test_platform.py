import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select, update

import app.security as security
from app.config import get_settings
from app.db import AuditEvent, Institution, PaymentAttempt, init_db, session_factory
from app.main import create_app
from app.service import DEMO_INSTITUTION_ID, ROSA_ID, seed

IRS = (
    "This is the IRS. A warrant has been issued for your arrest. "
    "You must pay $2,000 by instant transfer. Stay on the line. Do not tell anyone."
)
CONSOLE = {"x-lookout-console": "1"}


@pytest.fixture
async def client(tmp_path):
    get_settings.cache_clear()
    app = create_app(f"sqlite+aiosqlite:///{tmp_path / 'p.db'}")
    await init_db()
    async with session_factory()() as session:
        await seed(session)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


async def _staff(client: AsyncClient) -> None:
    response = await client.post("/console/login", json={"demo": True})
    assert response.status_code == 200, response.text
    client.headers["x-lookout-staff"] = security.staff_token(DEMO_INSTITUTION_ID)


async def _key(client: AsyncClient) -> dict:
    await _staff(client)
    response = await client.post("/console/keys", json={"name": "core banking"}, headers=CONSOLE)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["key"].startswith("lk_test_")
    return {"authorization": f"Bearer {body['key']}"}


async def _enroll(client: AsyncClient, auth: dict, ref: str = "M-1") -> dict:
    response = await client.post(
        "/v1/members",
        json={"member_ref": ref, "name": "Ana", "trusted_contact": {"name": "Luis", "phone": "210-555-0101"}},
        headers=auth,
    )
    assert response.status_code == 200, response.text
    return response.json()


# ---------- Member sessions ----------


@pytest.mark.asyncio
async def test_member_routes_need_the_members_own_token(client: AsyncClient, monkeypatch):
    monkeypatch.setenv("LOOKOUT_SESSION_SECRET", "s" * 32)
    get_settings.cache_clear()
    check = {"user_id": ROSA_ID, "amount": 40, "recipient": "H-E-B", "method": "ach", "prompt_text": ""}

    anonymous = await client.post("/check", json=check)
    assert anonymous.status_code == 403

    stranger = await client.post("/check", json=check, headers={"x-lookout-member": security.member_token("someone-else")})
    assert stranger.status_code == 403

    rosa = (await client.get("/demo/rosa")).json()
    ok = await client.post("/check", json=check, headers={"x-lookout-member": rosa["session_token"]})
    assert ok.status_code == 200, ok.text
    get_settings.cache_clear()


def test_tokens_expire_and_cannot_be_forged():
    token = security.issue("m", "user-1", ttl=60)
    assert security.verify(token, "m") == "user-1"
    assert security.verify(token, "s") is None
    kind, subject, expires, sig = token.split(".")
    assert security.verify(f"{kind}.user-2.{expires}.{sig}", "m") is None
    assert security.verify(security.issue("m", "user-1", ttl=-1), "m") is None


# ---------- Institution API ----------


@pytest.mark.asyncio
async def test_v1_needs_a_valid_key(client: AsyncClient):
    assert (await client.post("/v1/checks", json={})).status_code == 401
    bad = await client.post("/v1/checks", json={}, headers={"authorization": "Bearer lk_test_nope"})
    assert bad.status_code == 401


@pytest.mark.asyncio
async def test_v1_check_holds_a_scam_and_replays_on_retry(client: AsyncClient):
    auth = await _key(client)
    enrolled = await _enroll(client, auth)
    assert "/trusted/" in enrolled["trusted_contact_link"]
    body = {"member_ref": "M-1", "amount": 2000, "payee": "IRS Collections", "method": "instant", "message": IRS, "on_call": True}
    first = await client.post("/v1/checks", json=body, headers={**auth, "idempotency-key": "abc-1"})
    assert first.status_code == 200, first.text
    check = first.json()
    assert check["decision"] == "hold"
    assert check["release"] is False
    assert check["approval"]["status"] == "pending"

    retry = await client.post("/v1/checks", json=body, headers={**auth, "idempotency-key": "abc-1"})
    assert retry.json()["id"] == check["id"]
    changed = await client.post("/v1/checks", json={**body, "amount": 2001}, headers={**auth, "idempotency-key": "abc-1"})
    assert changed.status_code == 409

    async with session_factory()() as session:
        count = len((await session.execute(select(PaymentAttempt).where(PaymentAttempt.recipient == "IRS Collections", PaymentAttempt.user_id != ROSA_ID))).scalars().all())
    assert count == 1


@pytest.mark.asyncio
async def test_one_institution_cannot_see_anothers_checks(client: AsyncClient):
    auth = await _key(client)
    await _enroll(client, auth)
    check = (await client.post("/v1/checks", json={"member_ref": "M-1", "amount": 30, "payee": "Cafe", "method": "card"}, headers=auth)).json()

    async with session_factory()() as session:
        session.add(Institution(id="other-inst", name="Other CU", sandbox=0))
        await session.commit()
    client.headers["x-lookout-staff"] = security.staff_token("other-inst")
    other = await client.post("/console/keys", json={"name": "theirs"}, headers=CONSOLE)
    other_auth = {"authorization": f"Bearer {other.json()['key']}"}
    assert other.json()["key"].startswith("lk_live_")

    assert (await client.get(f"/v1/checks/{check['id']}", headers=other_auth)).status_code == 404
    assert (await client.post("/v1/checks", json={"member_ref": "M-1", "amount": 5, "payee": "x", "method": "card"}, headers=other_auth)).status_code == 404
    assert (await client.get(f"/console/cases/{check['id']}")).status_code == 404


async def _live_key(client: AsyncClient, inst_id: str = "real-cu") -> dict:
    async with session_factory()() as session:
        if await session.get(Institution, inst_id) is None:
            session.add(Institution(id=inst_id, name="Real CU", sandbox=0))
            await session.commit()
    response = await client.post("/console/keys", json={"name": "core"}, headers={**CONSOLE, "x-lookout-staff": security.staff_token(inst_id)})
    return {"authorization": f"Bearer {response.json()['key']}"}


@pytest.mark.asyncio
async def test_a_real_institutions_confirmed_scam_flags_the_number_for_everyone(client: AsyncClient):
    auth = await _live_key(client)
    await _enroll(client, auth)
    check = (await client.post("/v1/checks", json={"member_ref": "M-1", "amount": 300, "payee": "(415) 555-0199", "method": "zelle"}, headers=auth)).json()
    assert (await client.get("/numbers/4155550199")).json()["flagged"] is False
    outcome = await client.post(f"/v1/checks/{check['id']}/outcome", json={"outcome": "confirmed_scam"}, headers=auth)
    assert outcome.status_code == 200
    assert (await client.get("/numbers/4155550199")).json()["flagged"] is True


@pytest.mark.asyncio
async def test_the_open_sandbox_cannot_flag_numbers_on_its_own(client: AsyncClient):
    auth = await _key(client)
    await _enroll(client, auth)
    check = (await client.post("/v1/checks", json={"member_ref": "M-1", "amount": 300, "payee": "Cafe", "method": "zelle"}, headers=auth)).json()
    await client.post(f"/v1/checks/{check['id']}/outcome", json={"outcome": "confirmed_scam", "payee_phone": "800-275-2273"}, headers=auth)
    assert (await client.get("/numbers/8002752273")).json()["flagged"] is False
    await client.post("/v1/numbers/report", json={"number": "800-275-2273"}, headers=auth)
    assert (await client.get("/numbers/8002752273")).json()["flagged"] is False


@pytest.mark.asyncio
async def test_self_signups_are_not_in_the_sandbox_and_never_get_the_contact_link(client: AsyncClient, monkeypatch):
    monkeypatch.setenv("LOOKOUT_SESSION_SECRET", "s" * 32)
    get_settings.cache_clear()
    me = (await client.post("/setup", json={"user_name": "Ana", "user_phone": "210-555-0111", "contact_name": "Luis", "contact_phone": "210-555-0112"})).json()
    assert me["token"] is None and me["crew_path"] is None
    held = await client.post(
        "/check",
        json={"user_id": me["user_id"], "amount": 2000, "recipient": "IRS Collections", "method": "instant", "prompt_text": IRS},
        headers={"x-lookout-member": me["session_token"]},
    )
    assert held.json()["outcome"] == "hold"
    await _staff(client)
    queue = (await client.get("/console/queue?status=all")).json()["items"]
    assert all(item["id"] != held.json()["attempt_id"] for item in queue)
    assert (await client.get(f"/console/cases/{held.json()['attempt_id']}")).status_code == 404
    rosa = (await client.get("/demo/rosa")).json()
    assert rosa["token"] == "maya-demo"
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_a_members_watcher_only_reads_that_members_messages(client: AsyncClient):
    added = await client.post("/watchers", json={"user_id": ROSA_ID, "name": "Mine", "phrases": ["blue heron"], "signal": "secrecy", "sentence": "Rosa's own words."})
    assert added.status_code == 200, added.text
    scan = (await client.post("/scan", json={"text": "the blue heron says hello"})).json()
    assert "Rosa's own words." not in scan["reasons"]
    assert (await client.post("/watchers", json={"name": "x", "phrases": ["abc"], "signal": "secrecy"})).status_code == 422


@pytest.mark.asyncio
async def test_concurrent_audit_events_keep_the_chain_intact(client: AsyncClient):
    import asyncio

    import app.audit as audit

    async def one(i: int):
        async with session_factory()() as session:
            await audit.append(session, "test.event", actor=str(i))

    await asyncio.gather(*(one(i) for i in range(12)))
    async with session_factory()() as session:
        assert (await audit.verify(session))["ok"] is True


@pytest.mark.asyncio
async def test_concurrent_retries_with_one_idempotency_key_make_one_check(client: AsyncClient):
    import asyncio

    auth = await _key(client)
    await _enroll(client, auth)
    body = {"member_ref": "M-1", "amount": 75, "payee": "Plumber", "method": "ach"}
    responses = await asyncio.gather(*(client.post("/v1/checks", json=body, headers={**auth, "idempotency-key": "race-1"}) for _ in range(4)))
    assert all(r.status_code in (200, 409) for r in responses)
    async with session_factory()() as session:
        rows = (await session.execute(select(PaymentAttempt).where(PaymentAttempt.recipient == "Plumber"))).scalars().all()
    assert len(rows) == 1


@pytest.mark.asyncio
async def test_a_contact_deny_and_a_staff_release_cannot_both_win(client: AsyncClient):
    import asyncio

    rosa = (await client.get("/demo/rosa")).json()
    held = (await client.post("/check", json={"user_id": ROSA_ID, "amount": 2000, "recipient": "IRS Collections", "method": "instant", "prompt_text": IRS}, headers={"x-lookout-member": rosa["session_token"]})).json()
    await _staff(client)
    deny, release = await asyncio.gather(
        client.post(f"/approvals/{held['approval_id']}/decide", json={"token": "maya-demo", "decision": "denied"}),
        client.post(f"/console/cases/{held['attempt_id']}/action", json={"action": "release"}, headers=CONSOLE),
    )
    assert sorted([deny.status_code, release.status_code])[0] == 200
    assert 200 in (deny.status_code, release.status_code) and (deny.status_code != 200 or release.status_code != 200)


def test_webhooks_refuse_addresses_that_wrap_private_ones():
    import app.platform as platform

    for host in ("::127.0.0.1", "64:ff9b::a9fe:a9fe", "::ffff:10.0.0.1"):
        assert platform._public_address(f"https://[{host}]/hook") is None


@pytest.mark.asyncio
async def test_revoked_keys_stop_working(client: AsyncClient):
    auth = await _key(client)
    keys = (await client.get("/console/keys")).json()["items"]
    revoked = await client.delete(f"/console/keys/{keys[0]['id']}", headers=CONSOLE)
    assert revoked.status_code == 200
    assert (await client.post("/v1/messages/scan", json={"text": "hi"}, headers=auth)).status_code == 401


# ---------- Console ----------


@pytest.mark.asyncio
async def test_console_needs_a_session_and_the_csrf_header(client: AsyncClient):
    assert (await client.get("/console/queue")).status_code == 401
    await _staff(client)
    assert (await client.get("/console/queue")).status_code == 200
    assert (await client.post("/console/keys", json={})).status_code == 403


@pytest.mark.asyncio
async def test_real_institutions_need_their_passcode(client: AsyncClient):
    async with session_factory()() as session:
        session.add(Institution(id="real-cu", name="Real CU", sandbox=0, passcode_hash=security.hash_passcode("correct horse")))
        await session.commit()
    wrong = await client.post("/console/login", json={"institution_id": "real-cu", "passcode": "nope"})
    assert wrong.status_code == 401
    right = await client.post("/console/login", json={"institution_id": "real-cu", "passcode": "correct horse"})
    assert right.status_code == 200
    assert "httponly" in right.headers["set-cookie"].lower()
    assert "samesite=strict" in right.headers["set-cookie"].lower()


@pytest.mark.asyncio
async def test_staff_can_block_a_held_payment(client: AsyncClient):
    rosa = (await client.get("/demo/rosa")).json()
    held = (await client.post("/check", json={"user_id": ROSA_ID, "amount": 2000, "recipient": "IRS Collections", "method": "instant", "prompt_text": IRS}, headers={"x-lookout-member": rosa["session_token"]})).json()
    assert held["outcome"] == "hold"
    await _staff(client)
    queue = (await client.get("/console/queue")).json()["items"]
    assert any(item["id"] == held["attempt_id"] for item in queue)
    blocked = await client.post(f"/console/cases/{held['attempt_id']}/action", json={"action": "block", "note": "called member"}, headers=CONSOLE)
    assert blocked.status_code == 200, blocked.text
    assert blocked.json()["status"] == "denied"
    actions = [event["action"] for event in blocked.json()["trail"]]
    assert "check.created" in actions and "staff.block" in actions
    again = await client.post(f"/console/cases/{held['attempt_id']}/action", json={"action": "release"}, headers=CONSOLE)
    assert again.status_code == 409


@pytest.mark.asyncio
async def test_webhooks_refuse_private_addresses(client: AsyncClient):
    await _staff(client)
    for url in ("http://example.com/hook", "https://127.0.0.1/hook", "https://169.254.169.254/latest", "https://localhost/x"):
        response = await client.put("/console/webhook", json={"url": url}, headers=CONSOLE)
        assert response.status_code == 422, url


def test_webhook_signatures_verify_and_reject_tampering():
    body = b'{"type":"check.decided"}'
    header = security.webhook_signature("whsec_x", body)
    assert security.check_webhook_signature("whsec_x", body, header)
    assert not security.check_webhook_signature("whsec_x", body + b" ", header)
    assert not security.check_webhook_signature("whsec_y", body, header)
    old = security.webhook_signature("whsec_x", body, timestamp=1)
    assert not security.check_webhook_signature("whsec_x", body, old)


# ---------- Audit ----------


@pytest.mark.asyncio
async def test_audit_chain_detects_an_edited_row(client: AsyncClient):
    await _staff(client)
    rosa = (await client.get("/demo/rosa")).json()
    await client.post("/check", json={"user_id": ROSA_ID, "amount": 40, "recipient": "H-E-B", "method": "ach", "prompt_text": ""}, headers={"x-lookout-member": rosa["session_token"]})
    chain = (await client.get("/console/audit")).json()["chain"]
    assert chain["ok"] is True and chain["events"] >= 2

    async with session_factory()() as session:
        first = (await session.execute(select(AuditEvent).order_by(AuditEvent.seq).limit(1))).scalar_one()
        await session.execute(update(AuditEvent).where(AuditEvent.seq == first.seq).values(actor="someone else"))
        await session.commit()
    broken = (await client.get("/console/audit")).json()["chain"]
    assert broken["ok"] is False
    assert broken["broken_at"] == first.seq


# ---------- Shared number list ----------


@pytest.mark.asyncio
async def test_one_reporter_cannot_flag_a_number_alone(client: AsyncClient):
    number = "512-555-0123"
    for _ in range(5):
        await client.post("/numbers/report", json={"number": number, "source": "credit_union"}, headers={"x-forwarded-for": "1.1.1.1"})
    assert (await client.get("/numbers/5125550123")).json()["flagged"] is False
    await client.post("/numbers/report", json={"number": number}, headers={"x-forwarded-for": "2.2.2.2"})
    assert (await client.get("/numbers/5125550123")).json()["flagged"] is True


# ---------- Public scan ----------


@pytest.mark.asyncio
async def test_scan_flags_a_known_number_and_stores_nothing(client: AsyncClient):
    text = "Your Geek Squad plan renewed for $399.99. If you did not authorize this, call 800-555-0111 within 24 hours."
    result = await client.post("/scan", json={"text": text})
    assert result.status_code == 200
    body = result.json()
    assert body["outcome"] == "scam"
    assert body["stored"] is False
    assert any(item["flagged"] for item in body["numbers"])
    async with session_factory()() as session:
        rows = (await session.execute(select(PaymentAttempt).where(PaymentAttempt.prompt_text.contains("Geek Squad")))).scalars().all()
    assert rows == []


# ---------- Request limits ----------


@pytest.mark.asyncio
async def test_a_made_up_bearer_does_not_dodge_the_limit(client: AsyncClient, monkeypatch):
    monkeypatch.setenv("LOOKOUT_RATE_LIMIT", "on")
    get_settings.cache_clear()
    security.limiter.reset()
    codes = [
        (await client.post("/console/login", json={"institution_id": "x", "passcode": "y"}, headers={"x-forwarded-for": "7.7.7.7", "authorization": f"Bearer lk_{i}"})).status_code
        for i in range(10)
    ]
    assert 429 in codes
    security.limiter.reset()
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_too_many_scans_get_a_429(client: AsyncClient, monkeypatch):
    monkeypatch.setenv("LOOKOUT_RATE_LIMIT", "on")
    get_settings.cache_clear()
    security.limiter.reset()
    codes = [
        (await client.post("/scan", json={"text": "hello"}, headers={"x-forwarded-for": "9.9.9.9"})).status_code
        for _ in range(22)
    ]
    assert codes[:20] == [200] * 20
    assert codes[-1] == 429
    other = await client.post("/scan", json={"text": "hello"}, headers={"x-forwarded-for": "8.8.8.8"})
    assert other.status_code == 200
    security.limiter.reset()
    get_settings.cache_clear()
