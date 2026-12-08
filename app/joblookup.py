"""Look a job up by id: pending, running or finished, with plain-English findings."""
from __future__ import annotations

import pwd
import re
from typing import Any, Dict, List, Optional

from . import parse

JOB_ID_RE = re.compile(r"^\d{1,12}(_\d{1,9})?$")
SACCT_FIELDS = ("JobID,JobIDRaw,JobName,User,Account,Partition,QOS,State,ExitCode,Reason,Submit,Eligible,Start,End,"
                "ElapsedRaw,Timelimit,TotalCPU,AllocCPUS,ReqMem,MaxRSS,AllocTRES,TRESUsageInAve,NodeList,WorkDir")
SACCT_COLS = [c.lower() for c in SACCT_FIELDS.split(",")]


def cpu_seconds(s: Optional[str]) -> Optional[float]:
    m = parse.parse_duration_min(s) if s else None
    return None if m is None else m * 60.0


def tres_value(s: str, key: str) -> Optional[str]:
    for kv in (s or "").split(","):
        if kv.startswith(key + "="):
            return kv.split("=", 1)[1]
    return None


def req_mem_mb(s: str, cpus: int, nodes: int = 1) -> Optional[float]:
    """sacct ReqMem: ``96G`` per node, ``4000Mc`` per CPU, ``8Gn`` per node."""
    if not s:
        return None
    per_cpu = s.endswith("c")
    mb = parse.parse_mem_mb(s.rstrip("cn"))
    if mb is None:
        return None
    return mb * (cpus if per_cpu else nodes)


def parse_sacct(text: str) -> List[Dict[str, Any]]:
    """Group rows into jobs (main row + its steps)."""
    jobs: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    for r in parse.parse_pipe_table(text, SACCT_COLS):
        raw = r["jobidraw"]
        if not raw:
            continue
        is_step = "." in r["jobid"]
        base = raw.split(".")[0]
        j = jobs.get(base)
        if j is None:
            j = jobs[base] = {"raw": base, "steps": []}
            order.append(base)
        if is_step:
            j["steps"].append(r)
        else:
            j["main"] = r
    return [jobs[k] for k in order if "main" in jobs[k]]


def summarize(j: Dict[str, Any], owner_view: bool) -> Dict[str, Any]:
    m = j["main"]
    tres = parse.parse_tres(m["alloctres"])
    cpus = int(m["alloccpus"] or 0) or tres["cpu"]
    nodes = max(tres["node"], 1)
    rss = [parse.parse_mem_mb(s["maxrss"]) for s in j["steps"] if s["maxrss"]]
    gpuutil = []
    gpumem = []
    for s in j["steps"]:
        u = tres_value(s["tresusageinave"], "gres/gpuutil")
        if u and u.isdigit():
            gpuutil.append(int(u))
        g = tres_value(s["tresusageinave"], "gres/gpumem")
        if g:
            gpumem.append(parse.parse_mem_mb(g) or 0)
    state = m["state"].split(" ")[0]
    cancelled_by = None
    mm = re.match(r"CANCELLED by (\d+)", m["state"])
    if mm:
        try:
            cancelled_by = pwd.getpwuid(int(mm.group(1))).pw_name
        except KeyError:
            cancelled_by = "uid " + mm.group(1)
    st, el = parse.parse_time(m["start"]), parse.parse_time(m["end"])
    elapsed = float(m["elapsedraw"] or 0)
    limit_min = parse.parse_duration_min(m["timelimit"])
    ec = m["exitcode"].split(":") if m["exitcode"] else ["0", "0"]
    return {
        "id": m["jobid"], "raw": j["raw"], "name": m["jobname"], "user": m["user"], "account": m["account"],
        "partition": m["partition"], "qos": m["qos"], "state": state, "state_text": m["state"], "cancelled_by": cancelled_by,
        "exit_code": int(ec[0] or 0), "exit_signal": int(ec[1] or 0) if len(ec) > 1 else 0, "reason": m["reason"],
        "submit": parse.parse_time(m["submit"]), "eligible": parse.parse_time(m["eligible"]), "start": st, "end": el,
        "elapsed_s": elapsed, "limit_min": None if limit_min in (None, float("inf")) else limit_min,
        "cpus": cpus, "gpus": tres["gpu"], "nodes": nodes, "mem_req_mb": req_mem_mb(m["reqmem"], cpus, nodes),
        "mem_peak_mb": max(rss) if rss else None, "cpu_time_s": cpu_seconds(m["totalcpu"]),
        "gpu_util": max(gpuutil) if gpuutil else None, "gpu_mem_mb": max(gpumem) if gpumem else None,
        "nodelist": m["nodelist"] if m["nodelist"] not in ("None assigned", "") else None,
        "workdir": m["workdir"] if owner_view else None,
    }


