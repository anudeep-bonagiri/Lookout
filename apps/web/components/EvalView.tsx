"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { ProTop } from "@/components/ProTop";
import { evaluation } from "@/lib/api";
import type { EvalResults } from "@/lib/types";

const LABELERS: Record<string, string> = {
  rules_original: "Offline rules (before)",
  rules_improved: "Offline rules (tuned on train split)",
  gemini_prompt_v1: "Gemini, first prompt*",
  gemini: "Gemini, current prompt*",
  rules_or_gemini: "Rules or Gemini*",
};

const SCENARIO_ROWS: [string, string][] = [
  ["wallet_only", "Payment details only, no message"],
  ["rules_improved", "Plus offline rules on the message"],
  ["gemini", "Plus Gemini (current prompt)"],
];

const SAMPLED = new Set(["gemini_prompt_v1", "gemini", "rules_or_gemini"]);

const pct = (n: number) => `${(n * 100).toFixed(1)}%`;
const ci = (pair: [number, number]) => `${(pair[0] * 100).toFixed(1)}–${(pair[1] * 100).toFixed(1)}%`;

export function EvalView() {
  const [data, setData] = useState<EvalResults | null>(null);
  const [missing, setMissing] = useState(false);

  useEffect(() => {
    evaluation().then(setData).catch(() => setMissing(true));
  }, []);

  return (
    <main className="pro">
      <ProTop crumb="Results" />
      <div className="pro-page" style={{ display: "grid", gap: "1.5rem" }}>
        <section className="pro-narrow">
          <p className="pro-kicker">Measured, not claimed</p>
          <h1>How well Lookout reads scam pressure</h1>
          <p className="pro-muted">
            Message-level results on held-out test splits of public labeled datasets, plus an end-to-end run of the full
            payment score on written scenarios. Phrases for the offline rules were chosen on the training split only. The
            harness is <code>apps/api/eval/run_eval.py</code> in the{" "}
            <a href="https://github.com/anudeep-bonagiri/Lookout/tree/main/apps/api/eval">repository</a>; rerun it to get the same numbers.
          </p>
        </section>

        {missing ? <div className="pro-card">The evaluation has not been published yet.</div> : null}
        {!data && !missing ? <p className="pro-muted">Loading…</p> : null}

        {data ? (
          <>
            <section>
              <h2>Data</h2>
              <div className="pro-grid three">
                {data.datasets.map((d) => (
                  <div key={d.id} className="pro-card">
                    <h3>{d.name}</h3>
                    <p className="pro-small pro-muted" style={{ margin: "0 0 0.4rem" }}>{d.license}</p>
                    <p className="pro-small" style={{ margin: 0 }}>Test split: {d.n_test.toLocaleString()} messages ({d.n_scam.toLocaleString()} scam, {d.n_legit.toLocaleString()} legitimate)</p>
                    <p className="pro-small" style={{ margin: "0.4rem 0 0" }}><a href={d.source_url}>Source</a></p>
                  </div>
                ))}
              </div>
            </section>

            <section>
              <h2>Message level</h2>
              <div className="pro-card pro-scroll" style={{ padding: 0 }}>
                <table className="pro-table">
                  <thead>
                    <tr><th>Dataset</th><th>Labeler</th><th className="pro-num">n</th><th className="pro-num">Precision</th><th className="pro-num">Recall (95% CI)</th><th className="pro-num">False positives (95% CI)</th><th className="pro-num">F1</th></tr>
                  </thead>
                  <tbody>
                    {data.message_level.map((row) => (
                      <tr key={row.dataset + row.labeler}>
                        <td className="pro-small">{data.datasets.find((d) => d.id === row.dataset)?.name ?? row.dataset}</td>
                        <td>{LABELERS[row.labeler] ?? row.labeler}</td>
                        <td className="pro-num">{row.n.toLocaleString()}{SAMPLED.has(row.labeler) ? <span className="pro-muted pro-small"> sample</span> : null}</td>
                        <td className="pro-num">{pct(row.precision)}</td>
                        <td className="pro-num">{pct(row.recall)} <span className="pro-muted pro-small">({ci(row.recall_ci)})</span></td>
                        <td className="pro-num">{pct(row.fpr)} <span className="pro-muted pro-small">({ci(row.fpr_ci)})</span></td>
                        <td className="pro-num">{row.f1.toFixed(3)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {data.message_level.some((row) => SAMPLED.has(row.labeler)) ? (
                <p className="pro-muted pro-small">
                  * Gemini rows use a random sample of the test split balanced between scam and legitimate, so their precision
                  is higher than it would be at the real mix of messages. REPORT.md gives a prevalence-adjusted precision for each.
                  The current prompt was written after studying errors on the first sample and is measured on a separate sample
                  it never saw.
                </p>
              ) : null}
            </section>

            <section>
              <h2>Full payment score on written scenarios</h2>
              <div className="pro-card pro-scroll" style={{ padding: 0 }}>
                <table className="pro-table">
                  <thead>
                    <tr><th>What reads the payment</th><th className="pro-num">Scams flagged</th><th className="pro-num">Scams held</th><th className="pro-num">Ordinary held</th><th className="pro-num">Ordinary asked to confirm</th></tr>
                  </thead>
                  <tbody>
                    {SCENARIO_ROWS.map(([key, name]) => {
                      const block = [data.scenarios, ...(data.scenarios_other_labelers ?? [])].find((b) => b.labeler === key);
                      if (!block) return null;
                      return (
                        <tr key={key}>
                          <td>{name}</td>
                          <td className="pro-num">{pct(block.scam_caught_rate)} <span className="pro-muted pro-small">of {block.n_scam}</span></td>
                          <td className="pro-num">{block.scam_outcomes.hold}</td>
                          <td className="pro-num">{block.ordinary_outcomes.hold} <span className="pro-muted pro-small">of {block.n_ordinary}</span></td>
                          <td className="pro-num">{block.ordinary_outcomes.verify}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              <p className="pro-muted pro-small">Flagged means verify or hold. These scenarios are written by the team to exercise the whole score; they are a sanity check, not real-world accuracy.</p>
            </section>

            {data.notes.length ? (
              <section className="pro-narrow">
                <h2>Limits of these numbers</h2>
                <ul className="pro-reasons">{data.notes.map((note) => <li key={note}>{note}</li>)}</ul>
              </section>
            ) : null}
            <p className="pro-muted pro-small">Generated {new Date(data.generated_at).toLocaleString()}. <Link href="/">Back to Lookout</Link></p>
          </>
        ) : null}
      </div>
    </main>
  );
}
