// The "cars in traffic" scene.  One car = one waiting job; the line is ordered by priority,
// the garage is the partition's real nodes coloured by how full they are.
import { esc, raw, n0, gb, clock, dur } from "./util.js";

const PALETTE = ["#a6bfd6", "#aecdb8", "#e6cf9a", "#cfb0bb", "#c9c3a8", "#d8b9a0", "#9fc4c4"];
const hash = (s) => { let h = 7; for (const c of String(s)) h = (h * 31 + c.charCodeAt(0)) >>> 0; return h; };
const ORANGE = "#e57a24";

// car tuple: [id,user,prio,cpus,gpus,nodes,memGB,mine,start,ntasks,account]
export function kindOf(c) {
  const w = Math.max(c[3] / 24, c[6] / 160, c[4] / 1.5, (c[5] - 1) * 2);
  return w < 0.2 ? "scooter" : w < 0.8 ? "sedan" : w < 2.5 ? "van" : w < 6 ? "truck" : "bus";
}
export const KIND_LABEL = { scooter: "scooter", sedan: "car", van: "van", truck: "truck", bus: "bus" };
const DIM = { scooter: [30, 22], sedan: [58, 27], van: [74, 33], truck: [102, 38], bus: [136, 40] };

function carSvg(c, x, yb, { mine = false, idx = -1, ghost = false, selected = false } = {}) {
  const k = kindOf(c), [w, h] = DIM[k], y = yb - h;
  const body = mine ? ORANGE : PALETTE[hash(c[1]) % PALETTE.length];
  const dark = mine ? "#b85a12" : "#6e6a5f", win = mine ? "#fff4e8" : "#f7f5ef";
  let g = "";
  if (k === "scooter") {
    g = `<rect x="${x + 6}" y="${y + 8}" width="${w - 12}" height="8" rx="4" fill="${body}"/><rect x="${x + w - 12}" y="${y + 1}" width="4" height="12" rx="2" fill="${dark}"/><rect x="${x + 8}" y="${y + 3}" width="9" height="6" rx="3" fill="${dark}" opacity=".7"/>`;
  } else if (k === "truck") {
    g = `<rect x="${x}" y="${y + 3}" width="${w * 0.66}" height="${h - 11}" rx="4" fill="${body}" opacity=".92"/>
         <path d="M${x + w * 0.68},${yb - 8} V${y + 12} Q${x + w * 0.68},${y + 6} ${x + w * 0.74},${y + 6} H${x + w * 0.9} L${x + w},${y + 17} V${yb - 8} Z" fill="${body}"/>
         <path d="M${x + w * 0.76},${y + 10} H${x + w * 0.89} L${x + w * 0.96},${y + 17} H${x + w * 0.76} Z" fill="${win}"/>
         <rect x="${x + 6}" y="${y + 9}" width="${w * 0.66 - 12}" height="3" rx="1.5" fill="#fff" opacity=".45"/>`;
  } else if (k === "bus") {
    g = `<rect x="${x}" y="${y + 2}" width="${w}" height="${h - 9}" rx="8" fill="${body}"/>
         ${Array.from({ length: 6 }, (_, i) => `<rect x="${x + 10 + i * 18}" y="${y + 9}" width="13" height="10" rx="3" fill="${win}"/>`).join("")}
         <rect x="${x + w - 17}" y="${y + 9}" width="9" height="16" rx="2.5" fill="${win}"/>`;
  } else {
    const cab = k === "van" ? 0.12 : 0.22;
    g = `<path d="M${x},${yb - 8} V${y + h * 0.46} Q${x},${y + h * 0.36} ${x + 7},${y + h * 0.36} H${x + w * cab} L${x + w * (cab + .12)},${y + 4} H${x + w * 0.72} L${x + w * 0.84},${y + h * 0.36} H${x + w - 6} Q${x + w},${y + h * 0.36} ${x + w},${y + h * 0.5} V${yb - 8} Z" fill="${body}"/>
         <path d="M${x + w * (cab + .16)},${y + h * 0.33} L${x + w * (cab + .2)},${y + 8} H${x + w * 0.69} L${x + w * 0.78},${y + h * 0.33} Z" fill="${win}"/>`;
  }
  const wheels = k === "scooter" ? [[x + 8, 5], [x + w - 8, 5]] : [[x + w * 0.2, 6], [x + w * 0.8, 6]];
  g += wheels.map(([cx, r]) => `<circle cx="${cx}" cy="${yb - r + 1}" r="${r}" fill="#46423b"/><circle cx="${cx}" cy="${yb - r + 1}" r="${r * 0.4}" fill="#cfc8b8"/>`).join("");
  if (c[4] > 0 && k !== "scooter") g += `<rect x="${x + w * 0.3}" y="${y - 5}" width="${Math.min(22, w * .3)}" height="6" rx="2" fill="${dark}" opacity=".75"/>`;
  const ring = selected ? `<rect x="${x - 4}" y="${y - 8}" width="${w + 8}" height="${h + 10}" rx="9" fill="none" stroke="${ORANGE}" stroke-width="2" stroke-dasharray="4 3"/>` : "";
  return `<g class="car" data-i="${idx}" style="${ghost ? "opacity:.45" : ""}">${ring}${g}</g>`;
}

