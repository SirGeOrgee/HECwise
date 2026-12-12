// Shared actions used across views.
import { store, api, toast } from "./lib.js";

// ------------------------------------------------------------------ theme
export function applyTheme(pref) {
  const p = pref || "system";
  localStorage.setItem("hw-theme", p);
  const dark = p === "dark" || (p === "system" && matchMedia("(prefers-color-scheme: dark)").matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  document.getElementById("hljs-light").disabled = dark;
  document.getElementById("hljs-dark").disabled = !dark;
  // browser toolbar colour follows the chosen theme, not only the OS setting
  document.querySelectorAll('meta[name="theme-color"]').forEach((m) => { m.content = dark ? "#0a1222" : "#f5f3ee"; });
}
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => applyTheme(localStorage.getItem("hw-theme")));

let prefSeq = 0;
export async function savePrefs(patch) {
  // Optimistic update; only the response to the latest request may overwrite local state,
  // so a slow earlier response cannot undo a later toggle.
  const seq = ++prefSeq;
  store.set(s => ({ prefs: { ...s.prefs, ...patch } }));
  try { const prefs = await api("/api/preferences", { method: "PUT", body: patch }); if (seq === prefSeq) store.set({ prefs }); }
  catch (e) { toast(e.message, "bad"); }
}

export async function refreshConversations(q = "") {
  try { store.set({ conversations: await api("/api/conversations" + (q ? `?q=${encodeURIComponent(q)}` : "")) }); }
  catch { /* handled by 401 logic */ }
}

