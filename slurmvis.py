#!/usr/bin/env python3
"""Slurm Priority Explorer - Princeton Research Computing.

Author: Youssef Ali ryali@princeton.edu (any questions send me on email)
"""
import argparse
import getpass
import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.policy import load_policy      # noqa: E402
from app.runner import SlurmRunner      # noqa: E402
from app.server import serve            # noqa: E402
from app.views import Service           # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1", help="bind address (default 127.0.0.1; use an SSH tunnel)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--user", default=getpass.getuser(), help="user shown when the visitor cannot be identified")
    ap.add_argument("--trust-header", default=None, metavar="HEADER",
                    help="take the user name from this header set by a trusted reverse proxy (e.g. X-Remote-User)")
    ap.add_argument("--no-switch-restriction", action="store_true",
                    help="allow viewing other users even if Slurm's PrivateData is set")
    ap.add_argument("--interval", type=float, default=45.0, help="seconds between Slurm refreshes")
    ap.add_argument("--slurm-conf", default="/etc/slurm/slurm.conf")
    ap.add_argument("--job-submit", default="/etc/slurm/job_submit.lua")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        os.nice(5)   # be polite on a shared login node
    except OSError:
        pass
    svc = Service(SlurmRunner(), load_policy(a.slurm_conf, a.job_submit), a.interval)
    svc.start()
    if not svc.store.wait_ready(90):
        logging.error("no Slurm data after 90 s - is Slurm reachable from this node?")
    serve(svc, a.host, a.port, a.user, a.trust_header, a.no_switch_restriction)
    return 0


if __name__ == "__main__":
    sys.exit(main())
