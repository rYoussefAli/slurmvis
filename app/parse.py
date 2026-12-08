"""Parsers for the text output of Slurm client commands.

Everything here is a pure function of text, which keeps it unit-testable and
lets the rest of the app stay independent of how Slurm is invoked.
"""
from __future__ import annotations

import re
import time
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

# --------------------------------------------------------------------------
# small scalar helpers
# --------------------------------------------------------------------------
_NULLS = {"", "N/A", "(null)", "Unknown", "None", "NONE", "n/a", "INVALID", "NO_VAL"}


def is_null(s: Optional[str]) -> bool:
    return s is None or s.strip() in _NULLS


def parse_time(s: Optional[str]) -> Optional[float]:
    """Slurm local timestamp ``YYYY-MM-DDTHH:MM:SS`` -> epoch seconds."""
    if is_null(s):
        return None
    try:
        return time.mktime(time.strptime(s.strip(), "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return None


def parse_duration_min(s: Optional[str]) -> Optional[float]:
    """``D-HH:MM:SS`` / ``HH:MM:SS`` / ``MM:SS`` / ``MM`` -> minutes.

    UNLIMITED / INFINITE -> float('inf').
    """
    if s is None:
        return None
    s = s.strip()
    if s in ("UNLIMITED", "INFINITE", "infinite"):
        return float("inf")
    if is_null(s):
        return None
    days = 0
    try:
        if "-" in s:
            d, s = s.split("-", 1)
            days = int(d)
        parts = [float(p) for p in s.split(":")]
    except ValueError:
        return None
    if len(parts) == 1:          # bare number = minutes
        h, m, sec = 0.0, parts[0], 0.0
    elif len(parts) == 2:        # MM:SS (or HH:MM when a day prefix is present)
        if days:
            h, m, sec = parts[0], parts[1], 0.0
        else:
            h, m, sec = 0.0, parts[0], parts[1]
    else:
        h, m, sec = parts[0], parts[1], parts[2]
    return days * 1440 + h * 60 + m + sec / 60.0


_MEM_UNITS = {"K": 1 / 1024, "M": 1, "G": 1024, "T": 1024 * 1024, "P": 1024 ** 3, "": 1}


def parse_mem_mb(s: Optional[str]) -> Optional[float]:
    """``4G`` / ``512M`` / ``1.5T`` / ``4000`` -> MB (bare numbers are MB)."""
    if is_null(s):
        return None
    m = re.match(r"^\s*([\d.]+)\s*([KMGTP]?)", s.strip(), re.I)
    if not m:
        return None
    return float(m.group(1)) * _MEM_UNITS[m.group(2).upper()]


def parse_tres(s: Optional[str]) -> Dict[str, Any]:
    """``cpu=12,mem=80G,node=1,billing=128,gres/gpu=2`` -> normalised dict.

    Keys: cpu, mem_mb, node, billing, gpu (ints / floats), gpu_types {type: n}.
    """
    out: Dict[str, Any] = {"cpu": 0, "mem_mb": 0.0, "node": 0, "billing": 0, "gpu": 0, "gpu_types": {}}
    if is_null(s):
        return out
    for item in s.split(","):
        if "=" not in item:
            continue
        k, v = item.split("=", 1)
        k = k.strip()
        try:
            if k == "cpu":
                out["cpu"] = int(float(v))
            elif k == "mem":
                out["mem_mb"] = parse_mem_mb(v) or 0.0
            elif k == "node":
                out["node"] = int(float(v))
            elif k == "billing":
                out["billing"] = int(float(v))
            elif k == "gres/gpu":
                out["gpu"] = int(float(v))
            elif k.startswith("gres/gpu:"):
                out["gpu_types"][k.split(":", 1)[1]] = int(float(v))
        except ValueError:
            continue
    if out["gpu_types"] and not out["gpu"]:
        out["gpu"] = sum(out["gpu_types"].values())
    return out


def parse_array_count(task_id: Optional[str]) -> int:
    """Number of tasks in an array task spec such as ``[19-70%5]`` or ``0,3,5-9``."""
    if is_null(task_id):
        return 1
    s = task_id.strip().strip("[]")
    s = s.split("%", 1)[0]
    total = 0
    for part in s.split(","):
        part = part.strip()
        if not part:
            continue
        step = 1
        if ":" in part:
            part, st = part.split(":", 1)
            try:
                step = max(1, int(st))
            except ValueError:
                step = 1
        if "-" in part:
            lo, hi = part.split("-", 1)
            try:
                total += (int(hi) - int(lo)) // step + 1
            except ValueError:
                total += 1
        else:
            total += 1
    return max(total, 1)


def array_throttle(task_id: Optional[str]) -> Optional[int]:
    if task_id and "%" in task_id:
        try:
            return int(task_id.strip("[]").split("%", 1)[1])
        except ValueError:
            return None
    return None


# --------------------------------------------------------------------------
# squeue
# --------------------------------------------------------------------------
# (key, squeue -O name, width)  - widths are generous so values are never cut.
SQUEUE_FIELDS: List[Tuple[str, str, int]] = [
    ("id", "JobID", 14),
    ("array_id", "ArrayJobID", 14),
    ("array_task", "ArrayTaskID", 36),
    ("user", "UserName", 20),
    ("account", "Account", 32),
    ("partition", "Partition", 80),
    ("state", "State", 14),
    ("reason", "Reason", 40),
    ("tres", "tres-alloc", 120),
    ("submit", "SubmitTime", 20),
    ("eligible", "EligibleTime", 20),
    ("start", "StartTime", 20),
    ("end", "EndTime", 20),
    ("timelimit", "TimeLimit", 16),
    ("qos", "qos", 24),
    ("nodes", "NumNodes", 8),
    ("nodelist", "NodeList", 300),
    ("dependency", "Dependency", 80),
    ("features", "Feature", 80),
    ("reservation", "Reservation", 30),
    ("name", "Name", 48),
]


def squeue_format_arg() -> str:
    return ",".join("%s:%d" % (n, w) for _k, n, w in SQUEUE_FIELDS)


def parse_squeue(text: str) -> List[Dict[str, Any]]:
    """Parse ``squeue -h -O <squeue_format_arg()>`` output into job dicts."""
    jobs: List[Dict[str, Any]] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        i, rec = 0, {}
        for key, _n, w in SQUEUE_FIELDS:
            rec[key] = line[i:i + w].strip()
            i += w
        if not rec["id"] or not rec["id"][0].isdigit():
            continue
        tres = parse_tres(rec["tres"])
        is_collapsed_array = rec["array_task"].startswith("[")
        ntasks = parse_array_count(rec["array_task"]) if is_collapsed_array else 1
        part_list = [p for p in rec["partition"].split(",") if p]
        nodes = max(int(rec["nodes"]) if rec["nodes"].isdigit() else 1, 1)
        job = {
            "id": rec["id"],
            "array_id": rec["array_id"] if not is_null(rec["array_id"]) else None,
            "array_task": None if is_null(rec["array_task"]) else rec["array_task"],
            "ntasks": ntasks,
            "user": rec["user"],
            "account": rec["account"],
            "partition": part_list[0] if part_list else "",
            "partitions": part_list,
            "state": rec["state"],
            "reason": "" if is_null(rec["reason"]) else rec["reason"],
            "tres": tres,
            "submit": parse_time(rec["submit"]),
            "eligible": parse_time(rec["eligible"]),
            "start": parse_time(rec["start"]),
            "end": parse_time(rec["end"]),
            "timelimit_min": parse_duration_min(rec["timelimit"]),
            "qos": rec["qos"],
            "num_nodes": nodes,
            "nodelist": "" if is_null(rec["nodelist"]) else rec["nodelist"],
            "dependency": "" if is_null(rec["dependency"]) else rec["dependency"],
            "features": "" if is_null(rec["features"]) else rec["features"],
            "reservation": "" if is_null(rec["reservation"]) else rec["reservation"],
            "name": rec["name"],
        }
        jobs.append(job)
    return jobs


# --------------------------------------------------------------------------
# sprio
# --------------------------------------------------------------------------
SPRIO_FORMAT = "%i|%u|%r|%o|%Y|%A|%F|%J|%P|%Q|%T|%n|%N|%a|%f|%j|%p|%q|%S"
SPRIO_KEYS = ["id", "user", "partition", "account", "priority", "age", "fairshare", "jobsize",
              "partition_w", "qos_w", "tres_w", "qos", "nice", "age_n", "fairshare_n",
              "jobsize_n", "partition_n", "qos_n", "site"]


def _f(x: str) -> float:
    try:
        return float(x)
    except ValueError:
        return 0.0


def parse_sprio(text: str) -> Dict[str, Dict[str, Any]]:
    """Job id -> weighted priority components (as printed by ``sprio``)."""
    out: Dict[str, Dict[str, Any]] = {}
    for line in text.splitlines():
        p = line.rstrip("\n").split("|")
        if len(p) < len(SPRIO_KEYS):
            continue
        d = dict(zip(SPRIO_KEYS, p))
        tres_total = 0.0
        for kv in d["tres_w"].split(","):
            if "=" in kv:
                tres_total += _f(kv.split("=", 1)[1])
        out[d["id"]] = {
            "user": d["user"], "partition": d["partition"], "account": d["account"], "qos": d["qos"],
            "priority": _f(d["priority"]),
            "age": _f(d["age"]), "fairshare": _f(d["fairshare"]), "jobsize": _f(d["jobsize"]),
            "partition_w": _f(d["partition_w"]), "qos_w": _f(d["qos_w"]), "tres": tres_total,
            "nice": _f(d["nice"]), "site": _f(d["site"]),
            "age_n": _f(d["age_n"]), "fairshare_n": _f(d["fairshare_n"]),
            "jobsize_n": _f(d["jobsize_n"]), "partition_n": _f(d["partition_n"]),
            "qos_n": _f(d["qos_n"]),
        }
    return out


# --------------------------------------------------------------------------
# sshare (fair-share tree)
# --------------------------------------------------------------------------
SSHARE_ARGS = ["-a", "-n", "-P", "-o",
               "Account,User,RawShares,NormShares,RawUsage,NormUsage,EffectvUsage,FairShare,LevelFS"]


def _num(x: str) -> Optional[float]:
    x = x.strip()
    if not x:
        return None
    if x.lower() == "inf":
        return float("inf")
    try:
        return float(x)
    except ValueError:
        return None


def parse_sshare(text: str) -> List[Dict[str, Any]]:
    """Return association rows in tree order, each with ``depth`` and ``parent`` (index)."""
    rows: List[Dict[str, Any]] = []
    stack: List[Tuple[int, int]] = []  # (depth, index)
    for line in text.splitlines():
        if not line.strip():
            continue
        p = line.split("|")
        if len(p) < 9:
            continue
        raw_acct = p[0]
        depth = len(raw_acct) - len(raw_acct.lstrip(" "))
        while stack and stack[-1][0] >= depth:
            stack.pop()
        parent = stack[-1][1] if stack else None
        idx = len(rows)
        user = p[1].strip()
        rows.append({
            "idx": idx, "depth": depth, "parent": parent,
            "account": raw_acct.strip(), "user": user or None,
            "raw_shares": _num(p[2]), "norm_shares": _num(p[3]), "raw_usage": _num(p[4]),
            "norm_usage": _num(p[5]), "effective_usage": _num(p[6]), "fairshare": _num(p[7]),
            "level_fs": _num(p[8]),
        })
        stack.append((depth, idx))
    return rows


# --------------------------------------------------------------------------
# scontrol ... -o  (key=value records, one per line)
# --------------------------------------------------------------------------
_KV_SPLIT = re.compile(r"\s+(?=[A-Za-z][A-Za-z0-9_/:.\-]*=)")


def parse_kv_line(line: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for tok in _KV_SPLIT.split(line.strip()):
        if "=" in tok:
            k, v = tok.split("=", 1)
            out[k] = v.strip()
    return out


def _csv(v: Optional[str]) -> Optional[List[str]]:
    """``ALL`` / empty -> None (meaning unrestricted), else list."""
    if v is None or v.strip() in ("", "ALL", "(null)", "N/A"):
        return None
    return [x for x in v.split(",") if x]


_GPU_GRES = re.compile(r"gpu(?::([A-Za-z0-9_.\-]+))?:(\d+)")
_BAD_STATE = ("DOWN", "DRAIN", "FAIL", "FUTURE", "INVAL", "MAINT", "POWER", "NOT_RESPONDING", "UNKNOWN", "PERFCTRS")


def parse_nodes(text: str) -> List[Dict[str, Any]]:
    nodes = []
    for line in text.splitlines():
        if not line.startswith("NodeName="):
            continue
        d = parse_kv_line(line)
        gres = d.get("Gres", "")
        gpu_tot, gpu_type = 0, None
        for m in _GPU_GRES.finditer(gres):
            gpu_tot += int(m.group(2))
            gpu_type = gpu_type or m.group(1)
        cfg = parse_tres(d.get("CfgTRES"))
        alloc = parse_tres(d.get("AllocTRES"))
        if cfg["gpu"]:
            gpu_tot = cfg["gpu"]
        state = d.get("State", "")
        base = state.split("+")[0].rstrip("*~#%$@^-!")
        nodes.append({
            "name": d["NodeName"],
            "cpu_tot": int(d.get("CPUTot", 0) or 0),
            "cpu_alloc": int(d.get("CPUAlloc", 0) or 0),
            "mem_tot_mb": float(d.get("RealMemory", 0) or 0),
            "mem_alloc_mb": float(d.get("AllocMem", 0) or 0),
            "gpu_tot": gpu_tot, "gpu_alloc": alloc["gpu"], "gpu_type": gpu_type,
            "features": set(f for f in d.get("ActiveFeatures", "").split(",") if f and f != "(null)"),
            "partitions": [p for p in d.get("Partitions", "").split(",") if p],
            "state": state, "base_state": base,
            "usable": not any(b in state for b in _BAD_STATE),
            "weight": int(d.get("Weight", 1) or 1),
            "reason": d.get("Reason", ""),
        })
    return nodes


def parse_partitions(text: str) -> List[Dict[str, Any]]:
    parts = []
    for line in text.splitlines():
        if not line.startswith("PartitionName="):
            continue
        d = parse_kv_line(line)
        tres = parse_tres(d.get("TRES"))
        parts.append({
            "name": d["PartitionName"],
            "state": d.get("State", "UP"),
            "default": d.get("Default") == "YES",
            "hidden": d.get("Hidden") == "YES",
            "root_only": d.get("RootOnly") == "YES",
            "req_resv": d.get("ReqResv") == "YES",
            "max_time_min": parse_duration_min(d.get("MaxTime")),
            "default_time_min": parse_duration_min(d.get("DefaultTime")),
            "max_nodes": None if d.get("MaxNodes", "UNLIMITED") == "UNLIMITED" else int(d["MaxNodes"]),
            "min_nodes": int(d.get("MinNodes", 0) or 0),
            "max_cpus_per_node": None if d.get("MaxCPUsPerNode", "UNLIMITED") == "UNLIMITED" else int(d["MaxCPUsPerNode"]),
            "allow_groups": _csv(d.get("AllowGroups")),
            "allow_accounts": _csv(d.get("AllowAccounts")),
            "deny_accounts": _csv(d.get("DenyAccounts")) or [],
            "allow_qos": _csv(d.get("AllowQos")),
            "deny_qos": _csv(d.get("DenyQos")) or [],
            "qos": None if d.get("QoS", "N/A") in ("N/A", "(null)") else d["QoS"],
            "nodes_expr": d.get("Nodes", ""),
            "total_cpus": int(d.get("TotalCPUs", 0) or 0),
            "total_nodes": int(d.get("TotalNodes", 0) or 0),
            "tres": tres,
            "billing_weights": d.get("TRESBillingWeights", ""),
            "priority_factor": int(d.get("PriorityJobFactor", 1) or 1),
            "priority_tier": int(d.get("PriorityTier", 1) or 1),
            "oversubscribe": d.get("OverSubscribe", ""),
        })
    return parts


def parse_reservations(text: str) -> List[Dict[str, Any]]:
    out = []
    for line in text.splitlines():
        if not line.startswith("ReservationName="):
            continue
        d = parse_kv_line(line)
        out.append({
            "name": d["ReservationName"],
            "start": parse_time(d.get("StartTime")), "end": parse_time(d.get("EndTime")),
            "nodes_expr": d.get("Nodes", ""),
            "flags": [f for f in d.get("Flags", "").split(",") if f],
            "users": [u for u in d.get("Users", "").split(",") if u and u != "(null)"],
            "accounts": [u for u in d.get("Accounts", "").split(",") if u and u != "(null)"],
            "groups": [u for u in d.get("Groups", "").split(",") if u and u != "(null)"],
            "partition": d.get("PartitionName", ""),
            "state": d.get("State", ""),
        })
    return out


def parse_config(text: str) -> Dict[str, str]:
    """``scontrol show config`` -> {Key: value}."""
    out: Dict[str, str] = {}
    for line in text.splitlines():
        if "=" not in line or line.startswith(("Configuration data", "Slurmctld(primary)", "Cgroup")):
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        if k and " " not in k:
            out[k] = v.strip()
    return out


def parse_pipe_table(text: str, columns: List[str]) -> List[Dict[str, str]]:
    """Parse ``-nP`` (parsable2) output into dicts using the given column names."""
    rows = []
    for line in text.splitlines():
        if not line.strip():
            continue
        parts = line.split("|")
        parts += [""] * (len(columns) - len(parts))
        rows.append(dict(zip(columns, parts)))
    return rows


def parse_sdiag(text: str) -> Dict[str, Any]:
    """A few scheduler health numbers from ``sdiag``."""
    out: Dict[str, Any] = {}
    section = None
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("Backfilling stats"):
            section = "bf"
        elif s.startswith("Main schedule statistics"):
            section = "main"
        elif s.startswith("Remote Procedure Call"):
            section = None
        if section == "bf":
            m = re.match(r"Total backfilled jobs \(since last stats cycle start\):\s+(\d+)", s)
            if m:
                out["bf_jobs_recent"] = int(m.group(1))
            m = re.match(r"Last cycle:\s+(\d+)", s)
            if m:
                out["bf_last_cycle_us"] = int(m.group(1))
            m = re.match(r"Mean cycle:\s+(\d+)", s)
            if m:
                out["bf_mean_cycle_us"] = int(m.group(1))
            m = re.match(r"Last depth cycle:\s+(\d+)", s)
            if m:
                out["bf_last_depth"] = int(m.group(1))
        m = re.match(r"Jobs submitted:\s+(\d+)", s)
        if m:
            out["jobs_submitted"] = int(m.group(1))
        m = re.match(r"Jobs started:\s+(\d+)", s)
        if m:
            out["jobs_started"] = int(m.group(1))
        m = re.match(r"Data since\s+(.*?)\s*\(", s)
        if m:
            out["since"] = m.group(1)
    return out


# --------------------------------------------------------------------------
# Feature expressions (--constraint)
# --------------------------------------------------------------------------
def compile_feature_expr(expr: str) -> Callable[[Set[str]], bool]:
    """Compile a Slurm constraint such as ``nomig&(gpu40|gpu80)`` to a predicate.

    Supports ``&``, ``|``, parentheses, ``[a|b]`` (treated as OR) and ignores
    ``*N`` / ``:N`` count suffixes.  Unparseable input matches every node.
    """
    expr = (expr or "").strip()
    if not expr or expr in ("(null)", "N/A"):
        return lambda feats: True
    tokens = re.findall(r"[A-Za-z0-9_.\-]+|[&|()\[\]]", re.sub(r"[*:]\d+", "", expr))
    pos = 0

    def peek() -> Optional[str]:
        return tokens[pos] if pos < len(tokens) else None

    def parse_or():
        nonlocal pos
        left = parse_and()
        while peek() == "|":
            pos += 1
            right = parse_and()
            l, r = left, right
            left = (lambda l, r: lambda f: l(f) or r(f))(l, r)
        return left

    def parse_and():
        nonlocal pos
        left = parse_atom()
        while peek() == "&":
            pos += 1
            right = parse_atom()
            l, r = left, right
            left = (lambda l, r: lambda f: l(f) and r(f))(l, r)
        return left

    def parse_atom():
        nonlocal pos
        t = peek()
        if t in ("(", "["):
            pos += 1
            inner = parse_or()
            if peek() in (")", "]"):
                pos += 1
            return inner
        if t is None or t in ("&", "|", ")", "]"):
            raise ValueError("bad constraint")
        pos += 1
        return lambda f, t=t: t in f

    try:
        pred = parse_or()
        if pos != len(tokens):
            raise ValueError("trailing tokens")
        return pred
    except ValueError:
        return lambda feats: True


_GFREE_ROW = re.compile(r"^\s*(?P<model>.+?)\s{2,}(?P<free>\d+)/(?P<total>\d+)\s+(?P<cores>\d+)\s+(?P<mem>\d+)\s*GB\s+(?P<directive>.+?)\s*$")


def parse_gfree(text: str) -> List[Dict[str, Any]]:
    """Rows of the site's ``gfree`` table: GPU model, free/total, soft cores & memory per GPU, directive."""
    rows = []
    for line in text.splitlines():
        m = _GFREE_ROW.match(line)
        if not m:
            continue
        d = m.groupdict()
        model = d["model"].strip()
        who = re.search(r"\((\w[\w\-]*)\)\s*$", model)
        rows.append({"model": model, "free": int(d["free"]), "total": int(d["total"]), "cores_per_gpu": int(d["cores"]),
                     "mem_gb_per_gpu": int(d["mem"]), "directive": d["directive"],
                     "restricted": "restricted" in d["directive"].lower(), "group": who.group(1) if who else None})
    return rows
