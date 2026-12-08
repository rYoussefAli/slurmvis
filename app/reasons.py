"""Plain-English (and traffic-analogy) explanations of Slurm pending-reason codes.

``kind`` drives the UI colour and whether a job competes for resources:

  ready      just submitted / being evaluated          (competes)
  queued     waiting its turn in priority order        (competes)
  front      first in line, waiting for free resources (competes)
  held       a hold is on the job                      (does not compete)
  waiting    waiting for a dependency / begin time     (does not compete)
  limit      a per-user / per-group limit is reached   (does not compete right now)
  stuck      the request itself is a problem           (will not run until fixed)
  maint      nodes unavailable (maintenance / down)    (does not compete right now)
  other
"""
from __future__ import annotations

import re
from typing import Any, Dict

COMPETING_KINDS = {"ready", "queued", "front"}

# Reasons for which a pending job takes part in scheduling.
SCHEDULABLE = {"Priority", "Resources", "None", ""}

_R: Dict[str, Dict[str, str]] = {
    "Priority": dict(
        kind="queued", title="Waiting its turn",
        plain="Jobs that are ahead of yours in priority order will be considered first. Nothing is wrong with your job.",
        traffic="There are cars ahead of you in line at the gate. Slurm does not serve cars first-come-first-served; "
                "it waves through the car with the highest priority first.",
        fix="Be patient, or make your request easier to fit: a shorter time limit and smaller memory/CPU request "
            "let the scheduler slot you into gaps (backfill)."),
    "Resources": dict(
        kind="front", title="Next in line, waiting for space",
        plain="Your job is at the front of its line but the cluster does not yet have a free slot big enough for it.",
        traffic="You are first at the gate, but no parking space big enough for your vehicle is free. "
                "Slurm holds a space for you as running jobs finish.",
        fix="Ask for less (CPUs, memory, GPUs, nodes) or a shorter time limit if you can; the job starts as soon as "
            "enough resources are free."),
    "None": dict(
        kind="ready", title="Just arrived",
        plain="The scheduler has not evaluated this job yet, or it is about to start.",
        traffic="Your car just pulled up to the entrance; the traffic officer has not looked at it yet.",
        fix="Check again in a minute."),
    "Dependency": dict(
        kind="waiting", title="Waiting for another job",
        plain="This job was submitted with --dependency and the job(s) it depends on have not finished yet.",
        traffic="You asked to wait for a friend's car to arrive (and finish parking) before you drive in.",
        fix="Look at the dependency column. If the other job is stuck, fix that one first."),
    "DependencyNeverSatisfied": dict(
        kind="stuck", title="Dependency can never be met",
        plain="A job this one depends on failed or was cancelled, so the dependency will never be satisfied.",
        traffic="The friend you were waiting for turned back; your car will wait forever.",
        fix="Cancel this job (scancel) and resubmit it with a correct dependency."),
    "JobHeldUser": dict(
        kind="held", title="On hold (by you)",
        plain="A user hold is on this job (--hold, or scontrol hold). It will not be scheduled until released.",
        traffic="There is a \"wait here\" cone on your car. It will not move until someone removes it.",
        fix="Release it with: scontrol release <jobid>"),
    "JobHeldAdmin": dict(
        kind="held", title="On hold (by staff)",
        plain="An administrator placed a hold on this job.",
        traffic="A traffic officer put a cone on your car.",
        fix="Contact research computing support to find out why."),
    "BeginTime": dict(
        kind="waiting", title="Scheduled for later",
        plain="The job was submitted with --begin and its start time has not been reached.",
        traffic="You asked to leave at a particular time and the road clock has not reached it yet.",
        fix="Nothing to do, or resubmit without --begin."),
    "QOSMaxJobsPerUserLimit": dict(
        kind="limit", title="Per-user running-jobs limit reached",
        plain="You already have the maximum number of jobs this QOS lets one user run at once.",
        traffic="Each driver may have only so many cars inside the garage at once. Your other cars must leave first.",
        fix="Wait for some of your running jobs to finish, or use job arrays with a throttle (%N)."),
    "QOSMaxCpuPerUserLimit": dict(
        kind="limit", title="Per-user CPU limit reached",
        plain="The jobs you are running already use the maximum number of CPUs allowed per user in this QOS.",
        traffic="You have reached your personal parking quota in this lane.",
        fix="Wait for running jobs to finish or request fewer CPUs per job."),
    "QOSMaxGRESPerUser": dict(
        kind="limit", title="Per-user GPU limit reached",
        plain="The jobs you are running already use the maximum number of GPUs allowed per user in this QOS.",
        traffic="You have reached your personal GPU parking quota in this lane.",
        fix="Wait for running jobs to finish, or request fewer GPUs."),
    "QOSMaxMemoryPerUser": dict(
        kind="limit", title="Per-user memory limit reached",
        plain="Your running jobs already use the maximum memory a user may hold in this QOS.",
        traffic="You have reached your personal storage quota in this lane.",
        fix="Wait for running jobs to finish or request less memory."),
    "QOSMaxNodePerUserLimit": dict(
        kind="limit", title="Per-user node limit reached",
        plain="Your running jobs already use the maximum number of nodes a user may hold in this QOS.",
        traffic="You have reached your personal quota of parking bays in this lane.",
        fix="Wait for running jobs to finish or request fewer nodes."),
    "QOSMaxWallDurationPerJobLimit": dict(
        kind="stuck", title="Time limit exceeds QOS maximum",
        plain="The requested time limit is longer than this QOS allows.",
        traffic="Your trip is longer than this lane allows.",
        fix="Lower --time or choose a longer-running QOS."),
    "AssocGrpCpuLimit": dict(
        kind="limit", title="Group CPU limit reached",
        plain="Your group (account) is using all the CPUs it is allowed at the same time.",
        traffic="Your whole carpool group has used up its shared parking quota.",
        fix="It will start when someone in your group finishes a job."),
    "AssocGrpGRES": dict(
        kind="limit", title="Group GPU limit reached",
        plain="Your group (account) is using all the GPUs it is allowed at the same time.",
        traffic="Your whole carpool group has used up its shared GPU parking quota.",
        fix="It will start when someone in your group finishes a job."),
    "AssocGrpCPUMinutesLimit": dict(
        kind="limit", title="Group CPU-hours budget used up",
        plain="Your group has consumed the CPU-hours budget attached to its account.",
        traffic="Your group's prepaid parking pass has run out.",
        fix="Contact your PI / research computing about additional allocation."),
    "AssocGrpBillingMinutes": dict(
        kind="limit", title="Group usage budget used up",
        plain="Your group has consumed the usage budget attached to its account.",
        traffic="Your group's prepaid parking pass has run out.",
        fix="Contact your PI / research computing about additional allocation."),
    "AssocMaxJobsLimit": dict(
        kind="limit", title="Account running-jobs limit reached",
        plain="Your account already has the maximum number of running jobs it is allowed.",
        traffic="Your group may only have so many cars in the garage at once.",
        fix="Wait for a running job in the account to finish."),
    "JobArrayTaskLimit": dict(
        kind="limit", title="Array throttle reached",
        plain="The job array was submitted with a limit (%N) on simultaneously running tasks and that limit is reached.",
        traffic="You told the array to send only N cars in at a time.",
        fix="Tasks start as earlier ones finish. Raise the throttle with scontrol update ArrayTaskThrottle=N."),
    "PartitionConfig": dict(
        kind="stuck", title="Request does not fit the partition",
        plain="The job asks for something this partition cannot provide (time limit, node count, CPUs per node, ...).",
        traffic="Your vehicle is too big (or the trip too long) for this road. It will wait forever.",
        fix="Run: scontrol show job <jobid>   and compare with scontrol show partition. Cancel and resubmit with a valid request."),
    "PartitionDown": dict(
        kind="maint", title="Partition is down",
        plain="The partition is not accepting jobs to run right now.",
        traffic="The road is closed.",
        fix="Wait for it to reopen or submit to another partition."),
    "PartitionInactive": dict(
        kind="maint", title="Partition is inactive",
        plain="The partition is not scheduling jobs right now.",
        traffic="The road is closed.",
        fix="Wait for it to reopen or submit to another partition."),
    "PartitionNodeLimit": dict(
        kind="stuck", title="Too many (or too few) nodes for this partition",
        plain="The node count requested is outside what the partition permits.",
        traffic="You brought more (or fewer) vehicles than this road allows.",
        fix="Change --nodes."),
    "PartitionTimeLimit": dict(
        kind="stuck", title="Time limit exceeds partition maximum",
        plain="The requested time limit is longer than the partition maximum.",
        traffic="Your trip is longer than this road allows.",
        fix="Lower --time or choose a partition with a longer limit."),
    "ReqNodeNotAvail": dict(
        kind="maint", title="Needed nodes unavailable",
        plain="Nodes the job needs are down, drained, reserved (for example for maintenance) or in use for the whole time you asked for.",
        traffic="The lot you need is closed or already reserved for a scheduled event. "
                "A job whose time limit runs into a maintenance window waits until after it.",
        fix="Shorten the time limit so the job finishes before the reservation, or wait until the window passes."),
    "Reservation": dict(
        kind="waiting", title="Waiting for a reservation",
        plain="The job is waiting for its reservation to become active.",
        traffic="Your reserved spot is not open yet.",
        fix="Nothing to do."),
    "ReservationDeleted": dict(
        kind="stuck", title="Reservation was removed",
        plain="The reservation this job was submitted to no longer exists.",
        traffic="Your reserved spot was removed.",
        fix="Cancel and resubmit without --reservation."),
    "NodeDown": dict(
        kind="maint", title="A required node is down",
        plain="A node the job needs is down.", traffic="The spot you asked for is out of service.",
        fix="Wait for the node to come back or resubmit without specifying nodes."),
    "BadConstraints": dict(
        kind="stuck", title="Constraints cannot be satisfied",
        plain="The job's --constraint / --gres / feature request can never be satisfied.",
        traffic="You asked for a kind of parking space that does not exist.",
        fix="Check --constraint and --gres values against the node features of the partition."),
    "InvalidAccount": dict(
        kind="stuck", title="Invalid account",
        plain="The account on the job is not valid for you.", traffic="Your pass is not valid here.",
        fix="Cancel and resubmit with a valid --account."),
    "InvalidQOS": dict(
        kind="stuck", title="Invalid QOS",
        plain="The QOS on the job is not valid for you.", traffic="You are in a lane you are not allowed in.",
        fix="Cancel and resubmit with a valid --qos."),
    "Licenses": dict(
        kind="waiting", title="Waiting for a software license",
        plain="The job needs a license that is not available at the moment.",
        traffic="You need a toll tag and all are in use.",
        fix="Wait for a license to be released."),
}

