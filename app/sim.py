"""A small replay of Slurm's conservative backfill, used to estimate start times.

The scheduler works through pending jobs in priority order.  Each job reserves
the earliest time slot where enough nodes have the CPUs / memory / GPUs free for
its whole time limit; lower-priority jobs can only use what is left.  We copy
that, using the running jobs' time limits for when resources free up (exactly
what Slurm itself assumes), and per-node free-resource timelines held in numpy
arrays.  Checkpoints let us place a hypothetical job at any priority cheaply.
"""
from __future__ import annotations

import logging
import math
import time
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from . import hostlist, parse
from .snapshot import Snapshot

log = logging.getLogger("slurmvis.sim")

RES_S = 300          # seconds per time slot
CHECKPOINT_EVERY = 200


class Spec:
    """Resource request normalised to per-node numbers."""
    __slots__ = ("nn", "cpn", "mem_gb", "gpn", "dur", "parts", "features", "user", "priority", "id", "copies")

    def __init__(self, nn, cpn, mem_gb, gpn, dur_min, parts, features="", user="", priority=0.0, id="", copies=1):
        self.nn, self.cpn, self.mem_gb, self.gpn = max(1, int(nn)), max(1, int(cpn)), max(0, int(mem_gb)), max(0, int(gpn))
        self.dur = max(1, int(math.ceil(dur_min * 60.0 / RES_S)))
        self.parts, self.features = tuple(parts), features or ""
        self.user, self.priority, self.id, self.copies = user, priority, id, copies


def spec_from_job(j: dict) -> Spec:
    nn = j["nn"]
    return Spec(nn, math.ceil(j["cpus"] / nn), math.ceil(j["mem_mb"] / nn / 1024.0), math.ceil(j["gpus"] / nn),
                j["timelimit_min"] if j["timelimit_min"] not in (None, float("inf")) else 24 * 60,
                j["partitions"], j["features"], j["user"], j["priority"], j["id"])


