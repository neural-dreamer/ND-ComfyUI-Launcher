# SPDX-License-Identifier: GPL-3.0-or-later
"""Local Launcher API. No Qt calls, executable commands or user paths on the wire."""
from dataclasses import dataclass, replace
from hashlib import sha256
import json
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
from uuid import uuid4

from nd_operations import Target, build_id
from nd_inspection import LocalState, READS, inspect_section

import nd_runtime as runtime
import nd_service_contract as sc
import nd_generation_contract as gc
from nd_service import Service

import nd_catalog_contract as catalog
from nd_catalog import Index
import nd_workflow_edit as workflow_edit

VERSION = catalog.API_VERSION
PREFIX = "/api/v1"
PORT = 17864
SCOPES = (("build.read", "runtime.read", "monitor.read", "monitor.cancel")
          + tuple(k+".read" for k in READS) + ("model_files.read",) + tuple(runtime.RIGHTS.values()) + tuple(sc.RIGHTS.values()) + tuple(gc.RIGHTS.values())
          + tuple(catalog.OPERATIONS[k][0] for k in catalog.GRAPH)+("graph.execute","graph.custom")+catalog.editor.RIGHTS)
MODES = ("deny", "ask", "allow")
FINAL = ("completed", "cancelled", "interrupted")
APPROVAL_SECONDS = 120


def uid():
    return uuid4().hex


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(key):
    return sha256(key.encode("utf8")).hexdigest()


class ApiError(Exception):
    def __init__(self, status, code):
        self.status = status
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class Snapshot:
    target: Target
    launcher_version: str
    state: str = "stopped"
    process_id: str | None = None
    root: Path | None = None
    local: LocalState = LocalState()
    fingerprint: str = ""

    def identity(self):
        return dict(build_id=self.target.build_id, instance_id=self.target.instance_id)


def policy(modes):
    if set(modes) - set(SCOPES) or any(m not in MODES for m in modes.values()):
        raise ValueError("invalid_policy")
    result = {s: modes.get(s, "deny") for s in SCOPES}
    if result["graph.read"] == result["editor.read"] == "deny":
        result["graph.text"] = "deny"
    if result["monitor.read"] == "deny":
        result["monitor.cancel"] = "deny"
    return result


