"""HTTP front end: a tiny JSON API plus the static single-page app."""
from __future__ import annotations

import getpass
import json
import logging
import mimetypes
import os
import re
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Optional
from urllib.parse import parse_qs, unquote, urlparse

from . import identity, reasons
from .views import USER_RE, Service

log = logging.getLogger("slurmvis.server")
WEB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
CSP = ("default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")


class App:
    def __init__(self, service: Service, default_user: str, trust_header: Optional[str], allow_switch: bool):
        self.service, self.default_user = service, default_user
        self.trust_header, self.allow_switch = trust_header, allow_switch
        self.port = 0

    def strict(self) -> bool:
        s = self.service.snap
        return bool(s) and s.private_data.lower() not in ("none", "") and not self.allow_switch


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = "slurmvis"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):  # route to logging
            log.debug("%s %s", self.address_string(), fmt % args)

        # ---------------------------------------------------------- helpers
        def _send(self, code: int, body: bytes, ctype: str, extra: Optional[dict] = None) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", CSP)
            self.send_header("Cache-Control", "no-store" if ctype.startswith("application/json") else "no-cache")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, obj: Any, code: int = 200) -> None:
            self._send(code, json.dumps(_clean(obj), separators=(",", ":"), allow_nan=False, default=_default).encode(),
                       "application/json; charset=utf-8")

        def _err(self, code: int, msg: str) -> None:
            self._json({"error": msg}, code)

        def requester(self) -> tuple:
            if app.trust_header:
                v = self.headers.get(app.trust_header)
                if v and USER_RE.match(v.split("@")[0]):
                    return v.split("@")[0], "proxy header"
            host, port = self.client_address[:2]
            u = identity.socket_owner(host, port, app.port)
            if u:
                return u, "ssh session"
            return app.default_user, "server owner"

        def _target(self, name: str) -> Optional[str]:
            if not USER_RE.match(name):
                self._err(400, "invalid user name")
                return None
            me, _ = self.requester()
            if app.strict() and name != me:
                self._err(403, "This cluster hides other users' data (PrivateData is set).")
                return None
            return name

        # ------------------------------------------------------------ routes
        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            try:
                self._route(urlparse(self.path), "GET")
            except BrokenPipeError:
                pass
            except Exception:
                log.error("GET %s failed:\n%s", self.path, traceback.format_exc())
                self._err(500, "internal error")

        def do_POST(self):
            try:
                self._route(urlparse(self.path), "POST")
            except BrokenPipeError:
                pass
            except Exception:
                log.error("POST %s failed:\n%s", self.path, traceback.format_exc())
                self._err(500, "internal error")

        def _route(self, u, method: str) -> None:
            path = u.path
            if not path.startswith("/api/"):
                return self._static(path)
            svc = app.service
            if svc.snap is None:
                return self._json({"loading": True}, 503)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            parts = [unquote(p) for p in path[5:].strip("/").split("/")]
            if parts == ["whoami"]:
                me, how = self.requester()
                return self._json({"user": me, "method": how, "strict": app.strict(), "cluster": svc.cluster(),
                                   "server_user": app.default_user})
            if parts == ["cluster"]:
                return self._json(svc.cluster())
            if parts == ["users"]:
                return self._json({"users": [] if app.strict() else svc.search_users(q.get("q", ""))})
            if parts == ["guide"]:
                return self._json({"reasons": reasons.catalog()})
            if parts[0] == "user" and len(parts) >= 2:
                user = self._target(parts[1])
                if not user:
                    return
                sub = parts[2] if len(parts) > 2 else ""
                if sub == "":
                    return self._json(svc.user_view(user))
                if sub == "fairshare":
                    return self._json(svc.fairshare_view(user))
                if sub == "history":
                    return self._json(svc.history(user))
                if sub == "partitions":
                    return self._json(svc.partitions_view(user))
            if parts[0] == "job" and len(parts) == 2 and re.match(r"^\d+$", parts[1]):
                d = svc.job_detail(parts[1])
                if d and app.strict() and d["mine_user"] != self.requester()[0]:
                    return self._err(403, "not your job")
                return self._json(d) if d else self._err(404, "job is not pending")
            if parts[0] == "lookup" and len(parts) == 2:
                return self._json(svc.job_lookup(parts[1].strip(), self.requester()[0], app.strict()))
            if parts[0] == "traffic" and len(parts) == 2:
                user = self._target(q.get("user", self.requester()[0]))
                if not user:
                    return
                d = svc.traffic(parts[1], user)
                if app.strict() and d:   # do not reveal other users' ids
                    for c in d["cars"]:
                        if c[1] != user:
                            c[1], c[10] = "", ""
                return self._json(d) if d else self._err(404, "unknown partition")
            if parts == ["whatif"] and method == "POST":
                n = int(self.headers.get("Content-Length", "0") or 0)
                if n > 20000:
                    return self._err(413, "too large")
                try:
                    body = json.loads(self.rfile.read(n) or b"{}")
                except ValueError:
                    return self._err(400, "bad json")
                user = self._target(str(body.get("user") or self.requester()[0]))
                if not user:
                    return
                return self._json(svc.whatif(user, body))
            self._err(404, "not found")

        def _static(self, path: str) -> None:
            if path in ("", "/"):
                path = "/index.html"
            rel = os.path.normpath(unquote(path).lstrip("/"))
            full = os.path.realpath(os.path.join(WEB_DIR, rel))
            if not full.startswith(os.path.realpath(WEB_DIR) + os.sep) or not os.path.isfile(full):
                return self._err(404, "not found")
            ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript", "image/svg+xml"):
                ctype += "; charset=utf-8"
            with open(full, "rb") as f:
                self._send(200, f.read(), ctype)

    return Handler


def _clean(o: Any) -> Any:
    """Replace inf/NaN (not valid JSON) with null, recursively."""
    if isinstance(o, float):
        return o if o == o and o not in (float("inf"), float("-inf")) else None
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    return o


def _default(o: Any) -> Any:
    if isinstance(o, (set, frozenset)):
        return sorted(o)
    raise TypeError(type(o))


def serve(service: Service, host: str, port: int, default_user: str, trust_header: Optional[str], allow_switch: bool) -> None:
    app = App(service, default_user, trust_header, allow_switch)
    app.port = port
    httpd = ThreadingHTTPServer((host, port), make_handler(app))
    httpd.daemon_threads = True
    log.info("serving on http://%s:%d (default user %s)", host, port, default_user)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
