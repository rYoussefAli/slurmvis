import { $, $$, html, raw, esc, setHTML, api, n0, n1, pct, dur, durSec, clock, ago, inWait, gb, hms, initials, debounce, showTip, hideTip, FACTOR_COLORS, FACTOR_LABELS } from "./util.js";
import { S, label } from "./state.js";
import { miniBar, histogram } from "./charts.js";
import { renderScene, carTip } from "./traffic.js";
import { renderFairshare } from "./fairshare.js";
import { initWhatIf, renderWhatIf } from "./whatif.js";
import { renderPartitions } from "./partitions.js";
import { renderGuide } from "./guide.js";
import { renderLookup, initLookup } from "./lookup.js";

const REFRESH_MS = 45000;
let lastOk = 0;

// ============================================================ header
function renderWho() {
  const cl = S.cluster;
  setHTML($("#brand-sub"), esc("Princeton Research Computing" + (cl ? " · " + cl.name : "")));
  const viewing = S.user !== S.me;
  setHTML($("#who"), html`
    <span class="fresh" id="fresh"><span class="dot" id="fdot"></span><span id="ftxt">live</span></span>
    <div class="userchip" id="chip" tabindex="0" role="button" aria-haspopup="true" title="${viewing ? "Viewing another user. Click to change." : "Detected automatically from your session. Click to view another user."}">
      <span class="avatar">${initials(S.user)}</span>
      <span class="t"><b>${S.user}</b><small>${viewing ? "viewing another user" : "you"}</small></span><span class="chev">▾</span>
    </div>
    <div class="pop hidden" id="pop">
      <h4>View a different user</h4>
      <input id="usearch" placeholder="Type a NetID…" autocomplete="off" spellcheck="false">
      <div class="sugg" id="sugg"></div>
      <div class="foot"><span>${viewing ? raw(`<button class="link" data-act="me">Back to ${esc(S.me)}</button>`) : raw(`<span class="faint">You are viewing yourself</span>`)}</span>
        <label class="faint" style="cursor:pointer"><input type="checkbox" id="anon" ${S.anon ? "checked" : ""}> hide others' NetIDs</label></div>
    </div>`);
  if (S.strict) $("#chip").style.pointerEvents = "none";
}
function tickFresh() {
  const el = $("#ftxt"); if (!el || !S.cluster) return;
  const age = Date.now() / 1000 - S.cluster.taken_at;
  el.textContent = ago(S.cluster.taken_at);
  $("#fdot").classList.toggle("stale", age > 180);
}
async function searchUsers(q) {
  try { const r = await api("users?q=" + encodeURIComponent(q)); setHTML($("#sugg"), r.users.length ? r.users.map((u) => `<button data-user="${esc(u)}"><span>${esc(u)}</span><span class="faint">view</span></button>`).join("") : `<div class="faint" style="padding:8px">No match</div>`); } catch (e) { /* ignore */ }
}
document.addEventListener("click", (e) => {
  const chip = e.target.closest("#chip"), pop = $("#pop");
  if (chip && pop) { pop.classList.toggle("hidden"); if (!pop.classList.contains("hidden")) { $("#usearch").focus(); searchUsers(""); } return; }
  if (pop && !e.target.closest("#pop")) pop.classList.add("hidden");
  const u = e.target.closest("[data-user]"); if (u) { pop?.classList.add("hidden"); switchUser(u.dataset.user); }
  if (e.target.closest("[data-act=me]")) { pop?.classList.add("hidden"); switchUser(S.me); }
});
document.addEventListener("input", debounce((e) => { if (e.target.id === "usearch") searchUsers(e.target.value.trim()); }, 160));
document.addEventListener("keydown", (e) => { if (e.target.id === "usearch" && e.key === "Enter") { const v = e.target.value.trim(); if (v) { $("#pop").classList.add("hidden"); switchUser(v); } } if (e.key === "Escape") $("#pop")?.classList.add("hidden"); });
document.addEventListener("change", (e) => { if (e.target.id === "anon") { S.anon = e.target.checked; localStorage.setItem("anon", S.anon ? "1" : "0"); renderAll(); } });

