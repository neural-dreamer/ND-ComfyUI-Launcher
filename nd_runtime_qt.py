# SPDX-License-Identifier: GPL-3.0-or-later
"""Pump commands on the Launcher thread. Socket checks run on a worker."""
from dataclasses import dataclass
import json
from queue import SimpleQueue
from threading import Thread
import time
from uuid import uuid4

import nd_operations as ops
from nd_runtime import RIGHTS, FINAL
from nd_inspection import run_event, CONTROL_ERRORS
from nd_runtime_io import probe, available


@dataclass
class Command:
    client: str
    rid: str
    op: str
    params: dict
    stage: str = "queued"
    plan: object = None
    job: object = None
    ticket: str = ""
    deadline: float = 0
    process_id: str = None
    next_check: float = 0


class RuntimeController:
    def __init__(self, control):
        self.control = control
        self.w = control.window
        self.command = None
        self.pending = None
        self.next_check = 0

    def _record(self, code, *, failed=False):
        w = self.w
        if getattr(w, "_run_findings", None) is None:
            w._run_findings, w._run_events = {}, []
        if failed:
            w._run_findings["control"] = w._run_findings.get("control", 0) + 1
        run_event(w._run_events, code)

    def message(self, line):
        w = self.w
        if line in ("ND_CONTROL listening", "ND_CONTROL closed"):
            w._shutdown_channel = line.split()[1]
            self._record("channel_" + w._shutdown_channel)
            return
        parts = line.split()
        if (len(parts) != 3 or parts[0] != "ND_CONTROL" or
                parts[1] != getattr(w, "_shutdown_ticket", None) or w._shutdown_ack):
            return
        ticket, result = parts[1:]
        if result in ("received", "accepted"):
            self._record("shutdown_" + result)
        if result in ("accepted", "queue_busy", "unsupported_shutdown", "expired"):
            w._shutdown_ack = (ticket, result)

    def _write(self, cmd, state, reason=None):
        h = self.control.hub
        cmd.stage = state
        h.db.execute("""UPDATE controls SET state=?,reason=?,process_id=?,profile=?,port=?
                        WHERE client=? AND rid=?""",
                     (state, reason, cmd.process_id, cmd.plan.profile if cmd.plan else None,
                      cmd.plan.port if cmd.plan else self.w.spin_port.value(), cmd.client, cmd.rid))
        h._audit(cmd.client,cmd.rid,cmd.op,"{}",reason or state)
        if state in FINAL:
            if cmd.op in ("stop", "restart", "start"):
                if state == "failed":
                    self._record(cmd.op + "_failed")
                    self._record(reason if reason in CONTROL_ERRORS else "control_failed", failed=True)
                elif cmd.op in ("stop", "restart"):
                    self._record(cmd.op + "_complete")
                h.snapshot = self.control.snapshot()
            self.command = None

    def _fail(self, cmd, reason):
        self._write(cmd,"failed",reason)

    def _check(self, cmd, job, port, *, queue=False, external=False):
        # Only primitive values cross the thread boundary. Discard stale results.
        root = self.w._run_identity if job else None
        if job and (not root or not self.w.running or self.w.proc.processId() != root[0]):
            return ("unverified_process",None)
        tag = ((cmd.client,cmd.rid) if cmd else None, job.process_id if job else None, root, port, queue, external)
        if self.pending:
            last, mailbox = self.pending
            if mailbox.empty():
                return None
            self.pending = None
            checked_at, result = mailbox.get()
            if tag == last and time.monotonic()-checked_at < 1:
                return result
        mailbox = SimpleQueue()
        self.pending = tag, mailbox
        def run():
            try:
                result = probe(port,root,external=external,check_queue=queue)
            except Exception:
                result = ("probe_failed",None)
            mailbox.put((time.monotonic(),result))
        Thread(target=run,daemon=True).start()
        return None

    def _ready(self, job, owner):
        w = self.w
        w._verified_owner = owner
        w.operations.ready(job)
        if w._quiet_run and not w.server_url:
            w.server_url = f"http://127.0.0.1:{w._active_launch.port}"
            w.set_status("running")
        self.control.hub.snapshot = self.control.snapshot()
        self.next_check = time.monotonic()+3

    def _heartbeat(self):
        w, now = self.w, time.monotonic()
        if (not w._runtime_job or not w.running or not w._cooperative or w._stop_requested
                or now < self.next_check or not w._active_launch):
            return
        result = self._check(None,w._runtime_job,w._active_launch.port)
        if result:
            if result[0] == "managed":
                self._ready(w._runtime_job,result[1])
            else:
                w._verified_owner = None
                self.next_check = now+1

    def tick(self):
        h = self.control.hub
        if not h or not h.online or not hasattr(self.w,"spin_port"):
            return
        with h.lock, h.db:
            row = h.db.execute("""SELECT c.*,r.params,u.digest,u.modes,u.build FROM controls c
                 JOIN requests r ON c.client=r.client AND c.rid=r.rid JOIN clients u ON u.id=c.client
                 WHERE c.state IN ('queued','checking','starting','stopping') LIMIT 1""").fetchone()
            if not row:
                self.command = None
                self._heartbeat()
                return
            cmd = self.command
            if not cmd or (cmd.client,cmd.rid) != (row["client"],row["rid"]):
                self.command = cmd = Command(row["client"],row["rid"],row["operation"],json.loads(row["params"]),
                                             deadline=time.monotonic()+15)
            target = self.w.operations.target
            if (not row["digest"] or json.loads(row["modes"]).get(RIGHTS[cmd.op]) not in ("allow","ask")
                    or row["build"] != target.build_id or row["instance"] != target.instance_id
                    or ops.build_id(self.w.root) != target.build_id):
                return self._fail(cmd,"access_or_instance_changed")
            if cmd.stage in ("queued","checking") and row["fingerprint"] != h.snapshot.fingerprint:
                return self._fail(cmd,"settings_changed")
            try:
                self._step(cmd)
            except Exception:
                # Do not echo process output, filesystem paths or user settings to a client.
                self._fail(cmd,"control_failed")

    def _step(self, cmd):
        w, now = self.w, time.monotonic()
        job = w._runtime_job
        if now > cmd.deadline:
            if (cmd.stage == "checking" and cmd.op in ("stop", "restart")
                    and job and w._shutdown_channel == "pending"):
                return self._fail(cmd, "shutdown_unavailable")
            if cmd.stage == "stopping" and job is cmd.job and job and not w._shutdown_ack:
                w._stop_requested = False
            return self._fail(cmd,{"starting":"ready_timeout","stopping":"stop_timeout"}.get(cmd.stage,"check_timeout"))
        if now < cmd.next_check:
            return
        if cmd.stage == "queued":
            if w._restart_pending or (job and w._stop_requested):
                return self._fail(cmd,"busy")
            cmd.job = job
            if job:
                cmd.process_id, cmd.plan = job.process_id, w._active_launch
            if cmd.op in ("stop","restart"):
                self._record(cmd.op + "_requested")
                if not job or cmd.params["process_id"] != job.process_id:
                    return self._fail(cmd,"runtime_changed")
                if not w._cooperative or not cmd.plan:
                    return self._fail(cmd,"unsupported_shutdown")
                if job.state != "ready" or not w._verified_owner:
                    return self._fail(cmd,"server_not_ready")
                if cmd.op == "restart" and not w.safe_control_args(cmd.plan.argv,cmd.plan.port):
                    return self._fail(cmd,"conflicting_arguments")
                if cmd.op == "restart" and (not w.python_exe.is_file() or not (w.root/"ComfyUI/main.py").is_file()):
                    return self._fail(cmd,"build_unavailable")
            if cmd.op == "start":
                try:
                    requested = w.requested_launch(cmd.params)
                except ValueError as e:
                    reason = str(e)
                    return self._fail(cmd,reason if reason in ("invalid_port","build_unavailable","unknown_profile",
                                                               "conflicting_arguments") else "invalid_profile")
                if job and requested != cmd.plan:
                    return self._fail(cmd,"profile_mismatch")
                cmd.plan = requested
            self._write(cmd,"checking")
        if cmd.stage == "stopping":
            if job and job is not cmd.job:
                return self._fail(cmd,"runtime_changed")
            ack = w._shutdown_ack
            if not ack and job and w._shutdown_channel == "closed":
                w._stop_requested = False
                return self._fail(cmd,"shutdown_unavailable")
            if ack and ack[0] == cmd.ticket and ack[1] != "accepted":
                w._stop_requested = False
                return self._fail(cmd,"stop_timeout" if ack[1] == "expired" else ack[1])
            if job:
                return
            if ack != (cmd.ticket,"accepted") or w._last_exit_code != 0:
                return self._fail(cmd,"shutdown_unconfirmed")
            cmd.job = None
            self._write(cmd,"checking")
            # Re-authorize from persistent state before the second half of restart.
            return
        if job is not cmd.job:
            return self._fail(cmd,"process_exited" if not job else "runtime_changed")
        if job and (w._stop_requested or not w.running):
            return self._fail(cmd,"runtime_changed")
        port = cmd.plan.port if cmd.plan else w.spin_port.value()
        if port in (17863,self.control.port) or not 1024 <= port <= 65535:
            return self._fail(cmd,"invalid_port")
        stopping = bool(job and cmd.op in ("stop","restart") and cmd.stage != "starting")
        if job and not getattr(w,"_run_identity",None):
            if cmd.stage == "starting":
                return
            return self._fail(cmd,"unverified_process")
        result = self._check(cmd, job, port, queue=stopping, external=cmd.op=="connect")
        if result is None:
            return
        kind, owner = result
        if not job:
            if kind == "external" and cmd.op == "connect":
                return self._write(cmd,"external","read_only")
            if kind != "free":
                return self._fail(cmd,kind)
            if cmd.op in ("connect","stop"):
                return self._write(cmd,"stopped")
            if not available(port):
                return self._fail(cmd,"port_busy")
            # The two halves of a restart are one operation. Preserve only
            # the shutdown trace, not findings from the previous process.
            trace = []
            if cmd.op == "restart":
                for item in reversed(w._run_events):
                    trace.append(item)
                    if item[1] == "restart_requested":
                        break
            service = w.operations
            client = service.register_client(allow_start=True)
            try:
                started = service.start(client,ops.Request(service.target,cmd.rid),launch=cmd.plan)
            finally:
                service.revoke(client)
            if not started.job_id or started is not w._runtime_job:
                return self._fail(cmd,"busy" if started.state == "busy" else "launch_failed")
            if trace:
                w._run_events[:] = (trace[::-1] + w._run_events)[-32:]
            cmd.job, cmd.process_id = started, started.process_id
            cmd.deadline = now+180
            return self._write(cmd,"starting")
        if kind != "managed":
            if not stopping and kind in ("server_not_ready","server_unavailable") and job.state == "starting":
                cmd.next_check = now+0.4
                if cmd.stage != "starting":
                    cmd.deadline = now+180
                    self._write(cmd,"starting")
                return
            return self._fail(cmd,kind)
        if not stopping:
            self._ready(job,owner)
            return self._write(cmd,"ready","already_running" if cmd.op=="start" and cmd.stage=="checking" else None)
        if w._verified_owner != owner or w.proc.processId() != w._run_identity[0]:
            return self._fail(cmd,"unverified_process")
        if w._shutdown_channel == "pending":
            return  # Listener may start just after the HTTP port opens.
        if w._shutdown_channel != "listening":
            return self._fail(cmd, "shutdown_unavailable")
        w._shutdown_ticket = cmd.ticket = uuid4().hex
        w._shutdown_ack = None
        cmd.deadline = now + 30
        expires = int(cmd.deadline * 1_000_000_000)
        line = f"ND_STOP {cmd.ticket} {expires}\n".encode("ascii")
        if w.proc.write(line) != len(line):
            return self._fail(cmd,"shutdown_unavailable")
        w._stop_requested = True
        self._record("shutdown_sent")
        self._write(cmd,"stopping")
