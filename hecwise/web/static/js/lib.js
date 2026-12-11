// Core utilities: Preact + htm bindings, API client, tiny global store, formatting.
import { h, render, Fragment } from "../vendor/preact.mjs";
import { useState, useEffect, useRef, useMemo, useCallback, useLayoutEffect } from "../vendor/preact-hooks.mjs";
import htm from "../vendor/htm.mjs";

export const html = htm.bind(h);
export { h, render, Fragment, useState, useEffect, useRef, useMemo, useCallback, useLayoutEffect };

// ------------------------------------------------------------------ API
export class ApiError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

export async function api(path, { method = "GET", body, form } = {}) {
  const opts = { method, headers: { "X-HECwise": "1" }, credentials: "same-origin" };
  if (form) opts.body = form;
  else if (body !== undefined) { opts.body = JSON.stringify(body); opts.headers["Content-Type"] = "application/json"; }
  let res;
  try { res = await fetch(path, opts); }
  catch (e) { throw new ApiError(0, "Cannot reach the HECwise server. Check that it is running."); }
  let data = null;
  const text = await res.text();
  try { data = text ? JSON.parse(text) : null; } catch { data = null; }
  if (!res.ok) {
    let msg = (data && (typeof data.detail === "string" ? data.detail : null)) || `Request failed (${res.status}).`;
    if (data && Array.isArray(data.detail)) msg = data.detail.map(d => d.msg).join("; ");
    if (res.status === 401 && path !== "/api/auth/login") store.set({ user: null });
    throw new ApiError(res.status, msg);
  }
  return data;
}

// ------------------------------------------------------------------ store
function createStore(initial) {
  let state = initial;
  const subs = new Set();
  return {
    get: () => state,
    set(patch) { state = { ...state, ...(typeof patch === "function" ? patch(state) : patch) }; subs.forEach(f => f(state)); },
    subscribe(f) { subs.add(f); return () => subs.delete(f); },
  };
}

export const store = createStore({
  user: undefined, prefs: {}, flags: {}, conversations: [], route: parseRoute(), panel: null,
  toasts: [], collapsed: localStorage.getItem("hw-collapsed") === "1", mobileOpen: false, runs: {},
});

export function useStore(selector = s => s) {
  const [val, setVal] = useState(() => selector(store.get()));
  useEffect(() => store.subscribe(s => setVal(() => selector(s))), []);
  return val;
}

// ------------------------------------------------------------------ routing (hash based)
export function parseRoute() {
  const raw = (location.hash || "#/").slice(1);
  const [path, query = ""] = raw.split("?");
  const parts = path.split("/").filter(Boolean);
  return { name: parts[0] || "chat", parts, query: Object.fromEntries(new URLSearchParams(query)) };
}
window.addEventListener("hashchange", () => store.set({ route: parseRoute(), mobileOpen: false }));
export const go = (hash) => { if (location.hash !== hash) location.hash = hash; else store.set({ route: parseRoute() }); };

// ------------------------------------------------------------------ toasts
export function toast(text, kind = "") {
  const id = Math.random().toString(36).slice(2);
  store.set(s => ({ toasts: [...s.toasts, { id, text, kind }] }));
  setTimeout(() => store.set(s => ({ toasts: s.toasts.filter(t => t.id !== id) })), 3600);
}

// ------------------------------------------------------------------ formatting
export const fmt = {
  int: n => (n ?? 0).toLocaleString("en-US"),
  num: (n, d = 1) => n == null ? "–" : Number(n).toLocaleString("en-US", { maximumFractionDigits: d, minimumFractionDigits: d }),
  usd: n => n == null ? "–" : (n < 0.01 && n > 0 ? "<$0.01" : "$" + Number(n).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })),
  usd4: n => n == null ? "–" : "$" + Number(n).toFixed(4),
  pct: n => n == null ? "–" : `${Math.round(n * 100)}%`,
  secs: n => n == null ? "–" : n < 10 ? `${n.toFixed(1)} s` : `${Math.round(n)} s`,
  ms: n => n == null ? "" : n < 1000 ? `${n} ms` : `${(n / 1000).toFixed(1)} s`,
  date: ts => ts ? new Date(ts * 1000).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "–",
  day: ts => ts ? new Date(ts * 1000).toLocaleDateString(undefined, { dateStyle: "medium" }) : "–",
  ago(ts) {
    if (!ts) return "never";
    const s = Date.now() / 1000 - ts;
    if (s < 60) return "just now";
    if (s < 3600) return `${Math.floor(s / 60)} min ago`;
    if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
    return `${Math.floor(s / 86400)} d ago`;
  },
  kb: n => n == null ? "–" : n < 1024 * 1024 ? `${Math.max(1, Math.round(n / 1024))} KB` : `${(n / 1048576).toFixed(1)} MB`,
  tokens: n => n == null ? "–" : n >= 1e6 ? `${(n / 1e6).toFixed(2)}M` : n >= 1e3 ? `${(n / 1e3).toFixed(1)}k` : String(n),
};

export const initials = name => (name || "?").split(/[\s._-]+/).filter(Boolean).slice(0, 2).map(p => p[0].toUpperCase()).join("");

export function greeting() {
  const h = new Date().getHours();
  return h < 5 ? "Good evening" : h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
}

export const COLLECTIONS = {
  course_materials: { label: "Course materials", color: "var(--s1)" },
  academic_readings: { label: "Academic readings", color: "var(--s2)" },
  methodologies: { label: "Methodologies", color: "var(--s3)" },
  practical_examples: { label: "Practical examples", color: "var(--s4)" },
  case_materials: { label: "Case materials", color: "var(--s5)" },
};

export const QUALITY = {
  verified: { label: "Verified", kind: "good", icon: "check-shield", tip: "An independent verifier checked every cited claim against the sources." },
  verified_after_correction: { label: "Verified after correction", kind: "good", icon: "check-shield", tip: "Unsupported statements were corrected, then re-checked by the independent verifier." },
  corrected_not_rechecked: { label: "Corrected", kind: "warn", icon: "alert", tip: "Flagged statements were revised but not re-verified." },
  partially_verified: { label: "Partially verified", kind: "warn", icon: "alert", tip: "Some statements could not be confirmed; they are listed in the verification note." },
  not_verified: { label: "Not verified", kind: "warn", icon: "alert", tip: "The verifier was unavailable: only deterministic citation checks ran." },
  deterministic_only: { label: "Citations checked", kind: "info", icon: "check", tip: "Citations and quotations were checked in code; no independent verification was needed." },
  general_knowledge: { label: "General knowledge", kind: "neutral", icon: "info", tip: "No course sources cited: general knowledge or reasoning, not grounded in the course materials." },
  no_claims: { label: "Conversational", kind: "neutral", icon: "chat", tip: "No factual claims to verify." },
  verification_report: { label: "Verification report", kind: "info", icon: "check-shield", tip: "" },
};

export async function copyText(text) {
  try { await navigator.clipboard.writeText(text); toast("Copied to clipboard"); }
  catch { toast("Copy failed", "bad"); }
}

export function useClickOutside(ref, onOut) {
  useEffect(() => {
    const f = e => { if (ref.current && !ref.current.contains(e.target)) onOut(); };
    document.addEventListener("mousedown", f);
    return () => document.removeEventListener("mousedown", f);
  }, []);
}