// ============================================================ overview
function focusJob() {
  const p = S.data?.pending || [];
  return p.find((j) => j.rank && j.id === S.data.summary.best_job) || p[0] || null;
}
function verdict() {
  const d = S.data, u = S.user, who = u === S.me ? "Your" : esc(u) + "'s";
  if (!d.known) return raw(`I can't find <b>${esc(u)}</b> in Slurm's accounting. Check the NetID.`);
  const f = focusJob();
  if (f && f.rank) {
    const st = f.slurm_start || f.sim?.start, src = f.slurm_start ? "Slurm plans" : "The model expects";
    return raw(`${who} next job to start is <b>#${esc(f.label)}</b>, <b>#${n0(f.rank.rank)} of ${n0(f.rank.total)}</b> in line for <b>${esc(f.rank.partition)}</b>. ` +
      (st ? `${src} it to start around <b>${esc(clock(st))}</b> (in ${esc(inWait(st, S.cluster.taken_at))}).` : f.sim?.status === "limit" ? `Slurm only plans ten jobs per user per partition, so it will be planned once earlier ones start.` : `It's beyond the ${n0(S.cluster.bf.window_min / 1440)}-day planning window, so there's no start estimate yet.`));
  }
  if (f) return raw(`${who} job <b>#${esc(f.label)}</b> isn't in line right now: <b>${esc(f.reason.title.toLowerCase())}</b>. ${esc(f.reason.plain)}`);
  if (d.running.length) return raw(`Everything ${u === S.me ? "you've" : "they've"} submitted is running. Nothing is waiting.`);
  return raw(`${u === S.me ? "You have" : esc(u) + " has"} nothing in the queue right now. Try the <a href="#whatif">What if</a> tool to see where a new job would land.`);
}
function renderOverview() {
  const d = S.data, w = S.cluster.weights, f = focusJob();
  const pend = d.summary.pending, kinds = d.counts || {};
  const waitSub = [kinds.queued || kinds.front || kinds.ready ? `${(kinds.queued || 0) + (kinds.front || 0) + (kinds.ready || 0)} in line` : "", kinds.held ? `${kinds.held} on hold` : "", kinds.limit ? `${kinds.limit} at a limit` : "", kinds.waiting ? `${kinds.waiting} waiting` : "", kinds.stuck ? `${kinds.stuck} stuck` : ""].filter(Boolean).join(" · ");
  const runC = d.running.reduce((a, j) => a + j.cpus, 0), runG = d.running.reduce((a, j) => a + j.gpus, 0);
  const fsV = d.fairshare.value, tot = w.age + w.fairshare + w.qos + w.jobsize;
  const sc = S.traffic ? renderScene(S.traffic, { compact: true, selectedId: f?.id, anon: S.anon }) : null;
  setHTML($("#overview"), html`
    <div class="hero">
      <div>
        <span class="eyebrow">Overview${S.user !== S.me ? " · " + S.user : ""}</span>
        <h1>${S.user === S.me ? "Hello" : "Looking at"} <em>${S.user}</em>.<br>Here is where ${S.user === S.me ? "your" : "their"} jobs stand.</h1>
        <p class="verdict">${verdict()}</p>
        <div class="stats">
          <div class="stat"><div class="k">Running</div><div class="v num">${n0(d.running.length)}</div><div class="s">${d.running.length ? n0(runC) + " cores" + (runG ? ", " + runG + " GPU" : "") : "none right now"}</div></div>
          <div class="stat"><div class="k">Waiting</div><div class="v num">${n0(pend)}</div><div class="s">${waitSub || "none"}</div></div>
          <div class="stat"><div class="k">Fair share</div><div class="v num">${d.fairshare.percentile == null ? "–" : pct(d.fairshare.percentile)}</div><div class="s">${d.fairshare.percentile == null ? "no association" : "of users rank below you"}</div></div>
          <div class="stat"><div class="k">Place in line</div><div class="v num">${f?.rank ? "#" + n0(f.rank.rank) : "–"}</div><div class="s">${f?.rank ? "of " + n0(f.rank.total) + " in " + f.rank.partition : "not in line"}</div></div>
        </div>
      </div>
      <div class="scene-card">
        ${sc ? sc.svg : raw(`<div class="sk" style="height:250px;margin:0"></div>`)}
        <div class="cap"><b>Think of the cluster as a garage.</b> Each car is a waiting job; ${S.user === S.me ? "yours" : "theirs"} ${f ? "is" : "would be"} orange. The gate opens in priority order, not arrival order. <a href="#traffic">See the full picture</a>.</div>
      </div>
    </div>
    <div class="card" style="margin-top:22px">
      <div class="toolbar" style="margin:0"><h3>What decides your place in line</h3><span class="faint" style="font-size:13px">Priority = the sum of five parts. Bar widths are their maximum weights on ${esc(S.cluster.name)}.</span></div>
      <div class="formula">${raw(["fairshare", "age", "jobsize", "qos"].map((k) => `<i class="c-${k}" style="width:${(w[k] / tot) * 100}%" title="${FACTOR_LABELS[k]}: up to ${n0(w[k])}"></i>`).join(""))}</div>
      <div class="legend">${raw(["fairshare", "age", "jobsize", "qos"].map((k) => `<span><i class="sw c-${k}"></i><b>${FACTOR_LABELS[k]}</b> up to ${n0(w[k])}</span>`).join("") + `<span><i class="sw c-partition"></i><b>Partition</b> usually ~${n0(w.partition)}</span>`)}</div>
    </div>`);
  bindScene($("#overview"), S.traffic, { compact: true, selectedId: f?.id });
}

