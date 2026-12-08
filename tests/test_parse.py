import unittest

from app import hostlist, parse


class ParseTests(unittest.TestCase):
    def test_duration(self):
        self.assertEqual(parse.parse_duration_min("1-12:00:00"), 2160)
        self.assertEqual(parse.parse_duration_min("00:30:00"), 30)
        self.assertEqual(parse.parse_duration_min("45:00"), 45)
        self.assertEqual(parse.parse_duration_min("UNLIMITED"), float("inf"))
        self.assertIsNone(parse.parse_duration_min("N/A"))

    def test_tres_and_mem(self):
        t = parse.parse_tres("cpu=12,mem=80G,node=2,billing=128,gres/gpu=4")
        self.assertEqual((t["cpu"], t["node"], t["gpu"], t["mem_mb"]), (12, 2, 4, 80 * 1024))
        self.assertEqual(parse.parse_mem_mb("1.5T"), 1.5 * 1024 * 1024)
        self.assertEqual(parse.parse_tres("")["cpu"], 0)

    def test_array_count(self):
        self.assertEqual(parse.parse_array_count("[19-70]"), 52)
        self.assertEqual(parse.parse_array_count("[0-99%10]"), 100)
        self.assertEqual(parse.parse_array_count("0,3,5-9"), 7)
        self.assertEqual(parse.parse_array_count("[0-10:2]"), 6)
        self.assertEqual(parse.array_throttle("[0-99%10]"), 10)

    def test_kv_line_double_space(self):
        d = parse.parse_kv_line("NodeName=a Partitions=all,cpu  BootTime=2026 Reason=down for repair [root@x]")
        self.assertEqual(d["Partitions"], "all,cpu")
        self.assertEqual(d["Reason"], "down for repair [root@x]")

    def test_feature_expr(self):
        f = parse.compile_feature_expr("nomig&(gpu40|gpu80)")
        self.assertTrue(f({"nomig", "gpu80"}))
        self.assertFalse(f({"gpu80"}))
        self.assertFalse(f({"nomig"}))
        self.assertTrue(parse.compile_feature_expr("")({"x"}))
        self.assertTrue(parse.compile_feature_expr("((")({"x"}))     # unparseable: match everything

    def test_sshare_tree(self):
        from tests.fixtures import SSHARE
        rows = parse.parse_sshare(SSHARE)
        alice = next(r for r in rows if r["user"] == "alice")
        self.assertEqual(rows[alice["parent"]]["account"], "grpa")
        self.assertAlmostEqual(alice["fairshare"], 0.75)

    def test_nodes_state(self):
        from tests.fixtures import NODES
        ns = {n["name"]: n for n in parse.parse_nodes(NODES)}
        self.assertTrue(ns["n1"]["usable"]); self.assertFalse(ns["d1"]["usable"])
        self.assertEqual(ns["g1"]["gpu_tot"], 4); self.assertEqual(ns["g1"]["gpu_alloc"], 3); self.assertEqual(ns["g1"]["gpu_type"], "a100")
        self.assertEqual(ns["n1"]["partitions"], ["cpu", "all"])


class GfreeTests(unittest.TestCase):
    def test_rows(self):
        from tests.fixtures import GFREE
        r = parse.parse_gfree(GFREE)
        self.assertEqual(len(r), 3)
        self.assertEqual((r[0]["model"], r[0]["free"], r[0]["total"], r[0]["cores_per_gpu"], r[0]["mem_gb_per_gpu"]), ("80 GB A100", 0, 232, 12, 240))
        self.assertEqual(r[0]["directive"], "#SBATCH --constraint=gpu80")
        self.assertTrue(r[2]["restricted"]); self.assertEqual(r[2]["group"], "ailab")
        self.assertFalse(r[1]["restricted"])


class HostlistTests(unittest.TestCase):
    def test_expand(self):
        self.assertEqual(hostlist.expand("n[1-3,7]"), ["n1", "n2", "n3", "n7"])
        self.assertEqual(hostlist.expand("a[01-03]b"), ["a01b", "a02b", "a03b"])
        self.assertEqual(hostlist.expand("x1,y[1-2]"), ["x1", "y1", "y2"])
        self.assertEqual(hostlist.expand("r[1-2]c[1-2]"), ["r1c1", "r1c2", "r2c1", "r2c2"])
        self.assertEqual(hostlist.expand("(null)"), [])


if __name__ == "__main__":
    unittest.main()
