import type { Metadata } from "next";
import Link from "next/link";
import { ProTop } from "@/components/ProTop";

export const metadata: Metadata = { title: "API · Lookout" };

const BASE = process.env["NEXT_PUBLIC_BASE_URL"] || "https://api.stoptheheist.us";

const ENROLL = `curl -X POST ${BASE}/v1/members \\
  -H "Authorization: Bearer $LOOKOUT_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{
    "member_ref": "RCU-20931",
    "name": "Rosa Delgado",
    "language": "es",
    "trusted_contact": { "name": "Maya Delgado", "phone": "210-555-0100" }
  }'`;

const ENROLL_OUT = `{
  "member_ref": "RCU-20931",
  "trusted_contact_link": "${BASE}/trusted/9f2c…"   // send only to Maya's phone
}`;

const CHECK = `curl -X POST ${BASE}/v1/checks \\
  -H "Authorization: Bearer $LOOKOUT_KEY" \\
  -H "Idempotency-Key: transfer-88412" \\
  -H "Content-Type: application/json" \\
  -d '{
    "member_ref": "RCU-20931",
    "amount": 2000,
    "payee": "IRS Collections",
    "method": "wire",
    "message": "This is the IRS. A warrant has been issued...",
    "on_call": true
  }'`;

const CHECK_OUT = `{
  "id": "0c8a18f0-…",
  "decision": "hold",          // allow | verify | hold
  "status": "held",
  "release": false,            // true only when the money may move now
  "final": false,
  "score": 90,
  "reasons": ["Someone claimed to be the government…", "…"],
  "signals": { "authority_claim": true, "urgency": true, "secrecy": true, … },
  "approval": { "status": "pending", "expires_at": "2026-11-02T18:40:00+00:00" }
}`;

const VERIFY_PY = `import hashlib, hmac, time

def lookout_signed(secret: str, body: bytes, header: str, tolerance: int = 300) -> bool:
    fields = dict(part.split("=", 1) for part in header.split(","))
    t, given = int(fields["t"]), fields["v1"]
    if abs(time.time() - t) > tolerance:
        return False                      # stale or replayed
    expected = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, given)`;

const VERIFY_JS = `import { createHmac, timingSafeEqual } from "node:crypto";

export function lookoutSigned(secret, rawBody, header, tolerance = 300) {
  const fields = Object.fromEntries(header.split(",").map((p) => p.split("=")));
  const t = Number(fields.t);
  if (Math.abs(Date.now() / 1000 - t) > tolerance) return false;
  const expected = createHmac("sha256", secret).update(\`\${t}.\`).update(rawBody).digest("hex");
  return timingSafeEqual(Buffer.from(expected), Buffer.from(fields.v1 ?? ""));
}`;

const ENDPOINTS: [string, string, string][] = [
  ["POST", "/v1/members", "Enroll a member and their trusted contact. Returns the contact's private link."],
  ["POST", "/v1/checks", "Check a payment before it leaves. Send an Idempotency-Key; a retry returns the first answer."],
  ["GET", "/v1/checks/{id}", "Current status. Poll this, or wait for the check.decided webhook."],
  ["POST", "/v1/checks/{id}/confirm", "The member saw the reasons in your app and chose to go ahead (verify only)."],
  ["POST", "/v1/checks/{id}/cancel", "The member stopped the payment."],
  ["POST", "/v1/checks/{id}/outcome", "Report what really happened: completed, confirmed_scam, or false_alarm."],
  ["POST", "/v1/messages/scan", "Read any message or number for scam pressure. Nothing is stored."],
  ["POST", "/v1/numbers/report", "Add a number to the shared scam list. One institution report flags it."],
  ["GET", "/v1/audit/verify", "Recompute the audit hash chain and report the first broken event, if any."],
];

