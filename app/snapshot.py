"""Collect Slurm state and assemble an immutable-ish ``Snapshot``.

Collection is rate limited (per-command TTLs) so the web page can never hammer
slurmctld, no matter how many people have it open.
"""
from __future__ import annotations

import bisect
import logging
import re
import threading
import time
from collections import defaultdict
from typing import Any, Dict, List, Optional

from . import hostlist, parse, reasons
from .runner import SlurmRunner

log = logging.getLogger("slurmvis.snapshot")

# name -> (argv, ttl seconds, timeout)
COMMANDS = {
    "squeue": (["squeue", "-h", "-a", "-t", "PD,R", "-O", parse.squeue_format_arg()], 0, 60),
    "sprio": (["sprio", "-h", "-o", parse.SPRIO_FORMAT], 0, 30),
    "nodes": (["scontrol", "show", "node", "-o"], 0, 30),
    "sshare": (["sshare"] + parse.SSHARE_ARGS, 120, 60),
    "partitions": (["scontrol", "-a", "show", "partition", "-o"], 300, 30),
    "reservations": (["scontrol", "show", "reservation", "-o"], 120, 30),
    "config": (["scontrol", "show", "config"], 1800, 30),
    "qos": (["sacctmgr", "-nP", "show", "qos", "format=Name,Priority,MaxWall,MaxTRESPU,MaxJobsPU,MaxSubmitPU,GrpTRES,MaxTRES"], 600, 30),
    "sdiag": (["sdiag"], 120, 30),
    "gfree": (["gfree"], 60, 20),     # optional site tool: free GPUs by model
}
OPTIONAL = {"gfree"}
QOS_COLS = ["name", "priority", "maxwall", "maxtres_pu", "maxjobs_pu", "maxsubmit_pu", "grptres", "maxtres"]


def _days(s: str) -> float:
    m = parse.parse_duration_min(s)
    return (m / 1440.0) if m not in (None, float("inf")) else 0.0


class Collector:
    def __init__(self, runner: SlurmRunner):
        self.runner = runner
        self.raw: Dict[str, str] = {}
        self.when: Dict[str, float] = {}
        self.errors: Dict[str, str] = {}
        self.seconds: Dict[str, float] = {}

    def refresh(self) -> None:
        now = time.time()
        for name, (argv, ttl, timeout) in COMMANDS.items():
            if name in self.when and now - self.when[name] < ttl:
                continue
            res = self.runner.run(argv, timeout=timeout)
            self.seconds[name] = res.seconds
            if res.ok or (name == "reservations" and "No reservations" in res.err):
                self.raw[name] = res.out
                self.when[name] = time.time()
                self.errors.pop(name, None)
            elif name in OPTIONAL:
                self.when[name] = time.time() + 600   # tool absent here: do not retry for a while
                self.raw.pop(name, None)
            else:
                self.errors[name] = res.err or "failed"
                self.when[name] = time.time() - ttl + 15  # retry soon, not instantly


