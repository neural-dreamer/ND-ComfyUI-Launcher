# SPDX-License-Identifier: GPL-3.0-or-later
"""Launcher operations. All admission and lifecycle callbacks run on the owner thread.

No network, shell, Qt or credentials here.
The host supplies the process adapter, current busy state and a per-build lease.
"""
from dataclasses import dataclass, field
import os
from pathlib import Path
from threading import get_ident
from uuid import uuid4, uuid5, NAMESPACE_URL


START = "runtime.start"
INSTALL = "nodes.install"
UPDATE = "updates.apply"
RESTORE = "backups.restore"
MAINTENANCE = frozenset({INSTALL, UPDATE, RESTORE})


def _new_id():
    return uuid4().hex


def build_id(root):
    """Resolve directory aliases, distinguish a replacement at the same path."""
    if not root:
        return None
    try:
        path = Path(root).resolve(strict=True)
        stat = path.stat()
    except (OSError, RuntimeError):
        return None
    key = f"{os.path.normcase(str(path))}:{stat.st_dev}:{stat.st_ino}"
    return uuid5(NAMESPACE_URL, "nd-build:" + key).hex


@dataclass(frozen=True)
class Target:
    build_id: str | None
    instance_id: str


@dataclass(frozen=True)
class Request:
    target: Target
    request_id: str = field(default_factory=_new_id)


@dataclass(frozen=True, eq=False)
class Client:
    """Opaque, local handle. A client ID alone does not convey permission."""
    client_id: str = field(default_factory=_new_id)


@dataclass
class Result:
    request: Request
    client_id: str
    operation: str
    state: str
    job_id: str | None = None
    process_id: str | None = None
    launch: object | None = None


class Operations:
    """One exclusive runtime or maintenance operation per build.

    A successful call returns a live local receipt. The adapter completes it on
    process exit or task completion. The active receipt is checked by identity.
    """
    def __init__(self, root, *, launch, busy, acquire):
        self._thread = get_ident()
        self._root = root
        self.target = Target(build_id(root), _new_id())
        self._launch = launch
        self._busy = busy
        self._acquire = acquire
        self._release = None
        self._grants = {}
        self.active = None
        self.owner = Client()
        self._grants[self.owner] = (self.target, MAINTENANCE | {START})

    def _check_thread(self):
        if get_ident() != self._thread:
            raise RuntimeError("Dispatch on the launcher thread")

    def bind(self, root):
        self._check_thread()
        identity = build_id(root)
        if self.active is not None or identity is None:
            return False
        self._root = root
        self.target = Target(identity, self.target.instance_id)
        self._grants = {self.owner: (self.target, MAINTENANCE | {START})}
        return True

    def register_client(self, *, allow_start=False):
        """Trusted host only. The test client has no maintenance rights."""
        self._check_thread()
        client = Client()
        self._grants[client] = (self.target, frozenset({START}) if allow_start else frozenset())
        return client

    def revoke(self, client):
        self._check_thread()
        if client is not self.owner:
            self._grants.pop(client, None)

    def _begin(self, client, request, operation):
        self._check_thread()
        def deny(state):
            return Result(request, client.client_id, operation, state)

        grant = self._grants.get(client)
        if not grant or operation not in grant[1]:
            return deny("forbidden")
        if request.target != self.target or request.target != grant[0]:
            return deny("wrong_target")
        if self.target.build_id is None:
            return deny("no_build")
        if self.active is not None or self._busy(operation):
            return deny("busy")
        if build_id(self._root) != self.target.build_id:
            return deny("wrong_target")
        release = self._acquire(self.target.build_id)
        if release is None:
            return deny("busy")
        self._release = release
        self.active = Result(request, client.client_id, operation,
                             "starting" if operation == START else "running",
                             _new_id(), _new_id() if operation == START else None)
        return self.active

    def start(self, client, request, *, launch=None):
        job = self._begin(client, request, START)
        if job.job_id:
            job.launch = launch
            try:
                self._launch(job)
            except Exception:
                self.finish(job, failed=True)
                raise
        return job

    def begin_maintenance(self, client, operation, request):
        """UI-only reservation. The existing task/backup workers do the work."""
        if operation not in MAINTENANCE:
            raise ValueError(operation)
        return self._begin(client, request, operation)

    def ready(self, job):
        self._check_thread()
        if job is self.active and job is not None and job.state == "starting":
            job.state = "ready"

    def finish(self, job, *, failed=False):
        self._check_thread()
        if job is None or job is not self.active:
            return
        job.state = "failed" if failed else "finished"
        release, self._release = self._release, None
        self.active = None
        release()
