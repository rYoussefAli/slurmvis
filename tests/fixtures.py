"""Synthetic Slurm output (no real users) that goes through the real parsers."""
import time

from app import parse
from app.runner import CommandResult

NOW = time.time()


def iso(offset_min):
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(NOW + offset_min * 60))


def sq(id, user="alice", account="grpa", part="cpu", state="PENDING", reason="Priority", cpus=4, mem="8G", gpus=0,
       nodes=1, limit="01:00:00", qos="short", start="N/A", end="N/A", nodelist="", features="", dep="", name="job", array_task="N/A"):
    tres = "cpu=%d,mem=%s,node=%d,billing=%d" % (cpus, mem, nodes, cpus) + (",gres/gpu=%d" % gpus if gpus else "")
    vals = {"id": str(id), "array_id": str(id), "array_task": array_task, "user": user, "account": account, "partition": part,
            "state": state, "reason": reason, "tres": tres, "submit": iso(-600), "eligible": iso(-600), "start": start, "end": end,
            "timelimit": limit, "qos": qos, "nodes": str(nodes), "nodelist": nodelist, "dependency": dep or "(null)",
            "features": features or "(null)", "reservation": "(null)", "name": name}
    return "".join(vals[k].ljust(w)[:w] for k, _n, w in parse.SQUEUE_FIELDS)


def sp(id, user, part, prio, age=0, fs=0, js=1, qos_w=0, qos="short", acct="grpa"):
    # %i|%u|%r|%o|%Y|%A|%F|%J|%P|%Q|%T|%n|%N|%a|%f|%j|%p|%q|%S
    return "|".join(map(str, [id, user, part, acct, prio, age, fs, js, 1, qos_w, "cpu=0,mem=0", qos, 0, 0, 0, 0, 1, 0, 0]))


NODES = "\n".join([
    "NodeName=n1 CPUAlloc=8 CPUTot=16 RealMemory=64000 AllocMem=32768 Gres=(null) State=MIXED Partitions=cpu,all  ActiveFeatures=intel CfgTRES=cpu=16,mem=62G,node=1 AllocTRES=cpu=8,mem=32G Weight=1",
    "NodeName=g1 CPUAlloc=4 CPUTot=32 RealMemory=256000 AllocMem=65536 Gres=gpu:a100:4(S:0-1) State=MIXED Partitions=gpu,lab  ActiveFeatures=a100,gpu80 CfgTRES=cpu=32,mem=250G,node=1,gres/gpu=4 AllocTRES=cpu=4,mem=64G,gres/gpu=3 Weight=1",
    "NodeName=d1 CPUAlloc=0 CPUTot=16 RealMemory=64000 AllocMem=0 Gres=(null) State=DOWN* Partitions=cpu CfgTRES=cpu=16,mem=62G,node=1 Weight=1 Reason=broken [root@x]",
])
PARTS = "\n".join([
    "PartitionName=cpu AllowGroups=ALL AllowAccounts=ALL AllowQos=ALL Default=YES MaxTime=1-00:00:00 State=UP TotalCPUs=32 TotalNodes=2 PriorityJobFactor=1 PriorityTier=1 TRES=cpu=32,mem=125G,node=2",
    "PartitionName=gpu AllowGroups=ALL AllowAccounts=ALL AllowQos=ALL Default=NO MaxTime=3-00:00:00 State=UP TotalCPUs=32 TotalNodes=1 PriorityJobFactor=1 PriorityTier=1 TRES=cpu=32,mem=250G,node=1,gres/gpu=4",
    "PartitionName=lab AllowGroups=labgrp AllowAccounts=ALL AllowQos=ALL Default=NO MaxTime=3-00:00:00 State=UP TotalCPUs=32 TotalNodes=1 PriorityJobFactor=5000 PriorityTier=1 TRES=cpu=32,node=1,gres/gpu=4",
    "PartitionName=all AllowGroups=ALL AllowAccounts=ALL Default=NO MaxTime=00:10:00 State=DOWN TotalCPUs=48 TotalNodes=3 PriorityJobFactor=1 PriorityTier=1",
])
CONFIG = """ClusterName             = testc
PriorityWeightAge       = 1000
PriorityWeightFairShare = 2000
PriorityWeightJobSize   = 1000
PriorityWeightPartition = 1
PriorityWeightQOS       = 800
PriorityMaxAge          = 7-00:00:00
PriorityDecayHalfLife   = 7-00:00:00
PriorityFlags           = NO_NORMAL_PART
PrivateData             = none
SchedulerParameters     = bf_window=1440,bf_resolution=300,bf_max_job_test=100,bf_max_job_user_part=3
SLURM_VERSION           = 26.05.0
"""
QOS = "normal|0||||||\nshort|1000||cpu=100|50|100||\ngpu-short|1000||gres/gpu=4|2|10||\n"
SSHARE = "\n".join([
    "root||||1000|0|1.000000||",
    " grpa||1|0.500000|600|0.600000|0.600000||0.833333",
    "  grpa|alice|1|0.500000|500|0.500000|0.833333|0.750000|0.600000",
    "  grpa|carol|1|0.500000|100|0.100000|0.166667|0.250000|3.000000",
    " grpb||1|0.500000|400|0.400000|0.400000||1.250000",
    "  grpb|bob|1|0.500000|400|0.400000|1.000000|0.500000|0.500000",
])
SDIAG = "Main schedule statistics (microseconds):\n\tLast cycle:   10\nBackfilling stats\n\tTotal backfilled jobs (since last stats cycle start): 7\n\tLast cycle:   5\n\tMean cycle:   4\n\tLast depth cycle: 3\n"

