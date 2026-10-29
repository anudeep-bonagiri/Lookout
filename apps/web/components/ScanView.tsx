"use client";

import { useState } from "react";
import { ProTop } from "@/components/ProTop";
import { reportNumber, scan } from "@/lib/api";
import type { Lang, ScanResult } from "@/lib/types";

const COPY = {
  en: {
    crumb: "Check a message",
    title: "Got a message asking for money? Check it first.",
    lead: "Paste a text, email, voicemail, or what a caller said. Add the number they gave you if there is one.",
    message: "The message",
    placeholder: "Example: Your account is locked. Call 800-555-0111 within 24 hours or it will be closed.",
    number: "Phone number they want you to call (optional)",
    check: "Check it",
    checking: "Checking…",
    privacy: "Nothing you paste is saved. Codes and passwords are removed before anything reads it.",
    verdict: { scam: "This looks like a scam", caution: "Be careful with this one", clear: "No scam pressure found" },
    advice: {
      scam: "Do not pay, do not call the number in the message, and do not share any code. Call your bank using the number on the back of your card.",
      caution: "Slow down. Check with your bank or someone you trust before you pay or call anyone back.",
      clear: "Nothing here matched the usual scam patterns. If someone is still rushing you, trust that feeling and check with your bank.",
    },
    why: "Why",
    numbers: "Phone numbers",
    reported: (n: number) => `Reported ${n} ${n === 1 ? "time" : "times"}`,
    notReported: "Not on the reported list",
    report: "Report this number as a scam",
    reportedThanks: "Thanks. Your report is counted once; a number is flagged for everyone after two different people report it.",
    model: { gemini: "Read by Gemini and the offline rules", fallback: "Read by the offline rules", none: "Only the number was checked" },
    report_elsewhere: "You can also report scams to the FTC at reportfraud.ftc.gov.",
    error: "That did not go through. Try again in a moment.",
    empty: "Paste a message or a number first.",
  },
  es: {
    crumb: "Revisar un mensaje",
    title: "¿Le llegó un mensaje pidiendo dinero? Revíselo primero.",
    lead: "Pegue un texto, correo, mensaje de voz o lo que le dijo quien llamó. Agregue el número que le dieron, si hay uno.",
    message: "El mensaje",
    placeholder: "Ejemplo: Su cuenta está bloqueada. Llame al 800-555-0111 en las próximas 24 horas o será cerrada.",
    number: "Número al que le piden llamar (opcional)",
    check: "Revisar",
    checking: "Revisando…",
    privacy: "No guardamos nada de lo que pegue. Los códigos y contraseñas se quitan antes de leerlo.",
    verdict: { scam: "Esto parece una estafa", caution: "Tenga cuidado con esto", clear: "No encontramos presión de estafa" },
    advice: {
      scam: "No pague, no llame al número del mensaje y no comparta ningún código. Llame a su banco al número que está detrás de su tarjeta.",
      caution: "Vaya despacio. Consulte con su banco o con alguien de confianza antes de pagar o devolver la llamada.",
      clear: "Nada coincidió con los patrones de estafa comunes. Si alguien todavía lo apura, confíe en esa sensación y consulte a su banco.",
    },
    why: "Por qué",
    numbers: "Números de teléfono",
    reported: (n: number) => `Reportado ${n} ${n === 1 ? "vez" : "veces"}`,
    notReported: "No está en la lista de reportes",
    report: "Reportar este número como estafa",
    reportedThanks: "Gracias. Su reporte cuenta una vez; un número se marca para todos cuando lo reportan dos personas distintas.",
    model: { gemini: "Leído por Gemini y las reglas sin conexión", fallback: "Leído por las reglas sin conexión", none: "Solo se revisó el número" },
    report_elsewhere: "También puede reportar estafas a la FTC en reportfraud.ftc.gov.",
    error: "No se pudo enviar. Intente de nuevo en un momento.",
    empty: "Primero pegue un mensaje o un número.",
  },
};