class Snapshot:
    """Parsed, joined view of the cluster at one instant."""

    def __init__(self, col: Collector):
        self.taken_at = time.time()
        raw = col.raw
        self.warnings = ["%s: %s" % (k, v) for k, v in col.errors.items()]
        self.timings = dict(col.seconds)
        self.config = parse.parse_config(raw.get("config", ""))
        self.nodes = parse.parse_nodes(raw.get("nodes", ""))
        self.node_by_name = {n["name"]: n for n in self.nodes}
        plist = parse.parse_partitions(raw.get("partitions", ""))
        self.partitions = {p["name"]: p for p in plist}
        self.reservations = parse.parse_reservations(raw.get("reservations", ""))
        self.sdiag = parse.parse_sdiag(raw.get("sdiag", ""))
        self.gfree = parse.parse_gfree(raw.get("gfree", ""))
        self.sshare = parse.parse_sshare(raw.get("sshare", ""))
        self.qos = {r["name"]: r for r in parse.parse_pipe_table(raw.get("qos", ""), QOS_COLS)}
        self._weights()
        self._partition_nodes()
        sprio = parse.parse_sprio(raw.get("sprio", ""))
        self.jobs = parse.parse_squeue(raw.get("squeue", ""))
        self._enrich(sprio)
        self._index()
        self._fairshare_index()

    # ---------------------------------------------------------------- config
    def _weights(self) -> None:
        c = self.config
        g = lambda k, d=0.0: float(re.sub(r"[^\d.]", "", c.get(k, "") or "") or d)
        self.w = {
            "age": g("PriorityWeightAge"), "fairshare": g("PriorityWeightFairShare"),
            "jobsize": g("PriorityWeightJobSize"), "partition": g("PriorityWeightPartition"),
            "qos": g("PriorityWeightQOS"), "assoc": g("PriorityWeightAssoc"),
        }
        self.max_age_days = _days(c.get("PriorityMaxAge", "7-0")) or 7.0
        self.half_life_days = _days(c.get("PriorityDecayHalfLife", "7-0")) or 7.0
        self.flags = [f for f in re.split(r"[,\s]+", c.get("PriorityFlags", "")) if f]
        self.favor_small = c.get("PriorityFavorSmall", "no").lower() in ("yes", "1")
        sp = dict(kv.split("=", 1) for kv in c.get("SchedulerParameters", "").split(",") if "=" in kv)
        gi = lambda k, d: int(sp.get(k, d))
        self.bf = {"window_min": gi("bf_window", 1440), "resolution_s": gi("bf_resolution", 60),
                   "max_job_test": gi("bf_max_job_test", 500), "max_job_user_part": gi("bf_max_job_user_part", 0),
                   "max_job_user": gi("bf_max_job_user", 0)}
        self.cluster_name = c.get("ClusterName", "cluster")
        self.slurm_version = c.get("SLURM_VERSION", "")
        self.private_data = c.get("PrivateData", "none")
        self.max_qos_priority = max([float(q["priority"] or 0) for q in self.qos.values()] or [1.0]) or 1.0
        self.n_nodes = len(self.nodes) or 1
        self.n_cpus = sum(n["cpu_tot"] for n in self.nodes) or 1

    def qos_weighted(self, name: str) -> float:
        q = self.qos.get(name)
        if not q:
            return 0.0
        return self.w["qos"] * float(q["priority"] or 0) / self.max_qos_priority

    def partition_weighted(self, name: str) -> float:
        p = self.partitions.get(name)
        if not p:
            return 0.0
        if "NO_NORMAL_PART" in self.flags:
            return self.w["partition"] * p["priority_factor"]
        mx = max(x["priority_factor"] for x in self.partitions.values()) or 1
        return self.w["partition"] * p["priority_factor"] / mx

    def jobsize_weighted(self, nodes: int, cpus: int) -> float:
        """Slurm's job-size factor: mean of node share and CPU share (inverted if favour-small)."""
        nf, cf = nodes / self.n_nodes, cpus / self.n_cpus
        f = ((1 - nf) + (1 - cf)) / 2 if self.favor_small else (nf + cf) / 2
        return self.w["jobsize"] * min(max(f, 0.0), 1.0)

    # ------------------------------------------------------------ partitions
    def _partition_nodes(self) -> None:
        self.part_nodes: Dict[str, List[str]] = defaultdict(list)
        for n in self.nodes:
            for p in n["partitions"]:
                self.part_nodes[p].append(n["name"])
        names = [p for p, ps in self.partitions.items() if ps["state"] == "UP"]
        sets = {p: set(self.part_nodes.get(p, [])) for p in names}
        self.overlap: Dict[str, List[str]] = {p: [q for q in names if sets[p] & sets[q]] for p in names}

    def partition_load(self, name: str) -> Dict[str, Any]:
        ns = [self.node_by_name[x] for x in self.part_nodes.get(name, []) if x in self.node_by_name]
        out = {"nodes": len(ns), "cpus": 0, "cpus_alloc": 0, "gpus": 0, "gpus_alloc": 0,
               "nodes_idle": 0, "nodes_mixed": 0, "nodes_alloc": 0, "nodes_down": 0,
               "mem_gb_per_node_max": 0, "cpus_per_node_max": 0}
        for n in ns:
            out["cpus"] += n["cpu_tot"]
            out["gpus"] += n["gpu_tot"]
            out["mem_gb_per_node_max"] = max(out["mem_gb_per_node_max"], n["mem_tot_mb"] / 1024)
            out["cpus_per_node_max"] = max(out["cpus_per_node_max"], n["cpu_tot"])
            if not n["usable"]:
                out["nodes_down"] += 1
                continue
            out["cpus_alloc"] += n["cpu_alloc"]
            out["gpus_alloc"] += n["gpu_alloc"]
            if n["cpu_alloc"] == 0 and n["gpu_alloc"] == 0:
                out["nodes_idle"] += 1
            elif n["cpu_alloc"] >= n["cpu_tot"]:
                out["nodes_alloc"] += 1
            else:
                out["nodes_mixed"] += 1
        return out

    # ------------------------------------------------------------------ jobs
    def _enrich(self, sprio: Dict[str, Dict[str, Any]]) -> None:
        now = self.taken_at
        for j in self.jobs:
            t = j["tres"]
            nn = max(j["num_nodes"], t["node"] or 1, 1)
            j["nn"] = nn
            j["cpus"], j["gpus"], j["mem_mb"] = t["cpu"], t["gpu"], t["mem_mb"]
            j["running"] = j["state"] == "RUNNING"
            j["pending"] = j["state"] == "PENDING"
            ex = reasons.explain(j["reason"]) if j["pending"] else None
            j["reason_info"] = ex
            j["schedulable"] = bool(j["pending"] and ex["code"] in reasons.SCHEDULABLE and not j["reservation"])
            pr = sprio.get(j["id"]) if j["pending"] else None
            j["prio"] = pr
            j["priority"] = pr["priority"] if pr else 0.0
            if j["pending"]:
                since = j["eligible"] or j["submit"] or now
                j["wait_s"] = max(0.0, now - (j["submit"] or since))
            if j["running"] and j["start"]:
                j["elapsed_s"] = max(0.0, now - j["start"])

    def _index(self) -> None:
        self.by_user: Dict[str, List[dict]] = defaultdict(list)
        self.pending_sorted: Dict[str, List[float]] = defaultdict(list)   # per partition, ascending -priority
        self.overlap_sorted: Dict[str, List[float]] = {}
        sched = [j for j in self.jobs if j["schedulable"] and j["priority"] > 0]
        for j in self.jobs:
            self.by_user[j["user"]].append(j)
        for p in self.partitions:
            self.pending_sorted[p] = sorted(-(j["priority"]) for j in sched if p in j["partitions"])
        for p, qs in self.overlap.items():
            qset = set(qs)
            self.overlap_sorted[p] = sorted(-(j["priority"]) for j in sched if qset & set(j["partitions"]))
        self.n_pending = sum(j["pending"] for j in self.jobs)
        self.n_running = sum(j["running"] for j in self.jobs)
        self.sched_jobs = sched

    def count_ahead(self, priority: float, partition: str, scope: str = "partition") -> int:
        arr = (self.overlap_sorted if scope == "overlap" else self.pending_sorted).get(partition, [])
        return bisect.bisect_left(arr, -priority)

    def total_in(self, partition: str, scope: str = "partition") -> int:
        return len((self.overlap_sorted if scope == "overlap" else self.pending_sorted).get(partition, []))

    # ------------------------------------------------------------- fairshare
    def _fairshare_index(self) -> None:
        self.assoc_by_user: Dict[str, List[dict]] = defaultdict(list)
        fs_vals = []
        for r in self.sshare:
            if r["user"]:
                self.assoc_by_user[r["user"]].append(r)
                if r["fairshare"] is not None:
                    fs_vals.append(r["fairshare"])
        self.fs_sorted = sorted(fs_vals)
        self.users = sorted(self.assoc_by_user)

    def fs_percentile(self, fs: float) -> float:
        """Share of associations with a lower fair-share factor (0..1)."""
        if not self.fs_sorted:
            return 0.0
        return bisect.bisect_left(self.fs_sorted, fs) / len(self.fs_sorted)

    def expand_nodes(self, expr: str) -> List[str]:
        return hostlist.expand(expr)


class Store:
    """Holds the latest snapshot; refreshes in a background thread."""

    def __init__(self, runner: SlurmRunner, interval: float = 45.0, on_snapshot=None):
        self.collector = Collector(runner)
        self.interval = interval
        self.snapshot: Optional[Snapshot] = None
        self.on_snapshot = on_snapshot
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="refresher", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def wait_ready(self, timeout: float = 60.0) -> bool:
        return self._ready.wait(timeout)

    def refresh_now(self) -> Snapshot:
        self.collector.refresh()
        snap = Snapshot(self.collector)
        self.snapshot = snap
        self._ready.set()
        if self.on_snapshot:
            try:
                self.on_snapshot(snap)
            except Exception:  # pragma: no cover
                log.exception("on_snapshot failed")
        return snap

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.refresh_now()
            except Exception:
                log.exception("refresh failed")
            self._stop.wait(self.interval)