function widthOf(c) { return DIM[kindOf(c)][0] + 9; }

/** Choose which cars to draw: the front, a window around "you", and counts for the rest. */
function plan(rem, target, budget, compact) {
  const total = rem.length;
  const take = (from, to) => rem.slice(Math.max(0, from), Math.max(0, Math.min(total, to))).map((c, i) => ({ c, i: Math.max(0, from) + i }));
  if (target < 0 || total === 0) {
    const out = []; let used = 0;
    for (let i = 0; i < total && used + widthOf(rem[i]) < budget - 90; i++) { out.push({ c: rem[i], i }); used += widthOf(rem[i]); }
    return { front: out, gap: 0, win: [], tail: Math.max(0, total - out.length) };
  }
  let used = 0; const front = [];
  const frontMax = compact ? budget * 0.3 : budget * 0.33;
  for (let i = 0; i < total && i < 8 && used < frontMax; i++) { front.push({ c: rem[i], i }); used += widthOf(rem[i]); }
  const lastFront = front.length - 1;
  if (target <= lastFront + 3) {                 // contiguous: just draw through the target and two behind
    const out = []; used = 0;
    for (let i = 0; i < total && i <= target + 2 && used + widthOf(rem[i]) < budget - 90; i++) { out.push({ c: rem[i], i }); used += widthOf(rem[i]); }
    return { front: out, gap: 0, win: [], tail: Math.max(0, total - out.length) };
  }
  const gapW = 104, tailW = 70, avail = budget - used - gapW - tailW;
  let before = 3, after = 2, win = take(target - before, target + after + 1), ww = win.reduce((s, x) => s + widthOf(x.c), 0);
  while (ww > avail && (before > 1 || after > 0)) { if (before > 1) before--; else after--; win = take(target - before, target + after + 1); ww = win.reduce((s, x) => s + widthOf(x.c), 0); }
  const gap = Math.max(0, win[0].i - (lastFront + 1));
  return { front, gap, win, tail: Math.max(0, total - (win[win.length - 1].i + 1)) };
}

const UTIL = ["#cfe5d7", "#dfe8c6", "#ecdfaa", "#efc79a", "#e6aa94"];
function garage(nodes, x0, y0, w, h) {
  if (!nodes.length) return { svg: "", open: false, free: 0 };
  const cols = Math.max(4, Math.ceil(Math.sqrt(nodes.length * (w / h))));
  const rows = Math.ceil(nodes.length / cols), cell = Math.min(16, Math.floor(Math.min(w / cols, h / rows)));
  const gx = x0 + (w - cols * cell) / 2, gy = y0 + (h - rows * cell) / 2;
  let free = 0;
  const sorted = nodes.slice().sort((a, b) => a[0].localeCompare(b[0], undefined, { numeric: true }));
  const sq = sorted.map((n, i) => {
    const [name, ct, ca, gt, ga, ok] = n;
    const u = ok ? Math.max(ct ? ca / ct : 0, gt ? ga / gt : 0) : 2;
    if (ok && u < 0.9) free++;
    const col = !ok ? "#dad5c9" : UTIL[Math.min(4, Math.floor(u * 4.999))];
    const x = gx + (i % cols) * cell, y = gy + Math.floor(i / cols) * cell;
    return `<rect class="node" data-n="${esc(name)}" data-u="${ok ? u.toFixed(2) : "down"}" x="${x + 1}" y="${y + 1}" width="${cell - 2}" height="${cell - 2}" rx="2.5" fill="${col}"/>`;
  }).join("");
  return { svg: sq, open: free > 0, free };
}

