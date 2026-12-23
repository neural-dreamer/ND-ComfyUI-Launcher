# SPDX-License-Identifier: GPL-3.0-or-later
"""Worker-only loopback probes. Never forward credentials or follow redirects."""
from http.client import HTTPConnection, HTTPException
import json
import socket
import psutil


class ProbeError(Exception):
    pass


def identity(pid):
    proc = psutil.Process(pid)
    return pid, proc.create_time()


def listener(port):
    listeners = [c for c in psutil.net_connections("tcp")
                 if c.status == psutil.CONN_LISTEN and c.laddr.port == port]
    owners = {c.pid for c in listeners if c.laddr.ip in ("0.0.0.0", "127.0.0.1")}
    if listeners and not owners:
        raise ProbeError("port_busy")
    if not owners:
        return None
    if len(owners) != 1 or not all(owners):
        raise ProbeError("unverified_process")
    return identity(owners.pop())


def belongs(root, owner):
    if not root or not owner or identity(root[0]) != root or identity(owner[0]) != owner:
        return False
    if root == owner:
        return True
    return any((p.pid, p.create_time()) == root for p in psutil.Process(owner[0]).parents())


def fetch(port, owner, path, limit):
    conn = HTTPConnection("127.0.0.1", port, timeout=1.5)
    try:
        conn.connect()
        peer, local = conn.sock.getpeername(), conn.sock.getsockname()
        matches = [c.pid for c in psutil.net_connections("tcp")
                   if c.laddr == peer and c.raddr == local and c.status == psutil.CONN_ESTABLISHED]
        if matches != [owner[0]] or identity(owner[0]) != owner:
            raise ProbeError("unverified_process")
        conn.request("GET", path)
        response = conn.getresponse()
        if response.status != 200:
            raise ProbeError("server_unavailable")
        raw = response.read(limit+1)
        if len(raw) > limit:
            raise ProbeError("server_unavailable")
        data = json.loads(raw)
        if not isinstance(data, list if path.startswith(("/experiment/models", "/models")) else dict) or listener(port) != owner:
            raise ProbeError("unverified_process")
        return data
    finally:
        conn.close()


def available(port):
    with socket.socket() as sock:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            sock.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def probe(port, root=None, *, external=False, check_queue=False):
    """Never query an unowned service unless the client explicitly requested connect."""
    try:
        owner = listener(port)
        if not owner:
            if root:
                return "server_not_ready", None
            return ("free" if available(port) else "port_busy"), None
        if not root and not external:
            return "port_busy", None
        if root and not belongs(root, owner):
            return "unverified_process", None
        stats = fetch(port, owner, "/system_stats", 131072)
        if (not isinstance(stats.get("system"), dict) or not stats["system"].get("comfyui_version")
                or not isinstance(stats.get("devices"), list)):
            return "not_comfyui", None
        if check_queue or not root:
            info = fetch(port,owner,"/prompt",4096).get("exec_info")
            count = info.get("queue_remaining") if isinstance(info,dict) else None
            if type(count) is not int or count < 0:
                return "queue_unknown", None
            if check_queue and count:
                return "queue_busy", None
        if root and not belongs(root, owner):
            return "unverified_process", None
        if not root and (listener(port)!=owner or identity(owner[0])!=owner):
            return "unverified_process", None
        return ("managed" if root else "external"), owner
    except ProbeError as err:
        return str(err), None
    except psutil.Error:
        return "unverified_process", None
    except (OSError, HTTPException, ValueError, TypeError, RecursionError):
        return "server_unavailable", None
