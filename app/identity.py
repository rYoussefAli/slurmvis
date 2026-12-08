"""Work out which cluster user is looking at the page.

When the page is reached through an SSH tunnel (``ssh -L 8765:localhost:8765 login``)
the TCP connection that arrives at the server is opened by the user's own sshd
process.  On Linux the kernel records that socket's owner in /proc/net/tcp, so we
can read the user's uid there - the same trick the old ``ident`` protocol used.
Only loopback peers are ever trusted this way.
"""
from __future__ import annotations

import ipaddress
import pwd
from typing import Optional

_LOOPBACK = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}


def _hex_ip(h: str) -> str:
    raw = bytes.fromhex(h)
    if len(raw) == 4:
        return str(ipaddress.IPv4Address(raw[::-1]))
    words = [raw[i:i + 4][::-1] for i in range(0, 16, 4)]
    return str(ipaddress.IPv6Address(b"".join(words)))


def socket_owner(peer_ip: str, peer_port: int, server_port: int) -> Optional[str]:
    """Username owning the client end of a loopback connection, or None."""
    if peer_ip not in _LOOPBACK:
        return None
    for path in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(path) as f:
                next(f, None)
                for line in f:
                    p = line.split()
                    if len(p) < 8:
                        continue
                    lip, lport = p[1].split(":")
                    rip, rport = p[2].split(":")
                    if int(lport, 16) != peer_port or int(rport, 16) != server_port:
                        continue
                    if _hex_ip(lip) not in _LOOPBACK or _hex_ip(rip) not in _LOOPBACK:
                        continue
                    uid = int(p[7])
                    if uid == 0:
                        return None
                    try:
                        return pwd.getpwuid(uid).pw_name
                    except KeyError:
                        return None
        except (OSError, ValueError):
            continue
    return None
