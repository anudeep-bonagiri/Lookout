"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { ProTop } from "@/components/ProTop";
import { console_ as api } from "@/lib/api";
import type { ApiKeyRow, AuditEntry, CaseView, Chain, CheckView, ConsoleStats, FlaggedRow, Institution } from "@/lib/types";

type Tab = "queue" | "history" | "overview" | "numbers" | "audit" | "keys" | "webhook";

const TABS: { id: Tab; label: string }[] = [
  { id: "queue", label: "Needs a decision" },
  { id: "history", label: "All checks" },
  { id: "overview", label: "Overview" },
  { id: "numbers", label: "Scam numbers" },
  { id: "audit", label: "Audit log" },
  { id: "keys", label: "API keys" },
  { id: "webhook", label: "Webhook" },
];

const SIGNAL_NAMES: Record<string, string> = {
  context_drift: "Shown vs. authorized mismatch",
  flagged_number: "Reported scam number",
  new_recipient: "New payee",
  irreversible_method: "Irreversible method",
  threat_or_reward: "Threat or prize",
  secrecy: "Told to keep it secret",
  sensitive_request: "Asked for codes, gift cards, wire",
  stated_reason: "High-risk stated reason",
  unusual_amount: "Unusual amount",
  authority_claim: "Claims authority",
  urgency: "Rushed",
  on_call: "On a call while paying",
  pressure_elevated: "Pulse rose",
};

const money = (n: number) => n.toLocaleString("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 2 });
const when = (iso: string) => new Date(iso).toLocaleString("en-US", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });

function errorText(error: unknown) {
  return error instanceof Error && error.message ? error.message : "That did not go through.";
}

export function ConsoleView() {
  const [institution, setInstitution] = useState<Institution | null>(null);
  const [checking, setChecking] = useState(true);
  const [tab, setTab] = useState<Tab>("queue");
  const [openCount, setOpenCount] = useState(0);

  useEffect(() => {
    api.me().then(setInstitution).catch(() => setInstitution(null)).finally(() => setChecking(false));
  }, []);

  async function logout() {
    await api.logout().catch(() => undefined);
    setInstitution(null);
  }

  if (checking) {
    return <main className="pro"><ProTop crumb="Fraud console" /></main>;
  }
  if (!institution) {
    return <Login onIn={setInstitution} />;
  }

  return (
    <main className="pro">
      <ProTop crumb="Fraud console">
        <span className="pro-small pro-muted">{institution.name}</span>
        {institution.sandbox ? <span className="pro-pill neutral">Sandbox</span> : null}
        <button type="button" className="pro-btn small" onClick={logout}>Sign out</button>
      </ProTop>
      <div className="pro-shell">
        <nav className="pro-nav" aria-label="Console sections">
          {TABS.map((item) => (
            <button key={item.id} type="button" className={`pro-tab ${tab === item.id ? "on" : ""}`} onClick={() => setTab(item.id)} aria-current={tab === item.id ? "page" : undefined}>
              {item.label}
              {item.id === "queue" && openCount ? <span className="count">{openCount}</span> : null}
            </button>
          ))}
        </nav>
        <section className="pro-main">
          {tab === "queue" ? <Queue status="open" onCount={setOpenCount} /> : null}
          {tab === "history" ? <Queue status="all" onCount={() => undefined} /> : null}
          {tab === "overview" ? <Overview /> : null}
          {tab === "numbers" ? <Numbers /> : null}
          {tab === "audit" ? <Audit /> : null}
          {tab === "keys" ? <Keys sandbox={institution.sandbox} /> : null}
          {tab === "webhook" ? <Webhook /> : null}
        </section>
      </div>
    </main>
  );
}

