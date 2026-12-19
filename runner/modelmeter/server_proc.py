"""Capture the local server process cmdline (the effective 'start script')."""
from __future__ import annotations

import re
import socket
import subprocess
from pathlib import Path
from urllib.parse import urlparse

LOCAL_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "::1"}


def is_local_endpoint(endpoint: str) -> bool:
    host = urlparse(endpoint).hostname or ""
    if host in LOCAL_HOSTS:
        return True
    try:  # any of this machine's addresses
        return socket.gethostbyname(host) in _local_ips()
    except Exception:
        return False


def _local_ips() -> set[str]:
    ips = set()
    try:
        out = subprocess.run(["ip", "-o", "-4", "addr"], capture_output=True,
                             text=True, timeout=5).stdout
        ips |= set(re.findall(r"inet (\d+\.\d+\.\d+\.\d+)", out))
    except Exception:
        pass
    return ips


def listener_cmdline(endpoint: str) -> str | None:
    """cmdline of the process listening on the endpoint port (own processes, no sudo)."""
    u = urlparse(endpoint)
    port = u.port or (443 if u.scheme == "https" else 80)
    try:
        out = subprocess.run(["ss", "-tlnp"], capture_output=True, text=True,
                             timeout=5).stdout
    except Exception:
        return None
    for line in out.splitlines():
        m = re.search(rf":{port}\s", line)
        if not m:
            continue
        p = re.search(r"pid=(\d+)", line)
        if not p:
            continue
        try:
            raw = Path(f"/proc/{p.group(1)}/cmdline").read_bytes()
            parts = [x.decode(errors="replace") for x in raw.split(b"\0") if x]
            return " ".join(parts) if parts else None
        except Exception:
            return None
    return None
