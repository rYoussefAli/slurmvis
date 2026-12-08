// Hand-built SVG / HTML chart helpers (no libraries, so the page works offline).
import { esc, raw, html, FACTOR_COLORS, n0, clock, dur } from "./util.js";

const INK3 = "#8d867b", LINE = "#e6e0d3";

/** Tiny stacked bar of a job's priority factors, scaled so bars are comparable between rows. */
export function miniBar(f, scale) {
  if (!f) return raw(`<div class="minibar"></div>`);
  const keys = ["fairshare", "age", "qos", "jobsize", "partition"];
  const parts = keys.map((k) => ({ k, v: Math.max(0, f[k] || 0) })).filter((p) => p.v > 0);
  return raw(`<div class="minibar" title="${esc(parts.map((p) => p.k + " " + n0(p.v)).join(", "))}">` +
    parts.map((p) => `<i style="width:${(p.v / scale) * 100}%;background:${FACTOR_COLORS[p.k]}"></i>`).join("") + `</div>`);
}

/** Histogram with a "you" marker. h = {bins,min,max,mine}; marks = [{x,label,color}] */
export function histogram(h, { w = 520, hgt = 150, marks = [], xlabel = "priority" } = {}) {
  if (!h || !h.bins.length) return raw("");
  const pad = { l: 8, r: 8, t: 22, b: 26 }, iw = w - pad.l - pad.r, ih = hgt - pad.t - pad.b;
  const max = Math.max(...h.bins, 1), bw = iw / h.bins.length, span = h.max - h.min || 1;
  const xOf = (v) => pad.l + ((v - h.min) / span) * iw;
  const bars = h.bins.map((c, i) => {
    const bh = (c / max) * ih;
    return `<rect x="${(pad.l + i * bw + 1).toFixed(1)}" y="${(pad.t + ih - bh).toFixed(1)}" width="${(bw - 2).toFixed(1)}" height="${Math.max(bh, c ? 1.5 : 0).toFixed(1)}" rx="2.5" fill="#e4ddcd"/>`;
  }).join("");
  const mk = marks.filter((m) => m.x != null).map((m, i) => {
    const x = Math.min(Math.max(xOf(m.x), pad.l + 2), w - pad.r - 2);
    const anchor = x > w - 90 ? "end" : x < 90 ? "start" : "middle";
    return `<line x1="${x}" x2="${x}" y1="${pad.t - 4}" y2="${pad.t + ih}" stroke="${m.color}" stroke-width="2" ${m.dash ? 'stroke-dasharray="3 3"' : ""}/>
      <circle cx="${x}" cy="${pad.t - 6}" r="4" fill="${m.color}"/>
      <text x="${x}" y="${(i % 2 ? 11 : 11)}" text-anchor="${anchor}" font-size="11" fill="${m.color}" font-weight="600">${esc(m.label)}</text>`;
  }).join("");
  return raw(`<svg viewBox="0 0 ${w} ${hgt}" role="img" aria-label="distribution of ${esc(xlabel)}">
    <line x1="${pad.l}" x2="${w - pad.r}" y1="${pad.t + ih}" y2="${pad.t + ih}" stroke="${LINE}"/>${bars}${mk}
    <text x="${pad.l}" y="${hgt - 7}" font-size="11" fill="${INK3}">${n0(h.min)}</text>
    <text x="${w - pad.r}" y="${hgt - 7}" font-size="11" fill="${INK3}" text-anchor="end">${n0(h.max)} ${esc(xlabel)}</text></svg>`);
}

