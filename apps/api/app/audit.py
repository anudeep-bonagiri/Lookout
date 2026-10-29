"""Tamper-evident audit trail.

Every row stores sha256(prev_hash + canonical row). Changing any field of any
past row, deleting a row, or reordering rows makes verify() report the first
broken sequence number."""

import asyncio
import hashlib
import json

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import AuditEvent, as_utc, loads, utcnow

GENESIS = "0" * 64
# Reading the last hash and writing the next row must not interleave, or two
# events chain to the same parent and the log reads as tampered. One API
# process serves this; across processes this becomes a database lock.
_append_lock = asyncio.Lock()


def _digest(prev_hash: str, at: str, institution_id: str, actor: str, action: str, subject: str, data: str) -> str:
    canonical = json.dumps(
        [prev_hash, at, institution_id, actor, action, subject, data],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


async def append(
    session: AsyncSession,
    action: str,
    *,
    institution_id: str = "",
    actor: str = "",
    subject: str = "",
    data: dict | None = None,
) -> AuditEvent:
    async with _append_lock:
        return await _append(session, action, institution_id, actor, subject, data)


async def _append(
    session: AsyncSession, action: str, institution_id: str, actor: str, subject: str, data: dict | None
) -> AuditEvent:
    last = (await session.execute(select(AuditEvent).order_by(AuditEvent.seq.desc()).limit(1))).scalar_one_or_none()
    prev_hash = last.hash if last else GENESIS
    at = utcnow().replace(microsecond=0)
    body = json.dumps(data or {}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    row = AuditEvent(
        at=at,
        institution_id=institution_id,
        actor=actor,
        action=action,
        subject=subject,
        data=body,
        prev_hash=prev_hash,
        hash=_digest(prev_hash, at.isoformat(), institution_id, actor, action, subject, body),
    )
    session.add(row)
    await session.commit()
    return row


async def verify(session: AsyncSession) -> dict:
    rows = (await session.execute(select(AuditEvent).order_by(AuditEvent.seq))).scalars().all()
    prev_hash = GENESIS
    for row in rows:
        at = as_utc(row.at).replace(microsecond=0).isoformat()
        expected = _digest(prev_hash, at, row.institution_id, row.actor, row.action, row.subject, row.data)
        if row.prev_hash != prev_hash or row.hash != expected:
            return {"ok": False, "events": len(rows), "broken_at": row.seq, "head": prev_hash}
        prev_hash = row.hash
    return {"ok": True, "events": len(rows), "broken_at": None, "head": prev_hash}


async def recent(session: AsyncSession, institution_id: str, limit: int = 100) -> list[dict]:
    query = (
        select(AuditEvent)
        .where(AuditEvent.institution_id == institution_id)
        .order_by(AuditEvent.seq.desc())
        .limit(limit)
    )
    rows = (await session.execute(query)).scalars().all()
    return [
        {
            "seq": row.seq,
            "at": as_utc(row.at).isoformat(),
            "actor": row.actor,
            "action": row.action,
            "subject": row.subject,
            "data": loads(row.data, {}),
            "hash": row.hash,
        }
        for row in rows
    ]