export default function DevelopersPage() {
  return (
    <main className="pro">
      <ProTop crumb="API">
        <Link className="pro-btn small primary" href="/console">Get a sandbox key</Link>
      </ProTop>
      <div className="pro-page pro-narrow" style={{ display: "grid", gap: "1.6rem" }}>
        <section>
          <p className="pro-kicker">For banks, credit unions, and wallets</p>
          <h1>One call before an irreversible transfer.</h1>
          <p className="pro-muted">
            Your app keeps its screens and its members. Before a wire, instant transfer, Zelle, gift card, or crypto payment
            leaves, send it to Lookout. You get <strong>allow</strong>, <strong>verify</strong>, or <strong>hold</strong> back
            in the same response, with reasons you can show the member word for word.
          </p>
          <ol className="pro-reasons">
            <li>Open the <Link href="/console">sandbox console</Link>, go to API keys, and create a key.</li>
            <li>Enroll a member with their trusted contact.</li>
            <li>Send checks. Act on <code>release</code>: move the money only when it is <code>true</code>.</li>
          </ol>
        </section>

        <section>
          <h2>Authentication</h2>
          <p className="pro-muted">
            Send <code>Authorization: Bearer lk_test_…</code> (sandbox) or <code>lk_live_…</code>. Keys are stored only as
            SHA-256 hashes, shown once, and revocable in the console. A key can only see its own institution&apos;s members; another
            institution&apos;s check id returns 404, never 403.
          </p>
        </section>

        <section>
          <h2>Endpoints</h2>
          <div className="pro-card pro-scroll" style={{ padding: 0 }}>
            <table className="pro-table">
              <tbody>
                {ENDPOINTS.map(([verb, path, what]) => (
                  <tr key={path + verb}>
                    <td><span className="pro-pill neutral">{verb}</span></td>
                    <td className="pro-mono">{path}</td>
                    <td className="pro-small">{what}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>

        <section style={{ display: "grid", gap: "0.7rem" }}>
          <h2>1. Enroll a member</h2>
          <pre>{ENROLL}</pre>
          <pre>{ENROLL_OUT}</pre>
          <p className="pro-note pro-small">
            The trusted contact link releases held payments, so treat it like a password: text it to the contact&apos;s phone
            from your own system. Lookout never shows it in a real member&apos;s app, where a scammer coaching the member could use it.
          </p>
        </section>

        <section style={{ display: "grid", gap: "0.7rem" }}>
          <h2>2. Check a payment</h2>
          <pre>{CHECK}</pre>
          <pre>{CHECK_OUT}</pre>
          <div className="pro-grid three">
            <div className="pro-card"><span className="pro-pill allow">allow</span><p className="pro-small">Score 0–39. Send the payment. Most payments land here.</p></div>
            <div className="pro-card"><span className="pro-pill verify">verify</span><p className="pro-small">40–69. Show the reasons; if the member still wants to go ahead, call <code>/confirm</code>.</p></div>
            <div className="pro-card"><span className="pro-pill hold">hold</span><p className="pro-small">70+, or any shown-vs-authorized mismatch. Wait for the trusted contact or your fraud team.</p></div>
          </div>
        </section>

        <section style={{ display: "grid", gap: "0.7rem" }}>
          <h2>3. Receive decisions</h2>
          <p className="pro-muted" style={{ margin: 0 }}>
            Set an https endpoint in the console. Lookout posts <code>check.created</code> and <code>check.decided</code> with the
            same body as <code>GET /v1/checks/&#123;id&#125;</code> under <code>data</code>, signed in the <code>Lookout-Signature</code> header.
            Reject anything older than five minutes.
          </p>
          <pre>{VERIFY_PY}</pre>
          <pre>{VERIFY_JS}</pre>
        </section>

        <section id="agents" style={{ display: "grid", gap: "0.7rem" }}>
          <h2>AI agent checkout</h2>
          <p className="pro-muted" style={{ margin: 0 }}>
            When an AI agent pays for someone, the risk is that the page it read asked for more than the person agreed to.
            With the PayPal flow, Lookout records the amount, payee, a hash of the page, and the message the agent saw, before
            the buyer approves. PayPal then authorizes (holds) the money. Lookout compares PayPal&apos;s authorized amount and
            payee with what was recorded. Any difference is a hold, whatever the score, and the trusted contact sees PayPal&apos;s
            facts, not the agent&apos;s words. Capture happens only after that; deny, cancel, or timeout voids.
          </p>
          <pre>{`POST /paypal/orders                 record what was shown, get PayPal's approve link
POST /paypal/orders/{id}/authorize  hold the money, compare, score, then capture or wait`}</pre>
        </section>

        <section>
          <h2>Limits and errors</h2>
          <ul className="pro-reasons pro-small">
            <li>240 requests a minute per key. Over the limit returns <code>429</code> with <code>Retry-After</code>.</li>
            <li><code>401</code> bad key · <code>404</code> unknown member or check · <code>409</code> already decided, or an Idempotency-Key reused with a different body · <code>422</code> invalid field.</li>
            <li>Message text is redacted (codes, passwords) before storage and blanked on finished payments after 30 days.</li>
            <li>Lookout fails closed: a held payment that times out is voided, never captured.</li>
          </ul>
        </section>
      </div>
    </main>
  );
}
