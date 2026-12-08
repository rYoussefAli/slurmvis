import { $, $$, html, raw, esc, setHTML, post, debounce, n0, n1, pct, dur, hms, clock, inWait, gb, FACTOR_COLORS, FACTOR_LABELS } from "./util.js";
import { S } from "./state.js";
import { drainChart } from "./charts.js";

const DEF = { partition: "auto", account: "", nodes: 1, cpus: 4, mem_gb: 16, gpus: 0, hours: 4, features: [] };
const TMIN = 10, TMAX = 8640;                       // minutes, log slider
const tFromSlider = (v) => Math.round(TMIN * Math.pow(TMAX / TMIN, v / 100));
const sliderFromT = (m) => Math.round((Math.log(Math.max(m, TMIN) / TMIN) / Math.log(TMAX / TMIN)) * 100);
const PRESETS = [["15 min", 15], ["1 h", 60], ["4 h", 240], ["12 h", 720], ["24 h", 1440], ["3 d", 4320], ["6 d", 8640]];
let built = null;

export function initWhatIf() {
  const f = S.data.pending.find((j) => j.id === S.selId);
  const v = { ...DEF };
  if (f) { v.nodes = f.nodes; v.cpus = Math.max(1, Math.round(f.cpus / f.nodes)); v.mem_gb = Math.max(1, Math.round(f.mem_gb / f.nodes)); v.gpus = Math.round(f.gpus / f.nodes); v.hours = Math.max(0.17, (f.timelimit_min || 240) / 60); }
  S.whatif.values = v; built = null; S.whatif.result = null;
  renderWhatIf(); run();
}

