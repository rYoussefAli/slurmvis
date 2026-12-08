# Slurm Priority Explorer

A small web page for Princeton Research Computing users (and support staff) that answers
**"why is my job not running?"** It runs on a login node, reads Slurm directly, and explains in plain
English and with a *cars-in-traffic* analogy:

* the user's queue, each job's **priority** and exactly what it is made of (age, fair share, QOS, job size, partition)
* their **place in line** among everyone else, who is ahead of them and why
* **fair share** compared with all other users, as the Fair Tree (account first, then person), with 30 days of decayed usage
* a **what-if simulator**: change memory, cores, GPUs, nodes, time limit or partition and see the new priority,
  rank and an **estimated start time**; compares every partition the user can use and suggests changes that help
* **partitions** the user can use (groups / accounts read from Slurm), which are special for them, and live load; plus the `gfree` GPU table
* a **job lookup**: paste any job id and get the right view for its stage (pending: reason, rank, priority; running: time left and live CPU / memory / GPU use; finished: wait, run time, efficiency, exit code, and what to change next time)
* the **traffic scene**: cars = jobs, gate = scheduler, garage = the real nodes, with a time-lapse of the line draining
* a glossary of every pending-reason code

The page detects who is looking automatically, and anyone can type another NetID to see that user's view.

Author: Youssef Ali <ryali@princeton.edu> (any questions send me an email)

## Run it

```bash
python3 slurmvis.py                 # http://127.0.0.1:8765, needs Python 3.9+ and numpy (for start-time estimates)
python3 slurmvis.py --port 9000 -v
```

Standard library only, plus `numpy` for the backfill replay (without it everything works except start-time estimates).
No internet access or CDN is needed; fonts are system fonts.

### Letting users reach it

The server binds to `127.0.0.1` by default. Users open it through an SSH tunnel to the login node:

```bash
ssh -L 8765:localhost:8765 della.princeton.edu      # then browse to http://localhost:8765
```

**How the user is detected.** A tunnelled connection reaches the server from the user's own `sshd` process, and the
kernel records that socket's owner in `/proc/net/tcp`, so the server learns the real uid with no login (the `ident`
trick). Only loopback peers are trusted this way. Alternatives:

| Situation | Option |
|---|---|
| Each user runs their own copy | nothing: falls back to `--user` (default: the account running it) |
| Central service behind a reverse proxy / OnDemand that authenticates users | `--trust-header X-Remote-User` (only enable when the proxy always sets it and the port is not directly reachable) |

Run it centrally as an unprivileged account (it only needs to run Slurm *read-only* commands), for example in `tmux`
or a systemd user service:

```ini
[Service]
ExecStart=/usr/bin/python3 /path/to/slurmvis/slurmvis.py --port 8765
Restart=on-failure
Nice=5
```

### Privacy

Everything shown is what `squeue`, `sprio`, `sshare` and `sacct` already reveal to any cluster user. If Slurm's
`PrivateData` is set, the server automatically **only lets people see themselves** (override: `--no-switch-restriction`).
By default other users' NetIDs are masked in the page (`j•••`), with a toggle in the user menu.

### Options

| Flag | Meaning |
|---|---|
| `--host`, `--port` | bind address (default `127.0.0.1:8765`) |
| `--user NAME` | user shown when the visitor cannot be identified |
| `--trust-header H` | take the user from a header set by a trusted proxy |
| `--interval S` | seconds between Slurm refreshes (default 45) |
| `--slurm-conf`, `--job-submit` | site files read for the routing rules (defaults `/etc/slurm/...`) |

## What it asks Slurm (and how often)

It never polls per page view. One background thread refreshes a shared snapshot:
`squeue -O` (~0.8 s), `sprio`, `scontrol show node -o` every 45 s; `sshare -a`, reservations, `sdiag` every 2 min;
`scontrol show partition|config`, `sacctmgr show qos` every 5-30 min; `gfree` every minute (the page shows its GPU availability table). A job lookup runs one `sacct -j` (and, for the owner's running jobs, one `sstat`). Per-user `sacct` (30 days)
and group/association lookups are cached for 5 minutes, and one cluster-wide 3-day `sacct` runs in the background
every 30 minutes for real wait-time statistics. It deliberately avoids `scontrol show job` (7 s, 22 MB on Della).

## How it works

* **Priority** is read from `sprio` for waiting jobs. For hypothetical jobs it uses Slurm's own formulas: job size =
  mean of node share and CPU share, QOS = weight x QOS priority / highest QOS priority, partition = factor x weight
  (`NO_NORMAL_PART`), age = 0, fair share = the user's current factor. On Della these reproduce `sprio` for 3,566 of 3,571 jobs.
* **Rank** = 1 + the waiting, schedulable jobs in the partition with higher priority. Held, dependency, limit and
  begin-time jobs are not "in line" (they are parked on the shoulder).
* **Routing** (which partition and QOS a request gets) comes from the site's `job_submit.lua`: test <= 1 h, short <= 24 h,
  medium <= 72 h, long up to 6 days; GPU jobs get `gpu-*`; <= 1 h GPU jobs go to `gputest`.
* **Estimated start** replays Slurm's conservative backfill (`app/sim.py`): jobs in priority order each take the
  earliest slot where enough nodes have the CPUs, memory and GPUs free for their whole time limit; running jobs release
  at their time limits; maintenance reservations block nodes; `bf_max_job_user_part` and `bf_window` are respected.
  A hypothetical job is inserted at its priority by restoring a checkpoint and replaying only the jobs ahead of it.
* **Accuracy.** `python3 tools/validate_sim.py` compares the model with Slurm's own planned start times. On Della
  about 4 in 10 agree within 30 min and 6 in 10 within 2 h; the model tends to be slightly early. Real waits are usually
  shorter than planned because jobs often finish before their limit. The page shows real recent waits next to the estimate.

## Develop / test

```bash
python3 -m unittest discover -s tests -t .     # parsers, formulas, simulator, HTTP API (no Slurm needed)
tools/restart.sh                                # restart the dev server on :8765
python3 tools/validate_sim.py                   # model vs. Slurm's own plans (needs Slurm)
```

```
slurmvis.py          entry point
app/parse.py         parsers for squeue / sprio / sshare / scontrol / sacctmgr / gfree
app/snapshot.py      rate-limited collection, job enrichment, ranking indices
app/sim.py           backfill replay (numpy)
app/policy.py        site routing rules (job_submit.lua), partition descriptions
app/access.py        partition access + "special" perks per user
app/views.py         JSON for the page; what-if engine
app/history.py       sacct usage history and wait statistics
app/identity.py      who is looking (loopback socket owner)
web/                 the single-page app (no build step, no dependencies)
```
