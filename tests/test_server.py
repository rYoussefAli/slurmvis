import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from app.policy import Policy
from app.server import App, make_handler
from app.views import Service
from tests.fixtures import FakeRunner


def start(strict=False):
    svc = Service(FakeRunner(strict), Policy(), 3600)
    svc.store.refresh_now()
    app = App(svc, "alice", None, False)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    app.port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, "http://127.0.0.1:%d" % app.port


def get(url):
    try:
        with urllib.request.urlopen(url) as r:
            return r.status, json.loads(r.read() or b"{}") if "json" in r.headers.get("Content-Type", "") else r.read()
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd, cls.base = start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def test_whoami_detects_loopback_owner(self):
        st, d = get(self.base + "/api/whoami")
        self.assertEqual(st, 200)
        import getpass
        self.assertEqual(d["user"], getpass.getuser())            # the test process owns the socket
        self.assertEqual(d["method"], "ssh session")

    def test_user_view(self):
        st, d = get(self.base + "/api/user/alice")
        self.assertEqual(st, 200)
        self.assertEqual(d["summary"]["pending_jobs"], 3); self.assertEqual(d["accounts"], ["grpa"])
        j = next(x for x in d["pending"] if x["id"] == "2")
        self.assertEqual(j["rank"]["rank"], 1); self.assertEqual(j["rank"]["total"], 3)
        self.assertTrue(j["sim"]["start"])
        held = next(x for x in d["pending"] if x["id"] == "5")
        self.assertEqual(held["reason"]["kind"], "held"); self.assertIsNone(held["rank"])
        self.assertAlmostEqual(d["fairshare"]["value"], 0.75)

    def test_other_endpoints(self):
        for path in ("/api/user/alice/fairshare", "/api/user/alice/partitions", "/api/cluster", "/api/guide",
                     "/api/traffic/cpu?user=alice", "/api/job/3", "/api/users?q=al"):
            st, d = get(self.base + path)
            self.assertEqual(st, 200, path)
        st, d = get(self.base + "/api/user/alice/partitions")
        cards = {c["name"]: c for c in d["cards"]}
        self.assertTrue(cards["lab"]["allowed"] and cards["lab"]["special"])    # via group 'labgrp'
        self.assertFalse(cards["gpu"]["special"])
        st, d = get(self.base + "/api/user/alice/fairshare")
        self.assertEqual(d["assocs"][0]["chain"][-1]["name"], "alice")

    def test_whatif(self):
        req = urllib.request.Request(self.base + "/api/whatif", data=json.dumps(
            {"user": "alice", "nodes": 1, "cpus": 2, "mem_gb": 4, "gpus": 1, "hours": 0.5}).encode(), method="POST")
        with urllib.request.urlopen(req) as r:
            d = json.loads(r.read())
        p = d["primary"]
        self.assertEqual((p["partition"], p["qos"]), ("gputest", "gpu-test"))   # <=1h GPU job is routed to gputest
        self.assertTrue(d["table"])
        names = [t["partition"] for t in d["table"]]
        self.assertIn("lab", names)                                              # special partition appears for this user
        bad = urllib.request.Request(self.base + "/api/whatif", data=json.dumps(
            {"user": "alice", "hours": 24 * 30, "cpus": 1}).encode(), method="POST")
        with urllib.request.urlopen(bad) as r:
            self.assertIn("error", json.loads(r.read()))                         # beyond cluster max time

    def test_security(self):
        self.assertEqual(get(self.base + "/api/user/..%2f..%2fetc")[0], 400)
        self.assertEqual(get(self.base + "/api/user/a%3Bb")[0], 400)
        self.assertEqual(get(self.base + "/../app/server.py")[0], 404)
        self.assertEqual(get(self.base + "/%2e%2e/app/server.py")[0], 404)
        self.assertEqual(get(self.base + "/api/job/abc")[0], 404)
        with urllib.request.urlopen(self.base + "/") as r:
            self.assertIn("default-src 'self'", r.headers["Content-Security-Policy"])
        st, d = get(self.base + "/api/user/nobody-here")
        self.assertEqual(st, 200); self.assertFalse(d["known"])

    def test_privatedata_restricts_other_users(self):
        httpd, base = start(strict=True)
        try:
            import getpass
            me = getpass.getuser()
            self.assertEqual(get(base + "/api/user/alice")[0], 403 if me != "alice" else 200)
            self.assertEqual(get(base + "/api/user/%s" % me)[0], 200)
            self.assertEqual(get(base + "/api/users?q=a")[1]["users"], [])
        finally:
            httpd.shutdown()


if __name__ == "__main__":
    unittest.main()


class LookupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd, cls.base = start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def test_states(self):
        st, d = get(self.base + "/api/lookup/2")             # pending, in line
        self.assertEqual(d["group"], "pending"); self.assertEqual(d["job"]["rank"]["rank"], 1)
        st, d = get(self.base + "/api/lookup/5")             # held
        self.assertEqual(d["group"], "pending"); self.assertEqual(d["job"]["reason"]["kind"], "held")
        st, d = get(self.base + "/api/lookup/1")             # running (owned by someone else here)
        self.assertEqual(d["group"], "running"); self.assertFalse(d["live_available"])
        st, d = get(self.base + "/api/lookup/900")           # finished: timeout
        self.assertEqual(d["group"], "finished"); self.assertEqual(d["job"]["state"], "TIMEOUT")
        self.assertIn("Hit its time limit", [f["title"] for f in d["findings"]])
        self.assertAlmostEqual(d["wait_s"], 1200)
        self.assertFalse(get(self.base + "/api/lookup/123456")[1]["found"])
        self.assertFalse(get(self.base + "/api/lookup/12;rm")[1]["found"])
