"""Who may use which partition, and what is special about each one for them."""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional, Tuple

from . import parse
from .policy import Policy
from .snapshot import Snapshot

ASSOC_COLS = ["account", "partition", "qos", "defqos", "grptres", "maxjobs", "maxsubmit", "maxtres", "grptresmins"]
ASSOC_FIELDS = "Account,Partition,QOS,DefaultQOS,GrpTRES,MaxJobs,MaxSubmit,MaxTRES,GrpTRESMins"


class UserCtx:
    """Group / account / QOS facts about one user (cached by the service)."""

    def __init__(self, user: str, groups: List[str], assocs: List[Dict[str, str]]):
        self.user, self.groups = user, groups
        self.assocs = assocs
        self.accounts = sorted({a["account"] for a in assocs if a["account"]})
        qos = set()
        for a in assocs:
            qos.update(q for q in a["qos"].split(",") if q)
        self.qos = sorted(qos)
        self.fetched = time.time()


def fetch_user_ctx(runner, user: str) -> UserCtx:
    g = runner.run(["id", "-Gn", user], timeout=10)
    groups = g.out.split() if g.ok else []
    a = runner.run(["sacctmgr", "-nP", "show", "assoc", "user=" + user, "format=" + ASSOC_FIELDS], timeout=20)
    assocs = parse.parse_pipe_table(a.out, ASSOC_COLS) if a.ok else []
    return UserCtx(user, groups, assocs)


def check_access(snap: Snapshot, ctx: UserCtx, name: str) -> Tuple[bool, List[str], List[str]]:
    """(allowed, why-allowed lines, why-denied lines)."""
    p = snap.partitions[name]
    yes: List[str] = []
    no: List[str] = []
    if p["root_only"]:
        no.append("Reserved for administrators.")
    if p["allow_groups"] is not None:
        hit = [g for g in p["allow_groups"] if g in ctx.groups]
        if hit:
            yes.append("You are in Unix group %s." % ", ".join("'%s'" % g for g in hit))
        else:
            no.append("Needs membership in one of the Unix groups: %s." % ", ".join(p["allow_groups"]))
    accts = [a for a in ctx.accounts]
    if p["allow_accounts"] is not None:
        hit = [a for a in accts if a in p["allow_accounts"]]
        if hit:
            yes.append("Your Slurm account '%s' is allowed." % hit[0])
        else:
            no.append("Needs a Slurm account in: %s." % ", ".join(p["allow_accounts"]))
    if p["deny_accounts"]:
        remaining = [a for a in accts if a not in p["deny_accounts"]]
        if accts and not remaining:
            no.append("Your account%s %s %s not allowed here." % (
                "s" if len(accts) > 1 else "", ", ".join("'%s'" % a for a in accts), "are" if len(accts) > 1 else "is"))
    if p["allow_qos"] is not None and ctx.qos and not set(p["allow_qos"]) & set(ctx.qos):
        no.append("None of your QOS levels is permitted on this partition.")
    if p["deny_qos"] and ctx.qos and set(ctx.qos) <= set(p["deny_qos"]):
        no.append("Your QOS levels are denied on this partition.")
    return (not no), yes, no


def hardware_summary(snap: Snapshot, name: str) -> Dict[str, Any]:
    ns = [snap.node_by_name[x] for x in snap.part_nodes.get(name, []) if x in snap.node_by_name]
    groups: Dict[Tuple, int] = {}
    for n in ns:
        key = (n["cpu_tot"], int(round(n["mem_tot_mb"] / 1024.0)), n["gpu_tot"], n["gpu_type"] or "")
        groups[key] = groups.get(key, 0) + 1
    kinds = [{"nodes": c, "cpus": k[0], "mem_gb": k[1], "gpus": k[2], "gpu_type": k[3] or None}
             for k, c in sorted(groups.items(), key=lambda kv: -kv[1])]
    return {"kinds": kinds[:6], "n_kinds": len(kinds)}


def partition_cards(snap: Snapshot, ctx: UserCtx, policy: Policy) -> List[Dict[str, Any]]:
    cards = []
    for name, p in sorted(snap.partitions.items()):
        if name == "all":
            continue
        ok, yes, no = check_access(snap, ctx, name)
        load = snap.partition_load(name)
        bonus = snap.partition_weighted(name)
        restricted = bool(p["allow_groups"] or p["allow_accounts"])
        perks = []
        if restricted and ok:
            perks.append("Restricted partition: you are one of a limited set of users who can submit here.")
        if bonus > 1.5:
            perks.append("Every job here gets +%s priority points, a large head start over the general partitions." % format(int(bonus), ","))
        if p["qos"]:
            perks.append("Jobs here run under the '%s' QOS (its own limits)." % p["qos"])
        others = [q for q in snap.overlap.get(name, []) if q != name and q != "all"]
        if others and restricted:
            perks.append("Its nodes are also visible to: %s, so idle capacity is shared." % ", ".join(others[:5]))
        pending = snap.total_in(name)
        cards.append({
            "name": name, "state": p["state"], "allowed": ok, "why_yes": yes, "why_no": no,
            "restricted": restricted, "special": bool(ok and (restricted or bonus > 1.5)),
            "description": policy.descriptions.get(name, ""),
            "max_time_min": None if p["max_time_min"] in (None, float("inf")) else p["max_time_min"],
            "priority_bonus": bonus, "priority_tier": p["priority_tier"], "qos": p["qos"],
            "default": p["default"], "name_explicitly": name not in policy.no_explicit,
            "billing": p["billing_weights"], "perks": perks, "hardware": hardware_summary(snap, name),
            "load": load, "pending": pending,
            "running": sum(1 for j in snap.jobs if j["running"] and j["partition"] == name),
        })
    return cards