# running job R1 holds 8 of n1's 16 cores until +60 min; queue below exercises backfill
SQUEUE = "\n".join([
    sq(1, "bob", "grpb", state="RUNNING", reason="None", cpus=8, mem="32G", start=iso(-30), end=iso(60), nodelist="n1", limit="01:30:00"),
    sq(2, "alice", cpus=12, mem="8G", limit="01:00:00"),                               # A: needs 12, waits for R1 to end
    sq(3, "carol", "grpa", cpus=4, mem="4G", limit="00:30:00"),                        # B: fits now (backfill)
    sq(4, "bob", "grpb", cpus=8, mem="4G", limit="02:00:00"),                          # C
    sq(5, "alice", cpus=4, reason="JobHeldUser", limit="01:00:00"),                    # held, no priority
    sq(6, "alice", "grpa", part="gpu", cpus=4, mem="16G", gpus=2, qos="gpu-short", limit="01:00:00"),
])
SPRIO = "\n".join([sp(2, "alice", "cpu", 500, age=100, fs=1500, js=10, qos_w=800, qos="short"),
                   sp(3, "carol", "cpu", 300, age=100, fs=500, js=5, qos_w=800),
                   sp(4, "bob", "cpu", 200, age=50, fs=1000, js=10, qos_w=800),
                   sp(6, "alice", "gpu", 450, age=100, fs=1500, js=10, qos_w=800, qos="gpu-short")])


GFREE = """
 80 GB A100            0/232         12         240 GB      #SBATCH --constraint=gpu80
 10 GB MIG A100        36/56          1          32 GB      #SBATCH --constraint=mig
141 GB H200 (ailab)    0/144          8         185 GB      (restricted access)
"""


SACCT_JOB = "\n".join([
    "900|900|train|alice|grpa|cpu|short|TIMEOUT|0:15||2026-01-01T10:00:00|2026-01-01T10:00:00|2026-01-01T10:20:00|2026-01-01T11:20:00|3600|01:00:00|00:30:00|8|32G||billing=8,cpu=8,mem=32G,node=1||n1|/home/alice",
    "900.batch|900.batch||||||TIMEOUT|0:15||||2026-01-01T10:20:00|2026-01-01T11:20:00|3600||00:30:00|8||30000000K||cpu=00:30:00,mem=30000000K,gres/gpuutil=20|n1|",
])


class FakeRunner:
    """Maps the argv of each Slurm command to canned text."""
    def __init__(self, strict=False):
        self.config = CONFIG.replace("PrivateData             = none", "PrivateData             = jobs" if strict else "PrivateData             = none")

    def run(self, argv, timeout=None, stdin=None):
        c, a = argv[0], argv[1:]
        out = ""
        if c == "squeue": out = SQUEUE
        elif c == "sprio": out = SPRIO
        elif c == "sshare": out = SSHARE
        elif c == "sdiag": out = SDIAG
        elif c == "gfree": out = GFREE
        elif c == "scontrol":
            if "node" in a: out = NODES
            elif "partition" in a: out = PARTS
            elif "reservation" in a: out = ""
            elif "config" in a: out = self.config
        elif c == "sacctmgr":
            out = QOS if "qos" in a else "grpa||short,gpu-short|short||||\n"
        elif c == "id": out = "alice grpa labgrp"
        elif c == "sacct": out = SACCT_JOB if "-j" in a and a[a.index("-j") + 1] == "900" else ""
        elif c == "sstat": out = "1.batch|cpu=00:20:00,mem=2048000K,gres/gpuutil=10\n1.extern|energy=0\n"
        return CommandResult(True, out, "", 0.0, argv)
