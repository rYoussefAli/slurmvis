// "Look up a job": type a job id, get the right explanation for pending / running / finished jobs.
import { $, html, raw, esc, setHTML, api, n0, pct, dur, durSec, clock, gb, inWait, FACTOR_COLORS } from "./util.js";
import { S } from "./state.js";

const L = { id: "", loading: false, result: null, first: true };
const mb = (x) => (x == null ? "–" : gb(x / 1024));
const NOTE = { ok: "ok", info: "info", warn: "warn", bad: "bad" };

function tile(k, v, s, extra = "") { return `<div class="stat"><div class="k">${k}</div><div class="v num" style="font-size:28px">${v}</div><div class="s">${s || ""}</div>${extra}</div>`; }
function bar(frac, color = "#e57a24", warnAt = 0.9) {
  const f = Math.max(0, Math.min(1, frac)), c = f > warnAt ? "#c3675a" : color;
  return `<div class="track" style="height:9px;margin:10px 0 0"><i style="width:${f * 100}%;background:${c}"></i></div>`;
}
const findings = (list) => (list || []).map((f) => `<div class="note ${NOTE[f.level] || "info"}"><b>${esc(f.title)}.</b> ${esc(f.text)}</div>`).join("");

function pendingView(r) {
  const j = r.job, d = r.detail, rs = j.reason, rk = j.rank, who = r.mine ? "Your" : esc(r.user) + "'s";
  const t = j.slurm_start || j.sim?.start;
  const compete = rs.competes;
  const tiles = [
    tile("Place in line", rk ? "#" + n0(rk.rank) : "–", rk ? `of ${n0(rk.total)} in ${esc(rk.partition)}` : "not in line right now"),
    tile("Priority", j.priority ? n0(j.priority) : "–", j.priority ? "points" : "none while on hold / blocked"),
    tile("Expected start", t ? esc(clock(t)) : "–", t ? `in ${esc(inWait(t, S.cluster.taken_at))} · ${j.slurm_start ? "Slurm's plan" : "model"}` : compete ? "beyond the planning window" : "not scheduled yet"),
    tile("Waiting", durSec(j.wait_s), `submitted ${esc(clock(j.submit))}`)].join("");
  const ex = d?.explain ? `<div class="card flat" style="margin-top:14px"><h3>What its priority is made of</h3><div class="formula" style="margin:10px 0 6px">${d.explain.map((e) => `<i style="width:${Math.max(0.6, (e.value / Math.max(j.priority, 1)) * 100)}%;background:${FACTOR_COLORS[e.key] || "#c4bdb0"}" title="${esc(e.label)}"></i>`).join("")}</div>
    <div class="legend">${d.explain.map((e) => `<span><i class="sw" style="background:${FACTOR_COLORS[e.key] || "#c4bdb0"}"></i>${esc(e.label)} <b class="num">${n0(e.value)}</b></span>`).join("")}</div>
    ${d.ahead.count ? `<p class="muted" style="margin:12px 0 0">${n0(d.ahead.count)} jobs from ${n0(d.ahead.users)} users are ahead of it${d.slipped_past ? `, and ${n0(d.slipped_past)} small jobs behind it may slip in first` : ""}.</p>` : `<p class="muted" style="margin:12px 0 0">Nothing is ahead of it.</p>`}</div>` : "";
  const wh = r.wait_history ? `<div class="note info">Recent jobs like this (${esc(r.wait_history.scope)}) waited a median of <b>${dur(r.wait_history.p50_min)}</b>, 9 in 10 under <b>${dur(r.wait_history.p90_min)}</b>.</div>` : "";
  return `<div class="card"><div class="lk-head"><span class="chip ${compete ? "info" : "warn"}">Pending</span><span class="chip">${esc(j.partition)}</span><span class="chip">QOS ${esc(j.qos)}</span></div>
    <h3 class="lk-title">${who} job is waiting: ${esc(rs.title.toLowerCase())}</h3><p class="muted">${esc(rs.plain)}</p>
    <div class="stats auto" style="margin:16px 0">${tiles}</div>
    <div class="analogy"><span class="lbl">In traffic terms</span>${esc(rs.traffic)}</div><p><b>What you can do.</b> ${esc(rs.fix)}</p>${wh}${ex}
    ${j.priority ? `<div style="margin-top:14px"><button class="btn primary sm" data-open="${esc(r.id)}" data-open-user="${esc(r.user)}">Open the full priority breakdown ▸</button></div>` : ""}</div>`;
}

function runningView(r) {
  const j = r.job, lv = r.live || {}, el = j.elapsed_s || 0, lim = (j.timelimit_min || 0) * 60, left = Math.max(0, lim - el);
  const cpuEff = lv.cpu_time_s && el > 60 && j.cpus ? lv.cpu_time_s / (el * j.cpus) : null;
  const memFrac = lv.mem_peak_mb && j.mem_gb ? lv.mem_peak_mb / (j.mem_gb * 1024) : null;
  const tiles = [
    tile("Time left", lim ? durSec(left) : "–", lim ? `ends ${esc(clock(j.end))}` : "", lim ? bar(el / lim, "#8fb9a1", 0.95) : ""),
    tile("Cores busy", cpuEff == null ? "–" : pct(Math.min(cpuEff, 1)), cpuEff == null ? (r.mine ? "measuring…" : "visible to the owner only") : `of ${j.cpus} allocated`, cpuEff == null ? "" : bar(cpuEff, "#8fb9a1", 2)),
    tile("Memory used", memFrac == null ? "–" : pct(memFrac), memFrac == null ? "" : `${mb(lv.mem_peak_mb)} of ${gb(j.mem_gb)}`, memFrac == null ? "" : bar(memFrac)),
    j.gpus ? tile("GPU busy", lv.gpu_util == null ? "–" : lv.gpu_util + "%", `${j.gpus} GPU${j.gpus > 1 ? "s" : ""} allocated`, lv.gpu_util == null ? "" : bar(lv.gpu_util / 100, "#92b0cc", 2)) : tile("Running on", esc((j.nodelist || "–").split(",")[0]), j.nodes > 1 ? j.nodes + " nodes" : "1 node")].join("");
  return `<div class="card"><div class="lk-head"><span class="chip ok">Running</span><span class="chip">${esc(j.partition)}</span><span class="chip">QOS ${esc(j.qos)}</span></div>
    <h3 class="lk-title">${r.mine ? "Your" : esc(r.user) + "'s"} job is running</h3>
    <p class="muted">Started ${esc(clock(j.start))} on <span class="mono">${esc(j.nodelist || "…")}</span>, ${durSec(el)} so far${lim ? ` of ${dur(j.timelimit_min)} allowed` : ""}.</p>
    <div class="stats auto" style="margin:16px 0">${tiles}</div>${findings(r.findings)}
    ${!r.mine ? `<p class="faint">Live CPU, memory and GPU use are only visible to the job's owner.</p>` : ""}
    <div class="analogy"><span class="lbl">In traffic terms</span>The car is inside the garage and the parking meter is running. ${lim ? `The meter shows ${durSec(left)} left; when it expires the car is towed, finished or not.` : ""}</div></div>`;
}

function finishedView(r) {
  const j = r.job, lim = (j.limit_min || 0) * 60, el = j.elapsed_s || 0;
  const eff = j.cpu_time_s && el > 60 && j.cpus ? j.cpu_time_s / (el * j.cpus) : null;
  const memFrac = j.mem_peak_mb && j.mem_req_mb ? j.mem_peak_mb / j.mem_req_mb : null;
  const ok = j.state === "COMPLETED", bad = ["FAILED", "TIMEOUT", "OUT_OF_MEMORY", "NODE_FAIL"].includes(j.state);
  const tiles = [
    tile("Waited", r.wait_s == null ? "–" : durSec(r.wait_s), j.start ? `before starting ${esc(clock(j.start))}` : "never started"),
    tile("Ran for", durSec(el), lim ? `${pct(el / lim)} of ${dur(j.limit_min)} limit` : "", lim ? bar(el / lim, "#8fb9a1", 0.98) : ""),
    tile("Cores busy", eff == null ? "–" : pct(Math.min(eff, 1)), eff == null ? "" : `of ${j.cpus} allocated`, eff == null ? "" : bar(eff, "#8fb9a1", 2)),
    tile("Peak memory", memFrac == null ? "–" : pct(memFrac), memFrac == null ? "" : `${mb(j.mem_peak_mb)} of ${mb(j.mem_req_mb)}`, memFrac == null ? "" : bar(memFrac)),
  ];
  if (j.gpus) tiles.splice(3, 0, tile("GPU busy", j.gpu_util == null ? "–" : j.gpu_util + "%", `${j.gpus} GPU${j.gpus > 1 ? "s" : ""}`, j.gpu_util == null ? "" : bar(j.gpu_util / 100, "#92b0cc", 2)));
  const steps = [["Submitted", j.submit], ["Started", j.start], ["Ended", j.end]].filter((x) => x[1]);
  const tl = steps.length > 1 ? `<div class="timeline">${steps.map(([k, t], i) => `<div><b>${k}</b><span>${esc(clock(t))}</span></div>${i < steps.length - 1 ? `<div class="seg-t">${i === 0 ? (j.eligible && j.eligible - j.submit > 3600 ? "held " + durSec(j.eligible - j.submit) + ", then waited " + durSec(r.wait_s) : "waited " + durSec(r.wait_s ?? steps[1][1] - t)) : "ran " + durSec(el)}</div>` : ""}`).join("")}</div>` : "";
  const arr = r.array ? `<div class="note info">This id is an array: ${n0(r.array.n)} tasks (${Object.entries(r.array.states).map(([k, v]) => v + " " + k.toLowerCase()).join(", ")}). Showing the first. Look up <b>${esc(r.id)}_N</b> for a specific task.</div>` : "";
  return `<div class="card"><div class="lk-head"><span class="chip ${ok ? "ok" : bad ? "bad" : "warn"}">${esc(j.state.replace(/_/g, " ").toLowerCase())}</span><span class="chip">${esc(j.partition)}</span><span class="chip">QOS ${esc(j.qos)}</span>${j.exit_code ? `<span class="chip">exit ${j.exit_code}${j.exit_signal ? ":" + j.exit_signal : ""}</span>` : ""}</div>
    <h3 class="lk-title">${esc(j.name || "Job " + r.id)} <span class="faint" style="font-weight:400">· ${esc(j.user)}</span></h3>${arr}
    <div class="stats auto" style="margin:16px 0">${tiles.join("")}</div>${tl}${findings(r.findings)}</div>`;
}

function body() {
  if (L.loading) return `<div class="card"><div class="sk" style="height:220px"></div></div>`;
  const r = L.result; if (!r) return "";
  if (!r.found || r.forbidden) return `<div class="card empty"><b>${r.forbidden ? "Not available" : "Not found"}</b>${esc(r.error)}</div>`;
  return r.group === "pending" ? pendingView(r) : r.group === "running" ? runningView(r) : finishedView(r);
}
export function renderLookup() {
  const mine = S.data ? [...S.data.pending.slice(0, 4), ...S.data.running.slice(0, 4)] : [];
  setHTML($("#lookup"), `<div class="sec-head"><span class="eyebrow">Job lookup</span><h2>Got a job number? Paste it here</h2>
    <p>Pending, running or finished, you get what matters for that stage: why it waits and where it stands, how it is using its resources and how much time is left, or how it ended and what to change next time.</p></div>
    <form class="lk-form" id="lkform"><input id="lkid" inputmode="numeric" placeholder="Job ID, for example 18810927 or 18742816_3" value="${esc(L.id)}" autocomplete="off" spellcheck="false"><button class="btn primary" type="submit">Look up</button></form>
    ${mine.length ? `<div class="chips" style="margin:12px 0 18px"><span class="faint" style="font-size:12.5px;align-self:center">${S.user === S.me ? "Your jobs" : esc(S.user) + "'s jobs"}:</span>${mine.map((j) => `<button class="chip" style="cursor:pointer" data-lk="${esc(j.id)}">#${esc(j.label)} · ${j.state === "RUNNING" ? "running" : "waiting"}</button>`).join("")}</div>` : '<div style="height:18px"></div>'}
    <div id="lkres">${body()}</div>`);
}
async function run(id) {
  id = String(id || "").trim().replace(/^#/, ""); if (!id) return;
  L.id = id; L.loading = true; L.result = null; renderLookup();
  try { L.result = await api("lookup/" + encodeURIComponent(id)); } catch (e) { L.result = { found: false, error: e.message }; }
  L.loading = false; renderLookup();
  history.replaceState(null, "", "?job=" + encodeURIComponent(id) + (S.user !== S.me ? "&user=" + encodeURIComponent(S.user) : ""));
}
document.addEventListener("submit", (e) => { if (e.target.id === "lkform") { e.preventDefault(); run($("#lkid").value); } });
document.addEventListener("click", (e) => {
  const c = e.target.closest("[data-lk]"); if (c) run(c.dataset.lk);
  const o = e.target.closest("[data-open]"); if (o) document.dispatchEvent(new CustomEvent("slurmvis:open", { detail: { id: o.dataset.open, user: o.dataset.openUser } }));
});
document.addEventListener("slurmvis:lookup", (e) => { run(e.detail.id); $("#lookup").scrollIntoView({ behavior: "smooth" }); });
export function initLookup() { if (!L.first) return; L.first = false; const j = new URLSearchParams(location.search).get("job"); if (j) { run(j); } }
