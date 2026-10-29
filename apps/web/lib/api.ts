import type {
  ApiKeyRow,
  AuditEntry,
  CaseView,
  Chain,
  ChartState,
  CheckResult,
  CheckView,
  ConsoleStats,
  CrewState,
  EvalResults,
  FlaggedRow,
  HistoryItem,
  Institution,
  Lang,
  ScanResult,
  Session,
  VitalsState,
  WatcherDesk,
  WhyRank,
} from "./types";

function memberToken(): string {
  try {
    const saved = localStorage.getItem(STORAGE_KEY);
    return saved ? ((JSON.parse(saved) as Partial<Session>).session_token ?? "") : "";
  } catch {
    return "";
  }
}

async function send<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  if (init?.body) headers.set("Content-Type", "application/json");
  // Member routes only act for the member whose signed token they carry.
  const token = typeof window === "undefined" ? "" : memberToken();
  if (token && !headers.has("x-lookout-member")) headers.set("x-lookout-member", token);
  const response = await fetch(path, { ...init, headers, cache: "no-store" });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = typeof data.detail === "string" ? data.detail : "";
    throw new Error(detail);
  }
  return data as T;
}

export function getRosa() {
  return send<Session>("/api/demo/rosa");
}

export function callMe(to: string) {
  return send<{ ok: boolean; reason?: string; detail?: string; sid?: string; to?: string }>("/api/voice/call", {
    method: "POST",
    body: JSON.stringify({ to }),
  });
}

export function setup(body: {
  user_name: string;
  user_phone: string;
  contact_name: string;
  contact_phone: string;
  language: Lang;
}) {
  return send<Session>("/api/setup", { method: "POST", body: JSON.stringify(body) });
}

export function setLanguage(userId: string, language: Lang) {
  return send<Session>(`/api/users/${userId}/language`, {
    method: "PATCH",
    body: JSON.stringify({ language }),
  });
}

export function getIrs(language: Lang) {
  return send<{ text: string }>(`/api/samples/irs?language=${language}`);
}

export function getReasons(language: Lang) {
  return send<{ reasons: WhyRank[] }>(`/api/reasons?language=${language}`);
}

export function checkPayment(body: {
  user_id: string;
  amount: number;
  recipient: string;
  method: string;
  prompt_text: string;
  image_base64?: string;
  on_call?: boolean;
  pressure_elevated?: boolean;
  why?: string;
}) {
  return send<CheckResult>("/api/check", { method: "POST", body: JSON.stringify(body) });
}

export function checkMessage(body: { user_id: string; prompt_text: string; image_base64?: string }) {
  return send<CheckResult>("/api/message-check", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function getWatchers(language: Lang, userId = "") {
  return send<{ watchers: WatcherDesk[] }>(`/api/watchers?language=${language}&user_id=${encodeURIComponent(userId)}`);
}

export function addWatcher(body: { user_id: string; name: string; phrases: string[]; signal: string; sentence: string; language: Lang }) {
  return send<WatcherDesk>("/api/watchers", { method: "POST", body: JSON.stringify(body) });
}

export function friction(attemptId: string, userId: string, onCall: boolean, secret: boolean) {
  return send<CheckResult>(`/api/attempts/${attemptId}/friction`, {
    method: "POST",
    body: JSON.stringify({ user_id: userId, on_call: onCall, told_to_keep_secret: secret }),
  });
}

export function askContact(attemptId: string, userId: string) {
  return send<CheckResult>(`/api/attempts/${attemptId}/ask`, {
    method: "POST",
    body: JSON.stringify({ user_id: userId }),
  });
}

export function continuePayment(attemptId: string, userId: string) {
  return send<CheckResult>(`/api/attempts/${attemptId}/continue`, {
    method: "POST",
    body: JSON.stringify({ user_id: userId }),
  });
}

export function cancelPayment(attemptId: string, userId: string) {
  return send<CheckResult>(`/api/attempts/${attemptId}/cancel`, {
    method: "POST",
    body: JSON.stringify({ user_id: userId }),
  });
}

export function getAttempt(attemptId: string, userId: string) {
  return send<CheckResult>(`/api/attempts/${attemptId}?user_id=${encodeURIComponent(userId)}`);
}

export function getCrew(token: string) {
  return send<CrewState>(`/api/trusted/${token}`);
}

export function decide(approvalId: string, token: string, decision: "approved" | "denied") {
  return send<CrewState["pending"]>(`/api/approvals/${approvalId}/decide`, {
    method: "POST",
    body: JSON.stringify({ token, decision }),
  });
}

export function getHistory(token: string) {
  return send<{ user_name: string; items: HistoryItem[] }>(`/api/history?token=${encodeURIComponent(token)}`);
}

export function getChart(token: string) {
  return send<ChartState>(`/api/history/chart?token=${encodeURIComponent(token)}`);
}

export function getVitals(userId: string) {
  return send<VitalsState>(`/api/vitals/status?user_id=${encodeURIComponent(userId)}`);
}

export async function playWarning(language: Lang) {
  const response = await fetch("/api/speak", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ language }),
  });
  const type = response.headers.get("content-type") || "";
  if (response.ok && type.includes("audio")) {
    const url = URL.createObjectURL(await response.blob());
    await new Audio(url).play();
    return;
  }
  const data = await response.json().catch(() => ({ text: "" }));
  const utterance = new SpeechSynthesisUtterance(data.text || "");
  utterance.lang = language === "es" ? "es-MX" : "en-US";
  utterance.rate = 0.92;
  window.speechSynthesis.cancel();
  window.speechSynthesis.speak(utterance);
}

