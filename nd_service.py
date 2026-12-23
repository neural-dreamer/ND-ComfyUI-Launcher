# SPDX-License-Identifier: GPL-3.0-or-later
"""Single admission and receipt path for REST and MCP. All DB access under Hub.lock."""
from dataclasses import dataclass, field
import json
import threading
import time
from typing import Callable

import nd_service_contract as sc
from nd_operations import build_id


class Blocked(Exception):
    pass


@dataclass
class Task:
    client: str
    rid: str
    op: str
    args: dict
    snapshot: object
    expected: str = ""
    prune: bool = False
    invalid: threading.Event = field(default_factory=threading.Event)
    pause: threading.Event = field(default_factory=threading.Event)
    cancel: threading.Event = field(default_factory=threading.Event)
    progress: int = 0
    size: int | None = None
    phase: str = "checking"
    outcome: tuple | None = None
    record_point: Callable | None = None
    can_backup: bool = False

    def check(self):
        if self.invalid.is_set() or self.cancel.is_set():
            raise Blocked("interrupted" if self.invalid.is_set() else "cancelled")
        if build_id(self.snapshot.root)!=self.snapshot.target.build_id:
            raise Blocked("wrong_build")

    def update(self, fraction, phase):
        self.progress = max(0,min(100,int(100*fraction)))
        self.phase = phase

    def transfer(self):
        while self.pause.is_set():
            self.check()
            self.phase = "paused"
            self.cancel.wait(.15)
        self.check()
        self.phase = "downloading"


