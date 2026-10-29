# Lookout

Stops the payment a scammer talked someone into.

Fraud tools are built to catch stolen cards and account takeovers. In a scam, the real owner sends the money from their own phone because someone is pressuring them: an impostor from "the IRS", a fake fraud desk, a grandchild "in jail", a fake invoice with a number to call. Lookout runs one check before an irreversible payment leaves, explains the risk in plain words, and gives a person the member trusts (or the institution's fraud team) the final say.

Live demo: https://api.stoptheheist.us (sandbox, no real money moves)

## Who uses it

| Who | What they do | Where |
|---|---|---|
| Member | Sends a payment from their bank's app; a risky one waits and says why | `/wallet` |
| Trusted contact | Gets the bank's facts (amount, payee), not the scammer's story, and approves or stops | `/trusted/maya-demo` |
| Fraud team | Works a queue of held payments, blocks or releases, marks confirmed scams, checks the audit chain, manages API keys and webhooks | `/console` |
| Anyone | Pastes a text, email, or number before acting on it; nothing is stored | `/check` |
| AI agent checkout | The agent's payment is compared with what PayPal authorized; any mismatch is held | `/developers#agents` |
| Developers | One API call before a transfer, signed webhooks back | `/developers` |

## How a payment is decided

1. The institution sends the amount, payee, method, and the message or call the member was acting on.
2. Gemini labels five pressure signals (authority, threat or prize, urgency, secrecy, sensitive request). If Gemini is slow (8s) or down, offline rules label instead. Watcher "desks" in `apps/api/app/desks` add patterns such as fake-invoice callbacks.
3. A fixed function scores 13 weighted signals (`apps/api/app/reasons.py`). The model only labels; code decides. 0-39 allow, 40-69 verify, 70+ hold. A mismatch between what was shown and what was authorized is always a hold.
4. A hold goes to the trusted contact and the fraud console. Deny, cancel, or timeout voids. A confirmed scam flags the payee's number for every institution.

## Security

- **Institution API keys** are stored only as SHA-256 hashes, shown once, revocable. Every query is scoped to the key's institution; another institution's check id returns 404.
- **Member sessions.** Every member route requires an HMAC-signed token for that exact member, so knowing a user id is not enough.
- **Trusted-contact links** release held money, and a scammer coaching the member can ask them to read one out, so no member's app ever receives one. The only exception is Rosa, the seeded demo persona, so one person can try both roles.
- **Tenant isolation for self-signups.** People who sign themselves up live in an institution with no console sign-in, so the shared sandbox console can never see or release their payments.
- **Member watchers** (custom phrase lists) only read that member's own messages; nobody can put words in front of anyone else.
- **One decision per payment at a time.** A contact's deny, a member's cancel, and a staff release are serialized, so the same money is never both captured and voided.
- **Staff sessions** are HttpOnly, Secure, SameSite=Strict cookies. Writes also need an `x-lookout-console` header (CSRF). Real institutions sign in with a scrypt-hashed passcode.
- **Tamper-evident audit log.** Each event's SHA-256 covers the previous event, and `/v1/audit/verify` reports the first edited row.
- **Signed webhooks** (`Lookout-Signature: t=…,v1=HMAC-SHA256`) go only to https URLs that resolve to public addresses, and the connection is pinned to the address that was checked (SSRF and DNS-rebinding guard).
- **Idempotency keys** on `/v1/checks`. A retry returns the first answer; the same key with a different body returns 409.
- **Rate limits** per client address (never by anything the caller chooses), with `429` and `Retry-After`.
- **Shared number list.** A crowd report counts once per reporter and needs two different reporters. The public, and the open sandbox, cannot report as a credit union.
- **Privacy.** Codes and passwords are redacted before any model or person reads a message. Message text is blanked on finished payments after 30 days. The public message check stores nothing.
- **Headers.** CSP, HSTS, frame-ancestors none, no-referrer, and a permissions policy.
- **Fail closed.** A held payment that times out is voided, never captured.

Tests for each of these are in `apps/api/tests/test_platform.py`. An independent adversarial review found two critical issues (the shared sandbox console could reach self-signup members, and those members received their own contact link) plus rate-limit, watcher, and number-list abuse; all are fixed and each has a regression test.

## Evaluation

`apps/api/eval/` measures the labelers on held-out test splits of public datasets (Mendeley SMS Phishing, CC BY 4.0; BothBosu scam-dialogue, Apache-2.0) and runs the full score on a written scenario set. Method, numbers, and limits are in [`apps/api/eval/REPORT.md`](apps/api/eval/REPORT.md); the live site renders them at `/evaluation`.

## Code

- `apps/api` is FastAPI. `app/service.py` is the decision flow, `app/platform.py` the institution API and console, `app/security.py` keys, tokens, signatures, and limits, `app/audit.py` the hash chain, `app/checkout.py` and `app/paypal.py` the PayPal hold.
- `apps/web` is Next.js: the member wallet, trusted contact, console, message check, API reference, and results.
- `apps/web/app/api/[...path]` is a same-origin proxy that adds the server-to-server key.

## Run it locally

```bash
cd apps/api && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --port 8077
cd ../web && npm install && API_URL=http://127.0.0.1:8077 npm run dev
```

No keys are needed: without `GEMINI_API_KEY` the offline rules label everything. `cp .env.example .env` lists every setting. Tests run offline with `cd apps/api && .venv/bin/pytest -q`.

## Deploy

`docker compose up -d --build` runs the API, the web app, and Caddy with automatic HTTPS. See [DEPLOY.md](DEPLOY.md).

## History

Started at RowdyHacks XII (October 3-4, 2026) as a scam-payment pause with a trusted contact. Extended for the PayPal AI Hackathon (PayPal sandbox hold and the shown-vs-authorized check) and for DataNova 2026 (institution API, fraud console, security hardening, public message check, and the evaluation).

MIT license.