class Hub:
    """Serialize decisions, revocation and job ticks. Never hold the lock over socket I/O."""
    def __init__(self, directory, snapshot):
        self.lock = threading.RLock()
        self.snapshot = snapshot
        self.online = False
        self.epoch = 0
        self.revisions = {}
        self.tool_calls = {}
        self.model_index = Index()
        self.readers = threading.BoundedSemaphore(4)
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(directory / "access.sqlite3", timeout=1, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        workflow_edit.initialize(self)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS preferences(
              id INTEGER PRIMARY KEY, enabled INTEGER, port INTEGER);
            CREATE TABLE IF NOT EXISTS permission_presets(
              name_key TEXT PRIMARY KEY, name TEXT NOT NULL, modes TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS clients(
              id TEXT PRIMARY KEY, name TEXT, build TEXT, digest TEXT UNIQUE, modes TEXT, last REAL);
            -- Older launchers reject unknown keys in clients.modes. Keep new grants separate.
            CREATE TABLE IF NOT EXISTS graph_grants(client TEXT PRIMARY KEY, modes TEXT NOT NULL);
            CREATE TRIGGER IF NOT EXISTS reset_graph_grants AFTER UPDATE OF modes ON clients
                BEGIN DELETE FROM graph_grants WHERE client=OLD.id; END;
            CREATE TRIGGER IF NOT EXISTS delete_graph_grants AFTER DELETE ON clients
                BEGIN DELETE FROM graph_grants WHERE client=OLD.id; END;
            CREATE TABLE IF NOT EXISTS file_grants(client TEXT PRIMARY KEY, mode TEXT NOT NULL);
            CREATE TRIGGER IF NOT EXISTS reset_file_grant AFTER UPDATE OF modes ON clients
                BEGIN DELETE FROM file_grants WHERE client=OLD.id; END;
            CREATE TRIGGER IF NOT EXISTS delete_file_grant AFTER DELETE ON clients
                BEGIN DELETE FROM file_grants WHERE client=OLD.id; END;
            CREATE TABLE IF NOT EXISTS connections(
              client TEXT PRIMARY KEY, settings TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS requests(
              client TEXT, rid TEXT, operation TEXT, params TEXT, instance TEXT, decision TEXT,
              expires REAL, job TEXT, PRIMARY KEY(client,rid));
            CREATE TABLE IF NOT EXISTS jobs(
              id TEXT PRIMARY KEY, client TEXT, build TEXT, instance TEXT, rid TEXT,
              state TEXT, done INTEGER, total INTEGER, period INTEGER, due REAL,
              last_state TEXT, revision INTEGER);
            CREATE TABLE IF NOT EXISTS job_events(
              job TEXT, revision INTEGER, ts REAL, state TEXT, completed INTEGER, last_state TEXT,
              PRIMARY KEY(job,revision));
            CREATE TABLE IF NOT EXISTS audit(
              seq INTEGER PRIMARY KEY, ts REAL, client TEXT, build TEXT, instance TEXT,
              rid TEXT, operation TEXT, params TEXT, outcome TEXT);
            CREATE INDEX IF NOT EXISTS by_state ON jobs(state);
            CREATE INDEX IF NOT EXISTS expiry ON requests(expires) WHERE job IS NULL;
            CREATE INDEX IF NOT EXISTS pending_expiry ON requests(expires) WHERE decision='pending';
        """)
        from nd_generation import Registry
        self.generation = Registry(self,directory/"generation")
        self.service = Service(self)
        self.approval_context = {}
        with self.db:
            runtime.setup(self.db)
            self._interrupt()

    def preferences(self):
        with self.lock:
            row = self.db.execute("SELECT enabled,port FROM preferences WHERE id=1").fetchone()
            return (bool(row[0]), row[1]) if row else (False, PORT)

    def configure(self, enabled, port):
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO preferences VALUES(1,?,?)", (enabled, port))

    def _audit(self, client, rid, operation, params, outcome):
        t = self.snapshot.target
        self.db.execute("INSERT INTO audit(ts,client,build,instance,rid,operation,params,outcome) "
                        "VALUES(?,?,?,?,?,?,?,?)",
                        (time.time(), client, t.build_id, t.instance_id, rid, operation, params, outcome))
        self.db.execute("DELETE FROM audit WHERE seq <= (SELECT max(seq)-2000 FROM audit)")
        # Retain job idempotency records. Expire only old, non-mutating request IDs.
        self.db.execute("DELETE FROM requests WHERE job IS NULL AND expires<? AND expires>0",
                        (time.time()-86400,))

    def _interrupt(self, client=None):
        runtime.interrupt(self.db, client)
        self.service.interrupt(client)
        self.approval_context = {k:v for k,v in self.approval_context.items()
                                 if client is not None and k[0] != client}
        if client is None:
            self.epoch += 1
        else:
            self.revisions[client] = self.revisions.get(client, 0) + 1
        rows = self.db.execute("SELECT * FROM jobs WHERE state='running' AND (? IS NULL OR client=?)",
                               (client, client)).fetchall()
        for row in rows:
            self._end(row, "interrupted")
        self.db.execute("UPDATE requests SET decision='denied' WHERE decision IN ('pending','approved') "
                        "AND (? IS NULL OR client=?)", (client, client))

    def publish(self, snapshot):
        with self.lock, self.db:
            if snapshot.target != self.snapshot.target:
                self._interrupt()
            self.snapshot = snapshot

    def set_online(self, value):
        with self.lock, self.db:
            if not value:
                self._interrupt()
            self.online = value
            self._audit("owner", uid(), "api", "{}", "enabled" if value else "disabled")

    def close(self):
        with self.lock:
            if self.online:
                self.set_online(False)
            self.db.close()

    def _rights(self, row):
        modes = json.loads(row["modes"])
        graph = self.db.execute("SELECT modes FROM graph_grants WHERE client=?", (row["id"],)).fetchone()
        if graph:
            modes.update(json.loads(graph[0]))
        modes.update(self.service.grants(row["id"]))
        modes.update(self.generation.rights(row["id"]))
        grant = self.db.execute("SELECT mode FROM file_grants WHERE client=?", (row["id"],)).fetchone()
        modes["model_files.read"] = grant[0] if grant else "deny"
        return policy(modes)

    def _save_file_grant(self, client, mode, graphs):
        if any(v!="deny" for v in graphs.values()):
            self.db.execute("INSERT INTO graph_grants VALUES(?,?)",(client,encode(graphs)))
        if mode != "deny":
            self.db.execute("INSERT INTO file_grants VALUES(?,?)", (client, mode))

    def clients(self):
        with self.lock:
            return [dict(id=r["id"], name=r["name"], build=r["build"], last=r["last"],
                         modes=self._rights(r), revoked=r["digest"] is None)
                    for r in self.db.execute("SELECT * FROM clients ORDER BY rowid")]

    def connection(self, client):
        with self.lock:
            row = self.db.execute("SELECT settings FROM connections WHERE client=?", (client,)).fetchone()
            return json.loads(row[0]) if row else None

    def save_connection(self, client, settings):
        with self.lock, self.db:
            if not self.db.execute("SELECT 1 FROM clients WHERE id=?", (client,)).fetchone():
                raise ValueError("inactive")
            self.db.execute("INSERT OR REPLACE INTO connections VALUES(?,?)", (client, encode(settings)))
            self.tool_calls.pop(client, None)

    def last_call(self, client):
        with self.lock:
            return self.tool_calls.get(client)

    def history(self):
        with self.lock:
            return [dict(r) for r in self.db.execute("SELECT * FROM audit ORDER BY seq DESC LIMIT 100")]

    def clear_history(self):
        """Owner only. Replay protection and decisions live outside the audit log."""
        with self.lock, self.db:
            self.db.execute("DELETE FROM audit")

    def delete_clients(self, ids, *, revoked_only=False):
        """Remove exactly the confirmed IDs, keeping their audit trail independent."""
        deleted = []
        with self.lock, self.db:
            for client in ids:
                row = self.db.execute("SELECT build,digest FROM clients WHERE id=?", (client,)).fetchone()
                if not row or (revoked_only and row["digest"] is not None):
                    continue
                self._interrupt(client)
                self.db.execute("DELETE FROM requests WHERE client=?", (client,))
                self.db.execute("DELETE FROM controls WHERE client=?", (client,))
                self.db.execute("DELETE FROM job_events WHERE job IN (SELECT id FROM jobs WHERE client=?)", (client,))
                self.db.execute("DELETE FROM jobs WHERE client=?", (client,))
                self.db.execute("DELETE FROM clients WHERE id=?", (client,))
                self.db.execute("DELETE FROM connections WHERE client=?", (client,))
                self.tool_calls.pop(client, None)
                self.revisions.pop(client, None)
                self._audit("owner", uid(), "client.delete",
                            encode(dict(client=client, build_id=row["build"])), "ok")
                deleted.append(client)
        return deleted

    def _target(self):
        snap = self.snapshot
        if not snap.target.build_id or (snap.root is not None and build_id(snap.root) != snap.target.build_id):
            raise ApiError(409, "build_unavailable")
        return snap.target

    def create(self, name, modes):
        name = name.strip()
        if not re.fullmatch(r"[\w .-]{1,48}", name) or "nd4_" in name:
            raise ValueError("invalid_name")
        key = "nd4_" + secrets.token_urlsafe(32)
        client = uid()
        rights = policy(modes)
        grants = self.service.extract(rights)
        generation = self.generation.extract(rights)
        graphs = {k:rights.pop(k) for k in ("graph.read","graph.text","editor.read","graph.execute","graph.custom")+catalog.editor.RIGHTS}
        files = rights.pop("model_files.read")
        with self.lock, self.db:
            target = self._target()
            self._audit("owner", uid(), "client.create", encode(dict(client=client, modes=policy(modes))), "ok")
            self.db.execute("INSERT INTO clients VALUES(?,?,?,?,?,NULL)",
                            (client, name, target.build_id, digest(key), encode(rights)))
            self._save_file_grant(client, files, graphs)
            self.service.save(client, grants)
            self.generation.save(client,generation)
        return client, key

    def change(self, client, action, modes=None):
        """Only callable from the local owner interface."""
        key = None
        with self.lock, self.db:
            row = self.db.execute("SELECT * FROM clients WHERE id=?", (client,)).fetchone()
            if not row or not row["digest"]:
                raise ValueError("inactive")
            details = dict(client=client, build_id=row["build"])
            if action == "permissions":
                details["modes"] = policy(modes)
            if action not in ("permissions", "revoke", "rotate"):
                raise ValueError("invalid_action")
            self._audit("owner", uid(), "client." + action, encode(details), "ok")
            self._interrupt(client)
            if action == "permissions":
                grants = self.service.extract(details["modes"])
                generation = self.generation.extract(details["modes"])
                graphs = {k:details["modes"].pop(k) for k in ("graph.read","graph.text","editor.read","graph.execute","graph.custom")+catalog.editor.RIGHTS}
                files = details["modes"].pop("model_files.read")
                self.db.execute("UPDATE clients SET modes=? WHERE id=?", (encode(details["modes"]), client))
                self._save_file_grant(client, files, graphs)
                self.service.save(client, grants)
                self.generation.save(client,generation)
            else:
                if action == "rotate":
                    key = "nd4_" + secrets.token_urlsafe(32)
                self.db.execute("UPDATE clients SET digest=? WHERE id=?", (digest(key) if key else None, client))
                self.tool_calls.pop(client, None)
        return key

    def pending(self):
        with self.lock:
            return [dict(r) for r in self.db.execute(
                "SELECT requests.*,clients.name,clients.build FROM requests JOIN clients ON clients.id=requests.client "
                "WHERE decision='pending' AND expires>? ORDER BY expires", (time.time(),))]

    def decide(self, client, rid, allow):
        with self.lock, self.db:
            decision = "approved" if allow else "denied"
            change = self.db.execute("UPDATE requests SET decision=? WHERE client=? AND rid=? AND decision='pending' "
                                     "AND expires>? AND instance=?",
                                     (decision, client, rid, time.time(), self.snapshot.target.instance_id))
            if change.rowcount:
                if (client,rid) in self.approval_context:
                    self.approval_context[client,rid] = self.approval_context[client,rid][:2]
                self._audit(client, rid, "owner.decision", "{}", decision)
            return bool(change.rowcount)

    def _auth(self, key):
        if not self.online:
            raise ApiError(503, "offline")
        row = self.db.execute("SELECT * FROM clients WHERE digest=?", (digest(key),)).fetchone()
        if not row:
            raise ApiError(401, "invalid_key")
        if self._target().build_id != row["build"]:
            raise ApiError(403, "wrong_build")
        return row

    def _record_job(self, job_id):
        self.db.execute("INSERT INTO job_events SELECT id,revision,?,state,done,last_state FROM jobs WHERE id=?",
                        (time.time(), job_id))

    def _end(self, row, state):
        self.db.execute("INSERT INTO audit(ts,client,build,instance,rid,operation,params,outcome) "
                        "VALUES(?,?,?,?,?,?,?,?)",
                        (time.time(), row["client"], row["build"], row["instance"], row["rid"],
                         "monitor.finish", encode({"job_id": row["id"]}), state))
        self.db.execute("UPDATE jobs SET state=?, revision=revision+1 WHERE id=?", (state, row["id"]))
        self._record_job(row["id"])
        # Keep status and idempotency keys, but bound detailed history per client.
        self.db.execute("DELETE FROM job_events WHERE job IN (SELECT id FROM jobs WHERE client=? "
                        "AND state!='running' ORDER BY rowid DESC LIMIT -1 OFFSET 64)", (row["client"],))

    def tick(self):
        with self.lock, self.db:
            if not self.online:
                return
            now = time.time()
            self.approval_context = {k:v for k,v in self.approval_context.items() if v[0] > now}
            for row in self.db.execute("SELECT * FROM jobs WHERE state='running' AND due<=?", (now,)).fetchall():
                c = self.db.execute("SELECT * FROM clients WHERE id=?", (row["client"],)).fetchone()
                try:
                    target = self._target()
                except ApiError:
                    self._end(row, "interrupted")
                    continue
                if (not c or not c["digest"] or c["build"] != target.build_id or
                        json.loads(c["modes"])["monitor.read"] == "deny" or
                        (row["build"], row["instance"]) != (target.build_id, target.instance_id)):
                    self._end(row, "interrupted")
                    continue
                self.db.execute("UPDATE jobs SET done=done+1,due=?,last_state=?,revision=revision+1 WHERE id=?",
                                (now + row["period"]/1000, self.snapshot.state, row["id"]))
                self._record_job(row["id"])
                if row["done"]+1 == row["total"]:
                    self._end(row, "completed")

    def _job(self, client, job_id):
        row = self.db.execute("SELECT * FROM jobs WHERE id=? AND client=? AND build=?",
                              (job_id, client, self.snapshot.target.build_id)).fetchone()
        if not row:
            raise ApiError(404, "job_not_found")
        return row

    @staticmethod
    def _view(row):
        return dict(job_id=row["id"], request_id=row["rid"], build_id=row["build"],
                    instance_id=row["instance"], state=row["state"], revision=row["revision"],
                    completed=row["done"], total=row["total"], interval_ms=row["period"],
                    last_state=row["last_state"])

    def stream_view(self, key, job_id, rid):
        with self.lock:
            row = self._auth(key)
            mode = json.loads(row["modes"])["monitor.read"]
            if mode == "deny":
                raise ApiError(403, "forbidden")
            if mode == "ask" and not self.db.execute(
                    "SELECT 1 FROM requests WHERE client=? AND rid=? AND decision='approved' AND expires>?",
                    (row["id"], rid, time.time())).fetchone():
                raise ApiError(403, "approval_required")
            return self._view(self._job(row["id"], job_id))

    def request(self, key, rid, target, op, args):
        """Only fixed operation names and normalized, nonsecret parameters enter the audit."""
        with self.lock:
            client = "unknown"
            params = "{}"
            try:
                row = self._auth(key)
                client = row["id"]
                modes = self._rights(row)
                if op not in ("info", "schema") and target != self.snapshot.target:
                    raise ApiError(409, "wrong_target")
                args = validate(op, args)
                params = encode(args)
                if op=="comfyui_check" and "prepare" in args:
                    params=encode({"prepare":digest(params)})
                if op=="comfyui_input" and "base64" in args:
                    params=encode({**args,"base64":digest(args["base64"])})
                if (op=="comfyui_run" and "iteration" in args) or (op=="comfyui_check" and "parameters" in args):
                    # Do not write client text to the API log or approval table.
                    fields = {k:(digest(v) if k.split("__")[-1] in ("positive","negative") else v) for k,v in args["parameters"].items()}
                    params = encode(dict(args,parameters=fields))
                if op=="workflow_edit":
                    p=args["edit"]
                    params=encode(dict(mode=p.get("mode","save"),id=p["id"],path=p.get("path"),
                                      show=p.get("show",False),local=p.get("local",False),
                                      count=len(p.get("operations",[])),digest=digest(params)))
                elif op in catalog.OPERATIONS:
                    # Bind approvals to exact filters, without logging arbitrary queries or paths.
                    params = encode({k: digest(v) if k in ("path","query","kind","node","group","parameter","proposed") else v for k,v in args.items()})
                scope = {"build": "build.read", "runtime": "runtime.read", "observe": "monitor.read",
                         "job": "monitor.read", "events": "monitor.read", "cancel": "monitor.cancel"}.get(op)
                if op in READS:
                    scope = op + ".read"
                if op in catalog.OPERATIONS:
                    scope = catalog.OPERATIONS[op][0]
                if op in sc.RIGHTS:
                    scope = sc.RIGHTS[op]
                    params = encode({"plan_id":args["plan_id"]} if "plan_id" in args else {"digest":digest(params)})
                if op in runtime.RIGHTS:
                    scope = runtime.RIGHTS[op]
                if op in gc.RIGHTS:
                    scope = gc.RIGHTS[op]
                mode = modes[scope] if scope else "allow"
                if op=="workflow_edit":
                    for extra in catalog.editor.scopes(args["edit"]):
                        mode=min(mode,modes[extra],key=MODES.index)
                    for step in args["edit"].get("operations",[]):
                        if step["op"]=="timeline_add":
                            for extra in self.generation.additional_scopes(client,"comfyui_result",step):
                                mode=min(mode,modes[extra],key=MODES.index)
                if op in ("template_read","workflow_validate"):
                    extra="workflows.read" if op=="template_read" else "packages.read"
                    mode=min(mode,modes[extra],key=MODES.index)
                if op == "workflow_text":
                    source_mode = modes["editor.read" if args.get("active") else "graph.read"]
                    mode = min(mode,source_mode,key=MODES.index)
                if op in gc.RIGHTS:
                    for extra in self.generation.additional_scopes(client,op,args):
                        mode=min(mode,modes[extra],key=MODES.index)
                if mode == "deny":
                    raise ApiError(403, "forbidden")
                with self.db:
                    # MCP readiness probes only discover /info. They are not external tool calls.
                    if op not in ("info", "schema"):
                        self.db.execute("UPDATE clients SET last=? WHERE id=?", (time.time(), client))
                    self._audit(client, rid, op, params, "received")
                if op in gc.RIGHTS:
                    if self.generation.requires_owner(client,op,args):
                        mode = "ask"
                result = self._dispatch(client, rid, op, args, params, mode, modes)
                if op not in READS and op not in catalog.OPERATIONS and op not in gc.RIGHTS:
                    if op not in ("info", "schema"):
                        self.tool_calls[client] = time.time()
                    return result
                snap, epoch, revision = self.snapshot, self.epoch, self.revisions.get(client, 0)
            except ApiError as exc:
                with self.db:
                    self._audit(client, rid, op, params, exc.code)
                raise

        # Disk and ComfyUI I/O must never hold the lock used by the GUI or SSE.
        if not self.readers.acquire(blocking=False):
            with self.lock:
                if self.online:
                    with self.db:
                        self._audit(client, rid, op, params, "read_limit")
            raise ApiError(429, "read_limit")
        try:
            if op in ("workflows", "workflow_dependencies"):
                snap = replace(snap, local=replace(snap.local, resolve_models=modes.get("models.read") == "allow",
                                                  resolve_classes=modes.get("packages.read") == "allow"))
            if op=="workflow_edit":
                report=workflow_edit.execute(self,client,args["edit"],snap,epoch,revision,
                    read_models=modes.get("model_files.read")==modes.get("packages.read")=="allow")
            elif op in gc.RIGHTS:
                report = self.generation.execute(client,op,args,rid,snap,epoch,revision,modes.get("generation.result")=="allow")
            elif op=="workflow_validate":
                report=inspect_section(snap,op,args,self.model_index,
                    check_models=modes.get("model_files.read")==modes.get("graph.text")=="allow")
            else:
                report = (inspect_section(snap, op, args, self.model_index) if op in catalog.OPERATIONS
                          else inspect_section(snap, op))
        finally:
            self.readers.release()
        with self.lock:
            if not self.online:
                raise ApiError(503, "offline")
            try:
                self._auth(key)
                if target != self.snapshot.target or epoch != self.epoch:
                    raise ApiError(409, "wrong_target")
                if revision != self.revisions.get(client, 0):
                    raise ApiError(403, "permissions_changed")
                if (op in gc.RIGHTS or op in catalog.OPERATIONS or op in ("queue", "process", "packages", "models", "workflows")) and snap.process_id != self.snapshot.process_id:
                    raise ApiError(409, "runtime_changed")
            except ApiError as exc:
                with self.db:
                    self._audit(client, rid, op, params, exc.code)
                raise
            with self.db:
                self._audit(client, rid, op, params, report.get("reason",report["status"]))
            self.tool_calls[client] = time.time()
            return 200, report

    def _dispatch(self, client, rid, op, args, params, mode, modes):
        snap = self.snapshot
        existing = self.db.execute("SELECT * FROM requests WHERE client=? AND rid=?", (client, rid)).fetchone()
        if existing and (existing["operation"], existing["params"]) != (op, params):
            raise ApiError(409, "request_conflict")
        if op in runtime.ACTIONS and existing and existing["job"] == "control":
            return 200, runtime.receipt(self,client,rid)
        if op in sc.RIGHTS:
            if existing and existing["job"] == "service":
                return 200, self.service.receipt(client,rid,op)
            if "plan_id" in args and not self.service.preview(client,args,op):
                raise ApiError(409,"plan_expired")
            if op in sc.WRITE and "plan_id" not in args:
                mode = "allow"  # the grant includes viewing this action's impact
            if existing and mode != "ask":
                raise ApiError(409,"permissions_changed")
        job_id = args.get("job_id")
        if job_id:
            self._job(client, job_id)
        if mode == "ask":
            if not existing:
                with self.db:
                    self.db.execute("INSERT INTO requests VALUES(?,?,?,?,?,?,?,NULL)",
                                    (client, rid, op, params, snap.target.instance_id, "pending",
                                     time.time()+APPROVAL_SECONDS))
                if op in gc.RIGHTS:
                    self.approval_context[client,rid] = (time.time()+APPROVAL_SECONDS,snap.process_id,self.generation.approval(client,op,args))
                if op in runtime.ACTIONS:
                    now = time.time()
                    self.approval_context = {k:v for k,v in self.approval_context.items() if v[0] > now}
                    self.approval_context[client,rid] = (now+APPROVAL_SECONDS,snap.fingerprint)
                raise ApiError(403, "approval_required")
            if existing["expires"] <= time.time() or existing["instance"] != snap.target.instance_id:
                raise ApiError(403, "approval_expired")
            if existing["decision"] != "approved":
                raise ApiError(403, "approval_required" if existing["decision"] == "pending" else "approval_denied")
            if op in gc.RIGHTS and self.approval_context.get((client,rid),(None,None))[1] != snap.process_id:
                raise ApiError(409, "runtime_changed")
            if op in runtime.ACTIONS and self.approval_context.get((client,rid),(None,None))[1] != snap.fingerprint:
                raise ApiError(409, "settings_changed")
        if op in runtime.ACTIONS and existing and mode != "ask":
            raise ApiError(409, "permissions_changed")
        if existing and existing["job"]:
            return 200, self._view(self._job(client, existing["job"]))
        with self.db:
            if not existing:
                self.db.execute("INSERT INTO requests VALUES(?,?,?,?,?,?,?,NULL)",
                                (client, rid, op, params, snap.target.instance_id, "allowed", time.time()))
            if op in runtime.ACTIONS:
                return runtime.submit(self,client,rid,op,params)
            if op in sc.RIGHTS:
                return self.service.submit(client,rid,op,args,modes)
            if op in READS or op in catalog.OPERATIONS or op in gc.RIGHTS:
                return None  # authorized, collect outside the transaction
            if op == "info":
                data = dict(api_version=VERSION, client_id=client, **snap.identity(),
                            permissions={k: v for k, v in modes.items() if v != "deny"},
                            workflow_library=True, events="sse", approval_seconds=APPROVAL_SECONDS)
            elif op == "schema":
                from nd_api_spec import specification
                data = specification()
            elif op == "build":
                data = dict(**snap.identity(), launcher_version=snap.launcher_version,
                            build_channel=catalog.CHANNEL, development_stage=catalog.STAGE,
                            api_version=VERSION, mcp_version=catalog.MCP_VERSION)
            elif op == "runtime":
                data = dict(**snap.identity(), state=snap.state, process_id=snap.process_id)
            elif op in ("job", "events"):
                data = self._view(self._job(client, job_id))
                if op == "job":
                    data["events"] = [dict(r) for r in self.db.execute(
                        "SELECT revision,ts,state,completed,last_state FROM job_events WHERE job=? ORDER BY revision",
                        (job_id,))]
            else:
                if op == "observe":
                    count = self.db.execute("SELECT count(*) FROM jobs WHERE state='running' AND client=?",
                                            (client,)).fetchone()[0]
                    if count >= 4:
                        raise ApiError(429, "job_limit")
                    job_id = uid()
                    self.db.execute("INSERT INTO jobs VALUES(?,?,?,?,?,'running',0,?,?,?,NULL,1)",
                                    (job_id, client, snap.target.build_id, snap.target.instance_id, rid,
                                     args["samples"], args["interval_ms"], time.time()))
                    self._record_job(job_id)
                elif op == "cancel":
                    job = self._job(client, job_id)
                    if job["state"] not in FINAL:
                        self._end(job, "cancelled")
                else:
                    raise ApiError(404, "not_found")
                self.db.execute("UPDATE requests SET job=? WHERE client=? AND rid=?", (job_id, client, rid))
                data = self._view(self._job(client, job_id))
            self._audit(client, rid, op, params, "accepted" if op == "observe" else "ok")
            return (202 if op == "observe" else 200), data


def validate(op, args):
    if op in gc.RIGHTS:
        if not gc.valid(op,args):
            raise ApiError(400,"bad_parameters")
        return args
    if op in sc.RIGHTS:
        if not sc.valid(op,args):
            raise ApiError(400,"bad_parameters")
        return args
    if op in catalog.OPERATIONS:
        if not catalog.valid(op, args):
            raise ApiError(400, "bad_parameters")
        return args
    if op in runtime.ACTIONS:
        if not runtime.valid(op,args):
            raise ApiError(400,"bad_parameters")
        return args
    if not isinstance(args, dict):
        raise ApiError(400, "bad_parameters")
    if op == "observe":
        if (set(args) != {"samples", "interval_ms"} or any(type(n) is not int for n in args.values())
                or not 2 <= args["samples"] <= 61 or not 250 <= args["interval_ms"] <= 5000):
            raise ApiError(400, "bad_parameters")
    elif op in ("job", "cancel", "events"):
        if set(args) != {"job_id"} or not re.fullmatch("[0-9a-f]{32}", str(args["job_id"])):
            raise ApiError(400, "bad_parameters")
    elif (op not in ("info", "schema", "build", "runtime") and op not in READS) or args:
        raise ApiError(400, "bad_parameters")
    return args
