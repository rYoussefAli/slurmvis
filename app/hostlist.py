"""Expand Slurm hostlist expressions such as ``della-h12n[1-3,7],della-i14g[1-2]``.

Pure Python so the server does not need to shell out to ``scontrol show hostnames``
for every job.  Handles zero padded ranges and several bracket groups per name.
"""
from __future__ import annotations

import re
from typing import Iterator, List

_RANGE = re.compile(r"^(\d+)(?:-(\d+))?$")


def _split_top_level(expr: str) -> List[str]:
    """Split on commas that are not inside [...]."""
    out, depth, cur = [], 0, []
    for ch in expr:
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth = max(0, depth - 1)
        if ch == "," and depth == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    if cur:
        out.append("".join(cur))
    return [p.strip() for p in out if p.strip()]


def _expand_one(token: str) -> Iterator[str]:
    lb = token.find("[")
    if lb < 0:
        yield token
        return
    rb = token.find("]", lb)
    if rb < 0:  # malformed - return as-is
        yield token
        return
    prefix, body, rest = token[:lb], token[lb + 1:rb], token[rb + 1:]
    for part in body.split(","):
        m = _RANGE.match(part.strip())
        if not m:
            continue
        lo_s = m.group(1)
        hi_s = m.group(2) or lo_s
        width = len(lo_s) if lo_s.startswith("0") or len(hi_s) == len(lo_s) else 0
        lo, hi = int(lo_s), int(hi_s)
        if hi - lo > 100000:  # absurd range, refuse
            continue
        for n in range(lo, hi + 1):
            num = str(n).zfill(width) if width else str(n)
            for tail in _expand_one(rest):
                yield prefix + num + tail


def expand(expr: str) -> List[str]:
    """Return the list of host names for a Slurm hostlist expression."""
    if not expr or expr in ("(null)", "N/A", "None"):
        return []
    out: List[str] = []
    for tok in _split_top_level(expr):
        out.extend(_expand_one(tok))
    return out