// ============================================================ queue
const KIND_CHIP = { queued: ["info", "in line"], front: ["ok", "next up"], ready: ["info", "just arrived"], held: ["warn", "on hold"], waiting: ["warn", "waiting"], limit: ["warn", "at a limit"], stuck: ["bad", "needs a fix"], maint: ["warn", "nodes unavailable"], other: ["", "pending"] };
function startCell(j) {
  if (j.state === "RUNNING") return raw(`<div>Running</div><div class="faint" style="font-size:12px">ends ${esc(clock(j.end))}</div>`);
  if (!j.reason.competes) return raw(`<span class="faint">not scheduled yet</span>`);
  const t = j.slurm_start || j.sim?.start;
  if (t) return raw(`<div><b>${esc(clock(t))}</b></div><div class="faint" style="font-size:12px">in ${esc(inWait(t, S.cluster.taken_at))} · ${j.slurm_start ? "Slurm's plan" : "model"}</div>`);
  const st = j.sim?.status;
  return raw(`<span class="faint" style="font-size:12.5px">${st === "limit" ? "Not planned yet:<br>10 jobs per user per partition" : "Later than the " + n0(S.cluster.bf.window_min / 1440) + "-day window"}</span>`);
}
function resChips(j) { return `<div class="chips">${[j.nodes > 1 ? j.nodes + " nodes" : "", j.cpus + " cores", gb(j.mem_gb), j.gpus ? j.gpus + " GPU" : "", j.timelimit_min ? dur(j.timelimit_min) : ""].filter(Boolean).map((x) => `<span class="chip">${esc(x)}</span>`).join("")}</div>`; }
function jobRow(j, scale) {
  const pend = j.state === "PENDING", [cls, txt] = pend ? KIND_CHIP[j.reason.kind] || ["", "pending"] : ["ok", "running"];
  const sel = j.id === S.selId, open = S.expanded.has(j.id);
  let tr = html`<tr class="job ${sel ? "sel" : ""}" data-job="${j.id}">
    <td><div class="id num">${j.label}${j.ntasks > 1 ? raw(` <span class="chip">${n0(j.ntasks)} tasks</span>`) : ""}</div><div class="nm" title="${j.name}">${j.name}</div></td>
    <td>${j.partition}<div class="faint" style="font-size:12px">${j.qos}</div></td>
    <td>${raw(resChips(j))}</td>
    <td><span class="chip ${cls}">${txt}</span>${pend && j.reason.kind !== "queued" && j.reason.kind !== "front" ? raw(`<div class="faint" style="font-size:12px;margin-top:3px">${esc(j.reason.title)}</div>`) : ""}</td>
    <td>${pend && j.priority ? raw(`<div class="num"><b>${n0(j.priority)}</b></div>${miniBar(j.factors, scale)}`) : raw(`<span class="faint">–</span>`)}</td>
    <td>${pend && j.rank ? raw(`<div class="num"><b>#${n0(j.rank.rank)}</b> <span class="faint">of ${n0(j.rank.total)}</span></div><div class="pctbar"><i style="width:${j.rank.percentile * 100}%"></i></div>`) : raw(`<span class="faint">–</span>`)}</td>
    <td>${startCell(j)}</td></tr>`.s;
  if (open || sel && pend && S.expanded.has(j.id)) tr += detailRow(j);
  return tr;
}
function detailRow(j) {
  if (j.state !== "PENDING") return `<tr class="detail"><td colspan="7">${html`<b>Running on</b> <span class="mono">${j.nodelist || "…"}</span>. Started ${clock(j.start)}, ${durSec(j.elapsed_s)} so far.`.s}</td></tr>`;
  const r = j.reason;
  return html`<tr class="detail"><td colspan="7"><div class="detail-grid"><div>
    <h3 style="font-family:var(--serif);font-size:20px;font-weight:500">${r.title}</h3>
    <p class="muted" style="margin-top:6px">${r.plain}</p>
    <div class="analogy"><span class="lbl">In traffic terms</span>${r.traffic}</div>
    <p><b>What you can do.</b> ${r.fix}</p></div>
    <div><div class="chips" style="margin-bottom:10px"><span class="chip">Submitted ${clock(j.submit)}</span><span class="chip">Waited ${durSec(j.wait_s)}</span>${j.dependency ? raw(`<span class="chip warn">${esc(j.dependency)}</span>`) : ""}${j.features ? raw(`<span class="chip">needs ${esc(j.features)}</span>`) : ""}</div>
    ${j.priority ? raw(`<button class="btn primary sm" data-explain="${esc(j.id)}">See the priority breakdown ▸</button> <button class="btn sm" data-lkjob="${esc(j.id)}">Look up this job</button>`) : raw(`<span class="faint">No priority is assigned while a job is held or blocked.</span>`)}</div></div></td></tr>`.s;
}
function renderQueue() {
  const d = S.data, all = [...d.pending, ...d.running];
  const f = S.filter;
  let rows = all.filter((j) => f === "all" || (f === "waiting" && j.state === "PENDING") || (f === "running" && j.state === "RUNNING") || (f === "attention" && j.state === "PENDING" && ["held", "limit", "stuck", "maint"].includes(j.reason.kind)));
  const total = rows.length, shown = S.showAll ? rows : rows.slice(0, 25);
  const scale = Math.max(...d.pending.map((j) => j.priority || 0), 1);
  const nAtt = d.pending.filter((j) => ["held", "limit", "stuck", "maint"].includes(j.reason.kind)).length;
  setHTML($("#queue"), html`
    <div class="sec-head"><span class="eyebrow">01 · My queue</span><h2>Every job, and why it is where it is</h2>
      <p>Click a job to read the reason it is waiting, in plain English. The small bar shows what its priority is made of.</p></div>
    <div class="card" style="padding:18px 18px 8px">
      <div class="toolbar"><div class="seg" id="filters">${raw([["all", "All " + all.length], ["waiting", "Waiting " + d.pending.length], ["running", "Running " + d.running.length], ["attention", "Needs attention " + nAtt]].map(([k, t]) => `<button data-filter="${k}" class="${f === k ? "on" : ""}">${esc(t)}</button>`).join(""))}</div>
        <span class="faint" style="font-size:12.5px">${total > shown.length ? `Showing ${shown.length} of ${n0(total)}` : ""}</span></div>
      ${total ? raw(`<div class="rtable"><table class="table"><thead><tr><th>Job</th><th>Where</th><th>Request</th><th>Status</th><th>Priority</th><th>Place in line</th><th>Expected start</th></tr></thead><tbody>${shown.map((j) => jobRow(j, scale)).join("")}</tbody></table></div>`) :
        raw(`<div class="empty"><b>Nothing here</b>No jobs match this filter.</div>`)}
      ${total > shown.length ? raw(`<div style="text-align:center;padding:12px"><button class="btn sm" id="showall">Show all ${n0(total)}</button></div>`) : ""}
    </div>`);
}
document.addEventListener("click", (e) => {
  const f = e.target.closest("[data-filter]"); if (f) { S.filter = f.dataset.filter; renderQueue(); return; }
  if (e.target.id === "showall") { S.showAll = true; renderQueue(); return; }
  const lk = e.target.closest("[data-lkjob]"); if (lk) { document.dispatchEvent(new CustomEvent("slurmvis:lookup", { detail: { id: lk.dataset.lkjob } })); return; }
  const ex = e.target.closest("[data-explain]"); if (ex) { selectJob(ex.dataset.explain, true); return; }
  const row = e.target.closest("tr.job"); if (row) {
    const id = row.dataset.job; if (S.expanded.has(id)) S.expanded.delete(id); else S.expanded.add(id);
    const j = [...S.data.pending, ...S.data.running].find((x) => x.id === id);
    if (j?.state === "PENDING" && id !== S.selId) selectJob(id, false); else renderQueue();
  }
});

// ============================================================ priority
async function selectJob(id, scroll) {
  S.selId = id; S.detail = null; renderQueue(); renderPriority();
  const j = S.data.pending.find((x) => x.id === id);
  try { S.detail = await api("job/" + id); } catch (e) { S.detail = { error: e.message }; }
  const part = j?.rank?.partition || j?.partition;
  if (part && part !== S.trafficPart) await loadTraffic(part);
  renderPriority(); renderTraffic(); renderOverview();
  if (scroll) $("#priority").scrollIntoView({ behavior: "smooth" });
}
function factorRow(f, maxOverall) {
  const pctW = Math.min(100, (f.value / (f.max || 1)) * 100);
  return html`<div class="factor"><div class="top"><span class="nm"><i class="sw c-${f.key}"></i>${f.label} <span class="an">${f.analogy}</span></span>
    <span class="val"><b>${n0(f.value)}</b> / ${n0(f.max)}</span></div>
    <div class="track"><i class="c-${f.key}" style="width:${pctW}%"></i></div><p>${f.text}</p>${f.tip ? raw(`<div class="tip-line faint" style="font-size:12.5px;margin-top:3px">${esc(f.tip)}</div>`) : ""}</div>`.s;
}
const WHY = { fairshare: "better fair share", age: "waiting longer", qos: "a faster QOS", jobsize: "a bigger request", partition: "a partition bonus", other: "tied or equal" };
function renderPriority() {
  const d = S.data, pend = d.pending.filter((j) => j.priority);
  const head = html`<div class="sec-head"><span class="eyebrow">02 · Priority</span><h2>Why ${S.user === S.me ? "your" : "this"} priority is what it is</h2>
    <p>A job's priority is a single number made of five parts. The higher it is, the earlier it is waved through the gate. Pick a job to see its parts.</p></div>`.s;
  if (!pend.length) {
    setHTML($("#priority"), head + `<div class="card"><div class="empty"><b>No job with a priority yet</b>Priority is only assigned to jobs that are waiting in line. Held jobs and jobs waiting on a dependency have none. Use <a href="#whatif">What if</a> to see what a new job would get.</div></div>`);
    return;
  }
  const dt = S.detail, j = dt?.job || pend.find((x) => x.id === S.selId) || pend[0];
  const sel = `<select id="jobpick" class="srch" style="min-width:300px">${pend.map((x) => `<option value="${esc(x.id)}" ${x.id === (S.selId || pend[0].id) ? "selected" : ""}>#${esc(x.label)} · ${esc(x.partition)} · ${n0(x.priority)} pts · ${esc(x.name.slice(0, 28))}</option>`).join("")}</select>`;
  if (!dt || dt.error) {
    setHTML($("#priority"), head + `<div class="toolbar">${sel}</div><div class="card"><div class="sk" style="height:300px"></div></div>`);
    return;
  }
  const f = j.factors, ex = dt.explain, a = dt.ahead, h = dt.histogram;
  const comp = Object.entries(a.dominant).sort((x, y) => y[1] - x[1]);
  const compTot = comp.reduce((s, [, v]) => s + v, 0) || 1;
  const hist = histogram(h, { marks: [{ x: j.priority, label: "you " + n0(j.priority), color: "#e57a24" }, ...(h.max ? [{ x: h.max, label: "front " + n0(h.max), color: "#5d574f", dash: true }] : []), ...(dt.start_threshold ? [{ x: dt.start_threshold, label: "starting now ≈ " + n0(dt.start_threshold), color: "#5f9d80", dash: true }] : [])] });
  const rung = (x, pos, me) => `<div class="rung ${me ? "me" : ""}"><span class="pos">${pos}</span><span class="who"><span class="avatar sm">${esc(initials(me ? S.user : label(x.user)))}</span><span>${esc(me ? S.user + " (this job)" : label(x.user))}${x.ntasks > 1 ? " ×" + x.ntasks : ""}</span></span><span class="pts">${n0(x.priority)}</span></div>`;
  const aheadN = a.count, top = dt.ladder, near = dt.ladder_near || [];
  const gapN = Math.max(0, aheadN - top.length - near.length);
  const total = f.total;
  setHTML($("#priority"), html`${raw(head)}
    <div class="toolbar">${raw(sel)}<span class="chips"><span class="chip">${j.partition}</span><span class="chip">QOS ${j.qos}</span></span></div>
    <div class="grid g-main">
      <div class="card">
        <div style="display:flex;justify-content:space-between;align-items:flex-end;gap:12px;flex-wrap:wrap;margin-bottom:6px">
          <div><div class="faint" style="font-size:12.5px">Job #${j.label} priority</div><div class="bigtotal num">${n0(total)}<small>points</small></div></div>
          <div class="chips"><span class="chip ok">higher than ${pct(1 - a.count / Math.max(1, h.bins.reduce((x, y) => x + y, 0)))} of waiting jobs</span></div></div>
        <div class="formula" style="margin:10px 0 4px">${raw(ex.map((e) => `<i class="c-${e.key}" style="width:${Math.max(0.6, (e.value / Math.max(total, 1)) * 100)}%" title="${esc(e.label)}"></i>`).join(""))}</div>
        ${raw(ex.map((e) => factorRow(e)).join(""))}
      </div>
      <div style="display:flex;flex-direction:column;gap:18px">
        <div class="card"><h3>Who is ahead of you</h3><div class="sub">${n0(a.count)} jobs from ${n0(a.users)} users and ${n0(a.accounts)} accounts are in front of you in <b>${esc(dt.partition)}</b>.</div>
          ${a.count ? raw(`<div class="compo">${comp.map(([k, v]) => `<i class="c-${k === "other" ? "other" : k}" style="width:${(v / compTot) * 100}%" title="${v} jobs lead mainly through ${WHY[k] || k}">${v / compTot > 0.12 ? n0(v) : ""}</i>`).join("")}</div>
          <div class="legend">${comp.map(([k, v]) => `<span><i class="sw c-${k === "other" ? "other" : k}"></i>${n0(v)} ahead mainly through ${esc(WHY[k] || k)}</span>`).join("")}</div>`) : raw(`<p class="muted">Nobody is ahead of you. You are first in line.</p>`)}
          ${dt.slipped_past ? raw(`<div class="note info" style="margin-top:14px"><b>${n0(dt.slipped_past)} jobs behind you</b> are small enough to slip into gaps right now (backfill), so they may start before you. That does not delay you.</div>`) : ""}
        </div>
        <div class="card"><h3>Where you sit among waiting jobs</h3><div class="sub">Each bar is a band of priorities. Further right = more important.</div>${hist}</div>
      </div>
    </div>
    <div class="card" style="margin-top:18px"><div class="toolbar" style="margin-bottom:8px"><div><h3>The line in front of you</h3><div class="sub" style="margin:0">Top of the line, the jobs just ahead of you, then you.</div></div>
      <span class="faint" style="font-size:12.5px">${S.anon ? "Other users' NetIDs are hidden" : "NetIDs visible"} · change in the user menu</span></div>
      <div class="ladder">${raw(top.map((x, i) => rung(x, "#" + (i + 1))).join("") +
        (gapN > 0 ? `<div class="gap">· · ·  ${n0(gapN)} more  · · ·</div>` : "") +
        near.map((x, i) => rung(x, "#" + (aheadN - near.length + i + 1))).join("") +
        rung({ priority: j.priority, ntasks: 1 }, "#" + n0(a.count + 1), true) +
        dt.ladder_behind.map((x, i) => rung(x, "#" + (a.count + 2 + i))).join(""))}</div></div>`);
}
document.addEventListener("change", (e) => { if (e.target.id === "jobpick") selectJob(e.target.value, false); });