export function ScanView() {
  const [language, setLanguage] = useState<Lang>("en");
  const [text, setText] = useState("");
  const [number, setNumber] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState<ScanResult | null>(null);
  const [reported, setReported] = useState<Record<string, boolean>>({});
  const t = COPY[language];

  async function run(event: React.FormEvent) {
    event.preventDefault();
    if (!text.trim() && !number.trim()) {
      setError(t.empty);
      return;
    }
    setBusy(true);
    setError("");
    try {
      setResult(await scan({ text, number, language }));
      setReported({});
    } catch {
      setError(t.error);
    } finally {
      setBusy(false);
    }
  }

  async function report(value: string) {
    try {
      await reportNumber(value, "Reported from the public message check.");
      setReported((current) => ({ ...current, [value]: true }));
    } catch {
      setError(t.error);
    }
  }

  return (
    <main className="pro">
      <ProTop crumb={t.crumb}>
        <button type="button" className={`pro-btn small ${language === "en" ? "primary" : ""}`} onClick={() => setLanguage("en")} aria-pressed={language === "en"}>English</button>
        <button type="button" className={`pro-btn small ${language === "es" ? "primary" : ""}`} onClick={() => setLanguage("es")} aria-pressed={language === "es"}>Español</button>
      </ProTop>
      <div className="pro-page pro-narrow">
        <h1>{t.title}</h1>
        <p className="pro-muted">{t.lead}</p>
        <form className="pro-card" onSubmit={run} style={{ display: "grid", gap: "0.9rem" }}>
          <label className="pro-label">
            {t.message}
            <textarea className="pro-textarea" value={text} onChange={(e) => setText(e.target.value)} placeholder={t.placeholder} maxLength={4000} />
          </label>
          <label className="pro-label">
            {t.number}
            <input className="pro-input" value={number} onChange={(e) => setNumber(e.target.value)} inputMode="tel" maxLength={40} autoComplete="off" />
          </label>
          <div className="pro-actions">
            <button type="submit" className="pro-btn primary" disabled={busy}>{busy ? t.checking : t.check}</button>
          </div>
          <p className="pro-muted pro-small" style={{ margin: 0 }}>{t.privacy}</p>
          {error ? <p className="pro-error" role="alert">{error}</p> : null}
        </form>

        {result ? (
          <section className="pro-card" aria-live="polite" style={{ marginTop: "1rem" }}>
            <p style={{ margin: 0 }}><span className={`pro-pill ${result.outcome}`}>{t.verdict[result.outcome]}</span></p>
            <p style={{ fontSize: "1.1rem", margin: "0.8rem 0" }}>{t.advice[result.outcome]}</p>
            {result.reasons.length ? (
              <>
                <h3>{t.why}</h3>
                <ul className="pro-reasons">
                  {result.reasons.map((reason) => <li key={reason}>{reason}</li>)}
                </ul>
              </>
            ) : null}
            {result.numbers.length ? (
              <>
                <h3 style={{ marginTop: "1rem" }}>{t.numbers}</h3>
                <div className="pro-grid">
                  {result.numbers.map((item) => (
                    <div key={item.number} className="pro-card" style={{ display: "grid", gap: "0.4rem" }}>
                      <div className="pro-actions" style={{ alignItems: "center" }}>
                        <span className="pro-mono">{item.number}</span>
                        <span className={`pro-pill ${item.flagged ? "scam" : "neutral"}`}>{item.flagged ? t.reported(item.reports) : t.notReported}</span>
                      </div>
                      {item.line ? <p className="pro-small" style={{ margin: 0 }}>{item.line}</p> : null}
                      {reported[item.number] ? (
                        <p className="pro-small pro-ok" style={{ margin: 0 }}>{t.reportedThanks}</p>
                      ) : (
                        <div><button type="button" className="pro-btn small" onClick={() => report(item.number)}>{t.report}</button></div>
                      )}
                    </div>
                  ))}
                </div>
              </>
            ) : null}
            <p className="pro-muted pro-small" style={{ marginBottom: 0 }}>{t.model[result.label_source === "gemini" ? "gemini" : result.label_source === "none" ? "none" : "fallback"]}. {t.report_elsewhere}</p>
          </section>
        ) : null}
      </div>
    </main>
  );
}
