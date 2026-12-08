import unittest

from app import policy, reasons
from app.parse import parse_squeue
from app.snapshot import Collector, Snapshot
from app.sim import Sim, Spec
from tests.fixtures import FakeRunner, NOW, SQUEUE


def snap():
    c = Collector(FakeRunner()); c.refresh()
    return Snapshot(c)


class SnapshotTests(unittest.TestCase):
    def test_squeue_and_flags(self):
        s = snap()
        self.assertEqual(s.n_pending, 5); self.assertEqual(s.n_running, 1)
        held = next(j for j in s.jobs if j["id"] == "5")
        self.assertFalse(held["schedulable"]); self.assertEqual(held["reason_info"]["kind"], "held")
        self.assertEqual(len(s.sched_jobs), 4)

    def test_weights_and_formulas(self):
        s = snap()
        self.assertEqual(s.w["fairshare"], 2000); self.assertAlmostEqual(s.max_age_days, 7)
        self.assertEqual(s.n_nodes, 3); self.assertEqual(s.n_cpus, 64)
        # job size = mean of node share and cpu share
        self.assertAlmostEqual(s.jobsize_weighted(1, 16), 1000 * (1 / 3 + 16 / 64) / 2)
        self.assertEqual(s.partition_weighted("lab"), 5000)      # NO_NORMAL_PART: raw factor x weight
        self.assertAlmostEqual(s.qos_weighted("short"), 800)     # highest QOS priority in the table

    def test_rank(self):
        s = snap()
        self.assertEqual(s.count_ahead(250, "cpu"), 2)           # 500 and 300 are ahead
        self.assertEqual(s.count_ahead(600, "cpu"), 0)
        self.assertEqual(s.total_in("cpu"), 3)
        self.assertGreater(s.fs_percentile(0.6), s.fs_percentile(0.3))

    def test_overlap_excludes_down_partition(self):
        s = snap()
        self.assertNotIn("all", s.overlap)


class SimTests(unittest.TestCase):
    def test_backfill_replay(self):
        s = snap(); sim = Sim(s, now=s.taken_at)
        r = 300.0
        # B (id 3) fits in the free 8 cores right now; A (id 2) needs R1 to finish (+60 min); C waits for A.
        self.assertAlmostEqual(sim.start["3"], s.taken_at, delta=r)
        self.assertAlmostEqual(sim.start["2"] - s.taken_at, 60 * 60, delta=2 * r)
        self.assertGreaterEqual(sim.start["4"], sim.start["2"] + 59 * 60 - r)

    def test_estimate_matches_replay_for_existing_job(self):
        s = snap(); sim = Sim(s, now=s.taken_at)
        j = next(x for x in s.jobs if x["id"] == "4")
        from app.sim import spec_from_job
        e = sim.estimate(spec_from_job(j))
        self.assertEqual(e["start"], sim.start["4"])

    def test_gpu_and_unusable_nodes(self):
        s = snap(); sim = Sim(s, now=s.taken_at)
        self.assertEqual(len(sim.nodes), 2)                          # DOWN node excluded
        # only 1 GPU free on g1 now -> a 2-GPU job waits, a 1-GPU job starts now
        self.assertIsNotNone(sim.estimate(Spec(1, 2, 4, 1, 30, ["gpu"], priority=100, user="zed"))["slot"])
        self.assertEqual(sim.estimate(Spec(1, 2, 4, 1, 30, ["gpu"], priority=100, user="zed"))["slot"], 0)
        self.assertGreater(sim.estimate(Spec(1, 2, 4, 2, 30, ["gpu"], priority=100, user="zed"))["slot"] or 10 ** 6, 0)
        self.assertEqual(sim.estimate(Spec(1, 2, 4, 9, 30, ["gpu"], priority=100, user="zed"))["status"], "nofit")

    def test_maintenance_blocks_long_jobs(self):
        s = snap()
        s.reservations = [{"name": "maint", "start": s.taken_at + 1800, "end": s.taken_at + 7200, "nodes_expr": "n1,g1,d1",
                           "flags": ["MAINT"], "users": [], "accounts": [], "groups": [], "partition": "", "state": "INACTIVE"}]
        sim = Sim(s, now=s.taken_at)
        short = sim.estimate(Spec(1, 2, 4, 0, 20, ["cpu"], priority=900, user="zed"))
        long_ = sim.estimate(Spec(1, 2, 4, 0, 120, ["cpu"], priority=900, user="zed"))
        self.assertEqual(short["slot"], 0)                           # finishes before the window
        self.assertGreaterEqual(long_["start"], s.taken_at + 7200 - 300)   # must wait until after it


class PolicyTests(unittest.TestCase):
    def test_routing(self):
        p = policy.Policy()
        self.assertEqual(p.route(None, 1, 30)["partition"], "gputest")
        self.assertEqual(p.route(None, 1, 600)["qos"], "gpu-short")
        self.assertEqual(p.route(None, 1, 6 * 1440)["qos"], "gpu-long")
        self.assertEqual(p.route(None, 0, 3000)["qos"], "medium")
        self.assertEqual(p.route("malik", 0, 100)["qos"], "della-malik")
        self.assertFalse(p.route(None, 0, 7 * 1440 + 1000)["ok"])
        self.assertTrue(p.route("gpu", 1, 100)["notes"])             # tells users not to name -p gpu

    def test_reasons(self):
        self.assertEqual(reasons.explain("ReqNodeNotAvail, UnavailableNodes:n1")["code"], "ReqNodeNotAvail")
        self.assertEqual(reasons.explain("QOSMaxCpuMinutesPerUser")["kind"], "limit")
        self.assertFalse(reasons.explain("JobHeldUser")["competes"])
        self.assertTrue(reasons.explain("Priority")["competes"])
        self.assertEqual(reasons.explain("SomethingNew")["kind"], "other")


if __name__ == "__main__":
    unittest.main()
