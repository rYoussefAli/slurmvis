"""Run Slurm client commands safely.

* never uses a shell (arguments are passed as a list),
* always has a timeout,
* strips user-level Slurm environment variables so that a personal
  ``SQUEUE_FORMAT`` etc. cannot change the output we parse,
* records how long each call took so the UI can show a data-freshness footer.
"""
from __future__ import annotations

import logging
import os
import subprocess
import time
from typing import Dict, List, Optional, Tuple

log = logging.getLogger("slurmvis.runner")

_STRIP_PREFIXES = ("SQUEUE_", "SINFO_", "SACCT_", "SSHARE_", "SPRIO_", "SACCTMGR_", "SBATCH_", "SLURM_CONF_ARGS")


def clean_env() -> Dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(_STRIP_PREFIXES)}
    env["LC_ALL"] = "C"
    env["SLURM_TIME_FORMAT"] = "standard"
    return env


class CommandResult:
    __slots__ = ("ok", "out", "err", "seconds", "argv")

    def __init__(self, ok: bool, out: str, err: str, seconds: float, argv: List[str]):
        self.ok, self.out, self.err, self.seconds, self.argv = ok, out, err, seconds, argv


class SlurmRunner:
    """Thin wrapper over subprocess; subclass or replace in tests."""

    def __init__(self, default_timeout: float = 30.0):
        self.default_timeout = default_timeout
        self._env = clean_env()

    def run(self, argv: List[str], timeout: Optional[float] = None, stdin: Optional[str] = None) -> CommandResult:
        t0 = time.time()
        try:
            p = subprocess.run(
                argv, capture_output=True, text=True, errors="replace", input=stdin,
                timeout=timeout or self.default_timeout, env=self._env, check=False,
            )
            ok = p.returncode == 0
            res = CommandResult(ok, p.stdout, p.stderr.strip(), time.time() - t0, argv)
        except FileNotFoundError:
            res = CommandResult(False, "", "command not found: %s" % argv[0], time.time() - t0, argv)
        except subprocess.TimeoutExpired:
            res = CommandResult(False, "", "timed out after %.0fs" % (timeout or self.default_timeout),
                                time.time() - t0, argv)
        except OSError as e:  # pragma: no cover - defensive
            res = CommandResult(False, "", str(e), time.time() - t0, argv)
        if not res.ok:
            log.warning("command failed: %s -> %s", " ".join(argv[:4]), res.err[:200])
        else:
            log.debug("%s took %.2fs", " ".join(argv[:3]), res.seconds)
        return res
