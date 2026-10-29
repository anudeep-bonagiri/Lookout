export type Lang = "en" | "es";
export type Outcome = "allow" | "verify" | "hold";
export type Method = "ach" | "instant" | "wire" | "gift_card" | "crypto";

export type Session = {
  user_id: string;
  name: string;
  phone: string;
  language: Lang;
  contact_name: string;
  contact_phone: string;
  // Only sandbox members get the trusted contact's link; a real member's app never does.
  crew_path: string | null;
  token: string | null;
  home_id: string;
  sandbox: boolean;
  institution: string | null;
  session_token: string;
};

export type WhyLevel = "high" | "mid" | "low";

export type WhyRank = {
  id: string;
  label: string;
  rank: number;
  of: number;
  level: WhyLevel;
  q: number;
  points: number;
  successes: number;
  disputes: number;
};

export type Looked = {
  id: string;
  name: string;
  sentence: string;
  signal: string;
  heat: number;
};

export type WatcherDesk = {
  id: string;
  name: string;
  signal: string;
  phrases: string[];
  sentence: string;
  builtin: boolean;
};

export type CheckResult = {
  attempt_id: string;
  amount: number;
  recipient: string;
  method: Method;
  score: number;
  outcome: Outcome;
  stage: number;
  reasons: string[];
  signals: Record<string, boolean>;
  status: string;
  label_source: "gemini" | "fallback" | "none";
  approval_id: string | null;
  approval_status: string | null;
  warning: string;
  created_at: string;
  why?: WhyRank | null;
  suggested_why?: WhyRank | null;
  review_note?: string;
  saved_payment?: boolean;
  looked?: Looked[];
};

export type PendingApproval = {
  approval_id: string;
  attempt_id: string;
  status: string;
  fact: string;
  user_report: string;
  inference: string;
  unknown: string;
  action: string;
  amount: number;
  recipient: string;
  score: number;
  stage: number;
  reasons: string[];
};

export type CrewState = {
  contact_name: string;
  user_name: string;
  user_phone: string;
  pending: PendingApproval | null;
};

export type HistoryItem = {
  attempt_id: string;
  amount: number;
  recipient: string;
  method: string;
  status: string;
  outcome: Outcome;
  stage: number;
  score: number;
  reasons: string[];
  created_at: string;
};

export type ChartState = {
  tiger: boolean;
  buckets: { bucket: string; attempts: number; holds: number }[];
};

export type VitalsState = {
  baseline_ready: boolean;
  pressure_elevated: boolean;
  pulse: number | null;
  breathing: number | null;
  samples: number;
};

export type ScanResult = {
  outcome: "scam" | "caution" | "clear";
  score: number;
  reasons: string[];
  signals: Record<string, boolean>;
  label_source: string;
  numbers: { number: string; flagged: boolean; reports: number; line: string | null }[];
  stored: boolean;
};

export type CheckView = {
  id: string;
  member_ref: string;
  member_name?: string;
  amount: number;
  payee: string;
  method: string;
  decision: Outcome;
  status: string;
  release: boolean;
  final: boolean;
  score: number;
  stage: number;
  reasons: string[];
  signals: Record<string, boolean>;
  label_source: string;
  approval: { status: string; expires_at: string | null; decided_at: string | null } | null;
  created_at: string;
};

export type AuditEntry = { seq: number; at: string; actor: string; action: string; subject: string; data: Record<string, unknown>; hash: string };

export type CaseView = CheckView & {
  message: string;
  looked: { id: string; name: string; sentence: string; signal?: string; heat?: number }[];
  trusted_contact: { name: string; phone: string } | null;
  trail: AuditEntry[];
};

export type ConsoleStats = {
  window_days: number;
  checks: number;
  outcomes: Record<Outcome, number>;
  stopped: number;
  stopped_amount: number;
  members: number;
  median_decision_minutes: number | null;
};

export type FlaggedRow = { number: string; reports: number; source: string; flagged: boolean; reason: string; last_seen: string };
export type ApiKeyRow = { id: string; name: string; prefix: string; created_at: string; last_used_at: string | null; revoked: boolean };
export type Chain = { ok: boolean; events: number; broken_at: number | null; head: string };
export type Institution = { id: string; name: string; sandbox: boolean };

export type EvalRow = {
  dataset: string;
  labeler: "rules_original" | "rules_improved" | "gemini_prompt_v1" | "gemini" | "rules_or_gemini";
  threshold: number;
  n: number;
  precision: number;
  recall: number;
  f1: number;
  fpr: number;
  recall_ci: [number, number];
  fpr_ci: [number, number];
  confusion: { tp: number; fp: number; tn: number; fn: number };
};

export type EvalResults = {
  generated_at: string;
  datasets: { id: string; name: string; source_url: string; license: string; n_test: number; n_scam: number; n_legit: number }[];
  message_level: EvalRow[];
  signal_rates: { dataset: string; signal: string; scam_rate: number; legit_rate: number }[];
  scenarios: {
    n_scam: number;
    n_ordinary: number;
    scam_outcomes: Record<Outcome, number>;
    ordinary_outcomes: Record<Outcome, number>;
    false_hold_rate: number;
    scam_caught_rate: number;
    labeler?: string;
  };
  scenarios_other_labelers?: EvalResults["scenarios"][];
  notes: string[];
};
