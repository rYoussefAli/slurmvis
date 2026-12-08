import { $, html, raw, esc, setHTML, n0, pct } from "./util.js";
import { S, label } from "./state.js";
import { histogram, usageChart, levelBars } from "./charts.js";

let idx = 0;
document.addEventListener("change", (e) => { if (e.target.id === "fsacct") { idx = +e.target.value; renderFairshare(); } });

function node(n, i, last, parent) {
  const entitled = n.norm_shares || 0, used = n.usage_share || 0, mx = Math.max(entitled, used, 1e-9);
  const over = used > entitled * 1.05;
  return `<div class="tnode ${last ? "me" : ""}"><div class="rail"><b></b><s></s></div><div class="body">
    <div class="hd"><b>${esc(n.is_user ? (n.name === S.user ? n.name + " (you)" : label(n.name)) : n.name)}</b><span>#${n0(n.rank)} of ${n0(n.siblings)} ${n.is_user ? "users" : "accounts"} at this level</span></div>
    <div class="two"><div class="a" style="width:${(entitled / mx) * 100}%"></div><div class="b" style="width:${(used / mx) * 100}%;background:${over ? "#e57a24" : "#8fb9a1"}"></div></div>
    <div class="faint" style="font-size:12px;margin-top:6px">entitled to ${(entitled * 100).toFixed(2)}% of ${esc(parent)} · recently used ${(used * 100).toFixed(2)}% ${n.level_fs == null ? "" : `· ratio ${n.level_fs >= 100 ? "100+" : n.level_fs.toFixed(2)}`}</div></div></div>`;
}

export function renderFairshare() {
  const head = `<div class="sec-head"><span class="eyebrow">03 · Fair share</span><h2>How your group's recent usage affects you</h2>
    <p>Fair share keeps the cluster fair over weeks. Groups that have used more than their share recently are placed lower; groups that have used less are placed higher. It decays with a ${n0(S.cluster.half_life_days)}-day half-life, so it recovers by itself.</p></div>`;
  const fs = S.fs;
  if (!fs || !fs.assocs || !fs.assocs.length) { setHTML($("#fairshare"), head + (fs ? `<div class="card empty"><b>No fair-share record</b>${esc(S.user)} has no Slurm association, so there is no fair-share score.</div>` : `<div class="card"><div class="sk" style="height:260px"></div></div>`)); return; }
  idx = Math.min(idx, fs.assocs.length - 1);
  const a = fs.assocs[idx];
  const sel = fs.assocs.length > 1 ? `<div class="toolbar"><label class="faint">Account <select id="fsacct" class="srch" style="min-width:180px">${fs.assocs.map((x, i) => `<option value="${i}" ${i === idx ? "selected" : ""}>${esc(x.account)}</option>`).join("")}</select></label></div>` : "";
  const hist = histogram({ bins: fs.histogram, min: 0, max: 1, mine: a.fairshare }, { marks: [{ x: a.fairshare || 0, label: "you " + (a.fairshare || 0).toFixed(2), color: "#e57a24" }], xlabel: "fair-share score" });
  const maxU = Math.max(...a.mates.map((m) => m.usage), 1);
  const mates = a.mates.slice(0, 10).map((m) => `<div class="hbar ${m.me ? "me" : ""}"><span class="nm">${esc(m.me ? m.user + " (you)" : label(m.user))}</span><span class="tr"><i style="width:${(m.usage / maxU) * 100}%;background:${m.me ? "#e57a24" : "#d9d1bf"}"></i></span><span class="num faint">${m.fairshare == null ? "" : m.fairshare.toFixed(2)}</span></div>`).join("");
  const sib = levelBars(a.sibling_accounts.map((x) => ({ name: x.account, value: x.level_fs, me: x.me }))).s;
  const h = S.hist;
  let hist30 = `<div class="sk" style="height:200px"></div>`;
  if (h && h.ok) {
    const hl = h.half_life_days, rem = (d) => Math.pow(0.5, d / hl);
    hist30 = `${usageChart(h.buckets).s}<div class="legend" style="margin-top:6px"><span><i class="sw" style="background:#efe3d3"></i>what you ran each day</span><span><i class="sw" style="background:#e57a24"></i>how much of it still counts</span></div>
      <p class="muted" style="margin-top:12px">${h.n_jobs ? `${pct(h.share_last3)} of your counted usage comes from the last 3 days. ` : "No jobs in the last 30 days. "}If you stopped submitting today, what is counted would fall to <b>${pct(rem(7))}</b> in a week, <b>${pct(rem(15))}</b> in ${n0(hl)} days and <b>${pct(rem(30))}</b> in a month.</p>
      ${h.median_wait_min != null ? `<p class="muted">Your jobs in the last 30 days waited a median of <b>${h.median_wait_min < 90 ? Math.round(h.median_wait_min) + " min" : (h.median_wait_min / 60).toFixed(1) + " h"}</b> (90% under ${(h.p90_wait_min / 60).toFixed(1)} h).</p>` : ""}`;
  } else if (h && !h.ok) hist30 = `<p class="muted">Usage history is unavailable (${esc(h.error || "accounting database not reachable")}).</p>`;
  setHTML($("#fairshare"), head + sel + `
    <div class="grid g-main">
      <div class="card"><div style="display:flex;justify-content:space-between;align-items:flex-end;flex-wrap:wrap;gap:10px"><div><div class="faint" style="font-size:12.5px">Fair-share score</div><div class="bigtotal num">${(a.fairshare || 0).toFixed(2)}<small>= ${n0(a.points)} priority points</small></div></div>
        <span class="chip ok">better than ${pct(a.percentile)} of users</span></div>
        <div style="margin-top:12px">${hist.s}</div>
        <ul class="story" style="margin-top:14px">${a.story.map((t) => `<li>${esc(t)}</li>`).join("")}</ul></div>
      <div class="card"><h3>Your place in the tree</h3><div class="sub">Slurm ranks accounts first, then people inside each account (the "Fair Tree" method).</div>
        <div class="tree">${a.chain.filter((n) => n.name !== "root").map((n, i, arr) => node(n, i, i === arr.length - 1, i ? arr[i - 1].name : "the cluster")).join("")}</div>
        <div class="legend"><span><i class="sw" style="background:#d9e6dd"></i>entitled share</span><span><i class="sw" style="background:#8fb9a1"></i>recent use (under share)</span><span><i class="sw" style="background:#e57a24"></i>recent use (over share)</span></div></div>
    </div>
    <div class="grid g3" style="margin-top:18px">
      <div class="card"><h3>Sibling accounts</h3><div class="sub">Ratio of entitled share to recent use. Right of the line = under-using, which helps.</div>${sib}</div>
      <div class="card"><h3>People in your account</h3><div class="sub">Recent usage; number on the right is each person's fair-share score.</div>${mates || '<span class="faint">No other users.</span>'}</div>
      <div class="card"><h3>Your last 30 days</h3><div class="sub">Usage in billing-hours, and how much still counts.</div>${hist30}</div>
    </div>`);
}