class Sim:
    def __init__(self, snap: Snapshot, now: Optional[float] = None, window_min: Optional[int] = None):
        t0 = time.time()
        self.snap = snap
        self.now = now or snap.taken_at
        wm = window_min or snap.bf["window_min"] or 4320
        self.S = max(12, int(wm * 60 / RES_S))
        self.nodes = [n for n in snap.nodes if n["usable"]]
        self.idx = {n["name"]: i for i, n in enumerate(self.nodes)}
        N, S = len(self.nodes), self.S
        self.cpu_tot = np.array([n["cpu_tot"] for n in self.nodes], dtype=np.int32)
        self.mem_tot = np.array([int(n["mem_tot_mb"] // 1024) for n in self.nodes], dtype=np.int32)
        self.gpu_tot = np.array([n["gpu_tot"] for n in self.nodes], dtype=np.int32)
        self._build_free()
        self._cand_cache: Dict[Tuple, np.ndarray] = {}
        self.entries: List[Dict[str, Any]] = []     # considered jobs in priority order
        self.checkpoints: List[Tuple[np.ndarray, np.ndarray, np.ndarray]] = []
        self.start: Dict[str, Optional[float]] = {}  # job id -> estimated epoch start (None = not within window)
        self.status: Dict[str, str] = {}             # job id -> placed | window | limit | nofit
        self.build_seconds = 0.0
        self._run()
        self.build_seconds = time.time() - t0

    # ------------------------------------------------------------ timelines
    def _build_free(self) -> None:
        snap, N, S = self.snap, len(self.nodes), self.S
        rel = {k: np.zeros((N, S + 1), dtype=np.int32) for k in ("cpu", "mem", "gpu")}
        for j in snap.jobs:
            if not j["running"] or not j["nodelist"]:
                continue
            end = j["end"] or ((j["start"] or self.now) + (j["timelimit_min"] or 60) * 60)
            slot = int(min(S, max(1, math.ceil((end - self.now) / RES_S))))
            hosts = [h for h in hostlist.expand(j["nodelist"]) if h in self.idx]
            if not hosts:
                continue
            nn = max(len(hosts), 1)
            c, m, g = j["cpus"] / nn, j["mem_mb"] / nn / 1024.0, j["gpus"] / nn
            for h in hosts:
                i = self.idx[h]
                rel["cpu"][i, slot] += int(round(c))
                rel["mem"][i, slot] += int(round(m))
                rel["gpu"][i, slot] += int(round(g))
        alloc_c = np.array([n["cpu_alloc"] for n in self.nodes], dtype=np.int32)[:, None]
        alloc_m = np.array([math.ceil(n["mem_alloc_mb"] / 1024.0) for n in self.nodes], dtype=np.int32)[:, None]
        alloc_g = np.array([n["gpu_alloc"] for n in self.nodes], dtype=np.int32)[:, None]

        def free(tot, alloc, r):
            cum = np.cumsum(r, axis=1)[:, :S]
            return (tot[:, None] - np.clip(alloc - cum, 0, None)).astype(np.int16)

        self.cpu = free(self.cpu_tot, alloc_c, rel["cpu"])
        self.mem = free(self.mem_tot, alloc_m, rel["mem"])
        self.gpu = free(self.gpu_tot, alloc_g, rel["gpu"])
        # reservations (maintenance etc.) make nodes unavailable in their window
        for r in snap.reservations:
            if not r["start"] or not r["end"] or r["end"] <= self.now:
                continue
            a = int(max(0, math.floor((r["start"] - self.now) / RES_S)))
            b = int(min(S, math.ceil((r["end"] - self.now) / RES_S)))
            if a >= S or b <= a:
                continue
            for h in hostlist.expand(r["nodes_expr"]):
                i = self.idx.get(h)
                if i is not None:
                    self.cpu[i, a:b] = -1
                    self.mem[i, a:b] = -1
                    self.gpu[i, a:b] = -1
        self.reservation_windows = [
            (r["name"], r["start"], r["end"], r["flags"]) for r in snap.reservations
            if r["start"] and r["end"] and r["end"] > self.now and r["start"] < self.now + S * RES_S]

    # ---------------------------------------------------------- candidates
    def candidates(self, spec: Spec) -> np.ndarray:
        key = (spec.parts, spec.features, spec.cpn, spec.mem_gb, spec.gpn, spec.dur)
        hit = self._cand_cache.get(key)
        if hit is not None:
            return hit
        names = set()
        for p in spec.parts:
            part = self.snap.partitions.get(p)
            if not part or part["state"] != "UP":
                continue
            mt = part["max_time_min"]
            if mt is not None and spec.dur * RES_S / 60.0 > mt + 1e-6:
                continue
            names.update(self.snap.part_nodes.get(p, []))
        pred = parse.compile_feature_expr(spec.features)
        sel = [self.idx[n] for n in names if n in self.idx
               and self.cpu_tot[self.idx[n]] >= spec.cpn and self.mem_tot[self.idx[n]] >= spec.mem_gb
               and self.gpu_tot[self.idx[n]] >= spec.gpn and pred(self.snap.node_by_name[n]["features"])]
        arr = np.array(sorted(sel), dtype=np.int64)
        self._cand_cache[key] = arr
        return arr

    # ------------------------------------------------------------- placing
    def find(self, spec: Spec, cand: Optional[np.ndarray] = None) -> Optional[Tuple[int, np.ndarray]]:
        idx = self.candidates(spec) if cand is None else cand
        k, S = len(idx), self.S
        if k < spec.nn:
            return None
        d = min(spec.dur, S)
        bad = (self.cpu[idx] < spec.cpn) | (self.mem[idx] < spec.mem_gb) | (self.gpu[idx] < spec.gpn)
        cs = np.zeros((k, S + d + 1), dtype=np.int32)
        np.cumsum(bad, axis=1, out=cs[:, 1:S + 1])
        cs[:, S + 1:] = cs[:, S:S + 1]
        ok = (cs[:, d:d + S] - cs[:, :S]) == 0
        hit = np.flatnonzero(ok.sum(axis=0) >= spec.nn)
        if not hit.size:
            return None
        s = int(hit[0])
        cols = np.flatnonzero(ok[:, s])
        if len(cols) > spec.nn:   # best fit: take the fullest nodes that still fit
            order = np.argsort(self.cpu[idx[cols], s], kind="stable")
            cols = cols[order[:spec.nn]]
        return s, idx[cols]

    def _apply(self, spec: Spec, s: int, nodes: np.ndarray, sign: int = -1) -> None:
        e = min(self.S, s + min(spec.dur, self.S))
        self.cpu[nodes, s:e] += sign * spec.cpn
        self.mem[nodes, s:e] += sign * spec.mem_gb
        self.gpu[nodes, s:e] += sign * spec.gpn

    # ----------------------------------------------------------------- run
    def _run(self) -> None:
        snap = self.snap
        jobs = sorted(snap.sched_jobs, key=lambda j: (-j["priority"], j["id"]))
        max_test = snap.bf["max_job_test"] or 10 ** 9
        per_up = snap.bf["max_job_user_part"] or 10 ** 9
        per_u = snap.bf["max_job_user"] or 10 ** 9
        up: Dict[Tuple[str, str], int] = {}
        u: Dict[str, int] = {}
        tested = 0
        for j in jobs:
            if tested >= max_test:
                self.status[j["id"]] = "window"
                continue
            key = (j["user"], j["partitions"][0] if j["partitions"] else "")
            if up.get(key, 0) >= per_up or u.get(j["user"], 0) >= per_u:
                self.status[j["id"]] = "limit"
                continue
            spec = spec_from_job(j)
            copies = max(1, min(j["ntasks"], per_up - up.get(key, 0)))
            first_start = None
            for c in range(copies):
                if len(self.entries) % CHECKPOINT_EVERY == 0:
                    self.checkpoints.append((self.cpu.copy(), self.mem.copy(), self.gpu.copy()))
                found = self.find(spec)
                ent = {"id": j["id"], "priority": j["priority"], "user": j["user"], "parts": spec.parts, "placed": None}
                if found:
                    s, nodes = found
                    self._apply(spec, s, nodes)
                    ent["placed"] = (spec, s, nodes)
                    if first_start is None:
                        first_start = s
                self.entries.append(ent)
                tested += 1
            up[key] = up.get(key, 0) + copies
            u[j["user"]] = u.get(j["user"], 0) + copies
            if first_start is None:
                self.status[j["id"]] = "nofit"
                self.start[j["id"]] = None
            else:
                self.status[j["id"]] = "placed"
                self.start[j["id"]] = self.now + first_start * RES_S
        self._prio = np.array([-e["priority"] for e in self.entries])  # ascending

    # ---------------------------------------------------------- hypothetical
    def estimate(self, spec: Spec) -> Dict[str, Any]:
        """Where would a new job with this spec and priority land?"""
        P = spec.priority
        k = int(np.searchsorted(self._prio, -P, side="left"))  # entries strictly ahead
        # per-user/partition scheduler limit
        per_up = self.snap.bf["max_job_user_part"] or 10 ** 9
        mine = sum(1 for e in self.entries[:k] if e["user"] == spec.user and set(e["parts"]) & set(spec.parts))
        considered = mine < per_up and k < (self.snap.bf["max_job_test"] or 10 ** 9)
        out = {"entries_ahead": k, "own_ahead": mine, "considered": considered, "start": None, "slot": None,
               "nodes_available": int(len(self.candidates(spec))), "free_now": None}
        cand = self.candidates(spec)
        if len(cand) < spec.nn:
            out["status"] = "nofit"
            return out
        ci = k // CHECKPOINT_EVERY
        base = ci * CHECKPOINT_EVERY
        saved = (self.cpu, self.mem, self.gpu)
        try:
            c0, m0, g0 = self.checkpoints[ci] if ci < len(self.checkpoints) else saved
            self.cpu, self.mem, self.gpu = c0.copy(), m0.copy(), g0.copy()
            for e in self.entries[base:k]:
                if e["placed"]:
                    sp, s, nodes = e["placed"]
                    self._apply(sp, s, nodes)
            found = self.find(spec, cand)
            # how many are idle right now for this shape (ignoring queue)?
            out["free_now"] = int(((saved[0][cand, 0] >= spec.cpn) & (saved[1][cand, 0] >= spec.mem_gb)
                                   & (saved[2][cand, 0] >= spec.gpn)).sum())
        finally:
            self.cpu, self.mem, self.gpu = saved
        if found:
            out["slot"] = found[0]
            out["start"] = self.now + found[0] * RES_S
            out["status"] = "placed"
        else:
            out["status"] = "window"
        return out

    def starts_ahead_curve(self, priority: float, partition_set: Tuple[str, ...], points: int = 24) -> List[Tuple[float, int]]:
        """(epoch, number of jobs still waiting ahead) over the window - the line draining."""
        k = int(np.searchsorted(self._prio, -priority, side="left"))
        slots = []
        for e in self.entries[:k]:
            if set(e["parts"]) & set(partition_set):
                slots.append(e["placed"][1] if e["placed"] else self.S)
        slots.sort()
        total = len(slots)
        out = []
        for i in range(points + 1):
            sl = int(i * (self.S - 1) / points)
            started = int(np.searchsorted(np.array(slots), sl, side="right")) if slots else 0
            out.append((self.now + sl * RES_S, total - started))
        return out