// ============================================================ traffic
async function loadTraffic(part) {
  try { S.traffic = await api("traffic/" + encodeURIComponent(part) + "?user=" + encodeURIComponent(S.user)); S.trafficPart = part; } catch (e) { /* keep old */ }
}
function renderTraffic() {
  const head = html`<div class="sec-head"><span class="eyebrow">04 · Traffic</span><h2>The cluster as a garage and a line of cars</h2>
    <p>Slurm lets jobs in through a gate, highest priority first. The garage on the right is the real partition: each square is a node, greener when emptier. Drag the slider to watch the line drain using the model's predicted start times.</p></div>`.s;
  const parts = S.parts ? S.parts.cards.filter((c) => c.allowed && c.load.nodes && c.name !== "all") : [];
  const opts = parts.map((c) => `<option value="${esc(c.name)}" ${c.name === S.trafficPart ? "selected" : ""}>${esc(c.name)} (${n0(c.pending)} waiting)</option>`).join("");
  const sc = S.traffic ? renderScene(S.traffic, { hours: S.hours, selectedId: S.selId, anon: S.anon }) : null;
  const maxH = Math.round((S.cluster.bf.window_min || 4320) / 60);
  setHTML($("#traffic"), html`${raw(head)}
    <div class="scene-wrap"><div id="scene">${sc ? sc.svg : raw(`<div class="sk" style="height:400px"></div>`)}</div>
      <div class="scene-ctl"><label class="faint">Road <select id="tpart">${raw(opts)}</select></label>
        <button class="btn sm" id="play">${S.playing ? "❚❚ Pause" : "▶ Play time-lapse"}</button>
        <input type="range" id="tlapse" min="0" max="${maxH}" step="0.5" value="${S.hours}" aria-label="time in the future">
        <span class="num" id="tlbl" style="min-width:150px;font-size:13px">${S.hours ? "+" + dur(S.hours * 60) + " from now" : "Right now"}</span></div></div>
    <div class="legend" style="margin-top:12px"><span><b>Vehicle size</b> shows what a job asks for:</span><span>scooter = a few cores</span><span>car</span><span>van</span><span>truck</span><span>bus = whole nodes or many GPUs</span><span>roof box = uses GPUs</span><span><i class="sw" style="background:#e57a24"></i>orange = ${S.user === S.me ? "yours" : "theirs"}</span></div>
    <div class="map">${raw([
      ["Priority", "Who gets waved through first", "The officer at the gate serves the highest-priority car, not the one that arrived first."],
      ["Age", "Patience pays", "The longer a car has waited, the more the officer notices it, up to " + n0(S.cluster.max_age_days) + " days."],
      ["Fair share", "Your road-use record", "Groups that have driven a lot recently go to the back of the queue so everyone gets turns. It fades with a " + n0(S.cluster.half_life_days) + "-day half-life."],
      ["QOS", "Express lanes", "Short trips get a faster lane: test, then short, medium, long."],
      ["Job size", "Bus or scooter?", "A bus needs several spaces side by side, so it gets a small boost; scooters slip into gaps."],
      ["Backfill", "Slipping into gaps", "While a big vehicle waits for enough room, small cars may use the gap if they leave before it's needed."],
    ].map(([a, t, p]) => `<div class="m"><div class="a">${a}</div><h4>${t}</h4><p>${p}</p></div>`).join(""))}</div>`);
  bindScene($("#scene"), S.traffic, { hours: S.hours, selectedId: S.selId });
}
function bindScene(root, data, opts) {
  if (!root || !data) return;
  const sc = renderScene(data, { ...opts, anon: S.anon });
  root.onmousemove = (e) => {
    const g = e.target.closest(".car"); if (!g || g.dataset.i === "-1") return hideTip();
    const it = sc.drawn[+g.dataset.i]; if (!it) return;
    showTip(e, carTip(it.c, it.i, data, sc.label(it.c)));
  };
  root.onmouseleave = hideTip;
  root.addEventListener("mouseover", (e) => { const n = e.target.closest?.(".node"); if (n) showTip(e, n.dataset.u === "down" ? `<b>${esc(n.dataset.n)}</b><br>unavailable` : `<b>${esc(n.dataset.n)}</b><br>${Math.round(+n.dataset.u * 100)}% in use`); });
}
document.addEventListener("change", async (e) => { if (e.target.id === "tpart") { await loadTraffic(e.target.value); renderTraffic(); } });
document.addEventListener("input", (e) => {
  if (e.target.id === "tlapse") { S.hours = +e.target.value; refreshScene(); }
});
document.addEventListener("click", (e) => {
  if (e.target.id !== "play") return;
  if (S.playing) { clearInterval(S.playing); S.playing = null; } else {
    const max = Math.round((S.cluster.bf.window_min || 4320) / 60);
    if (S.hours >= max) S.hours = 0;
    S.playing = setInterval(() => { S.hours = Math.min(max, S.hours + 0.5); $("#tlapse").value = S.hours; refreshScene(); if (S.hours >= max) { clearInterval(S.playing); S.playing = null; $("#play").textContent = "▶ Play time-lapse"; } }, 140);
  }
  $("#play").textContent = S.playing ? "❚❚ Pause" : "▶ Play time-lapse";
});
function refreshScene() {
  if (!S.traffic) return;
  const sc = renderScene(S.traffic, { hours: S.hours, selectedId: S.selId, anon: S.anon });
  setHTML($("#scene"), sc.svg); bindScene($("#scene"), S.traffic, { hours: S.hours, selectedId: S.selId });
  const l = $("#tlbl"); if (l) l.textContent = S.hours ? "+" + dur(S.hours * 60) + " from now" : "Right now";
}