export function telHref(phone: string) {
  const digits = phone.replace(/\D/g, "");
  if (digits.length === 10) return `tel:+1${digits}`;
  if (!digits) return "tel:";
  return digits.startsWith("1") ? `tel:+${digits}` : `tel:+${digits}`;
}

export const STORAGE_KEY = "lookout-session";

export function scan(body: { text: string; number: string; language: Lang }) {
  return send<ScanResult>("/api/scan", { method: "POST", body: JSON.stringify(body) });
}

export function reportNumber(number: string, reason: string) {
  return send<{ flagged: boolean; reports: number }>("/api/numbers/report", {
    method: "POST",
    body: JSON.stringify({ number, reason }),
  });
}

// Fraud team console. The staff session is an HttpOnly cookie; writes also
// carry a header a cross-site form cannot send.
function staff<T>(path: string, init?: RequestInit) {
  const headers = new Headers(init?.headers);
  headers.set("x-lookout-console", "1");
  return send<T>(`/api/console${path}`, { ...init, headers, credentials: "same-origin" });
}

export const console_ = {
  login: (body: { demo?: boolean; institution_id?: string; passcode?: string }) =>
    staff<{ institution: Institution }>("/login", { method: "POST", body: JSON.stringify(body) }),
  logout: () => staff<{ ok: boolean }>("/logout", { method: "POST" }),
  me: () => staff<Institution>("/me"),
  queue: (status: "open" | "all") => staff<{ items: CheckView[] }>(`/queue?status=${status}`),
  case: (id: string) => staff<CaseView>(`/cases/${id}`),
  act: (id: string, action: string, note: string, payee_phone = "") =>
    staff<CaseView>(`/cases/${id}/action`, { method: "POST", body: JSON.stringify({ action, note, payee_phone }) }),
  stats: () => staff<ConsoleStats>("/stats"),
  numbers: () => staff<{ items: FlaggedRow[] }>("/numbers"),
  audit: () => staff<{ events: AuditEntry[]; chain: Chain }>("/audit"),
  keys: () => staff<{ items: ApiKeyRow[] }>("/keys"),
  createKey: (name: string) => staff<{ id: string; name: string; prefix: string; key: string }>("/keys", { method: "POST", body: JSON.stringify({ name }) }),
  revokeKey: (id: string) => staff<{ revoked: boolean }>(`/keys/${id}`, { method: "DELETE" }),
  webhook: () => staff<{ url: string; has_secret: boolean; deliveries: { event: string; status_code: number; error: string; at: string }[] }>("/webhook"),
  setWebhook: (url: string) => staff<{ url: string; secret: string | null }>("/webhook", { method: "PUT", body: JSON.stringify({ url }) }),
  testWebhook: () => staff<{ sent: boolean }>("/webhook/test", { method: "POST" }),
};

export function evaluation() {
  return send<EvalResults>("/api/eval");
}