const field = (id, lab, out, ctl) => `<div class="fld"><label for="${id}">${lab}<output id="o-${id}">${out}</output></label>${ctl}</div>`;
function buildForm() {
  const v = S.whatif.values, cards = (S.parts?.cards || []).filter((c) => c.allowed && c.name !== "all" && c.state === "UP");
  const feats = (S.cluster.features?.[v.gpus > 0 ? "gpu" : "cpu"] || []);
  return `<div class="card form"><h3>Describe a job</h3><div class="sub">Change anything; the answer updates live.</div>
    <div class="fld"><label for="wf-part">Partition</label><select id="wf-part" data-k="partition"><option value="auto">Automatic (what Slurm would pick)</option>${cards.map((c) => `<option value="${esc(c.name)}" ${v.partition === c.name ? "selected" : ""}>${esc(c.name)}${c.special ? " ★ special access" : ""}</option>`).join("")}</select></div>
    ${S.data.accounts.length > 1 ? `<div class="fld"><label for="wf-acct">Account</label><select id="wf-acct" data-k="account">${S.data.accounts.map((a) => `<option>${esc(a)}</option>`).join("")}</select></div>` : ""}
    <div class="row2">${field("wf-nodes", "Nodes", v.nodes, `<input type="number" id="wf-nodes" data-k="nodes" min="1" max="64" value="${v.nodes}">`)}${field("wf-gpus", "GPUs per node", v.gpus, `<input type="number" id="wf-gpus" data-k="gpus" min="0" max="8" value="${v.gpus}">`)}</div>
    ${field("wf-cpus", "Cores per node", v.cpus, `<input type="range" id="wf-cpus" data-k="cpus" min="1" max="128" value="${v.cpus}">`)}
    ${field("wf-mem", "Memory per node", gb(v.mem_gb), `<input type="range" id="wf-mem" data-k="mem_gb" min="1" max="1024" value="${v.mem_gb}">`)}
    ${field("wf-time", "Time limit", dur(v.hours * 60), `<input type="range" id="wf-time" data-k="hours" min="0" max="100" value="${sliderFromT(v.hours * 60)}"><div class="presets">${PRESETS.map(([t, m]) => `<button data-preset="${m}">${t}</button>`).join("")}</div>`)}
    <div class="fld" id="wf-feats"><label>Hardware <span class="faint">(optional)</span></label><div class="presets">${feats.map((f) => `<button data-feat="${esc(f)}" class="${v.features.includes(f) ? "on" : ""}">${esc(f)}</button>`).join("")}</div></div>
    <div style="display:flex;gap:8px;flex-wrap:wrap"><button class="btn sm" id="wf-fromjob">Use my selected job</button><button class="btn sm" id="wf-reset">Reset</button></div></div>`;
}
function cmdLine(v, p) {
  const a = ["sbatch", "--nodes=" + v.nodes, "--ntasks=" + v.nodes, "--cpus-per-task=" + v.cpus, "--mem=" + Math.round(v.mem_gb) + "G"];
  if (v.gpus) a.push("--gres=gpu:" + v.gpus);
  a.push("--time=" + hms(v.hours * 60));
  if (p && p.name_explicitly && (v.partition !== "auto" || p.special)) a.push("--partition=" + p.partition);
  if (v.features.length) a.push("--constraint=" + v.features.join("&"));
  return a.join(" ") + " job.sh";
}
function startText(e) {
  if (e.status === "nofit") return ["–", "cannot run here"];
  if (e.start == null) return ["later than " + n0(S.cluster.bf.window_min / 1440) + " days", "beyond the planning window"];
  if (e.immediate) return ["right away", "free space exists now"];
  return [clock(e.start), "in " + inWait(e.start, S.whatif.result?.now)];
}
function delta(cur, base, kind) {
  if (base == null || cur == null) return "";
  const d = kind === "rank" ? base - cur : (base - cur) / 60;
  if (Math.abs(d) < (kind === "rank" ? 1 : 5)) return "";
  const good = d > 0, txt = kind === "rank" ? (good ? "▲ " + n0(d) + " places" : "▼ " + n0(-d) + " places") : (good ? "▲ " + dur(d) + " sooner" : "▼ " + dur(-d) + " later");
  return `<span class="delta ${good ? "up" : "down"}">${txt}</span>`;
}
function results() {
  const r = S.whatif.result, v = S.whatif.values;
  if (S.whatif.busy && !r) return `<div class="card"><div class="sk" style="height:300px"></div></div>`;
  if (!r) return "";
  if (r.error) return `<div class="note bad"><b>This request cannot be submitted as written.</b> ${esc(r.error)}</div>`;
  const p = r.primary, e = p.estimate, pr = p.priority, base = S.whatif.baseline;
  const [st, st2] = startText(e);
  const keys = ["fairshare", "age", "jobsize", "qos", "partition"];
  const notes = [...(p.route_notes || []).map((t) => ["info", t]), ...(r.limits || []).map((t) => ["warn", t]),
    ...(e.considered === false ? [["warn", "You already have ten jobs in this partition ahead of this one. Slurm plans at most ten per user per partition, so this one is planned only after earlier ones start."]] : []),
    ...(!p.fits ? [["bad", p.why_not]] : [])];
  const hist = r.history ? `<div class="note info">In the last ${r.history.days} days, jobs like this (${esc(r.history.scope)}) actually waited a median of <b>${dur(r.history.p50_min)}</b>; 9 in 10 started within <b>${dur(r.history.p90_min)}</b>. That is real data from ${n0(r.history.n)} jobs.</div>` : "";
  return `<div class="${S.whatif.busy ? "loading" : ""}">
    ${notes.map(([c, t]) => `<div class="note ${c}">${esc(t)}</div>`).join("")}
    <div class="result-hero">
      <div><div class="k">Estimated priority</div><div class="v num">${n0(pr.total)}</div><div class="s">on <b>${esc(p.partition)}</b> · QOS ${esc(p.qos)}</div></div>
      <div><div class="k">Place in line</div><div class="v num">${p.fits ? "#" + n0(p.rank.rank) : "–"}${p.fits ? delta(p.rank.rank, base?.rank, "rank") : ""}</div><div class="s">${p.fits ? (p.rank.total ? "of " + n0(p.rank.total) + " waiting · ahead of " + pct(p.rank.percentile) : "nobody is waiting here") : ""}</div></div>
      <div><div class="k">Estimated start</div><div class="v" style="font-size:${st.length > 14 ? 24 : 34}px">${esc(st)}${p.fits ? delta(e.start, base?.start, "start") : ""}</div><div class="s">${esc(st2)} · model</div></div></div>
    <div class="grid g2" style="margin-top:18px">
      <div class="card"><h3>What this job would earn</h3><div class="sub">A new job starts with zero age and uses your current fair share (${(r.fairshare || 0).toFixed(2)}).</div>
        <div class="formula" style="height:14px">${keys.map((k) => `<i class="c-${k}" style="width:${Math.max(0.5, (pr[k] / Math.max(pr.total, 1)) * 100)}%"></i>`).join("")}</div>
        <div class="legend">${keys.map((k) => `<span><i class="sw c-${k}"></i>${FACTOR_LABELS[k]} <b class="num">${n0(pr[k])}</b></span>`).join("")}</div>
        <p class="muted" style="margin-top:12px">Age adds about ${n0(S.cluster.weights.age / S.cluster.max_age_days)} points per day of waiting, so a new job always starts behind equally important older jobs.</p></div>
      <div class="card"><h3>The line ahead of you, hour by hour</h3><div class="sub">Jobs ahead of this one that have not yet started (model).</div>${p.curve ? drainChart(p.curve, { startAt: e.start, now: r.now, w: 430, hgt: 190 }).s : '<p class="muted">No forecast available.</p>'}</div></div>
    ${hist}
    <div class="card" style="margin-top:18px"><h3>Which partition is best for this request?</h3><div class="sub">The same request, tried in every partition you can use. The soonest estimated start wins.</div>
      <div class="rtable"><table class="cmp"><thead><tr><th>Partition</th><th>QOS</th><th>Place in line</th><th>Estimated start</th><th></th></tr></thead><tbody>
      ${r.table.map((t) => { const te = t.estimate, [s1] = startText(te), w = te.wait_min; const pos = w == null ? 100 : Math.min(100, (w / (S.cluster.bf.window_min || 4320)) * 100 + 1);
        return `<tr class="${t.best ? "best" : ""} ${t.fits ? "" : "off"}"><td><b>${esc(t.partition)}</b> ${t.special ? '<span class="chip you">special</span>' : ""}${t.best ? ' <span class="chip ok">best</span>' : ""}${t.fits ? "" : `<div class="faint" style="font-size:12px;max-width:260px">${esc(t.why_not)}</div>`}</td>
          <td>${esc(t.qos)}</td><td class="num">${t.fits ? (t.rank.total ? "#" + n0(t.rank.rank) + ' <span class="faint">of ' + n0(t.rank.total) + "</span>" : '<span class="faint">no one waiting</span>') : "–"}</td>
          <td>${t.fits ? `<div>${esc(s1)}</div>` : "–"}</td><td style="width:34%">${t.fits ? `<div class="tl"><i class="${t.best ? "best" : ""}" style="left:${pos}%"></i></div>` : ""}</td></tr>`; }).join("")}</tbody></table></div></div>
    ${r.suggestions.length ? `<div class="card" style="margin-top:18px"><h3>Things that would help</h3><div class="sub">Each change is tried against today's queue.</div>
      ${r.suggestions.map((s) => `<div class="sugg-item"><div><b>${esc(s.text)}</b><div class="faint" style="font-size:12.5px">${s.partition !== p.partition ? "moves you to " + esc(s.partition) + " · " : ""}QOS ${esc(s.qos)} · place #${n0(s.rank)}${s.start ? " · start " + esc(clock(s.start)) : ""}</div></div>
        <span class="chip ok">${[s.minutes_sooner == null || s.minutes_sooner < 1 ? "" : s.minutes_sooner > 1e6 ? "gets a start time" : dur(s.minutes_sooner) + " sooner", s.places_gained > 0 ? n0(s.places_gained) + " places ahead" : ""].filter(Boolean).join(" · ")}</span></div>`).join("")}</div>` : ""}
    <div style="margin-top:18px" class="cmd"><span id="cmdtxt">${esc(cmdLine(v, p))}</span><button id="cpy">Copy</button></div>
    <div style="display:flex;gap:8px;margin-top:12px"><button class="btn sm" id="wf-pin">${base ? "Update baseline" : "Pin as baseline to compare"}</button>${base ? '<button class="btn sm" id="wf-unpin">Clear baseline</button>' : ""}</div></div>`;
}
export function renderWhatIf() {
  if (!S.data || !S.whatif.values) return;
  const head = `<div class="sec-head"><span class="eyebrow">05 · What if</span><h2>Try a different job before you submit it</h2>
    <p>See where a request would land in line, its estimated start, and which partition would serve it best. Smaller memory, fewer nodes or a shorter time limit often changes the answer a lot.</p></div>`;
  if (built !== S.user || !$("#wi-form")) {
    setHTML($("#whatif"), head + `<div class="whatif"><div id="wi-form">${buildForm()}</div><div id="wi-res"></div></div>`); built = S.user;
  }
  setHTML($("#wi-res"), results());
}
async function run() {
  const v = S.whatif.values; S.whatif.busy = true; renderWhatIf();
  try { S.whatif.result = await post("whatif", { user: S.user, partition: v.partition, account: v.account || undefined, nodes: v.nodes, cpus: v.cpus, mem_gb: v.mem_gb, gpus: v.gpus, hours: v.hours, features: v.features }); }
  catch (e) { S.whatif.result = { error: e.message }; }
  S.whatif.busy = false; renderWhatIf();
}
const runSoon = debounce(run, 250);
function sync() {
  const v = S.whatif.values;
  $("#o-wf-nodes") && ($("#o-wf-nodes").textContent = v.nodes); $("#o-wf-gpus") && ($("#o-wf-gpus").textContent = v.gpus);
  $("#o-wf-cpus") && ($("#o-wf-cpus").textContent = v.cpus); $("#o-wf-mem") && ($("#o-wf-mem").textContent = gb(v.mem_gb)); $("#o-wf-time") && ($("#o-wf-time").textContent = dur(v.hours * 60));
  $$("[data-preset]").forEach((b) => b.classList.toggle("on", Math.abs(+b.dataset.preset - v.hours * 60) < 1));
}
document.addEventListener("input", (e) => {
  const k = e.target.dataset?.k; if (!k || !S.whatif.values) return; const v = S.whatif.values;
  if (k === "hours") v.hours = tFromSlider(+e.target.value) / 60;
  else if (k === "partition" || k === "account") v[k] = e.target.value;
  else v[k] = Math.max(0, +e.target.value || 0);
  sync(); runSoon();
});
document.addEventListener("change", (e) => { if (e.target.dataset?.k === "gpus" && built) { built = null; renderWhatIf(); } });
document.addEventListener("click", (e) => {
  const v = S.whatif.values; if (!v) return;
  const pr = e.target.closest("[data-preset]"); if (pr) { v.hours = +pr.dataset.preset / 60; const s = $("#wf-time"); if (s) s.value = sliderFromT(+pr.dataset.preset); sync(); runSoon(); return; }
  const ft = e.target.closest("[data-feat]"); if (ft) { const f = ft.dataset.feat; v.features = v.features.includes(f) ? v.features.filter((x) => x !== f) : [...v.features, f]; ft.classList.toggle("on"); runSoon(); return; }
  if (e.target.id === "wf-reset") { S.whatif.values = { ...DEF, features: [] }; built = null; renderWhatIf(); run(); }
  if (e.target.id === "wf-fromjob") { initWhatIf(); }
  if (e.target.id === "wf-pin") { const p = S.whatif.result?.primary; if (p) { S.whatif.baseline = { rank: p.rank.rank, start: p.estimate.start }; renderWhatIf(); } }
  if (e.target.id === "wf-unpin") { S.whatif.baseline = null; renderWhatIf(); }
  if (e.target.id === "cpy") { navigator.clipboard?.writeText($("#cmdtxt").textContent); e.target.textContent = "Copied"; setTimeout(() => (e.target.textContent = "Copy"), 1200); }
});
