import Link from "next/link";
import { ProTop } from "@/components/ProTop";

const CASES = [
  {
    who: "Member",
    title: "Rosa is told to wire $2,000 to \"the IRS\"",
    body: "Her credit union's app runs the check before the money leaves. She sees, in plain words, why this looks like a scam, and the payment waits.",
    href: "/wallet",
    go: "Open Rosa's wallet",
  },
  {
    who: "Trusted contact",
    title: "Maya gets the facts, not the scammer's story",
    body: "Her mother's held payment reaches her phone with the amount and payee from the bank's own records. She approves or stops it.",
    href: "/trusted/maya-demo",
    go: "Open Maya's phone",
  },
  {
    who: "Fraud team",
    title: "Analysts see every held payment and why",
    body: "A queue of verify and hold decisions with the signals behind each one, release and block buttons, the shared scam-number list, and a tamper-evident audit log.",
    href: "/console",
    go: "Open the fraud console",
  },
  {
    who: "Anyone",
    title: "Got a text, an email, or a number to call back?",
    body: "Paste it before you act. Lookout reads it for scam pressure and checks any phone number against numbers other people and credit unions reported. Nothing is saved.",
    href: "/check",
    go: "Check a message",
  },
  {
    who: "AI agent checkout",
    title: "The agent saw $49. The page asked for $5,000.",
    body: "Lookout records what the agent was shown before it pays and compares it with what the processor authorized. A mismatch is held for a person, whatever the score.",
    href: "/developers#agents",
    go: "How the agent check works",
  },
  {
    who: "Developers",
    title: "One API call before an irreversible transfer",
    body: "Enroll a member, send a check, get allow, verify, or hold back in one response. Decisions arrive later as signed webhooks.",
    href: "/developers",
    go: "Read the API",
  },
];

const SECURITY = [
  "API keys stored only as SHA-256 hashes, shown once, revocable",
  "Each member route works only with that member's signed session",
  "Staff sessions in HttpOnly, SameSite=Strict cookies plus a CSRF header",
  "Every decision written to a hash-chained audit log that reports the first edited row",
  "Webhooks signed with HMAC-SHA256 and sent only to public https addresses",
  "Per-client rate limits; idempotency keys so a retry never makes a second check",
  "Codes and passwords redacted before any model or person reads a message",
  "Message text deleted from finished payments after 30 days",
];

export function Landing() {
  return (
    <main className="pro">
      <ProTop>
        <Link className="pro-btn small" href="/evaluation">Results</Link>
        <Link className="pro-btn small" href="/developers">API</Link>
        <Link className="pro-btn small primary" href="/console">Fraud console</Link>
      </ProTop>
      <div className="pro-page">
        <section className="pro-hero">
          <p className="pro-kicker">Scam-pressure check for payments</p>
          <h1>Stops the payment a scammer talked someone into.</h1>
          <p className="lead">
            Fraud tools are built to catch stolen cards and takeovers. In a scam, the real owner sends the money on their
            own phone, because someone is pressuring them. Lookout runs one check before money leaves, explains the risk in
            plain words, and gives a person they trust the final say.
          </p>
          <div className="pro-actions">
            <Link className="pro-btn primary" href="/wallet">Try the member app</Link>
            <Link className="pro-btn" href="/check">Check a message</Link>
            <Link className="pro-btn" href="/console">Open the fraud console</Link>
          </div>
          <p className="pro-muted pro-small">Sandbox. No real money moves. The credit union, Rosa, and Maya are demo accounts.</p>
        </section>

        <section className="pro-section" aria-labelledby="cases">
          <h2 id="cases">Who uses it</h2>
          <div className="pro-grid three">
            {CASES.map((item) => (
              <Link key={item.title} href={item.href} className="pro-card pro-case">
                <span className="who">{item.who}</span>
                <h3>{item.title}</h3>
                <p>{item.body}</p>
                <span className="go">{item.go} &rarr;</span>
              </Link>
            ))}
          </div>
        </section>

        <section className="pro-section" aria-labelledby="how">
          <h2 id="how">How a payment is decided</h2>
          <ol className="pro-steps" style={{ padding: 0, margin: 0 }}>
            <li className="pro-card">
              <h3>The bank calls Lookout</h3>
              <p className="pro-muted pro-small">Amount, payee, method, and any message or call the member was acting on.</p>
            </li>
            <li className="pro-card">
              <h3>AI labels, code scores</h3>
              <p className="pro-muted pro-small">Gemini (or offline rules) tags pressure signals. A fixed, weighted score decides. The model never has the last word.</p>
            </li>
            <li className="pro-card">
              <h3>Allow, verify, or hold</h3>
              <p className="pro-muted pro-small">Most payments pass untouched. Verify asks the member to confirm. Hold waits for a trusted contact or the fraud team.</p>
            </li>
            <li className="pro-card">
              <h3>The network learns</h3>
              <p className="pro-muted pro-small">A confirmed scam flags the payee&apos;s number for every institution on the list.</p>
            </li>
          </ol>
        </section>

        <section className="pro-section" aria-labelledby="security">
          <h2 id="security">Built to be trusted with money</h2>
          <div className="pro-card">
            <ul className="pro-reasons">
              {SECURITY.map((line) => (
                <li key={line}>{line}</li>
              ))}
            </ul>
          </div>
        </section>

        <p className="pro-muted pro-small pro-section">
          Open source under the MIT license:{" "}
          <a href="https://github.com/anudeep-bonagiri/Lookout">github.com/anudeep-bonagiri/Lookout</a>. Started at
          RowdyHacks XII (October 2026).
        </p>
      </div>
    </main>
  );
}
