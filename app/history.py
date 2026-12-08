"""Accounting-database views: a user's decayed usage and cluster wait-time statistics."""
from __future__ import annotations

import logging
import statistics
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from . import parse

log = logging.getLogger("slurmvis.history")
COLS = ["id", "partition", "account", "qos", "submit", "eligible", "start", "end", "elapsed", "limit", "state", "tres"]
FIELDS = "JobIDRaw,Partition,Account,QOS,Submit,Eligible,Start,End,ElapsedRaw,TimelimitRaw,State,AllocTRES"


def _rows(text: str) -> List[Dict[str, Any]]:
    out = []
    for r in parse.parse_pipe_table(text, COLS):
        t = parse.parse_tres(r["tres"])
        start = parse.parse_time(r["start"])
        if not start:
            continue
        out.append({
            "id": r["id"], "partition": r["partition"], "account": r["account"], "qos": r["qos"],
            "submit": parse.parse_time(r["submit"]), "eligible": parse.parse_time(r["eligible"]),
            "start": start, "end": parse.parse_time(r["end"]),
            "elapsed": float(r["elapsed"] or 0), "limit_min": float(r["limit"]) if r["limit"].isdigit() else None,
            "state": r["state"].split(" ")[0], "cpus": t["cpu"], "gpus": t["gpu"], "billing": t["billing"],
            "mem_gb": t["mem_mb"] / 1024.0,
        })
    return out


def user_history(runner, user: str, half_life_days: float, days: int = 30, now: Optional[float] = None) -> Dict[str, Any]:
    now = now or time.time()
    res = runner.run(["sacct", "-u", user, "-X", "-n", "-P", "-S", "now-%ddays" % days, "-E", "now", "-o", FIELDS], timeout=45)
    if not res.ok:
        return {"ok": False, "error": res.err}
    rows = _rows(res.out)
    half = half_life_days * 86400.0
    buckets = [{"day": i, "raw": 0.0, "decayed": 0.0, "jobs": 0} for i in range(days)]
    total_dec = total_raw = 0.0
    for r in rows:
        end = r["end"] or now
        el = max(0.0, end - r["start"])
        bh = r["billing"] * el / 3600.0
        mid = (r["start"] + end) / 2.0
        age_d = max(0.0, (now - mid) / 86400.0)
        i = min(days - 1, int(age_d))
        w = 0.5 ** (age_d * 86400.0 / half)
        buckets[i]["raw"] += bh
        buckets[i]["decayed"] += bh * w
        buckets[i]["jobs"] += 1
        total_raw += bh
        total_dec += bh * w
    recent = sorted(rows, key=lambda r: -(r["end"] or now))[:25]
    waits = [(r["start"] - (r["eligible"] or r["submit"] or r["start"])) / 60.0 for r in rows]
    waits = [w for w in waits if w >= 0]
    last3 = sum(b["decayed"] for b in buckets[:3])
    last7 = sum(b["decayed"] for b in buckets[:7])
    return {
        "ok": True, "days": days, "half_life_days": half_life_days,
        "buckets": buckets, "total_raw_bh": total_raw, "total_decayed_bh": total_dec,
        "share_last3": (last3 / total_dec) if total_dec else 0.0,
        "share_last7": (last7 / total_dec) if total_dec else 0.0,
        "n_jobs": len(rows),
        "median_wait_min": statistics.median(waits) if waits else None,
        "p90_wait_min": (sorted(waits)[int(len(waits) * 0.9)] if waits else None),
        "recent": [{"id": r["id"], "partition": r["partition"], "state": r["state"], "start": r["start"], "end": r["end"],
                    "elapsed_s": r["elapsed"], "limit_min": r["limit_min"], "cpus": r["cpus"], "gpus": r["gpus"],
                    "wait_min": max(0.0, (r["start"] - (r["eligible"] or r["submit"] or r["start"])) / 60.0)}
                   for r in recent],
    }


def _gclass(g: int) -> str:
    return "0" if g == 0 else "1" if g == 1 else "2-4" if g <= 4 else "5+"


def _cclass(c: int) -> str:
    return "1-4" if c <= 4 else "5-32" if c <= 32 else "33-128" if c <= 128 else "129+"


class WaitStats:
    """Recent real waits (eligible -> start) by partition and request size."""

    def __init__(self, runner, days: int = 3, ttl: float = 1800.0):
        self.runner, self.days, self.ttl = runner, days, ttl
        self.groups: Dict[Tuple, List[float]] = {}
        self.fetched = 0.0
        self.n = 0
        self._lock = threading.Lock()
        self._busy = False

    def refresh_async(self) -> None:
        if self._busy or time.time() - self.fetched < self.ttl:
            return
        self._busy = True
        threading.Thread(target=self._refresh, name="waitstats", daemon=True).start()

    def _refresh(self) -> None:
        try:
            res = self.runner.run(["sacct", "-a", "-X", "-n", "-P", "-S", "now-%ddays" % self.days, "-E", "now",
                                   "-s", "CD,TO,F,OOM,NF,CA,R", "-o", FIELDS], timeout=180)
            if not res.ok:
                self.fetched = time.time() - self.ttl + 120
                return
            cutoff = time.time() - self.days * 86400
            groups: Dict[Tuple, List[float]] = {}
            n = 0
            for r in _rows(res.out):
                if r["start"] < cutoff:
                    continue
                w = (r["start"] - (r["eligible"] or r["submit"] or r["start"])) / 60.0
                if w < 0 or w > self.days * 1440:
                    continue
                n += 1
                gc, cc = _gclass(r["gpus"]), _cclass(r["cpus"])
                for key in ((r["partition"], gc, cc), (r["partition"], gc, None), (None, gc, cc if gc == "0" else None)):
                    groups.setdefault(key, []).append(w)
            with self._lock:
                self.groups, self.n, self.fetched = groups, n, time.time()
        except Exception:  # pragma: no cover
            log.exception("wait stats failed")
        finally:
            self._busy = False

    def lookup(self, partition: str, gpus: int, cpus: int) -> Optional[Dict[str, Any]]:
        gc, cc = _gclass(gpus), _cclass(cpus)
        with self._lock:
            for key in ((partition, gc, cc), (partition, gc, None), (None, gc, cc if gc == "0" else None)):
                v = self.groups.get(key)
                if v and len(v) >= 15:
                    s = sorted(v)
                    return {"n": len(s), "p50_min": s[len(s) // 2], "p90_min": s[int(len(s) * 0.9)],
                            "scope": "%s, %s GPU, %s CPU" % (key[0] or "all partitions", gc, cc or "any") if key[0] else "all partitions, %s GPU" % gc,
                            "days": self.days}
        return None
