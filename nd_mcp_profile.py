# SPDX-License-Identifier: GPL-3.0-or-later
"""Windows current-user MCP credentials. No plaintext fallback or keys in client configuration."""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from hashlib import sha256
import socket
import sqlite3
import subprocess
import time
import psutil


class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("ptr", ctypes.c_void_p)]


def _protect(raw, decrypt=False):
    if os.name != "nt":
        raise OSError("Windows DPAPI required")
    buf = ctypes.create_string_buffer(raw)
    src = _Blob(len(raw), ctypes.addressof(buf))
    dest = _Blob()
    fn = ctypes.windll.crypt32.CryptUnprotectData if decrypt else ctypes.windll.crypt32.CryptProtectData
    # CRYPTPROTECT_UI_FORBIDDEN. No machine scope.
    if not fn(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dest)):
        raise OSError("profile protection failed")
    try:
        return ctypes.string_at(dest.ptr, dest.size)
    finally:
        ctypes.memset(dest.ptr, 0, dest.size)
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(dest.ptr))


def profile_file(profile):
    if not re.fullmatch(r"[0-9a-f]{24}-[0-9a-f]{32}", profile):
        raise ValueError("invalid profile")
    directory, client = profile.split("-")
    local = os.environ.get("LOCALAPPDATA")
    if not local and os.name == "nt":
        path = ctypes.create_unicode_buffer(32768)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 28, None, 0, path) == 0:
            local = path.value
    if not local:
        raise OSError("no local profile")
    return Path(local)/"NeuralDreamer"/"Launcher"/directory/"mcp"/(client+".bin")


def signal_permissions(profile):
    """Signal existing local adapters after commit. Never create a credential file."""
    try:
        path = profile_file(profile)
        if path.is_file() and path.resolve(strict=True) == path:
            # Windows does not support os.utime(..., follow_symlinks=False).
            os.utime(path)
    except (ValueError, OSError, RuntimeError):
        pass  # Discovery also checks grants on every call.


def stamp(profile):
    try:
        stat = profile_file(profile).lstat()
        return stat.st_mtime_ns, stat.st_ino
    except (ValueError, OSError):
        return None


def launcher_path():
    return Path(psutil.Process().exe()).resolve()


def save(profile, key, build, port, executable=None, *, allow_wake=False, compact=False):
    path = profile_file(profile)
    content = dict(profile=profile, key=key, build=build, port=port,
                   executable=str(Path(executable).resolve() if executable else launcher_path()))
    if compact:
        content["compact"] = True
    if allow_wake:
        exe = Path(content["executable"])
        if not re.fullmatch(r"ND_Launcher(?:_L[0-9_]+)?\.exe",exe.name,re.I):
            raise ValueError("unsupported_launcher")
        content["wake_sha256"] = sha256(exe.read_bytes()).hexdigest()
    encrypted = _protect(json.dumps(content).encode())
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with tmp:
            tmp.write(encrypted)
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def load(profile):
    with profile_file(profile).open("rb") as f:
        raw = f.read(65537)
    if len(raw) > 65536:
        raise ValueError("profile too large")
    data = json.loads(_protect(raw, True))
    if (data["profile"] != profile or not re.fullmatch(r"nd4_[A-Za-z0-9_-]{43}", data["key"])
            or not re.fullmatch("[0-9a-f]{32}", data["build"])
            or not 1024 <= data["port"] <= 65535 or data["port"] == 17863
            or not Path(data["executable"]).is_absolute()):
        raise ValueError("invalid profile")
    return data


def stale_wake(config):
    if not config.get("wake_sha256"):
        return False
    try:
        return sha256(Path(config["executable"]).read_bytes()).hexdigest()!=config["wake_sha256"]
    except OSError:
        return True


def wake(config):
    """Only the owner dialog can pin an executable. Never accept a path over MCP."""
    if not config.get("wake_sha256"):
        return False
    exe = Path(config["executable"])
    if (not re.fullmatch(r"ND_Launcher(?:_L[0-9_]+)?\.exe",exe.name,re.I)
            or exe.resolve()!=exe or sha256(exe.read_bytes()).hexdigest()!=config["wake_sha256"]):
        return False
    path = profile_file(config["profile"]).parents[1]/"access.sqlite3"
    try:
        db = sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=1)
        try:
            row = db.execute("""SELECT 1 FROM clients, preferences WHERE clients.id=? AND clients.digest=?
                            AND clients.build=? AND preferences.id=1 AND enabled=1 AND port=?""",
                             (config["profile"].split("-")[1], sha256(config["key"].encode()).hexdigest(),
                              config["build"],config["port"])).fetchone()
        finally:
            db.close()
    except sqlite3.Error:
        return False
    if not row:
        return False
    env = os.environ.copy()
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    subprocess.Popen([str(exe),"--mcp-tray","--minimized"],cwd=exe.parent,env=env,
                     stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                     creationflags=subprocess.CREATE_NO_WINDOW)
    deadline = time.monotonic()+18
    while time.monotonic()<deadline:
        try:
            with socket.create_connection(("127.0.0.1",config["port"]),timeout=.3):
                return True
        except OSError:
            time.sleep(.25)
    return False


def command(profile):
    if getattr(sys, "frozen", False):
        launcher = Path(sys.executable)
        # Side-by-side test builds must not replace a helper held open by a live client.
        suffix = re.fullmatch(r"ND_Launcher(_L[0-9_]+)\.exe", launcher.name, re.I)
        helper = "ND_Launcher_MCP" + (suffix[1] if suffix else "") + ".exe"
        return [str(launcher.with_name(helper)), "--profile", profile]
    return [sys.executable, "-B", str(Path(__file__).with_name("nd_mcp.py").resolve()), "--profile", profile]


def config(profile, codex=True):
    program, *args = command(profile)
    server = "nd_launcher_" + profile.split("-")[1][:8]
    if codex:
        return (f"[mcp_servers.{server}]\ncommand = " + json.dumps(program, ensure_ascii=False)
                + "\nargs = " + json.dumps(args, ensure_ascii=False) + "\nstartup_timeout_sec = 30\n")
    return json.dumps({"mcpServers": {server: {"command": program, "args": args}}}, ensure_ascii=False, indent=2)