/** Step line: how many jobs are still ahead of you as time passes. pts = [[epoch,count],...] */
export function drainChart(pts, { w = 560, hgt = 170, now, startAt } = {}) {
  if (!pts || pts.length < 2) return raw("");
  const pad = { l: 38, r: 14, t: 14, b: 26 }, iw = w - pad.l - pad.r, ih = hgt - pad.t - pad.b;
  const t0 = pts[0][0], t1 = pts[pts.length - 1][0];
  const ymax = Math.max(...pts.map((p) => p[1]), 1);
  const X = (t) => pad.l + ((t - t0) / (t1 - t0 || 1)) * iw, Y = (c) => pad.t + ih - (c / ymax) * ih;
  let d = `M${X(pts[0][0])},${Y(pts[0][1])}`;
  for (let i = 1; i < pts.length; i++) d += ` L${X(pts[i][0]).toFixed(1)},${Y(pts[i][1]).toFixed(1)}`;
  const area = d + ` L${X(t1)},${pad.t + ih} L${X(t0)},${pad.t + ih} Z`;
  const ticks = [0, 0.5, 1].map((f) => Math.round(ymax * f));
  const hrs = (t1 - t0) / 3600, xt = [0, 0.25, 0.5, 0.75, 1];
  const marker = startAt && startAt <= t1 ? `<line x1="${X(startAt)}" x2="${X(startAt)}" y1="${pad.t}" y2="${pad.t + ih}" stroke="#e57a24" stroke-width="2"/>
    <circle cx="${X(startAt)}" cy="${Y(0)}" r="5" fill="#e57a24"/><text x="${Math.min(X(startAt), w - 70)}" y="${pad.t + 10}" font-size="11" fill="#9a4a0c" font-weight="600">you start</text>` : "";
  return raw(`<svg viewBox="0 0 ${w} ${hgt}" role="img" aria-label="jobs ahead of you over time">
    ${ticks.map((v) => `<line x1="${pad.l}" x2="${w - pad.r}" y1="${Y(v)}" y2="${Y(v)}" stroke="${LINE}"/><text x="${pad.l - 6}" y="${Y(v) + 4}" font-size="11" fill="${INK3}" text-anchor="end">${n0(v)}</text>`).join("")}
    <path d="${area}" fill="#f3e4d3" opacity=".7"/><path d="${d}" fill="none" stroke="#e57a24" stroke-width="2.2" stroke-linejoin="round"/>${marker}
    ${xt.map((f) => `<text x="${pad.l + f * iw}" y="${hgt - 8}" font-size="11" fill="${INK3}" text-anchor="${f === 0 ? "start" : f === 1 ? "end" : "middle"}">${f === 0 ? "now" : "+" + dur(hrs * 60 * f)}</text>`).join("")}</svg>`);
}

/** 30 days of usage, raw (pale) and decayed (solid), newest on the right. */
export function usageChart(buckets, { w = 620, hgt = 190 } = {}) {
  const days = buckets.length, pad = { l: 40, r: 10, t: 12, b: 28 }, iw = w - pad.l - pad.r, ih = hgt - pad.t - pad.b;
  const max = Math.max(...buckets.map((b) => b.raw), 1), bw = iw / days;
  const bars = buckets.slice().reverse().map((b, i) => {
    const x = pad.l + i * bw, rh = (b.raw / max) * ih, dh = (b.decayed / max) * ih;
    return `<rect x="${x + 1.5}" y="${pad.t + ih - rh}" width="${bw - 3}" height="${rh}" rx="2.5" fill="#efe3d3"><title>${days - 1 - i} days ago: ${n0(b.raw)} billing-hours used</title></rect>
      <rect x="${x + 1.5}" y="${pad.t + ih - dh}" width="${bw - 3}" height="${dh}" rx="2.5" fill="#e57a24"><title>still counts as ${n0(b.decayed)} after decay</title></rect>`;
  }).join("");
  return raw(`<svg viewBox="0 0 ${w} ${hgt}" role="img" aria-label="usage history">
    ${[0, 0.5, 1].map((f) => `<line x1="${pad.l}" x2="${w - pad.r}" y1="${pad.t + ih - f * ih}" y2="${pad.t + ih - f * ih}" stroke="${LINE}"/><text x="${pad.l - 6}" y="${pad.t + ih - f * ih + 4}" font-size="11" fill="${INK3}" text-anchor="end">${n0(max * f)}</text>`).join("")}
    ${bars}<text x="${pad.l}" y="${hgt - 8}" font-size="11" fill="${INK3}">${days} days ago</text><text x="${w - pad.r}" y="${hgt - 8}" font-size="11" fill="${INK3}" text-anchor="end">today</text></svg>`);
}

/** Horizontal bars for fair-share levels; value 1 = exactly on share. Log scale. */
export function levelBars(items, { max = 8 } = {}) {
  const sc = (v) => { if (v == null) return 1; const l = Math.log2(Math.min(Math.max(v, 1 / max), max)); return (l + Math.log2(max)) / (2 * Math.log2(max)); };
  return raw(items.map((it) => `<div class="hbar ${it.me ? "me" : ""}"><span class="nm" title="${esc(it.name)}">${esc(it.name)}</span>
    <span class="tr"><i style="width:${(sc(it.value) * 100).toFixed(1)}%;background:${it.me ? "#e57a24" : "#d9d1bf"}"></i>
    <i style="left:50%;width:1px;background:#8d867b;border-radius:0;opacity:.5"></i></span>
    <span class="num faint">${it.value == null ? "idle" : it.value >= 100 ? "100+" : it.value.toFixed(2)}</span></div>`).join(""));
}
