"""The application layer: turns snapshots into the JSON the page needs."""
from __future__ import annotations

import logging
import math
import re
import time
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

from . import access, history, joblookup, parse, reasons
from .policy import Policy
from .runner import SlurmRunner
from .snapshot import Snapshot, Store

try:
    from .sim import Sim, Spec
    HAVE_SIM = True
except Exception:  # numpy missing
    Sim = Spec = None  # type: ignore
    HAVE_SIM = False

log = logging.getLogger("slurmvis.views")
USER_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.\-]{0,31}$")
FACTORS = ("age", "fairshare", "qos", "jobsize", "partition", "tres")


def _num(x: Any) -> Any:
    if isinstance(x, float) and (math.isinf(x) or math.isnan(x)):
        return None
    return x


def _mins(x: Optional[float]) -> Optional[float]:
    return None if x is None or math.isinf(x) else x


class Service:
    def __init__(self, runner: SlurmRunner, policy: Policy, interval: float = 45.0):
        self.runner, self.policy = runner, policy
        self.waits = history.WaitStats(runner)
        self.store = Store(runner, interval, on_snapshot=self._on_snapshot)
        self.sim: Optional[Sim] = None
        self._ctx: Dict[str, Tuple[float, access.UserCtx]] = {}
        self._hist: Dict[str, Tuple[float, Dict[str, Any]]] = {}

    # ----------------------------------------------------------- lifecycle
    def start(self) -> None:
        self.store.start()

    def _on_snapshot(self, snap: Snapshot) -> None:
        if HAVE_SIM:
            try:
                self.sim = Sim(snap)
            except Exception:
                log.exception("simulation failed")
                self.sim = None
        self.waits.refresh_async()

    @property
    def snap(self) -> Optional[Snapshot]:
        return self.store.snapshot

    def ctx(self, user: str) -> access.UserCtx:
        hit = self._ctx.get(user)
        if hit and time.time() - hit[0] < 300:
            return hit[1]
        c = access.fetch_user_ctx(self.runner, user)
        self._ctx[user] = (time.time(), c)
        return c

    # ------------------------------------------------------------- cluster
    def cluster(self) -> Dict[str, Any]:
        s = self.snap
        tot_c = sum(n["cpu_tot"] for n in s.nodes if n["usable"])
        al_c = sum(n["cpu_alloc"] for n in s.nodes if n["usable"])
        tot_g = sum(n["gpu_tot"] for n in s.nodes if n["usable"])
        al_g = sum(n["gpu_alloc"] for n in s.nodes if n["usable"])
        return {
            "name": s.cluster_name, "slurm": s.slurm_version, "taken_at": s.taken_at,
            "pending": s.n_pending, "running": s.n_running,
            "schedulable": len(s.sched_jobs),
            "cpus": {"total": tot_c, "alloc": al_c}, "gpus": {"total": tot_g, "alloc": al_g},
            "weights": s.w, "max_age_days": s.max_age_days, "half_life_days": s.half_life_days,
            "flags": s.flags, "bf": s.bf, "sdiag": s.sdiag, "warnings": s.warnings,
            "sim": {"enabled": self.sim is not None, "seconds": self.sim.build_seconds if self.sim else None,
                    "window_min": s.bf["window_min"]},
            "maintenance": [{"name": n, "start": a, "end": b, "flags": f}
                            for n, a, b, f in (self.sim.reservation_windows if self.sim else [])][:6],
            "waits": {"n": self.waits.n, "days": self.waits.days},
            "private_data": s.private_data,
            "features": self._features(), "gfree": s.gfree,
        }

    def _features(self) -> Dict[str, List[str]]:
        s = self.snap
        cnt: Counter = Counter()
        gcnt: Counter = Counter()
        for n in s.nodes:
            (gcnt if n["gpu_tot"] else cnt).update(n["features"])
        skip = {"rh9", "nvme", "pcie", "sxm", "nomig", "memory", "optane", "cascade", "ice", "cryoem", "donia", "gh", "gpu8"}
        return {"gpu": [f for f, _ in gcnt.most_common() if f not in skip][:8], "cpu": [f for f, _ in cnt.most_common() if f not in skip][:8]}

    def search_users(self, q: str, limit: int = 15) -> List[str]:
        q = (q or "").lower()
        users = self.snap.users
        if not q:
            busy = Counter(j["user"] for j in self.snap.jobs)
            return [u for u, _ in busy.most_common(limit)]
        pre = [u for u in users if u.startswith(q)]
        sub = [u for u in users if q in u and not u.startswith(q)]
        return (pre + sub)[:limit]

    # ----------------------------------------------------- priority helpers
    def user_fs(self, user: str, account: Optional[str] = None) -> Tuple[Optional[dict], float]:
        rows = self.snap.assoc_by_user.get(user, [])
        if account:
            rows = [r for r in rows if r["account"] == account] or rows
        for r in rows:
            if r["fairshare"] is not None:
                return r, r["fairshare"]
        return (rows[0] if rows else None), 0.0

    def factors_for_job(self, j: dict) -> Optional[Dict[str, Any]]:
        p = j["prio"]
        if not p:
            return None
        s = self.snap
        return {"age": p["age"], "fairshare": p["fairshare"], "qos": p["qos_w"], "jobsize": p["jobsize"],
                "partition": p["partition_w"], "tres": p["tres"], "nice": -p["nice"] + p["site"], "total": p["priority"],
                "age_n": p["age_n"], "fairshare_n": p["fairshare_n"], "age_days": p["age_n"] * s.max_age_days}

    def est_priority(self, fs: float, partition: str, qos: str, nn: int, cpus_total: int) -> Dict[str, Any]:
        s = self.snap
        f = {"age": 0.0, "fairshare": fs * s.w["fairshare"], "qos": s.qos_weighted(qos),
             "jobsize": s.jobsize_weighted(nn, cpus_total), "partition": s.partition_weighted(partition), "tres": 0.0,
             "nice": 0.0}
        f["total"] = sum(f[k] for k in ("age", "fairshare", "qos", "jobsize", "partition", "tres", "nice"))
        return f

    # --------------------------------------------------------------- jobs
    def _rank(self, j: dict) -> Optional[Dict[str, Any]]:
        if not (j["pending"] and j["schedulable"] and j["priority"] > 0):
            return None
        s = self.snap
        part = j["partition"]
        best = None
        for p in j["partitions"] or [part]:
            if p not in s.partitions:
                continue
            ahead = s.count_ahead(j["priority"], p)
            tot = s.total_in(p)
            if best is None or ahead < best["ahead"]:
                best = {"partition": p, "ahead": ahead, "total": tot,
                        "overlap_ahead": s.count_ahead(j["priority"], p, "overlap"),
                        "overlap_total": s.total_in(p, "overlap")}
        if best:
            best["rank"] = best["ahead"] + 1
            best["percentile"] = 1.0 - best["ahead"] / max(best["total"], 1)
        return best

    def job_row(self, j: dict) -> Dict[str, Any]:
        s, now = self.snap, self.snap.taken_at
        sim = self.sim
        row = {
            "id": j["id"], "label": ("%s_%s" % (j["array_id"], j["array_task"])) if j["array_task"] and j["array_task"].startswith("[") else j["id"],
            "name": j["name"], "user": j["user"], "account": j["account"], "partition": j["partition"], "partitions": j["partitions"],
            "state": j["state"], "qos": j["qos"], "nodes": j["nn"], "cpus": j["cpus"], "gpus": j["gpus"],
            "mem_gb": round(j["mem_mb"] / 1024.0, 1), "timelimit_min": _mins(j["timelimit_min"]),
            "ntasks": j["ntasks"], "dependency": j["dependency"], "features": j["features"],
            "submit": j["submit"],
        }
        if j["pending"]:
            info = j["reason_info"]
            row["reason"] = {k: info[k] for k in ("code", "kind", "title", "plain", "traffic", "fix", "competes")}
            row["reason"]["raw"] = j["reason"]
            row["wait_s"] = j.get("wait_s")
            row["priority"] = j["priority"]
            row["factors"] = self.factors_for_job(j)
            row["rank"] = self._rank(j)
            row["slurm_start"] = j["start"]
            if sim and j["schedulable"]:
                st = sim.status.get(j["id"])
                row["sim"] = {"status": st, "start": sim.start.get(j["id"])}
            else:
                row["sim"] = None
        else:
            row["start"] = j["start"]
            row["end"] = j["end"]
            row["elapsed_s"] = j.get("elapsed_s")
            row["nodelist"] = j["nodelist"][:80]
        return row

    def user_view(self, user: str) -> Dict[str, Any]:
        s = self.snap
        ctx = self.ctx(user)
        jobs = s.by_user.get(user, [])
        rows = [self.job_row(j) for j in jobs]
        pend = [r for r in rows if r["state"] == "PENDING"]
        run = [r for r in rows if r["state"] == "RUNNING"]
        pend.sort(key=lambda r: (-(r["priority"] or 0), r["id"]))
        run.sort(key=lambda r: r.get("end") or 0)
        ranked = [r for r in pend if r.get("rank")]
        best = min(ranked, key=lambda r: r["rank"]["ahead"], default=None)
        assoc, fs = self.user_fs(user)
        qos_use = self._qos_usage(user, jobs)
        return {
            "user": user, "known": bool(jobs or s.assoc_by_user.get(user)),
            "accounts": ctx.accounts, "groups": ctx.groups, "qos": ctx.qos,
            "fairshare": {"value": fs, "percentile": s.fs_percentile(fs) if assoc else None,
                          "points": fs * s.w["fairshare"], "account": assoc["account"] if assoc else None},
            "summary": {"pending": sum(r["ntasks"] for r in pend), "pending_jobs": len(pend),
                        "running": len(run), "ranked": len(ranked),
                        "best_job": best["id"] if best else None},
            "pending": pend, "running": run, "qos_usage": qos_use,
            "counts": dict(Counter((r["reason"]["kind"]) for r in pend)),
        }

    def _qos_usage(self, user: str, jobs: List[dict]) -> List[Dict[str, Any]]:
        out = []
        by = {}
        for j in jobs:
            d = by.setdefault(j["qos"], {"qos": j["qos"], "running": 0, "pending": 0, "cpus": 0, "gpus": 0})
            if j["running"]:
                d["running"] += 1
                d["cpus"] += j["cpus"]
                d["gpus"] += j["gpus"]
            else:
                d["pending"] += j["ntasks"]
        for q, d in by.items():
            info = self.snap.qos.get(q, {})
            lim = {"max_jobs": int(info["maxjobs_pu"]) if info.get("maxjobs_pu", "").isdigit() else None,
                   "max_submit": int(info["maxsubmit_pu"]) if info.get("maxsubmit_pu", "").isdigit() else None,
                   "max_cpus": None, "max_gpus": None}
            for kv in (info.get("maxtres_pu") or "").split(","):
                if kv.startswith("cpu="):
                    lim["max_cpus"] = int(kv[4:])
                if kv.startswith("gres/gpu="):
                    lim["max_gpus"] = int(kv[9:])
            d["limits"] = lim
            out.append(d)
        return out

    # --------------------------------------------------------- job detail
    def job_detail(self, job_id: str) -> Optional[Dict[str, Any]]:
        s = self.snap
        j = next((x for x in s.jobs if x["id"] == job_id), None)
        if not j or not j["pending"]:
            return None
        row = self.job_row(j)
        part = (row.get("rank") or {}).get("partition") or j["partition"]
        pool = [x for x in s.sched_jobs if part in x["partitions"] and x["id"] != j["id"]]
        ahead = sorted((x for x in pool if x["priority"] > j["priority"]), key=lambda x: -x["priority"])
        mine = j["prio"]
        comp = Counter()
        higher = {"fairshare": 0, "age": 0, "qos": 0, "jobsize": 0}
        if mine:
            for x in ahead:
                p = x["prio"]
                if not p:
                    continue
                d = {"age": p["age"] - mine["age"], "fairshare": p["fairshare"] - mine["fairshare"],
                     "qos": p["qos_w"] - mine["qos_w"], "jobsize": p["jobsize"] - mine["jobsize"],
                     "partition": p["partition_w"] - mine["partition_w"]}
                top = max(d, key=lambda k: d[k])
                comp[top if d[top] > 0 else "other"] += 1
                for k in higher:
                    if d[k] > 1:
                        higher[k] += 1
        small = len(ahead) <= 14
        ladder = [self._ladder_item(x) for x in (ahead if small else ahead[:5])]
        near = [] if small else [self._ladder_item(x) for x in ahead[-6:]]
        behind = sorted((x for x in pool if x["priority"] <= j["priority"]), key=lambda x: -x["priority"])[:4]
        prios = [x["priority"] for x in pool] + [j["priority"]]
        slipped = 0
        if self.sim:
            slipped = sum(1 for e in self.sim.entries if e["placed"] and e["placed"][1] == 0
                          and e["priority"] < j["priority"] and set(e["parts"]) & set(j["partitions"]))
        return {
            "job": row, "explain": self._explain_factors(j), "partition": part,
            "ahead": {"count": len(ahead), "users": len({x["user"] for x in ahead}),
                      "accounts": len({x["account"] for x in ahead}), "dominant": dict(comp), "higher": higher},
            "ladder": ladder, "ladder_near": near, "ladder_behind": [self._ladder_item(x) for x in behind],
            "histogram": self._histogram(prios, j["priority"]),
            "slipped_past": slipped,
            "mine_user": j["user"],
            "start_threshold": self._start_threshold(part),
        }

    def _ladder_item(self, x: dict) -> Dict[str, Any]:
        p = x["prio"] or {}
        return {"id": x["id"], "user": x["user"], "account": x["account"], "priority": x["priority"], "cpus": x["cpus"], "gpus": x["gpus"],
                "age": p.get("age"), "fairshare": p.get("fairshare"), "qos": p.get("qos_w"), "jobsize": p.get("jobsize"),
                "ntasks": x["ntasks"]}

    @staticmethod
    def _histogram(values: List[float], mine: float, bins: int = 28) -> Dict[str, Any]:
        if not values:
            return {"bins": [], "min": 0, "max": 0, "mine": mine}
        lo, hi = min(values), max(values)
        w = (hi - lo) / bins or 1.0
        counts = [0] * bins
        for v in values:
            counts[min(bins - 1, int((v - lo) / w))] += 1
        return {"bins": counts, "min": lo, "max": hi, "mine": mine}

    def _start_threshold(self, part: str) -> Optional[float]:
        """Lowest priority among jobs predicted to start in the next slot - roughly 'priority needed to go now'."""
        if not self.sim:
            return None
        pr = [e["priority"] for e in self.sim.entries if e["placed"] and e["placed"][1] == 0 and part in e["parts"]]
        return min(pr) if pr else None

    def _explain_factors(self, j: dict) -> List[Dict[str, Any]]:
        s = self.snap
        p = j["prio"]
        out: List[Dict[str, Any]] = []
        if not p:
            return out
        W = s.w
        held = j["reason_info"]["kind"] in ("held", "waiting")
        fs = p["fairshare_n"]
        pct = s.fs_percentile(fs)
        days = p["age_n"] * s.max_age_days
        out.append({"key": "age", "label": "Age", "value": p["age"], "max": W["age"], "analogy": "Time in line",
                    "text": "Waiting about %.1f of the %.0f days that count, worth %s of up to %s points. It grows by about %s points per day."
                            % (days, s.max_age_days, format(int(p["age"]), ","), format(int(W["age"]), ","), format(int(W["age"] / s.max_age_days), ",")),
                    "tip": "The only factor that grows just by waiting. It does not build up while a job is held or waiting on a dependency." if held else
                           "The only factor that grows just by waiting, so a job that has waited long jumps ahead of new arrivals."})
        out.append({"key": "fairshare", "label": "Fair share", "value": p["fairshare"], "max": W["fairshare"], "analogy": "Road-use record",
                    "text": "Your fair-share score is %.2f: better than %d%% of users, worth %s of up to %s points."
                            % (fs, round(pct * 100), format(int(p["fairshare"]), ","), format(int(W["fairshare"]), ",")),
                    "tip": "It depends on how much your group has run recently compared with its share, and recovers as old usage decays (it halves every %.0f days)." % s.half_life_days})
        out.append({"key": "qos", "label": "QOS", "value": p["qos_w"], "max": W["qos"], "analogy": "Express lane",
                    "text": "Quality of service '%s' gives %s of up to %s points. It is chosen from your time limit." % (j["qos"], format(int(p["qos_w"]), ","), format(int(W["qos"]), ",")),
                    "tip": "Shorter time limits land in higher-priority QOS levels: test, then short, medium, long."})
        out.append({"key": "jobsize", "label": "Job size", "value": p["jobsize"], "max": W["jobsize"], "analogy": "Vehicle size",
                    "text": "%d CPU%s on %d node%s is a small slice of the cluster, so it earns %s of up to %s points."
                            % (j["cpus"], "" if j["cpus"] == 1 else "s", j["nn"], "" if j["nn"] == 1 else "s", format(int(p["jobsize"]), ","), format(int(W["jobsize"]), ",")),
                    "tip": "Bigger jobs get a small boost so they are not starved. Most everyday jobs earn only a few points here."})
        out.append({"key": "partition", "label": "Partition", "value": p["partition_w"], "max": max([s.partition_weighted(n) for n in s.partitions] + [p["partition_w"], 1.0]), "analogy": "Which road",
                    "text": ("This partition adds a large bonus of %s points." % format(int(p["partition_w"]), ",")) if p["partition_w"] > 1.5 else
                            "This partition adds almost nothing, so it does not change your place in line.",
                    "tip": "A few dedicated partitions carry a bonus, see the Partitions section."})
        if p["nice"] or p["site"]:
            out.append({"key": "nice", "label": "Adjustments", "value": p["site"] - p["nice"], "max": 4000,
                        "analogy": "Special passes", "text": "An administrator or submit rule adjusted this job by %+d points." % (p["site"] - p["nice"]), "tip": ""})
        return out

    # ------------------------------------------------------------ fairshare
    def fairshare_view(self, user: str) -> Dict[str, Any]:
        s = self.snap
        rows = s.assoc_by_user.get(user, [])
        if not rows:
            return {"user": user, "assocs": []}
        total_usage = (s.sshare[0]["raw_usage"] if s.sshare else None) or 1.0
        fvals = [r["fairshare"] for r in s.sshare if r["user"] and r["fairshare"] is not None]
        bins = 25
        hist = [0] * bins
        for v in fvals:
            hist[min(bins - 1, int(v * bins))] += 1
        zero = sum(1 for r in s.sshare if r["user"] and (r["raw_usage"] or 0) == 0)
        n_users = sum(1 for r in s.sshare if r["user"])
        out = {"user": user, "assocs": [], "histogram": hist, "n": len(fvals), "zero_usage_users": zero, "n_assoc": n_users,
               "weights": s.w, "half_life_days": s.half_life_days}
        children: Dict[Optional[int], List[dict]] = {}
        for r in s.sshare:
            children.setdefault(r["parent"], []).append(r)
        for r in rows:
            chain = []
            cur = r
            while cur is not None:
                sibs = children.get(cur["parent"], [])
                ranked = sorted(sibs, key=lambda x: (-(x["level_fs"] if x["level_fs"] is not None else -1)))
                rank = next((i for i, x in enumerate(ranked) if x["idx"] == cur["idx"]), 0) + 1
                chain.append(self._fs_node(cur, rank, len(sibs), total_usage))
                cur = s.sshare[cur["parent"]] if cur["parent"] is not None else None
            chain.reverse()
            acct_row = s.sshare[r["parent"]] if r["parent"] is not None else None
            mates = []
            if acct_row:
                for x in sorted(children.get(acct_row["idx"], []), key=lambda x: -(x["raw_usage"] or 0))[:40]:
                    if x["user"]:
                        mates.append({"user": x["user"], "fairshare": x["fairshare"], "usage": x["raw_usage"] or 0,
                                      "level_fs": _num(x["level_fs"]), "me": x["user"] == user})
            sib_accts = []
            if acct_row and acct_row["parent"] is not None:
                sibs = children.get(acct_row["parent"], [])
                ranked = sorted(sibs, key=lambda x: (-(x["level_fs"] if x["level_fs"] is not None else -1)))
                pos = next((i for i, x in enumerate(ranked) if x["idx"] == acct_row["idx"]), 0)
                lo = max(0, pos - 6)
                for x in ranked[lo:lo + 14]:
                    sib_accts.append({"account": x["account"], "level_fs": _num(x["level_fs"]), "usage_share": x["effective_usage"],
                                      "norm_shares": x["norm_shares"], "me": x["idx"] == acct_row["idx"], "rank": ranked.index(x) + 1})
            out["assocs"].append({
                "account": r["account"], "fairshare": r["fairshare"], "percentile": s.fs_percentile(r["fairshare"] or 0),
                "points": (r["fairshare"] or 0) * s.w["fairshare"], "raw_usage": r["raw_usage"], "level_fs": _num(r["level_fs"]),
                "chain": chain, "mates": mates, "sibling_accounts": sib_accts, "story": self._fs_story(user, r, chain)})
        return out

    @staticmethod
    def _fs_node(r: dict, rank: int, n: int, total: float) -> Dict[str, Any]:
        return {"name": r["user"] or r["account"], "is_user": bool(r["user"]), "norm_shares": r["norm_shares"],
                "usage_share": r["effective_usage"], "level_fs": _num(r["level_fs"]), "raw_usage": r["raw_usage"],
                "rank": rank, "siblings": n}

    def _fs_story(self, user: str, r: dict, chain: List[Dict[str, Any]]) -> List[str]:
        s = self.snap
        story = []
        acct = chain[-2] if len(chain) >= 2 else None
        me = chain[-1]
        if acct and acct["level_fs"] is not None:
            use, share = acct["usage_share"] or 0, acct["norm_shares"] or 0
            lf = acct["level_fs"]
            if lf >= 1:
                story.append("Your account '%s' is using %.2f%% of the cluster against a share of %.2f%%, so it is under-using its share. That helps everyone in it." % (acct["name"], use * 100, share * 100))
            else:
                story.append("Your account '%s' is using %.2f%% of the cluster against a share of %.2f%%, so it has recently used more than its share. That lowers everyone in it." % (acct["name"], use * 100, share * 100))
            story.append("Among its sibling accounts it ranks #%d of %d. Fair Tree orders accounts first, so every user of a higher-ranked account is placed above users of a lower-ranked one." % (acct["rank"], acct["siblings"]))
        if (me["raw_usage"] or 0) == 0:
            story.append("You have no recent recorded usage, so inside your account you rank with the other idle users.")
        else:
            story.append("Inside the account you rank #%d of %d by usage relative to your share." % (me["rank"], me["siblings"]))
        story.append("Your fair-share factor is %.2f: better than %d%% of all users, worth %s of up to %s priority points." % (
            r["fairshare"] or 0, round(s.fs_percentile(r["fairshare"] or 0) * 100), format(int((r["fairshare"] or 0) * s.w["fairshare"]), ","), format(int(s.w["fairshare"]), ",")))
        return story

    # ----------------------------------------------------------- job lookup
    def job_lookup(self, job_id: str, requester: str, strict: bool = False) -> Dict[str, Any]:
        """Everything useful about one job id, shaped by whether it is pending, running or finished."""
        s = self.snap
        if not joblookup.JOB_ID_RE.match(job_id):
            return {"found": False, "error": "A job id looks like 123456 or 123456_7 (array task)."}
        live = None
        j = next((x for x in s.jobs if x["id"] == job_id), None)
        if j is None and "_" in job_id:
            a, t = job_id.split("_", 1)
            j = next((x for x in s.jobs if x["array_id"] == a and x["array_task"] == t), None)
        if j is None:
            j = next((x for x in s.jobs if x["array_id"] == job_id and x["pending"]), None)
        if j is not None and strict and j["user"] != requester:
            return {"found": True, "forbidden": True, "error": "This cluster only lets you look up your own jobs."}
        mine = j is not None and j["user"] == requester
        if j is not None and j["pending"]:
            detail = self.job_detail(j["id"])
            row = detail["job"] if detail else self.job_row(j)
            return {"found": True, "group": "pending", "id": j["id"], "user": j["user"], "mine": mine, "job": row, "detail": detail,
                    "wait_history": self.waits.lookup(j["partition"], j["gpus"], j["cpus"]), "findings": []}
        if j is not None and j["running"]:
            row = self.job_row(j)
            s_ = {"id": j["id"], "raw": j["id"], "user": j["user"], "cpus": j["cpus"], "gpus": j["gpus"],
                  "mem_req_mb": j["mem_mb"], "elapsed_s": j.get("elapsed_s") or 0.0,
                  "limit_min": None if j["timelimit_min"] in (None, float("inf")) else j["timelimit_min"]}
            live = {}
            if mine:
                r = self.runner.run(["sstat", "-a", "-j", j["id"], "-P", "-n", "-o", "JobID,TRESUsageInTot"], timeout=15)
                live = joblookup.parse_sstat(r.out) if r.ok else {}
            return {"found": True, "group": "running", "id": j["id"], "user": j["user"], "mine": mine, "job": row, "live": live,
                    "live_available": bool(live), "now": s.taken_at, "findings": joblookup.findings_running(s_, live)}
        r = self.runner.run(["sacct", "-j", job_id, "-P", "-n", "-o", joblookup.SACCT_FIELDS], timeout=30)
        jobs = joblookup.parse_sacct(r.out) if r.ok else []
        if not jobs:
            return {"found": False, "error": "No job %s in the queue or the accounting records." % job_id}
        main = jobs[0]
        summ = joblookup.summarize(main, owner_view=main["main"]["user"] == requester)
        if strict and summ["user"] != requester:
            return {"found": True, "forbidden": True, "error": "This cluster only lets you look up your own jobs."}
        grp = "finished"
        if summ["state"] in ("PENDING", "REQUEUED", "RESV_DEL_HOLD", "REQUEUE_HOLD"):
            grp = "requeued"
        elif summ["state"] == "RUNNING":
            grp = "running_acct"
        wait = None
        if summ["start"] and (summ["eligible"] or summ["submit"]):
            wait = max(0.0, summ["start"] - (summ["eligible"] or summ["submit"]))
        out = {"found": True, "group": grp, "id": summ["id"], "user": summ["user"], "mine": summ["user"] == requester, "job": summ,
               "wait_s": wait, "findings": joblookup.findings_finished(summ), "array": None}
        if len(jobs) > 1:
            from collections import Counter
            out["array"] = {"n": len(jobs), "states": dict(Counter(joblookup.summarize(x, False)["state"] for x in jobs))}
        return out

    # -------------------------------------------------------------- history
    def history(self, user: str) -> Dict[str, Any]:
        hit = self._hist.get(user)
        if hit and time.time() - hit[0] < 300:
            return hit[1]
        h = history.user_history(self.runner, user, self.snap.half_life_days)
        self._hist[user] = (time.time(), h)
        return h

    # ----------------------------------------------------------- partitions
    def partitions_view(self, user: str) -> Dict[str, Any]:
        ctx = self.ctx(user)
        return {"user": user, "groups": ctx.groups, "accounts": ctx.accounts, "qos": ctx.qos,
                "cards": access.partition_cards(self.snap, ctx, self.policy),
                "policy": {"test_min": self.policy.test_mins, "short_min": self.policy.short_mins,
                           "medium_min": self.policy.medium_mins, "max_min": self.policy.max_mins}}

    # -------------------------------------------------------------- traffic
    def traffic(self, partition: str, user: str) -> Optional[Dict[str, Any]]:
        s = self.snap
        if partition not in s.partitions:
            return None
        cars = [x for x in s.sched_jobs if partition in x["partitions"]]
        cars.sort(key=lambda x: (-x["priority"], x["id"]))
        sim = self.sim
        out_cars = []
        for x in cars[:4000]:
            out_cars.append([x["id"], x["user"], round(x["priority"], 1), x["cpus"], x["gpus"], x["nn"],
                             round(x["mem_mb"] / 1024.0), 1 if x["user"] == user else 0,
                             (sim.start.get(x["id"]) if sim else None), x["ntasks"], x["account"]])
        parked = Counter(x["reason_info"]["kind"] for x in s.jobs if x["pending"] and partition in x["partitions"] and not x["schedulable"])
        nodes = [[n["name"], n["cpu_tot"], n["cpu_alloc"], n["gpu_tot"], n["gpu_alloc"], 1 if n["usable"] else 0]
                 for n in (s.node_by_name[k] for k in s.part_nodes.get(partition, []) if k in s.node_by_name)]
        backfilled = 0
        if sim:
            backfilled = sum(1 for e in sim.entries if e["placed"] and e["placed"][1] == 0 and partition in e["parts"])
        return {"partition": partition, "cars": out_cars, "n_cars": len(cars), "parked": dict(parked), "nodes": nodes,
                "now": s.taken_at, "starting_now": backfilled, "load": s.partition_load(partition),
                "mine": sum(1 for c in cars if c["user"] == user), "backfill": s.sdiag}

    # --------------------------------------------------------------- what-if
    def whatif(self, user: str, req: Dict[str, Any]) -> Dict[str, Any]:
        s = self.snap
        ctx = self.ctx(user)
        nn = int(_clamp(req.get("nodes", 1), 1, 256))
        cpn = int(_clamp(req.get("cpus", 1), 1, 1024))
        mem = float(_clamp(req.get("mem_gb", 4), 0, 8192))
        gpn = int(_clamp(req.get("gpus", 0), 0, 16))
        hours = float(_clamp(req.get("hours", 1), 0.05, 24 * 40))
        feats = [f for f in (req.get("features") or []) if re.match(r"^[\w.\-]+$", str(f))][:6]
        want = (req.get("partition") or "auto")
        account = req.get("account") or None
        minutes = hours * 60.0
        assoc, fs = self.user_fs(user, account)
        base = {"request": {"nodes": nn, "cpus": cpn, "mem_gb": mem, "gpus": gpn, "hours": hours, "features": feats},
                "fairshare": fs, "account": assoc["account"] if assoc else None}
        route = self.policy.route(None if want == "auto" else want, gpn * nn, minutes)
        if not route["ok"]:
            base.update(error="; ".join(route["notes"]))
            return base
        cards = {c["name"]: c for c in access.partition_cards(s, ctx, self.policy)}
        if want != "auto" and want in cards and not cards[want]["allowed"]:
            base.update(error="You do not have access to '%s': %s" % (want, " ".join(cards[want]["why_no"])))
            return base
        primary = self._evaluate(user, fs, nn, cpn, mem, gpn, minutes, feats, route["partition"], route["qos"], ctx)
        primary["route_notes"] = route["notes"]
        primary["auto"] = want == "auto"
        base["primary"] = primary
        # candidate partitions
        alts = []
        for name, card in cards.items():
            if name == route["partition"] or not card["allowed"] or card["state"] != "UP":
                continue
            if name in ("all", "gputest") and name != route["partition"]:
                continue
            has_gpu = card["load"]["gpus"] > 0
            if (gpn > 0) != has_gpu:
                continue
            r2 = self.policy.route(name, gpn * nn, minutes)
            if not r2["ok"]:
                continue
            ev = self._evaluate(user, fs, nn, cpn, mem, gpn, minutes, feats, name, r2["qos"], ctx)
            ev["name_explicitly"] = card["name_explicitly"]
            ev["special"] = card["special"]
            alts.append(ev)
        primary["name_explicitly"] = route["partition"] not in self.policy.no_explicit
        primary["special"] = bool(cards.get(route["partition"], {}).get("special"))
        table = [primary] + alts
        fits = [t for t in table if t["fits"]]
        fits.sort(key=lambda t: (t["estimate"]["start"] is None, t["estimate"]["start"] or 0, t["rank"]["ahead"] if t.get("rank") else 10 ** 9))
        for t in table:
            t["best"] = bool(fits and t is fits[0])
        base["table"] = sorted(table, key=lambda t: (not t["fits"], t["estimate"]["start"] is None, t["estimate"]["start"] or 0))
        base["suggestions"] = self._suggestions(user, fs, nn, cpn, mem, gpn, minutes, feats, route, primary, ctx)
        base["now"] = s.taken_at
        base["limits"] = self._limit_warnings(user, route["qos"], nn, cpn, gpn)
        w = self.waits.lookup(route["partition"], gpn * nn, cpn * nn)
        base["history"] = w
        return base

    def _evaluate(self, user, fs, nn, cpn, mem, gpn, minutes, feats, partition, qos, ctx) -> Dict[str, Any]:
        s = self.snap
        pr = self.est_priority(fs, partition, qos, nn, nn * cpn)
        out: Dict[str, Any] = {"partition": partition, "qos": qos, "priority": pr, "fits": True, "why_not": None}
        ahead = s.count_ahead(pr["total"], partition)
        out["rank"] = {"ahead": ahead, "rank": ahead + 1, "total": s.total_in(partition),
                       "overlap_ahead": s.count_ahead(pr["total"], partition, "overlap"), "overlap_total": s.total_in(partition, "overlap")}
        out["rank"]["percentile"] = 1.0 - ahead / max(out["rank"]["total"], 1)
        est = {"start": None, "status": "disabled", "wait_min": None, "immediate": False}
        if self.sim and HAVE_SIM:
            sp = Spec(nn, cpn, math.ceil(mem), gpn, minutes, [partition], " & ".join("(%s)" % f for f in feats) if feats else "", user, pr["total"])
            why = self._why_not(sp, partition, minutes)
            if why:
                out["fits"], out["why_not"] = False, why
                est["status"] = "nofit"
            else:
                e = self.sim.estimate(sp)
                est.update(status=e["status"], start=e["start"], considered=e["considered"], own_ahead=e["own_ahead"],
                           free_now=e["free_now"], nodes_available=e["nodes_available"])
                if e["start"] is not None:
                    est["wait_min"] = max(0.0, (e["start"] - s.taken_at) / 60.0)
                    est["immediate"] = e["slot"] == 0
                out["curve"] = self.sim.starts_ahead_curve(pr["total"], (partition,))
        out["estimate"] = est
        return out

    def _why_not(self, sp, partition: str, minutes: float) -> Optional[str]:
        s = self.snap
        p = s.partitions.get(partition)
        if not p or p["state"] != "UP":
            return "Partition is not accepting jobs."
        if p["max_time_min"] not in (None, float("inf")) and minutes > p["max_time_min"]:
            return "Time limit exceeds the partition maximum of %s." % _fmt_min(p["max_time_min"])
        ns = [s.node_by_name[x] for x in s.part_nodes.get(partition, []) if x in s.node_by_name]
        if not ns:
            return "No nodes."
        pred = parse.compile_feature_expr(sp.features)
        ns2 = [n for n in ns if pred(n["features"])]
        if not ns2:
            return "No nodes here have the requested hardware feature."
        if sp.gpn > 0 and not any(n["gpu_tot"] >= sp.gpn for n in ns2):
            return "No node has %d GPUs (most has %d)." % (sp.gpn, max(n["gpu_tot"] for n in ns2))
        if sp.gpn == 0 and False:
            return None
        if not any(n["cpu_tot"] >= sp.cpn for n in ns2):
            return "No node has %d cores (most has %d)." % (sp.cpn, max(n["cpu_tot"] for n in ns2))
        if not any(n["mem_tot_mb"] / 1024.0 >= sp.mem_gb for n in ns2):
            return "No node has %d GB (largest has %d GB)." % (sp.mem_gb, max(n["mem_tot_mb"] for n in ns2) / 1024)
        if len([n for n in ns2 if n["cpu_tot"] >= sp.cpn and n["mem_tot_mb"] / 1024.0 >= sp.mem_gb and n["gpu_tot"] >= sp.gpn]) < sp.nn:
            return "Not enough nodes of that size (%d requested)." % sp.nn
        if partition == "mig" and (sp.cpn != 1 or sp.gpn != 1):
            return "MIG partition takes exactly 1 CPU and 1 GPU slice."
        return None

    def _suggestions(self, user, fs, nn, cpn, mem, gpn, minutes, feats, route, primary, ctx) -> List[Dict[str, Any]]:
        if not primary["fits"] or primary["estimate"]["start"] is None and primary["estimate"]["status"] != "window":
            return []
        base_start = primary["estimate"]["start"]
        base_rank = primary["rank"]["ahead"]
        variants = []
        pol = self.policy
        tier_caps = [(pol.test_mins, "1 hour"), (24 * 60, "24 hours"), (pol.medium_mins - 1, "72 hours")]
        for cap, label in tier_caps:
            if minutes > cap * 1.0 + 1:
                variants.append(("time", "Ask for %s instead of %s" % (label, _fmt_min(minutes)), dict(minutes=cap)))
                break
        if mem > 8:
            variants.append(("mem", "Request %d GB of memory instead of %d GB" % (max(4, math.ceil(mem / 2)), mem), dict(mem=max(4, math.ceil(mem / 2)))))
        if cpn > 2:
            variants.append(("cpus", "Use %d cores per node instead of %d" % (max(1, cpn // 2), cpn), dict(cpn=max(1, cpn // 2))))
        if gpn > 1:
            variants.append(("gpus", "Use %d GPU%s per node instead of %d" % (gpn // 2, "" if gpn // 2 == 1 else "s", gpn), dict(gpn=gpn // 2)))
        if nn > 1:
            variants.append(("nodes", "Use %d node%s instead of %d" % (nn // 2, "" if nn // 2 == 1 else "s", nn), dict(nn=nn // 2)))
        out = []
        for key, text, ch in variants:
            v = dict(nn=nn, cpn=cpn, mem=mem, gpn=gpn, minutes=minutes)
            v.update(ch)
            r = self.policy.route(route["partition"] if route["partition"] not in ("gpu", "gputest") else None, v["gpn"] * v["nn"], v["minutes"])
            if not r["ok"]:
                continue
            ev = self._evaluate(user, fs, v["nn"], v["cpn"], v["mem"], v["gpn"], v["minutes"], feats, r["partition"], r["qos"], ctx)
            if not ev["fits"]:
                continue
            ds = None
            if base_start is not None and ev["estimate"]["start"] is not None:
                ds = (base_start - ev["estimate"]["start"]) / 60.0
            elif base_start is None and ev["estimate"]["start"] is not None:
                ds = float("inf")
            dr = base_rank - ev["rank"]["ahead"]
            if (ds is not None and ds >= 15) or dr >= max(10, 0.03 * primary["rank"]["total"]):
                out.append({"key": key, "text": text, "minutes_sooner": _num(ds), "places_gained": dr,
                            "start": ev["estimate"]["start"], "rank": ev["rank"]["rank"], "qos": ev["qos"], "partition": ev["partition"]})
        out.sort(key=lambda x: -(x["minutes_sooner"] if x["minutes_sooner"] is not None else 0))
        return out[:4]

    def _limit_warnings(self, user: str, qos: str, nn: int, cpn: int, gpn: int) -> List[str]:
        warns = []
        for d in self._qos_usage(user, self.snap.by_user.get(user, [])):
            if d["qos"] != qos:
                continue
            lim = d["limits"]
            if lim["max_jobs"] and d["running"] >= lim["max_jobs"]:
                warns.append("You already run %d jobs in QOS '%s', the per-user maximum. A new job waits until one finishes, whatever its priority." % (d["running"], qos))
            if lim["max_gpus"] and d["gpus"] + gpn * nn > lim["max_gpus"]:
                warns.append("This request would take your running GPUs in '%s' to %d, above the per-user limit of %d." % (qos, d["gpus"] + gpn * nn, lim["max_gpus"]))
            if lim["max_cpus"] and d["cpus"] + cpn * nn > lim["max_cpus"]:
                warns.append("This request would take your running CPUs in '%s' to %d, above the per-user limit of %d." % (qos, d["cpus"] + cpn * nn, lim["max_cpus"]))
            if lim["max_submit"] and d["pending"] + d["running"] >= lim["max_submit"]:
                warns.append("You have %d jobs in '%s', at the submit limit of %d." % (d["pending"] + d["running"], qos, lim["max_submit"]))
        return warns


def _clamp(v: Any, lo: float, hi: float) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        f = lo
    return max(lo, min(hi, f))


def _fmt_min(m: float) -> str:
    if m is None or math.isinf(m):
        return "unlimited"
    if m < 90:
        return "%d min" % round(m)
    if m < 48 * 60:
        return "%.0f h" % (m / 60.0)
    return "%.1f days" % (m / 1440.0)