def parse_sstat(text: str) -> Dict[str, Any]:
    """Aggregate live usage over a running job's steps (``sstat -a -P -n -o JobID,TRESUsageInTot``)."""
    cpu = 0.0
    mem = 0.0
    gpuutil = None
    seen = False
    for line in text.splitlines():
        p = line.split("|")
        if len(p) < 2 or p[0].endswith(".extern"):
            continue
        seen = True
        c = tres_value(p[1], "cpu")
        if c:
            cpu += cpu_seconds(c) or 0.0
        m = tres_value(p[1], "mem")
        if m:
            mem = max(mem, parse.parse_mem_mb(m) or 0.0)
        g = tres_value(p[1], "gres/gpuutil")
        if g and g.isdigit():
            gpuutil = max(gpuutil or 0, int(g))
    return {"cpu_time_s": cpu, "mem_peak_mb": mem or None, "gpu_util": gpuutil} if seen else {}


EXIT_HINTS = {1: "a general error in the script or program", 2: "a command-line or usage error", 126: "a command that could not be run (permissions?)",
              127: "a command that was not found (check module loads and PATH)", 130: "interrupted (Ctrl-C)", 137: "killed (SIGKILL), often by the memory limit",
              139: "a segmentation fault", 143: "terminated (SIGTERM), for example by scancel or the time limit"}


def _f(level: str, title: str, text: str) -> Dict[str, str]:
    return {"level": level, "title": title, "text": text}


def _mb(x: Optional[float]) -> str:
    return "–" if x is None else ("%.1f GB" % (x / 1024.0) if x >= 1024 else "%d MB" % x)


def _dur(sec: float) -> str:
    m = sec / 60.0
    return "%d min" % round(m) if m < 90 else "%.1f h" % (m / 60.0) if m < 2880 else "%.1f days" % (m / 1440.0)