export function renderScene(d, o = {}) {
  const compact = !!o.compact, W = compact ? 720 : 1200, H = compact ? 236 : 400;
  const lapse = o.hours || 0, now = d.now;
  const rem = d.cars.filter((c) => c[8] == null || c[8] > now + lapse * 3600 + 1);
  const sel = o.selectedId;
  let target = rem.findIndex((c) => c[0] === sel);
  if (target < 0) target = rem.findIndex((c) => c[7]);
  const roadY0 = compact ? 92 : 128, roadH = compact ? 96 : 100, yb = roadY0 + roadH - 22;
  const gateX = compact ? 505 : 905, budget = gateX - 40 - 20;
  const P = plan(rem, target, budget, compact);
  const anon = o.anon;
  const label = (c) => (c[7] ? c[1] : anon ? c[1].slice(0, 1) + "•••" : c[1]);
  const GX = compact ? 548 : 950, GW = compact ? 150 : 214, gar = garage(d.nodes, GX + 6, roadY0 - 30, GW - 12, roadH + 52);
  let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Cars waiting in line for the cluster">
    <defs><pattern id="stripe" width="12" height="12" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="6" height="12" fill="${ORANGE}"/><rect x="6" width="6" height="12" fill="#fff"/></pattern></defs>
    <rect width="${W}" height="${H}" fill="#faf7f0"/>
    <rect x="0" y="${roadY0}" width="${gateX}" height="${roadH}" fill="#e4ded1"/>
    <rect x="0" y="${roadY0}" width="${gateX}" height="3" fill="#d4cdbd"/><rect x="0" y="${roadY0 + roadH - 3}" width="${gateX}" height="3" fill="#d4cdbd"/>
    ${Array.from({ length: compact ? 12 : 22 }, (_, i) => `<rect x="${12 + i * 42}" y="${roadY0 + roadH / 2 - 1.5}" width="22" height="3" rx="1.5" fill="#faf7f0" opacity=".8"/>`).join("")}`;
  // garage + gate
  const gcx = GX + GW / 2;
  s += `<rect x="${GX - 8}" y="${roadY0 - 50}" width="${GW + 16}" height="${roadH + 90}" rx="14" fill="#f1ece0" stroke="#e0d9c8"/>
    <text x="${gcx}" y="${roadY0 - 32}" text-anchor="middle" font-size="${compact ? 10.5 : 12}" fill="#8d867b" font-weight="600" letter-spacing=".08em">${esc((d.partition || "").toUpperCase())} · THE CLUSTER</text>${gar.svg}
    <text x="${gcx}" y="${roadY0 + roadH + 26}" text-anchor="middle" font-size="${compact ? 11 : 12}" fill="#5d574f">${gar.free} of ${d.nodes.length} nodes have room${lapse > 0 ? " (as of now)" : ""}</text>
    <rect x="${gateX - 4}" y="${roadY0 - 8}" width="10" height="${roadH + 16}" rx="3" fill="#3b372f"/>
    ${gar.open ? `<line x1="${gateX + 1}" y1="${roadY0 + 6}" x2="${gateX + 1}" y2="${roadY0 - 56}" stroke="url(#stripe)" stroke-width="8" stroke-linecap="round"/>` :
      `<rect x="${gateX - 16}" y="${roadY0 + 2}" width="9" height="${roadH - 4}" rx="3" fill="url(#stripe)"/>`}`;
  let cx = gateX - 24;
  const drawn = [];
  const put = (list) => list.forEach(({ c, i }) => {
    const w = DIM[kindOf(c)][0]; cx -= w;
    s += carSvg(c, cx, yb, { mine: !!c[7], idx: drawn.length, selected: i === target });
    drawn.push({ c, i });
    if (i === 0 || i === target) {
      const mine = i === target;
      const txt = mine ? `YOU · #${n0(i + 1)}` : "#1";
      const tw = txt.length * 7 + 18;
      s += `<g><rect x="${cx + w / 2 - tw / 2}" y="${yb - DIM[kindOf(c)][1] - 30}" width="${tw}" height="20" rx="10" fill="${mine ? ORANGE : "#3b372f"}"/><text x="${cx + w / 2}" y="${yb - DIM[kindOf(c)][1] - 16}" text-anchor="middle" font-size="11.5" fill="#fff" font-weight="600">${txt}</text></g>`;
    }
    cx -= 9;
  });
  put(P.front);
  if (P.gap > 0) {
    cx -= 4;
    s += `<g><text x="${cx - 50}" y="${yb - 24}" text-anchor="middle" font-size="22" fill="#a9a293" letter-spacing="6">···</text><text x="${cx - 50}" y="${yb - 4}" text-anchor="middle" font-size="12" fill="#5d574f" font-weight="600">${n0(P.gap)} cars</text></g>`;
    cx -= 104;
  }
  put(P.win);
  if (P.tail > 0) s += `<g><text x="${Math.max(36, cx - 30)}" y="${yb - 22}" text-anchor="middle" font-size="12" fill="#5d574f" font-weight="600">+${n0(P.tail)}</text><text x="${Math.max(36, cx - 30)}" y="${yb - 8}" text-anchor="middle" font-size="11" fill="#8d867b">behind</text></g>`;
  s += `<text x="24" y="${roadY0 - 18}" font-size="12" fill="#8d867b" letter-spacing=".1em" font-weight="600">BACK OF THE LINE</text>
        <text x="${gateX - 14}" y="${roadY0 - 18}" font-size="12" fill="#8d867b" letter-spacing=".1em" text-anchor="end" font-weight="600">FRONT · GATE ▸</text>`;
  if (lapse > 0) s += `<text x="24" y="30" font-size="15" fill="${ORANGE}" font-weight="700">In ${dur(lapse * 60)} · ${n0(d.cars.length - rem.length)} cars have entered</text>`;
  else if (!compact) s += `<text x="24" y="30" font-size="14" fill="#5d574f">${n0(rem.length)} jobs are waiting in line for ${esc(d.partition)}${d.mine ? ` · ${n0(d.mine)} ${d.mine === 1 ? "is" : "are"} yours` : ""}</text>`;
  if (!compact) {
    // backfill lane
    const bf = d.starting_now || 0;
    s += `<rect x="0" y="52" width="${gateX}" height="38" fill="#f3efe4"/><text x="24" y="75" font-size="11.5" fill="#8d867b" letter-spacing=".08em" font-weight="600">BACKFILL LANE</text>
      <text x="170" y="75" font-size="12.5" fill="#5d574f">${bf ? n0(bf) + " small jobs are expected to slip into gaps right now, even from the back of the line" : "Nothing is predicted to slip through right now: there are no gaps."}</text>`;
    for (let i = 0; i < Math.min(4, bf); i++) s += carSvg([0, "", 0, 1, 0, 1, 4, 0], gateX - 130 - i * 56, 86, { idx: -1, ghost: false });
    // shoulder
    const pk = d.parked || {}, parts = [];
    if (pk.held) parts.push(`${n0(pk.held)} on hold`); if (pk.waiting) parts.push(`${n0(pk.waiting)} waiting for another job or start time`);
    if (pk.limit) parts.push(`${n0(pk.limit)} at a per-user or group limit`); if (pk.stuck) parts.push(`${n0(pk.stuck)} with a request that cannot run`); if (pk.maint) parts.push(`${n0(pk.maint)} blocked by maintenance/nodes`);
    const sy = roadY0 + roadH + 12;
    s += `<rect x="0" y="${sy}" width="${gateX}" height="${H - sy}" fill="#f3efe4"/><text x="24" y="${sy + 24}" font-size="11.5" fill="#8d867b" letter-spacing=".08em" font-weight="600">PARKED ON THE SHOULDER · not in line</text>
      <text x="24" y="${sy + 46}" font-size="12.5" fill="#5d574f">${parts.length ? esc(parts.join("  ·  ")) : "Nothing is parked: every pending job here is in line."}</text>`;
    for (let i = 0; i < Math.min(5, (pk.held || 0) + (pk.waiting || 0)); i++) s += `<g opacity=".5">${carSvg([0, "", 0, 8, 0, 1, 16, 0], 640 + i * 66, sy + 96, { idx: -1 }).replace('class="car"', 'class="x"')}</g>`;
  }
  s += `</svg>`;
  return { svg: raw(s), drawn, remaining: rem.length, target, label };
}

export function carTip(c, rank, d, label, hours) {
  const k = KIND_LABEL[kindOf(c)];
  const start = c[8] ? `Expected start ${clock(c[8])} <small>(model)</small>` : "No start predicted within the planning window";
  return `<b>${esc(label)}</b>${c[7] ? " · you" : ""}<br>Job ${esc(c[0])}${c[9] > 1 ? ` (+${c[9] - 1} array tasks)` : ""} · #${n0(rank + 1)} in line<br>
    A ${k}: ${c[5] > 1 ? c[5] + " nodes, " : ""}${c[3]} cores, ${gb(c[6])}${c[4] ? ", " + c[4] + " GPU" + (c[4] > 1 ? "s" : "") : ""}<br>Priority ${n0(c[2])}<br>${start}`;
}
