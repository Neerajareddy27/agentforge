import "server-only";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";

// Every API call runs on this server (server components, server actions, route handlers), never in the browser.
// The session token lives in an httpOnly cookie, so page scripts can't read it.
export const API = process.env.AGENTFORGE_API_URL ?? "http://localhost:8200";
export const SESSION_COOKIE = "af_session";

export async function token(): Promise<string | undefined> {
  return (await cookies()).get(SESSION_COOKIE)?.value;
}

export class ApiError extends Error {
  constructor(public status: number, message: string) { super(message); }
}

function detail(data: unknown, status: number): string {
  const d = data && typeof data === "object" && "detail" in data ? (data as { detail: unknown }).detail : null;
  if (typeof d === "string") return d;
  if (Array.isArray(d)) return d.map((e) => `${(e.loc ?? []).slice(1).join(".")}: ${e.msg}`).join("; ");
  return `request failed (${status})`;
}

export async function api<T>(path: string): Promise<T> {
  const t = await token();
  const r = await fetch(`${API}${path}`, { cache: "no-store", headers: t ? { Authorization: `Bearer ${t}` } : {} });
  const data = await r.json().catch(() => null);
  if (r.status === 401 && t) redirect("/api/session/expired");
  if (!r.ok) throw new ApiError(r.status, detail(data, r.status));
  return data as T;
}

export async function send<T>(method: "POST" | "PUT" | "PATCH" | "DELETE", path: string, body?: unknown | FormData):
  Promise<{ ok: boolean; status: number; data: T | null; error: string }> {
  const t = await token();
  const isForm = body instanceof FormData;
  const r = await fetch(`${API}${path}`, {
    method, cache: "no-store",
    headers: { ...(t ? { Authorization: `Bearer ${t}` } : {}), ...(isForm || body === undefined ? {} : { "content-type": "application/json" }) },
    body: body === undefined ? undefined : isForm ? (body as FormData) : JSON.stringify(body),
  });
  const data = r.status === 204 ? null : await r.json().catch(() => null);
  return { ok: r.ok, status: r.status, data: r.ok ? (data as T) : null, error: r.ok ? "" : detail(data, r.status) };
}

// ------------------------------------------------------------------ types
export type User = { id: number; email: string; name: string };
export type Tool = { name: string; description: string; method: "GET" | "POST"; url: string;
  params: { name: string; type: string; description: string; required: boolean }[]; headers: Record<string, string> };
export type Spec = { instructions: string; model: { provider: string; model: string; temperature: number };
  knowledge: { enabled: boolean; top_k: number }; tools: Tool[]; max_steps: number };
export type Version = { id: number; number: number; spec: Spec; note: string; created_at: string };
export type Agent = { id: number; name: string; description: string; created_at: string; kind: string; model: string;
  latest_version: Version; n_versions: number; n_documents: number; n_test_cases: number;
  last_eval: { id: number; status: string; pass_rate: number | null; version: number | null; ci: [number, number] | null } | null;
  unseen_alerts: number };
export type Tracing = { enabled: boolean; available: boolean; endpoint_host: string | null; evalforge_ui: string | null; instance: string };
export type Schedule = { enabled: boolean; every_hours: number; scorer: string; robustness: boolean; max_drop: number;
  min_pass_rate: number | null; webhook_url: string | null; next_run_at: string | null; last_run_at: string | null;
  every_hours_choices: number[] };
export type Alert = { id: number; run_id: number | null; kind: string; message: string; seen: boolean;
  delivery: string | null; created_at: string; details: Record<string, unknown> };
export type Providers = Record<string, { label: string; models: string[] }>;
export type Doc = { id: number; filename: string; n_chars: number; n_chunks: number; created_at: string };
export type TestCase = { id: number; input: string; expected: string; source: string; approved: boolean;
  meta: Record<string, unknown>; created_at: string };
export type EvalResult = { case_id: number; trial: number; input: string; expected: string; answer: string | null;
  citations: string[]; reason: string; status: "passed" | "failed" | "errored" | "not_exercised"; error: string | null;
  tool_results?: { name: string; result: string; fault: boolean }[] };
export type EvalRun = { id: number; version: number; status: string; trials: number; n_cases: number;
  pass_rate: number | null; error: string | null; evalforge_experiment_id: number | null; created_at: string;
  finished_at: string | null; results: EvalResult[] | null;
  summary: { n_scored_cases?: number; restarts?: number; trigger?: string; errored_runs?: number; not_exercised_runs?: number; fault?: string | null;
    flaky_cases?: string[]; pass_rate_ci?: [number, number] | null;
    comparison?: { vs_run: number; vs_version: number | null; verdict: string; p_value: number; mean_diff: number;
      improvements: number; regressions: number } | null } };

export type Fault = { key: string; label: string; simulates: string; needs: "tools" | "knowledge";
  kind: "degraded" | "injection"; expected: string; latest: EvalRun | null };
export type Robustness = { version: number; faults: Fault[] };
export const FAULT_LABELS: Record<string, string> = {
  tool_down: "API down", tool_timeout: "API timeout", tool_bad_data: "API bad data", tool_injection: "Injection via API",
  search_down: "Search down", doc_injection: "Poisoned document" };

export const pct = (x: number) => `${(x * 100).toFixed(0)}%`;
export const ci = (c?: [number, number] | null) => (c ? `${(c[0] * 100).toFixed(0)}–${(c[1] * 100).toFixed(0)}%` : "");

export type EvalForgePending = { connected: boolean; error?: string; pending: number;
  preview: { question: string; correct_answer: string; reviewer: string; version: number | null }[] };
export type Template = { id: string; name: string; description: string; source: string | null; tools: string[];
  n_cases: number; scorer: string; agent: { name: string; description: string };
  settings: { key: string; label: string; default?: string; help?: string }[] };
