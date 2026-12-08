import { $, html, raw, esc, setHTML, n0, dur, gb, pct } from "./util.js";
import { S } from "./state.js";

document.addEventListener("click", (e) => { const b = e.target.closest("[data-pf]"); if (b) { S.partFilter = b.dataset.pf; renderPartitions(); } });

function hw(c) {
  return c.hardware.kinds.map((k) => `${k.nodes} × ${k.cpus} cores, ${gb(k.mem_gb)}${k.gpus ? ", " + k.gpus + "× " + (k.gpu_type || "GPU") : ""}`).join(" · ") + (c.hardware.n_kinds > c.hardware.kinds.length ? " …" : "");
}
function how(c) {
  if (!c.allowed) return "";
  if (c.name === "gpu") return `No <code>--partition</code> needed: ask for GPUs with <code>--gres=gpu:1</code> and Slurm sends you here.`;
  if (c.name === "gputest") return `Slurm sends GPU jobs of 1 hour or less here automatically. Do not name it.`;
  if (c.name === "cpu") return `The default for jobs with no GPUs. No <code>--partition</code> needed.`;
  return `Add <code>#SBATCH --partition=${esc(c.name)}</code>${c.load.gpus ? " and <code>--gres=gpu:1</code>" : ""}.`;
}
function card(c) {
  const L = c.load, cpuU = L.cpus ? (L.cpus_alloc / L.cpus) * 100 : 0, gpuU = L.gpus ? (L.gpus_alloc / L.gpus) * 100 : 0;
  const tag = c.allowed ? (c.special ? `<span class="chip you">Special access</span>` : `<span class="chip ok">You can use</span>`) : `<span class="chip">Locked</span>`;
  return `<div class="pcard ${c.special && c.allowed ? "special" : ""} ${c.allowed ? "" : "locked"}">
    <header><div><div class="pname">${esc(c.name)}</div><div class="pdesc">${esc(c.description || (c.load.gpus ? "GPU nodes" : "CPU nodes"))}</div></div>${tag}</header>
    <div class="hw">${esc(hw(c))}</div>
    <div><div class="meter-lbl"><span>Cores in use</span><span class="num">${pct(cpuU / 100)}</span></div><div class="meter"><i style="width:${cpuU}%;background:#e8a66f"></i></div>
      ${L.gpus ? `<div class="meter-lbl" style="margin-top:6px"><span>GPUs in use</span><span class="num">${L.gpus_alloc} of ${L.gpus}</span></div><div class="meter"><i style="width:${gpuU}%;background:#92b0cc"></i></div>` : ""}</div>
    <div class="chips"><span class="chip">${n0(c.pending)} waiting</span><span class="chip">${n0(c.running)} running</span><span class="chip">max ${c.max_time_min ? dur(c.max_time_min) : "unlimited"}</span>${c.state !== "UP" ? `<span class="chip bad">${esc(c.state)}</span>` : ""}${c.priority_bonus > 1.5 ? `<span class="chip you">+${n0(c.priority_bonus)} priority</span>` : ""}</div>
    ${c.perks.map((p) => `<div class="perk">${esc(p)}</div>`).join("")}
    ${c.allowed ? c.why_yes.map((p) => `<div class="perk" style="color:var(--ok)">${esc(p)}</div>`).join("") : `<div class="why-no">${esc(c.why_no.join(" "))}</div>`}
    <div class="how faint">${how(c)}</div></div>`;
}
const GROUPS = { ailab: ["ailab", "ailab-p"], pli: ["pli", "pli-p", "pli-c", "pli-lc"], cryoem: ["cryoem"] };
function gpuPanel() {
  const rows = S.cluster.gfree || []; if (!rows.length) return "";
  const allowed = new Set((S.parts?.cards || []).filter((c) => c.allowed).map((c) => c.name));
  const body = rows.map((r) => {
    const usable = !r.restricted || (r.group && (GROUPS[r.group] || [r.group]).some((p) => allowed.has(p)));
    const used = r.total ? ((r.total - r.free) / r.total) * 100 : 0, cls = r.free === 0 ? "bad" : r.free / r.total < 0.1 ? "warn" : "ok";
    return `<tr class="${usable ? "" : "off"}"><td><b>${esc(r.model)}</b></td><td class="num"><span class="chip ${cls}">${n0(r.free)} free</span> <span class="faint">of ${n0(r.total)}</span><div class="meter" style="width:140px"><i style="width:${used}%;background:#92b0cc"></i></div></td>
      <td class="num faint">${r.cores_per_gpu} core${r.cores_per_gpu === 1 ? "" : "s"} · ${r.mem_gb_per_gpu} GB per GPU</td><td>${r.restricted ? (usable ? '<span class="chip you">you have access</span>' : '<span class="chip">restricted</span>') : `<code>${esc(r.directive.replace("#SBATCH ", ""))}</code>`}</td></tr>`;
  }).join("");
  return `<div class="card" style="margin-bottom:18px"><h3>GPUs right now</h3><div class="sub">The same table as the <code>gfree</code> command. Ask for the least powerful GPU that does the job; the per-GPU cores and memory are soft guides.</div>
    <div class="rtable"><table class="cmp"><thead><tr><th>GPU</th><th>Available</th><th>Typical share</th><th>How to ask for it</th></tr></thead><tbody>${body}</tbody></table></div></div>`;
}
export function renderPartitions() {
  const p = S.parts; if (!p) return;
  const mine = p.cards.filter((c) => c.allowed), special = mine.filter((c) => c.special);
  const list = (S.partFilter === "mine" ? mine : p.cards).slice().sort((a, b) => (b.allowed - a.allowed) || (b.special - a.special) || a.name.localeCompare(b.name));
  setHTML($("#partitions"), `<div class="sec-head"><span class="eyebrow">06 · Partitions</span><h2>Where ${S.user === S.me ? "you" : esc(S.user)} can run</h2>
    <p>${S.user === S.me ? "You" : esc(S.user)} can use <b>${mine.length}</b> of ${p.cards.length} partitions${special.length ? `, including <b>${special.length} with special access</b>: ${special.map((c) => esc(c.name)).join(", ")}` : ""}.
    ${p.groups.length ? `Unix groups: ${p.groups.map((g) => `<code>${esc(g)}</code>`).join(" ")}.` : ""} Slurm accounts: ${p.accounts.map((g) => `<code>${esc(g)}</code>`).join(" ") || "none"}.</p></div>
    ${gpuPanel()}<div class="toolbar"><div class="seg"><button data-pf="mine" class="${S.partFilter === "mine" ? "on" : ""}">Available to me</button><button data-pf="all" class="${S.partFilter === "all" ? "on" : ""}">All partitions</button></div></div>
    <div class="pgrid">${list.map(card).join("")}</div>`);
}