function Login({ onIn }: { onIn: (institution: Institution) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [form, setForm] = useState({ institution_id: "", passcode: "" });

  async function go(body: { demo?: boolean; institution_id?: string; passcode?: string }) {
    setBusy(true);
    setError("");
    try {
      onIn((await api.login(body)).institution);
    } catch (exc) {
      setError(errorText(exc));
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="pro">
      <ProTop crumb="Fraud console" />
      <div className="pro-page pro-narrow">
        <p className="pro-kicker">For bank and credit union fraud teams</p>
        <h1>Every held payment, why it was held, and what happened next.</h1>
        <div className="pro-grid two" style={{ marginTop: "1.2rem" }}>
          <div className="pro-card" style={{ display: "grid", gap: "0.7rem", alignContent: "start" }}>
            <h2>Try the sandbox</h2>
            <p className="pro-muted pro-small" style={{ margin: 0 }}>
              Riverbend Credit Union is a demo institution with Rosa as a member. Send a payment from{" "}
              <Link href="/wallet">Rosa&apos;s wallet</Link> and it shows up here.
            </p>
            <button type="button" className="pro-btn primary" disabled={busy} onClick={() => go({ demo: true })}>Open the sandbox console</button>
          </div>
          <form className="pro-card" style={{ display: "grid", gap: "0.7rem" }} onSubmit={(e) => { e.preventDefault(); go(form); }}>
            <h2>Institution sign-in</h2>
            <label className="pro-label">Institution ID<input className="pro-input" value={form.institution_id} onChange={(e) => setForm({ ...form, institution_id: e.target.value })} autoComplete="username" /></label>
            <label className="pro-label">Passcode<input className="pro-input" type="password" value={form.passcode} onChange={(e) => setForm({ ...form, passcode: e.target.value })} autoComplete="current-password" /></label>
            <button type="submit" className="pro-btn" disabled={busy}>Sign in</button>
          </form>
        </div>
        {error ? <p className="pro-error" role="alert">{error}</p> : null}
        <p className="pro-muted pro-small" style={{ marginTop: "1rem" }}>Staff sessions last 8 hours, live in an HttpOnly cookie, and every sign-in is written to the audit log.</p>
      </div>
    </main>
  );
}

function Queue({ status, onCount }: { status: "open" | "all"; onCount: (n: number) => void }) {
  const [items, setItems] = useState<CheckView[] | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const data = await api.queue(status);
      setItems(data.items);
      if (status === "open") onCount(data.items.length);
      setError("");
    } catch (exc) {
      setError(errorText(exc));
    }
  }, [status, onCount]);

  useEffect(() => {
    const first = window.setTimeout(load, 0);
    const timer = window.setInterval(load, 5000);
    return () => {
      window.clearTimeout(first);
      window.clearInterval(timer);
    };
  }, [load]);

  return (
    <div className="pro-split">
      <div>
        <h2>{status === "open" ? "Payments waiting on a decision" : "All checks, newest first"}</h2>
        {error ? <p className="pro-error">{error}</p> : null}
        {items === null ? <p className="pro-muted">Loading…</p> : null}
        {items && !items.length ? (
          <div className="pro-card">
            <p style={{ margin: 0 }}>{status === "open" ? "Nothing is waiting." : "No checks yet."}</p>
            <p className="pro-muted pro-small" style={{ marginBottom: 0 }}>
              Open <Link href="/wallet">Rosa&apos;s wallet</Link>, paste the IRS sample, and send it. The hold appears here within five seconds.
            </p>
          </div>
        ) : null}
        {items && items.length ? (
          <div className="pro-card pro-scroll" style={{ padding: 0 }}>
            <table className="pro-table">
              <thead>
                <tr><th>When</th><th>Member</th><th>Payee</th><th className="pro-num">Amount</th><th>Score</th><th>Status</th></tr>
              </thead>
              <tbody>
                {items.map((item) => (
                  <tr key={item.id} className={`click ${selected === item.id ? "on" : ""}`} onClick={() => setSelected(item.id)} tabIndex={0} onKeyDown={(e) => { if (e.key === "Enter") setSelected(item.id); }}>
                    <td className="pro-small">{when(item.created_at)}</td>
                    <td>{item.member_name}<div className="pro-muted pro-small pro-mono">{item.member_ref}</div></td>
                    <td>{item.payee}<div className="pro-muted pro-small">{item.method}</div></td>
                    <td className="pro-num">{money(item.amount)}</td>
                    <td className="pro-num"><span className={`pro-pill ${item.decision}`}>{item.score}</span></td>
                    <td><span className={`pro-pill ${item.status}`}>{item.status}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </div>
      <div className="pro-sticky">
        {selected ? <Case id={selected} onChange={load} /> : <div className="pro-card pro-muted">Select a payment to see why it was flagged.</div>}
      </div>
    </div>
  );
}

function Case({ id, onChange }: { id: string; onChange: () => void }) {
  const [data, setData] = useState<CaseView | null>(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let live = true;
    api.case(id).then((value) => { if (live) setData(value); }).catch((exc) => { if (live) setError(errorText(exc)); });
    return () => { live = false; };
  }, [id]);

  async function act(action: string) {
    setBusy(true);
    setError("");
    try {
      setData(await api.act(id, action, note));
      setNote("");
      onChange();
    } catch (exc) {
      setError(errorText(exc));
    } finally {
      setBusy(false);
    }
  }

  if (!data) return <div className="pro-card pro-muted">{error || "Loading…"}</div>;
  const open = data.status === "held" || data.status === "verifying";
  const fired = Object.entries(data.signals).filter(([, on]) => on);

  return (
    <article className="pro-card" style={{ display: "grid", gap: "0.9rem" }}>
      <div>
        <div className="pro-actions" style={{ alignItems: "center" }}>
          <span className={`pro-pill ${data.decision}`}>{data.decision} · {data.score}</span>
          <span className={`pro-pill ${data.status}`}>{data.status}</span>
        </div>
        <h2 style={{ margin: "0.6rem 0 0.2rem" }}>{money(data.amount)} to {data.payee}</h2>
        <p className="pro-muted pro-small" style={{ margin: 0 }}>{data.member_name} ({data.member_ref}) · {data.method} · {when(data.created_at)}</p>
      </div>

      <div>
        <h3>Why</h3>
        {data.reasons.length ? <ul className="pro-reasons">{data.reasons.map((r) => <li key={r}>{r}</li>)}</ul> : <p className="pro-muted pro-small">No risk signals fired.</p>}
      </div>

      {fired.length ? (
        <div className="pro-actions">
          {fired.map(([key]) => <span key={key} className="pro-pill neutral">{SIGNAL_NAMES[key] ?? key}</span>)}
        </div>
      ) : null}

      {data.message ? (
        <div>
          <h3>What the member was acting on</h3>
          <p className="pro-quote">{data.message}</p>
          <p className="pro-muted pro-small" style={{ margin: 0 }}>Codes and passwords were redacted before storage. Read by: {data.label_source}.</p>
        </div>
      ) : null}

      {data.trusted_contact ? (
        <p className="pro-small" style={{ margin: 0 }}>
          Trusted contact: <strong>{data.trusted_contact.name}</strong> <span className="pro-mono pro-muted">{data.trusted_contact.phone}</span>
          {data.approval ? <> · request <span className={`pro-pill ${data.approval.status === "pending" ? "held" : data.approval.status}`}>{data.approval.status}</span></> : null}
        </p>
      ) : null}

      <div style={{ display: "grid", gap: "0.5rem" }}>
        <label className="pro-label">Note for the audit log<input className="pro-input" value={note} onChange={(e) => setNote(e.target.value)} maxLength={300} placeholder="e.g. Called member, confirmed impostor" /></label>
        <div className="pro-actions">
          {open ? <button type="button" className="pro-btn danger" disabled={busy} onClick={() => act("block")}>Block payment</button> : null}
          {open ? <button type="button" className="pro-btn ok" disabled={busy} onClick={() => act("release")}>Release payment</button> : null}
          <button type="button" className="pro-btn" disabled={busy} onClick={() => act("confirmed_scam")}>Confirmed scam</button>
          <button type="button" className="pro-btn" disabled={busy} onClick={() => act("false_alarm")}>False alarm</button>
        </div>
        <p className="pro-muted pro-small" style={{ margin: 0 }}>Confirmed scam flags the payee&apos;s number for every institution when it is a phone number. Both outcomes feed the reason rankings.</p>
        {error ? <p className="pro-error" role="alert">{error}</p> : null}
      </div>

      <div>
        <h3>Trail</h3>
        <ul className="pro-trail">
          {data.trail.map((event) => (
            <li key={event.seq}>
              <span className="dot" aria-hidden="true" />
              <span><strong>{event.action}</strong> by {event.actor} · {when(event.at)}{typeof event.data.note === "string" && event.data.note ? <> · “{event.data.note}”</> : null}</span>
            </li>
          ))}
        </ul>
      </div>
    </article>
  );
}

function Overview() {
  const [stats, setStats] = useState<ConsoleStats | null>(null);
  useEffect(() => { api.stats().then(setStats).catch(() => undefined); }, []);
  if (!stats) return <p className="pro-muted">Loading…</p>;
  const total = Math.max(1, stats.checks);
  return (
    <div style={{ display: "grid", gap: "1rem" }}>
      <h2>Last {stats.window_days} days</h2>
      <div className="pro-grid four">
        <div className="pro-card pro-stat"><strong>{stats.checks}</strong><span>payments checked</span></div>
        <div className="pro-card pro-stat"><strong>{stats.stopped}</strong><span>stopped before money left</span></div>
        <div className="pro-card pro-stat"><strong>{money(stats.stopped_amount)}</strong><span>kept in members&apos; accounts</span></div>
        <div className="pro-card pro-stat"><strong>{stats.median_decision_minutes ?? "–"}</strong><span>median minutes to a decision</span></div>
      </div>
      <div className="pro-card" style={{ display: "grid", gap: "0.7rem" }}>
        <h3>Decisions</h3>
        {(["allow", "verify", "hold"] as const).map((key) => (
          <div key={key} style={{ display: "grid", gridTemplateColumns: "5rem 1fr 3rem", gap: "0.7rem", alignItems: "center" }}>
            <span className={`pro-pill ${key}`}>{key}</span>
            <div className="pro-bar"><span style={{ width: `${(stats.outcomes[key] / total) * 100}%` }} /></div>
            <span className="pro-num">{stats.outcomes[key]}</span>
          </div>
        ))}
      </div>
      <p className="pro-muted pro-small">{stats.members} enrolled members. See <Link href="/evaluation">measured accuracy</Link> on public datasets.</p>
    </div>
  );
}

function Numbers() {
  const [rows, setRows] = useState<FlaggedRow[] | null>(null);
  useEffect(() => { api.numbers().then((d) => setRows(d.items)).catch(() => setRows([])); }, []);
  return (
    <div>
      <h2>Shared scam-number list</h2>
      <p className="pro-muted pro-small">Shared across every institution. A crowd report counts once per reporter and needs two different reporters; one institution report is enough.</p>
      <div className="pro-card pro-scroll" style={{ padding: 0 }}>
        <table className="pro-table">
          <thead><tr><th>Number</th><th>Reports</th><th>Source</th><th>Counts</th><th>Reason</th></tr></thead>
          <tbody>
            {(rows ?? []).map((row) => (
              <tr key={row.number}>
                <td className="pro-mono">{row.number}</td>
                <td className="pro-num">{row.reports}</td>
                <td>{row.source.replace("_", " ")}</td>
                <td><span className={`pro-pill ${row.flagged ? "scam" : "neutral"}`}>{row.flagged ? "flagged" : "pending"}</span></td>
                <td className="pro-small">{row.reason}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function Audit() {
  const [data, setData] = useState<{ events: AuditEntry[]; chain: Chain } | null>(null);
  const load = useCallback(() => { api.audit().then(setData).catch(() => undefined); }, []);
  useEffect(() => { const t = window.setTimeout(load, 0); return () => window.clearTimeout(t); }, [load]);
  if (!data) return <p className="pro-muted">Loading…</p>;
  return (
    <div style={{ display: "grid", gap: "1rem" }}>
      <h2>Audit log</h2>
      <div className={`pro-note ${data.chain.ok ? "" : "warn"}`}>
        {data.chain.ok ? (
          <span className="pro-ok">Chain intact: all {data.chain.events} events verify.</span>
        ) : (
          <span>Chain broken at event #{data.chain.broken_at}. A past record was changed or removed.</span>
        )}{" "}
        <span className="pro-muted pro-small">Each event&apos;s SHA-256 covers the one before it. Head: <span className="pro-mono">{data.chain.head.slice(0, 16)}…</span></span>{" "}
        <button type="button" className="pro-btn small" onClick={load}>Verify again</button>
      </div>
      <div className="pro-card pro-scroll" style={{ padding: 0 }}>
        <table className="pro-table">
          <thead><tr><th>#</th><th>When</th><th>Action</th><th>Actor</th><th>Subject</th><th>Hash</th></tr></thead>
          <tbody>
            {data.events.map((event) => (
              <tr key={event.seq}>
                <td className="pro-num">{event.seq}</td>
                <td className="pro-small">{when(event.at)}</td>
                <td><strong>{event.action}</strong></td>
                <td>{event.actor}</td>
                <td className="pro-mono pro-muted">{event.subject.slice(0, 13)}</td>
                <td className="pro-mono pro-muted">{event.hash.slice(0, 10)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function Keys({ sandbox }: { sandbox: boolean }) {
  const [rows, setRows] = useState<ApiKeyRow[]>([]);
  const [name, setName] = useState("");
  const [fresh, setFresh] = useState<string | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => { api.keys().then((d) => setRows(d.items)).catch(() => undefined); }, []);
  useEffect(() => { const t = window.setTimeout(load, 0); return () => window.clearTimeout(t); }, [load]);

  async function create(event: React.FormEvent) {
    event.preventDefault();
    setError("");
    try {
      const made = await api.createKey(name || "Core banking");
      setFresh(made.key);
      setName("");
      load();
    } catch (exc) {
      setError(errorText(exc));
    }
  }

  async function revoke(id: string) {
    await api.revokeKey(id).catch((exc) => setError(errorText(exc)));
    load();
  }

  return (
    <div style={{ display: "grid", gap: "1rem" }}>
      <h2>API keys</h2>
      <p className="pro-muted pro-small" style={{ margin: 0 }}>
        Your core banking system sends these as <code>Authorization: Bearer lk_…</code>. Lookout stores only a SHA-256 hash, so a key is shown once.
        {sandbox ? " Sandbox keys start with lk_test_ and the sandbox allows five at a time." : ""} See the <Link href="/developers">API reference</Link>.
      </p>
      <form className="pro-card pro-actions" onSubmit={create} style={{ alignItems: "end" }}>
        <label className="pro-label" style={{ flex: "1 1 14rem" }}>Key name<input className="pro-input" value={name} onChange={(e) => setName(e.target.value)} maxLength={80} placeholder="Core banking" /></label>
        <button type="submit" className="pro-btn primary">Create key</button>
      </form>
      {fresh ? (
        <div className="pro-reveal">
          <p style={{ margin: "0 0 0.4rem" }}><strong>Copy this key now. It will not be shown again.</strong></p>
          <code>{fresh}</code>
        </div>
      ) : null}
      {error ? <p className="pro-error">{error}</p> : null}
      <div className="pro-card pro-scroll" style={{ padding: 0 }}>
        <table className="pro-table">
          <thead><tr><th>Name</th><th>Key</th><th>Created</th><th>Last used</th><th /></tr></thead>
          <tbody>
            {rows.map((row) => (
              <tr key={row.id}>
                <td>{row.name}</td>
                <td className="pro-mono">{row.prefix}…</td>
                <td className="pro-small">{when(row.created_at)}</td>
                <td className="pro-small">{row.last_used_at ? when(row.last_used_at) : "never"}</td>
                <td>{row.revoked ? <span className="pro-pill neutral">revoked</span> : <button type="button" className="pro-btn small" onClick={() => revoke(row.id)}>Revoke</button>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function Webhook() {
  const [data, setData] = useState<Awaited<ReturnType<typeof api.webhook>> | null>(null);
  const [url, setUrl] = useState("");
  const [secret, setSecret] = useState<string | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(() => {
    api.webhook().then((d) => { setData(d); setUrl((current) => current || d.url); }).catch(() => undefined);
  }, []);
  useEffect(() => { const t = window.setTimeout(load, 0); return () => window.clearTimeout(t); }, [load]);

  async function save(event: React.FormEvent) {
    event.preventDefault();
    setError("");
    try {
      const saved = await api.setWebhook(url);
      setSecret(saved.secret);
      load();
    } catch (exc) {
      setError(errorText(exc));
    }
  }

  async function test() {
    setError("");
    try {
      await api.testWebhook();
      window.setTimeout(load, 800);
    } catch (exc) {
      setError(errorText(exc));
    }
  }

  return (
    <div style={{ display: "grid", gap: "1rem" }}>
      <h2>Webhook</h2>
      <p className="pro-muted pro-small" style={{ margin: 0 }}>
        Lookout posts <code>check.created</code> and <code>check.decided</code> here, signed with <code>Lookout-Signature: t=…,v1=…</code> (HMAC-SHA256 of <code>t.body</code>).
        Only https URLs on public addresses are accepted.
      </p>
      <form className="pro-card pro-actions" onSubmit={save} style={{ alignItems: "end" }}>
        <label className="pro-label" style={{ flex: "1 1 20rem" }}>Endpoint URL<input className="pro-input" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://hooks.example-cu.org/lookout" maxLength={500} /></label>
        <button type="submit" className="pro-btn primary">Save</button>
        {data?.url ? <button type="button" className="pro-btn" onClick={test}>Send a test event</button> : null}
      </form>
      {secret ? (
        <div className="pro-reveal">
          <p style={{ margin: "0 0 0.4rem" }}><strong>Signing secret. Copy it now; it will not be shown again.</strong></p>
          <code>{secret}</code>
        </div>
      ) : null}
      {error ? <p className="pro-error">{error}</p> : null}
      {data?.deliveries.length ? (
        <div className="pro-card pro-scroll" style={{ padding: 0 }}>
          <table className="pro-table">
            <thead><tr><th>When</th><th>Event</th><th>Result</th></tr></thead>
            <tbody>
              {data.deliveries.map((d, i) => (
                <tr key={i}>
                  <td className="pro-small">{when(d.at)}</td>
                  <td>{d.event}</td>
                  <td>{d.status_code ? <span className={`pro-pill ${d.status_code < 300 ? "allow" : "hold"}`}>{d.status_code}</span> : <span className="pro-small pro-error">{d.error}</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </div>
  );
}
