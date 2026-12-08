import { $, esc, setHTML, n0, api } from "./util.js";
import { S } from "./state.js";

let glossary = null;
document.addEventListener("input", (e) => { if (e.target.id === "gsearch") filter(e.target.value); });
function filter(q) {
  q = q.toLowerCase();
  document.querySelectorAll("#gl dt").forEach((dt) => { const dd = dt.nextElementSibling, hit = !q || (dt.textContent + dd.textContent).toLowerCase().includes(q); dt.classList.toggle("hidden", !hit); dd.classList.toggle("hidden", !hit); });
}
export function renderGuide() {
  const w = S.cluster.weights, c = S.cluster;
  setHTML($("#guide"), `<div class="sec-head"><span class="eyebrow">07 · Guide</span><h2>How Slurm decides, in one page</h2><p>Everything above comes down to this.</p></div>
    <div class="grid g2"><div class="card"><h3>The formula on ${esc(c.name)}</h3><div class="sub">Slurm's <code>priority/multifactor</code> plugin, with this cluster's weights.</div>
      <p class="mono" style="line-height:1.9">priority = <br>&nbsp; ${n0(w.fairshare)} × fair-share<br>+ ${n0(w.age)} × age <span class="faint">(of ${n0(c.max_age_days)} days)</span><br>+ ${n0(w.jobsize)} × job size<br>+ ${n0(w.qos)} × QOS<br>+ ${n0(w.partition)} × partition factor</p>
      <p class="muted">Every factor is a number between 0 and 1. The result is only used to <b>order</b> waiting jobs. Higher goes first.</p></div>
    <div class="card"><h3>Ways to start sooner</h3><div class="sub">Ordered by how much they usually help.</div>
      <ol class="story"><li><b>Ask for what you need, not more.</b> Smaller memory, fewer cores and fewer GPUs fit into more gaps.</li>
      <li><b>Request a shorter time limit.</b> Under 1 hour, 24 hours and 72 hours are the QOS boundaries; short jobs also backfill easily.</li>
      <li><b>Spread over time.</b> Heavy recent use lowers your group's fair share, and it recovers with a ${n0(c.half_life_days)}-day half-life.</li>
      <li><b>Use job arrays</b> with a throttle (<code>--array=1-100%10</code>) instead of hundreds of separate submissions.</li>
      <li><b>Check the What if tool</b> before submitting to compare partitions and requests.</li></ol></div></div>
    <div class="grid g2" style="margin-top:18px"><div class="card"><h3>See it from the command line</h3><div class="sub">The same data this page reads.</div>
      <p><code>squeue -u $USER --start</code> your jobs and Slurm's planned start times</p><p><code>sprio -u $USER -l</code> each priority factor of your pending jobs</p>
      <p><code>sshare -u $USER</code> your fair-share standing</p><p><code>sacct -u $USER -S now-7days</code> what ran recently</p><p><code>gfree</code> free GPUs by model, with the directive to request each</p></div>
    <div class="card"><h3>How good are the start-time estimates?</h3><div class="sub">Honest answer.</div>
      <p class="muted">The estimate replays Slurm's own backfill logic on today's queue, treating every job as if it runs for its full time limit. Checked against the start times Slurm itself had planned for waiting jobs, about 4 in 10 agreed within 30 minutes and 6 in 10 within 2 hours; the model tends to be a little early. Real waits are usually shorter than planned because jobs often finish before their limit, and longer if higher-priority jobs arrive after you. Treat it as a guide, not a promise.</p></div></div>
    <div class="card" style="margin-top:18px"><div class="toolbar"><div><h3>What the waiting reasons mean</h3><div class="sub" style="margin:0">The "Reason" column of <code>squeue</code>, translated.</div></div><input id="gsearch" class="srch" placeholder="Search reasons…"></div><dl class="glossary" id="gl"><div class="sk" style="height:80px"></div></dl></div>`);
  if (glossary) fill(); else api("guide").then((g) => { glossary = g.reasons; fill(); }).catch(() => {});
}
function fill() {
  const el = $("#gl"); if (!el || !glossary) return;
  el.innerHTML = Object.values(glossary).map((r) => `<dt>${esc(r.code)} <span class="faint" style="font-weight:400">· ${esc(r.title)}</span></dt><dd>${esc(r.plain)} <span class="faint">${esc(r.traffic)}</span></dd>`).join("");
}