// ============================================================ orchestration
function renderAll() {
  if (!S.data) return;
  renderWho(); renderOverview(); renderLookup(); renderQueue(); renderPriority(); renderFairshare(); renderTraffic(); renderWhatIf(); renderPartitions(); renderGuide(); tickFresh();
}
async function loadUser(first) {
  const u = S.user;
  const [data, parts] = await Promise.all([api("user/" + encodeURIComponent(u)), api("user/" + encodeURIComponent(u) + "/partitions")]);
  if (u !== S.user) return;
  S.data = data; S.parts = parts;
  const pend = data.pending;
  if (!S.selId || !pend.some((j) => j.id === S.selId)) S.selId = data.summary.best_job || (pend.find((j) => j.priority) || {}).id || null;
  const sj = pend.find((j) => j.id === S.selId);
  const part = sj?.rank?.partition || sj?.partition || (data.running[0]?.partition) || (parts.cards.find((c) => c.allowed && c.default)?.name) || "cpu";
  const [detail, fs, traffic] = await Promise.all([
    S.selId ? api("job/" + S.selId).catch(() => null) : null, api("user/" + encodeURIComponent(u) + "/fairshare"),
    api("traffic/" + encodeURIComponent(part) + "?user=" + encodeURIComponent(u)).catch(() => null)]);
  if (u !== S.user) return;
  S.detail = detail; S.fs = fs; S.traffic = traffic; S.trafficPart = traffic ? part : S.trafficPart;
  renderAll(); lastOk = Date.now();
  if (first) { initWhatIf(); initLookup(); }
  api("user/" + encodeURIComponent(u) + "/history").then((h) => { if (u === S.user) { S.hist = h; renderFairshare(); } }).catch(() => {});
}
async function switchUser(u) {
  S.user = u; S.data = null; S.selId = null; S.detail = null; S.hist = null; S.fs = null; S.whatif.result = null; S.expanded.clear(); S.showAll = false;
  setHTML($("#overview"), `<div class="hero"><div><div class="sk" style="height:48px;width:70%"></div><div class="sk" style="height:90px;margin-top:20px"></div></div><div class="sk" style="height:300px"></div></div>`);
  try { await loadUser(true); } catch (e) { setHTML($("#overview"), html`<div class="card empty"><b>Could not load ${u}</b>${e.message}</div>`.s); }
  history.replaceState(null, "", u === S.me ? location.pathname : "?user=" + encodeURIComponent(u));
}
async function boot() {
  let who;
  for (let i = 0; i < 40; i++) { try { who = await api("whoami"); break; } catch (e) { if (!e.loading) throw e; await new Promise((r) => setTimeout(r, 1500)); } }
  S.me = who.user; S.how = who.method; S.cluster = who.cluster; S.strict = who.strict;
  const q = new URLSearchParams(location.search).get("user");
  S.user = q && !S.strict ? q : S.me;
  renderWho();
  await loadUser(true).catch((e) => setHTML($("#overview"), html`<div class="card empty"><b>Something went wrong</b>${e.message}</div>`.s));
  setInterval(tickFresh, 5000);
  setInterval(async () => {
    try { const c = await api("cluster"); S.cluster = c; await loadUser(false); } catch (e) { /* keep showing last data */ }
  }, REFRESH_MS);
  const links = $$("#nav a"), secs = links.map((a) => $(a.getAttribute("href")));
  const io = new IntersectionObserver((es) => { es.forEach((en) => { if (en.isIntersecting) links.forEach((a) => a.classList.toggle("on", a.getAttribute("href") === "#" + en.target.id)); }); }, { rootMargin: "-30% 0px -60% 0px" });
  secs.forEach((s) => s && io.observe(s));
}
document.addEventListener("slurmvis:open", async (e) => { const { user, id } = e.detail; if (user && user !== S.user) await switchUser(user); await selectJob(id, true); });
boot();
export { renderAll, selectJob };