def findings_finished(s: Dict[str, Any]) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    st, el = s["state"], s["elapsed_s"]
    lim = (s["limit_min"] or 0) * 60.0
    if st == "COMPLETED":
        out.append(_f("ok", "Finished successfully", "The job ran to completion (exit code 0)."))
    elif st == "TIMEOUT":
        out.append(_f("bad", "Hit its time limit", "It was stopped after %s, the limit it asked for. Request more time, or have the program save checkpoints so a rerun can resume." % _dur(el)))
    elif st == "OUT_OF_MEMORY":
        out.append(_f("bad", "Ran out of memory", "It was killed for exceeding its memory request of %s%s. Ask for more with --mem, or reduce the program's memory use." % (
            _mb(s["mem_req_mb"]), "; peak seen was %s" % _mb(s["mem_peak_mb"]) if s["mem_peak_mb"] else "")))
    elif st == "FAILED":
        hint = EXIT_HINTS.get(s["exit_code"])
        out.append(_f("bad", "The program failed", "Exit code %d%s. The error is in the job's output file, not in Slurm." % (
            s["exit_code"], " means " + hint if hint else "") + (" It was killed by signal %d." % s["exit_signal"] if s["exit_signal"] else "")))
        if el == 0:
            out.append(_f("warn", "It never really started", "It failed after 0 seconds (reason: %s). Often a missing file, bad directive, or unavailable node." % (s["reason"] or "none")))
    elif st == "CANCELLED":
        who = "you" if s.get("cancelled_by") == s["user"] else (s.get("cancelled_by") or "someone")
        out.append(_f("warn", "Cancelled", "The job was cancelled by %s%s." % (who, " before it started" if not s["start"] else " while it was running")))
    elif st == "NODE_FAIL":
        out.append(_f("warn", "A node failed", "The node it ran on failed. Resubmit it; this is not caused by your script."))
    elif st == "PREEMPTED":
        out.append(_f("warn", "Preempted", "A higher-priority job took its place."))
    if el > 0 and lim and st in ("COMPLETED", "FAILED", "OUT_OF_MEMORY", "CANCELLED") and el < 0.25 * lim and lim >= 3600:
        out.append(_f("info", "The time limit was generous", "It used %s of the %s requested (%d%%). A tighter limit lets the scheduler fit your job into gaps and start sooner." % (_dur(el), _dur(lim), round(100 * el / lim))))
    if s["mem_peak_mb"] and s["mem_req_mb"] and s["mem_req_mb"] >= 8192 and s["mem_peak_mb"] < 0.35 * s["mem_req_mb"] and st != "OUT_OF_MEMORY":
        out.append(_f("info", "Memory was over-requested", "Peak memory was %s of %s requested. Asking for about %s would wait less." % (_mb(s["mem_peak_mb"]), _mb(s["mem_req_mb"]), _mb(max(1024, s["mem_peak_mb"] * 1.5)))))
    if s["cpu_time_s"] and el > 60 and s["cpus"] > 1:
        eff = s["cpu_time_s"] / (el * s["cpus"])
        if eff < 0.5:
            out.append(_f("info", "Many cores sat idle", "On average %d%% of the %d cores were busy. If the program is not parallel, ask for fewer cores; they wait longer than they pay back." % (round(eff * 100), s["cpus"])))
    if s["gpus"] and s["gpu_util"] is not None and s["gpu_util"] < 30 and el > 300:
        out.append(_f("info", "The GPU was mostly idle", "Average GPU utilisation was %d%%. Check data loading (more workers, faster storage) or consider a smaller GPU or a MIG slice." % s["gpu_util"]))
    return out


def findings_running(s: Dict[str, Any], live: Dict[str, Any]) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    lim = (s["limit_min"] or 0) * 60.0
    if lim:
        left = max(0.0, lim - s["elapsed_s"])
        if left < 1800:
            out.append(_f("warn", "Close to its time limit", "About %s left. If it will not finish, it will be stopped at the limit; checkpoint if you can." % _dur(left)))
    if live.get("mem_peak_mb") and s["mem_req_mb"]:
        ratio = live["mem_peak_mb"] / s["mem_req_mb"]
        if ratio > 0.9:
            out.append(_f("bad", "Memory is almost full", "Using %s of %s requested (%d%%). The job may be killed for running out of memory." % (_mb(live["mem_peak_mb"]), _mb(s["mem_req_mb"]), round(ratio * 100))))
    if live.get("cpu_time_s") and s["elapsed_s"] > 600 and s["cpus"] > 1:
        eff = live["cpu_time_s"] / (s["elapsed_s"] * s["cpus"])
        if eff < 0.5:
            out.append(_f("info", "Many cores are idle so far", "About %d%% of the %d cores have been busy. Fewer cores may start sooner next time." % (round(eff * 100), s["cpus"])))
    if s["gpus"] and live.get("gpu_util") is not None and live["gpu_util"] < 30 and s["elapsed_s"] > 600:
        out.append(_f("info", "The GPU looks idle", "GPU utilisation is about %d%%. Check the input pipeline." % live["gpu_util"]))
    if not out:
        out.append(_f("ok", "Running normally", "Nothing unusual in its resource use so far."))
    return out
