#!/usr/bin/env python3
"""Drive headless Firefox through Marionette (dev/test helper, stdlib only)."""
import base64, json, os, shutil, socket, subprocess, sys, tempfile, time

class Browser:
    def __init__(self, width=1280, height=900, port=2828):
        self.prof = tempfile.mkdtemp(prefix="ffprof")
        with open(os.path.join(self.prof, "user.js"), "w") as f:
            f.write('user_pref("marionette.port", %d);\nuser_pref("browser.shell.checkDefaultBrowser", false);\n' % port)
        self.proc = subprocess.Popen(["firefox", "--headless", "--marionette", "--profile", self.prof, "--no-remote"],
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(60):
            try:
                self.s = socket.create_connection(("127.0.0.1", port), timeout=2); break
            except OSError:
                time.sleep(0.5)
        else:
            raise RuntimeError("firefox did not start")
        self.s.settimeout(60); self.buf = b""; self.n = 0
        self._read()  # hello
        self.cmd("WebDriver:NewSession", {"capabilities": {}})
        self.cmd("WebDriver:SetWindowRect", {"width": width, "height": height})

    def _read(self):
        while b":" not in self.buf:
            self.buf += self.s.recv(65536)
        ln, rest = self.buf.split(b":", 1); ln = int(ln)
        while len(rest) < ln:
            rest += self.s.recv(1 << 20)
        self.buf = rest[ln:]
        return json.loads(rest[:ln])

    def cmd(self, name, params=None):
        self.n += 1
        msg = json.dumps([0, self.n, name, params or {}]).encode()
        self.s.sendall(str(len(msg)).encode() + b":" + msg)
        while True:
            r = self._read()
            if isinstance(r, list) and r[0] == 1 and r[1] == self.n:
                if r[2]: raise RuntimeError(r[2])
                return r[3]

    def get(self, url): self.cmd("WebDriver:Navigate", {"url": url})
    def js(self, script, args=None):
        r = self.cmd("WebDriver:ExecuteScript", {"script": script, "args": args or []})
        return r.get("value") if isinstance(r, dict) else r
    def shot(self, path, full=True):
        r = self.cmd("WebDriver:TakeScreenshot", {"full": full, "hash": False, "scroll": False})
        open(path, "wb").write(base64.b64decode(r["value"]))
    def close(self):
        try: self.cmd("Marionette:Quit")
        except Exception: pass
        self.proc.terminate(); shutil.rmtree(self.prof, ignore_errors=True)
