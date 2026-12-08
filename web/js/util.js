// Small helpers: escaped HTML templates, formatting, fetch, tooltip.

const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
export const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ESC[c]);

class Raw { constructor(s) { this.s = s; } toString() { return this.s; } }
export const raw = (s) => new Raw(s);

/** Tagged template: every interpolation is escaped unless wrapped in raw() (arrays of Raw are joined). */
export function html(strings, ...vals) {
  let out = strings[0];
  vals.forEach((v, i) => {
    let s;
    if (v instanceof Raw) s = v.s;
    else if (Array.isArray(v)) s = v.map((x) => (x instanceof Raw ? x.s : esc(x))).join("");
    else s = esc(v);
    out += s + strings[i + 1];
  });
  return new Raw(out);
}

export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
export function setHTML(el, content) { if (el) el.innerHTML = content instanceof Raw ? content.s : String(content); }

// ---------- number / time formatting ----------
export const n0 = (x) => (x == null ? "–" : Math.round(x).toLocaleString("en-US"));
export const n1 = (x) => (x == null ? "–" : (Math.round(x * 10) / 10).toLocaleString("en-US"));
export const pct = (x, d = 0) => (x == null ? "–" : (x * 100).toFixed(d) + "%");

export function dur(min) {
  if (min == null) return "–";
  if (min < 1) return "<1 min";
  if (min < 90) return Math.round(min) + " min";
  if (min < 48 * 60) { const h = min / 60; return (h < 10 ? h.toFixed(1).replace(/\.0$/, "") : Math.round(h)) + " h"; }
  const d = min / 1440; return (d < 10 ? d.toFixed(1).replace(/\.0$/, "") : Math.round(d)) + " days";
}
export function durSec(s) { return dur(s == null ? null : s / 60); }
export function hms(min) {                    // Slurm --time format
  if (min == null) return "";
  const t = Math.round(min * 60), d = Math.floor(t / 86400), h = Math.floor((t % 86400) / 3600), m = Math.floor((t % 3600) / 60), s = t % 60;
  const p = (x) => String(x).padStart(2, "0");
  return (d ? d + "-" : "") + p(h) + ":" + p(m) + ":" + p(s);
}
export function clock(epoch) {
  if (!epoch) return "–";
  const d = new Date(epoch * 1000), now = new Date();
  const same = d.toDateString() === now.toDateString();
  const tm = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  if (same) return "today " + tm;
  const tomorrow = new Date(now.getTime() + 86400000);
  if (d.toDateString() === tomorrow.toDateString()) return "tomorrow " + tm;
  return d.toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" }) + " " + tm;
}
export function ago(epoch) {
  const s = Math.max(0, Date.now() / 1000 - epoch);
  return s < 60 ? Math.round(s) + "s ago" : s < 3600 ? Math.round(s / 60) + " min ago" : Math.round(s / 3600) + " h ago";
}
export const inWait = (epoch, now) => dur(Math.max(0, (epoch - (now ?? Date.now() / 1000)) / 60));
export const gb = (x) => (x == null ? "–" : x >= 1024 ? (x / 1024).toFixed(x % 1024 ? 1 : 0).replace(/\.0$/, "") + " TB" : Math.round(x) + " GB");
export const initials = (u) => (u || "?").slice(0, 2);

// ---------- network ----------
export async function api(path, opts) {
  const r = await fetch("/api/" + path, opts);
  if (r.status === 503) { const e = new Error("loading"); e.loading = true; throw e; }
  const j = await r.json().catch(() => ({}));
  if (!r.ok) { const e = new Error(j.error || r.statusText); e.status = r.status; throw e; }
  return j;
}
export const post = (path, body) => api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
export function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }

// ---------- tooltip (for SVG scenes) ----------
let tipEl;
export function showTip(ev, content) {
  if (!tipEl) { tipEl = document.createElement("div"); tipEl.className = "tip"; document.body.appendChild(tipEl); }
  tipEl.innerHTML = content instanceof Raw ? content.s : content;
  tipEl.style.display = "block";
  const w = tipEl.offsetWidth, x = Math.min(ev.clientX + 14, innerWidth - w - 10);
  tipEl.style.left = x + "px"; tipEl.style.top = Math.max(8, ev.clientY - tipEl.offsetHeight - 12) + "px";
}
export function hideTip() { if (tipEl) tipEl.style.display = "none"; }

export const FACTOR_COLORS = { age: "#8fb9a1", fairshare: "#e8a66f", qos: "#e6c883", jobsize: "#92b0cc", partition: "#cb9fab", tres: "#c4bdb0", nice: "#c4bdb0" };
export const FACTOR_LABELS = { age: "Age", fairshare: "Fair share", qos: "QOS", jobsize: "Job size", partition: "Partition", tres: "Resources", nice: "Adjustments" };
