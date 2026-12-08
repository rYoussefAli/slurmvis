#!/usr/bin/env python3
"""Compare the simulator's start times with the ones Slurm itself has planned (squeue --start).

Run on a login node:  python3 tools/validate_sim.py
"""
import os, statistics, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app.runner import SlurmRunner
from app.sim import Sim
from app.snapshot import Collector, Snapshot

c = Collector(SlurmRunner()); c.refresh(); s = Snapshot(c); sim = Sim(s)
errs = [(sim.start[j["id"]] - j["start"]) / 60 for j in s.jobs if j["pending"] and j["start"] and sim.start.get(j["id"])]
print("pending jobs: %d, planned by Slurm: %d, replayed by model: %d (%.1fs)" % (
    s.n_pending, sum(1 for j in s.jobs if j["pending"] and j["start"]), len(sim.entries), sim.build_seconds))
if errs:
    ae = [abs(e) for e in errs]
    print("compared %d jobs | median offset %+.0f min (negative = model earlier) | median |error| %.0f min" % (len(errs), statistics.median(errs), statistics.median(ae)))
    for lim in (30, 60, 120, 360):
        print("  within %3d min: %3.0f%%" % (lim, 100 * sum(a <= lim for a in ae) / len(ae)))