_PATTERNS = [
    (re.compile(r"^QOS.*(PerUser|PerAccount)"), "limit", "Per-user QOS limit reached",
     "A limit on what one user may run at once in this QOS has been reached.",
     "You have reached your personal quota in this lane.",
     "Wait for some of your running jobs to finish."),
    (re.compile(r"^QOS"), "limit", "QOS limit reached",
     "A limit attached to the job's QOS has been reached.",
     "The lane you are in is at its limit.",
     "Wait for running jobs in this QOS to finish."),
    (re.compile(r"^Assoc(Grp|Max)"), "limit", "Account / group limit reached",
     "Your account (group) has reached one of its limits.",
     "Your carpool group has used up its quota.",
     "It will start when someone in your group finishes a job, or when the limit is raised."),
    (re.compile(r"^Partition"), "maint", "Partition restriction",
     "The partition cannot take this job right now.", "The road is closed or restricted.",
     "See scontrol show partition."),
]


def normalize(reason: str) -> str:
    """``ReqNodeNotAvail,_UnavailableNodes:...`` -> ``ReqNodeNotAvail``."""
    if not reason:
        return ""
    return re.split(r"[,(\s]", reason, maxsplit=1)[0]


def explain(reason: str) -> Dict[str, Any]:
    code = normalize(reason)
    if code in _R:
        d = dict(_R[code])
    else:
        d = None
        for rx, kind, title, plain, traffic, fix in _PATTERNS:
            if rx.search(code):
                d = dict(kind=kind, title=title, plain=plain, traffic=traffic, fix=fix)
                break
        if d is None:
            d = dict(kind="other", title=code or "Pending",
                     plain="Slurm reports the reason code '%s'." % code,
                     traffic="Slurm has a special rule for this car.",
                     fix="See 'JOB REASON CODES' in man squeue, or contact support.")
    d["code"] = code
    d["competes"] = d["kind"] in COMPETING_KINDS
    return d


def catalog() -> Dict[str, Dict[str, Any]]:
    return {k: explain(k) for k in _R}
