"""Site policy: how this cluster routes jobs to partitions / QOS.

Read best-effort from ``slurm.conf`` (partition descriptions, comments) and
``job_submit.lua`` (time-limit tiers, routing rules).  Everything has a
default that matches Princeton's Della so the app still works if the files are
not readable by the account running the server.
"""
from __future__ import annotations

import logging
import os
import re
from typing import Any, Dict, List, Optional

log = logging.getLogger("slurmvis.policy")


DEFAULT_DESCRIPTIONS = {
    "cpu": "General-purpose CPU nodes. The default for jobs without GPUs.",
    "gpu": "Shared A100 GPU nodes. Reached by requesting GPUs, no partition needed.",
    "gputest": "Quick GPU jobs of one hour or less. Slurm routes them here automatically.",
    "mig": "A100 GPUs split into small slices for light GPU work (1 core, 1 slice).",
    "gpu-ee": "Electrical Engineering GPU nodes (Fisac and Jha groups).",
    "gpu-wentzlaff": "A dedicated 8-GPU A100 node for the Wentzlaff group, with a large priority bonus.",
    "malik": "Electrical Engineering (Malik group) CPU nodes.",
    "donia": "Donia group big-memory nodes.",
    "cryoem": "Cryo-EM H100 and A100 nodes, with a large priority bonus.",
    "grace": "NVIDIA Grace-Hopper (ARM) nodes.",
    "rtx6000": "Loaner node with 8 RTX Pro 6000 GPUs.",
    "pli": "Princeton Language and Intelligence H100 nodes, general project access.",
    "pli-lc": "PLI nodes for long-context work, 3-day limit.",
    "pli-p": "PLI high-priority access.",
    "pli-c": "PLI core-member access.",
    "ailab": "AI Lab H200 nodes.",
    "ailab-p": "AI Lab high-priority access on the same H200 nodes.",
}


class Policy:
    def __init__(self):
        self.test_mins = 60
        self.short_mins = 1441
        self.medium_mins = 4321
        self.max_mins = 8641            # longer requests are rejected
        self.pli_max_mins = 2880
        self.mig_mem_gb = 32
        self.no_explicit = {"gpu", "gputest", "all"}   # users should not name these; the plugin routes
        self.descriptions: Dict[str, str] = dict(DEFAULT_DESCRIPTIONS)
        self.source: List[str] = []

    # --------------------------------------------------------------- loading
    def load(self, conf: str = "/etc/slurm/slurm.conf", lua: str = "/etc/slurm/job_submit.lua") -> "Policy":
        try:
            with open(lua, errors="replace") as f:
                text = f.read()
            for attr, key in (("test_mins", "TEST_MINS"), ("short_mins", "SHORT_MINS"),
                              ("medium_mins", "MEDIUM_MINS"), ("max_mins", "VLONG_MINS"),
                              ("pli_max_mins", "PLI_CP_MAX_MINS")):
                m = re.search(r"^\s*%s\s*=\s*(\d+)" % key, text, re.M)
                if m:
                    setattr(self, attr, int(m.group(1)))
            denied = set(re.findall(r'job_desc\.partition\s*==\s*"(\w+)"\s*\)?\s*then\s*\n\s*log_info\([^\n]*\n\s*slurm\.log_user\("ERROR: You specified a partition of', text))
            if denied:
                self.no_explicit |= denied
            self.source.append(lua)
        except OSError:
            log.info("job_submit.lua not readable; using built-in routing defaults")
        self.source.append("built-in partition descriptions")
        return self

    # --------------------------------------------------------------- routing
    def tier(self, minutes: float) -> str:
        if minutes <= self.test_mins:
            return "test"
        if minutes <= self.short_mins:
            return "short"
        if minutes <= self.medium_mins:
            return "medium"
        return "vlong"

    def route(self, partition: Optional[str], gpus: int, minutes: float) -> Dict[str, Any]:
        """What the submit plugin does with a request: (partition, qos, notes)."""
        notes: List[str] = []
        tier = self.tier(minutes)
        if minutes > self.max_mins:
            return {"ok": False, "partition": partition, "qos": None,
                    "notes": ["Time limit above the cluster maximum (%.0f days) is rejected at submit time." % (self.max_mins / 1440.0)]}
        part = partition
        if gpus > 0:
            qos = "gpu-" + ("long" if tier == "vlong" else tier)
            if not part or part in ("gpu", "gputest", "cpu", "all"):
                part = "gputest" if qos == "gpu-test" else "gpu"
                if partition in ("gpu", "gputest"):
                    notes.append("Do not name -p %s; just ask for GPUs (--gres=gpu:N) and Slurm routes you." % partition)
        else:
            qos = tier
            if not part or part == "all":
                part = "cpu"
            special = {"malik": "della-malik", "donia": "della-donia", "cryoem": "della-cryoem"}
            if part in special:
                qos = special[part]
            elif part == "pli-p":
                qos = "pli-high"
            elif part == "pli-lc":
                qos = "pli-lc"
            elif part in ("pli", "pli-c"):
                qos = "pli-" + ("low" if part == "pli" else tier)
        if part in ("pli", "pli-c", "pli-p", "pli-lc") and minutes > self.pli_max_mins:
            notes.append("PLI partitions limit jobs to %.0f hours." % (self.pli_max_mins / 60.0))
        return {"ok": True, "partition": part, "qos": qos, "tier": tier, "notes": notes}


def load_policy(conf: Optional[str] = None, lua: Optional[str] = None) -> Policy:
    kw = {}
    if conf:
        kw["conf"] = conf
    if lua:
        kw["lua"] = lua
    return Policy().load(**kw)