class Service:
    def __init__(self, hub):
        self.hub = hub
        self.plans = {}
        self.active = {}
        hub.db.executescript("""
        CREATE TABLE IF NOT EXISTS service_grants(client TEXT PRIMARY KEY, modes TEXT);
        CREATE TRIGGER IF NOT EXISTS reset_service AFTER UPDATE OF modes ON clients
            BEGIN DELETE FROM service_grants WHERE client=OLD.id; END;
        CREATE TRIGGER IF NOT EXISTS delete_service AFTER DELETE ON clients
            BEGIN DELETE FROM service_grants WHERE client=OLD.id;
                  DELETE FROM service_jobs WHERE client=OLD.id; END;
        CREATE TABLE IF NOT EXISTS service_jobs(
            client TEXT, rid TEXT, origin TEXT, state TEXT, result TEXT, PRIMARY KEY(client,rid));
        """)

    def extract(self, rights):
        return {k:rights.pop(k) for k in sc.RIGHTS.values()}

    def save(self, client, modes):
        self.hub.db.execute("INSERT INTO service_grants VALUES(?,?)",(client,json.dumps(modes)))

    def grants(self, client):
        row=self.hub.db.execute("SELECT modes FROM service_grants WHERE client=?",(client,)).fetchone()
        return json.loads(row[0]) if row else {}

    def interrupt(self, client):
        for (c,_), task in self.active.items():
            if client is None or c==client:
                task.invalid.set()
        self.plans={k:v for k,v in self.plans.items() if client and k[0]!=client}
        self.hub.db.execute("""UPDATE service_jobs SET state='interrupted',
            result=CASE WHEN json_extract(result,'$.point') IS NOT NULL
                        THEN json_object('reason','reconcile_before_retry','point',json_extract(result,'$.point'))
                        ELSE '{"reason":"reconcile_before_retry"}' END
            WHERE state='queued' AND (? IS NULL OR client=?)""",(client,client))

    def record_point(self, task, point):
        # Commit the restore ID before modifying any files. A restart must leave
        # enough information to reconcile without a second apply.
        h=self.hub
        with h.lock,h.db:
            task.check()
            updated=h.db.execute("UPDATE service_jobs SET result=? WHERE client=? AND rid=? AND state='queued'",
                                 (json.dumps(dict(point=point)),task.client,task.rid))
            if updated.rowcount!=1:
                raise Blocked("interrupted")
            h._audit(task.client,task.rid,task.op,json.dumps(dict(point=point)),"backup_complete")

    def receipt(self, client, rid, op):
        row=self.hub.db.execute("SELECT * FROM service_jobs WHERE client=? AND rid=?",(client,rid)).fetchone()
        data=dict(**self.hub.snapshot.identity(), request_id=rid, origin_instance_id=row["origin"],
                  operation=op, state=row["state"], **json.loads(row["result"]))
        task=self.active.get((client,rid))
        if task and data["state"]=="queued" and task.phase!="queued":
            data.update(progress_pct=task.progress,phase=task.phase,state="paused" if task.phase=="paused" else "running")
        if data["state"]=="planned" and (data["expires_at"]<=time.time() or (client,data["plan_id"]) not in self.plans):
            data.update(state="expired")
        return data

    def preview(self, client, args, op):
        item=self.plans.get((client,args.get("plan_id")))
        if item and item[0]>time.time() and item[1]==("update_plan" if op=="update_apply" else op):
            return item
        return None

    def submit(self, client, rid, op, args, modes):
        from nd_api import ApiError, encode
        h=self.hub
        t=h.snapshot.target
        pair=client,rid
        data={}
        task=None
        if op in sc.CONTROL:
            current=self.active.get((client,args["download_id"]))
            if not current or current.op!="download_model" or not current.expected or current.outcome or current.invalid.is_set():
                raise ApiError(404,"job_not_found")
            if op=="download_pause":
                current.pause.set()
            elif op=="download_resume":
                current.pause.clear()
                if current.phase=="paused":
                    current.phase="resuming"
            else:
                current.cancel.set()
            state="completed"
            data=dict(download_id=current.rid,command=op)
        else:
            if len(self.active)>=8 or sum(1 for c,_ in self.active if c==client)>=4:
                raise ApiError(429,"job_limit")
            expected=""
            if "plan_id" in args:
                plan=self.preview(client,args,op)
                if not plan:
                    raise ApiError(409,"plan_expired")
                plan_id=args["plan_id"]
                _,_,args,expected,public=plan
                if op=="download_model" and args.get("source")=="lora_manager":
                    for other in self.active.values():
                        if (other.op=="download_model" and other.expected and not other.outcome
                                and other.args.get("source")=="lora_manager"):
                            raise ApiError(409,"download_busy")
                del self.plans[client,plan_id]
                data=dict(plan=public)
            task=Task(client,rid,op,args,h.snapshot,expected,
                      modes["backup.delete"]=="allow",phase="queued")
            if op=="update_apply" or op.startswith("node_"):
                task.record_point=self.record_point
                task.can_backup=modes.get("backup.create")=="allow"
            state="queued"
        h.db.execute("INSERT INTO service_jobs VALUES(?,?,?,?,?)",(client,rid,t.instance_id,state,encode(data)))
        h.db.execute("UPDATE requests SET job='service' WHERE client=? AND rid=?",pair)
        h._audit(client,rid,op,"{}",state)
        if task:
            self.active[pair]=task
        return (202 if task else 200),self.receipt(client,rid,op)

    def finish(self, task):
        from nd_api import uid, encode
        h=self.hub
        pair=task.client,task.rid
        self.active.pop(pair,None)
        if task.invalid.is_set():
            return
        state,result,fingerprint=task.outcome
        if state=="planned":
            now=time.time()
            self.plans={k:v for k,v in self.plans.items() if v[0]>now}
            if len(self.plans)>=256:
                del self.plans[next(iter(self.plans))]
            pid=uid()
            self.plans[task.client,pid]=(now+600,task.op,task.args,fingerprint,result)
            result=dict(plan_id=pid,expires_at=now+600,plan=result)
        h.db.execute("UPDATE service_jobs SET state=?,result=? WHERE client=? AND rid=?",
                     (state,encode(result),*pair))
        info={}
        if task.op in sc.UPDATES:
            detail=result.get("plan",result.get("diagnostics",{}))
            info={k:value for k in ("mode","current_tag","target_tag","version","point","recovery")
                  if (value:=result.get(k,detail.get(k))) is not None}
        h._audit(*pair,task.op,encode(info),result.get("reason",state))
