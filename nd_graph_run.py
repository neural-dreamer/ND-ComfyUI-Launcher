# SPDX-License-Identifier: GPL-3.0-or-later
"""L12 pilot. Local owner grants one assignment per ticket to a dedicated stdio peer."""
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from uuid import uuid4

import psutil
from nd_generation_contract import MAX_FILE, stages, within
import requests
from PIL import Image

from nd_graphs import Refused, require, canonical, sha, digest, executable, load, bind, verify_set, WEIGHT


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def png(data, side):
    require(len(data) <= 4*1024*1024, "oversized")
    try:
        with Image.open(io.BytesIO(data), formats=["PNG"]) as image:
            require(image.size == (side,side) and image.n_frames == 1, "invalid_dimensions")
            image.load()
    except (OSError, ValueError, Image.DecompressionBombError):
        raise Refused("invalid_image")
    return dict(sha256=sha(data), width=side, height=side, bytes=len(data))


def vram():
    import subprocess
    try:
        output = subprocess.check_output(["nvidia-smi","--query-gpu=memory.free","--format=csv,noheader,nounits"],
                                         timeout=4, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        return [int(n) for n in output.splitlines()]
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


MIN_COMFY = "0.48.0"

# A development build can report a plain release, a suffixed version,
# a Git description or just a branch name. The update channel is independent.
_BASE_VERSION = re.compile(r"(?<![0-9.])([0-9]+)\.([0-9]+)(?:\.([0-9]+))?")


def compatible_server(version, baseline=MIN_COMFY):
    """Check the base release when known. Live checks decide unversioned builds."""
    if (baseline != MIN_COMFY or not isinstance(version, str) or not version.strip()
            or len(version) > 128 or not version.isprintable()):
        return False
    match = _BASE_VERSION.search(version)
    if match is None:
        return True
    return tuple(map(int, match.groups("0"))) >= tuple(map(int, MIN_COMFY.split(".")))


def checked_system(server, baseline=MIN_COMFY, *, cancelling=False):
    response = server.request("/system_stats")
    system = response.get("system") if isinstance(response, dict) else None
    version = system.get("comfyui_version") if isinstance(system, dict) else None
    require(compatible_server(version, baseline), "unsupported_server")
    # For nonstandard labels verify the read-only prompt endpoint before
    # checking the graph. Cancellation already located the owned job.
    if not cancelling and not re.fullmatch(r"[vV]?[0-9]+\.[0-9]+\.[0-9]+(?:[-+._a-zA-Z].*)?", version):
        try:
            status = server.request("/prompt")
        except (requests.RequestException, ValueError) as exc:
            raise Refused("queue_unknown") from exc
        info = status.get("exec_info") if isinstance(status, dict) else None
        count = info.get("queue_remaining") if isinstance(info, dict) else None
        require(type(count) is int and count >= 0, "queue_unknown")
    return system


class Managed:
    def __init__(self, directory, instance):
        self.directory = directory
        self.instance = instance
        self.http = requests.Session()
        self.http.trust_env = False

    def verify(self):
        info = read(self.directory/"instance.json")
        require(info["instance"] == self.instance, "instance_changed")
        process = psutil.Process(info["pid"])
        root = self.directory/"portable"
        require(process.create_time()==info["created"] and process.ppid()==info["owner"]
                and Path(process.exe()).resolve()==(root/"python_embeded/python.exe").resolve()
                and Path(process.cwd()).resolve()==root.resolve()
                and Path(info["root"]).resolve()==root.resolve(), "not_managed")
        listeners = [x.laddr.ip for x in process.net_connections(kind="tcp")
                     if x.status=="LISTEN" and x.laddr.port==info["port"]]
        require(listeners==["127.0.0.1"], "not_managed")
        return "http://127.0.0.1:"+str(info["port"])

    def request(self, path, *, raw=False, **kwargs):
        url = self.verify()+path
        with self.http.request("POST" if "json" in kwargs or "files" in kwargs else "GET",
                               url,allow_redirects=False,timeout=(3,15),stream=True,**kwargs) as r:
            require(r.status_code==200, "not_confirmed")
            limit = MAX_FILE if raw else (48*1024*1024 if path=="/object_info" else 4194304)
            data = r.raw.read(limit+1,decode_content=True)
            require(len(data)<=limit,"oversized")
            return data if raw else json.loads(data)

    def check(self, doc, graph):
        stats = checked_system(self, doc["comfy"])
        if doc.get("source")=="nd-moss":
            require("--disable-metadata" not in stats.get("argv",[]), "metadata_required")
            from nd_ndui import check_live, changed_field
            info = {}
            info["objects"]=self.request("/object_info")
            schema, replacements = check_live(graph, info["objects"], details=info)
            self.objects=info.get("objects",{})
            expected = getattr(self, "expected_schema", schema)
            if expected != schema:
                prior = getattr(self, "expected_fields", None)
                if prior is not None:
                    raise Refused("schema_changed_"+changed_field(prior, info["fields"]))
                # L14.4–5 saved just the original digest. Keep matching tickets
                # working. Only a local owner can accept a mismatched legacy grant.
                require(info["legacy"] == expected, "schema_changed_legacy")
            self.schema_fields = info["fields"]
            self.schema,self.replacements = schema,replacements
            return stats["comfyui_version"]
        self.objects={}
        for key in doc["components"]:
            response = self.request("/object_info/"+key)
            require(isinstance(response, dict), "schema_changed")
            component = response.get(key)
            require(isinstance(component, dict) and component.get("input"), "missing_component")
            self.objects[key] = component
            fields = component["input"]
            require(isinstance(fields, dict) and isinstance(fields.get("required", {}), dict)
                    and isinstance(fields.get("optional", {}), dict), "schema_changed")
            for node in graph.values():
                if node["class_type"]==key:
                    required = fields.get("required",{})
                    allowed = set(required) | set(fields.get("optional",{}))
                    if key=="SaveImageAdvanced":
                        allowed.update(("format.bit_depth","format.input_color_space"))
                    if key=="SaveVideo" and doc["name"] in ("media","user"):
                        # ComfyUI 0.48 exposes format.codec only inside the MP4 option.
                        try:
                            options = required["format"][1]["options"]
                            codecs = [o["inputs"]["required"]["codec"] for o in options if o["key"]=="mp4"]
                            require(len(codecs)==1 and any(o["key"]=="h264" for o in codecs[0][1]["options"]),
                                    "schema_changed")
                        except (KeyError, IndexError, TypeError):
                            raise Refused("schema_changed") from None
                        allowed.add("format.codec")
                    require(set(required) <= set(node["inputs"]) <= allowed, "schema_changed")
        if doc["model_sha256"]:
            model=getattr(self,"root",self.directory/"portable")/"ComfyUI/models/upscale_models/RealESRGAN_x2.pth"
            require(model.is_file() and model.stat().st_size==67061725 and sha(model.read_bytes())==WEIGHT,
                    "model_changed")
        return stats["comfyui_version"]

    def upload(self, data, name):
        res=self.request("/upload/image",files={"image":(name,data,"audio/wav" if name.endswith(".wav") else "image/png")})
        require(res.get("name")==name and not res.get("subfolder") and res.get("type")=="input","input_collision")
        self.download(name,"input",sha(data))

    def download(self, name, kind, expected=None):
        require(re.fullmatch(r"nd-[a-f0-9-]+[_0-9]*[.](?:png|wav|mp4|flac)", name), "unexpected_name")
        data=self.request("/view",params={"filename":name,"type":kind},raw=True)
        require(not expected or sha(data)==expected, "input_changed")
        return data

    def locate(self, job):
        pid=job["prompt_id"]
        history=self.request("/history/"+pid).get(pid)
        if not history:
            queue=self.request("/queue")
            matches=[(state,x) for state,key in (("running","queue_running"),("queued","queue_pending"))
                     for x in queue[key] if x[1]==pid]
            if not matches:
                # The item can finish between the two reads. Reconcile by ID only, never POST again.
                history=self.request("/history/"+pid).get(pid)
                if not history:
                    return "unconfirmed", None
            else:
                require(len(matches)==1,"ambiguous_owner")
                state,item=matches[0]
        if history:
            item=history["prompt"]
            state="finished" if history["status"]["completed"] and history["status"]["status_str"]=="success" else "failed"
            if any(x[0]=="execution_interrupted" for x in history["status"]["messages"]):
                state="interrupted"
        # Expanded graphs are authorized by their exact submitted payload. No fresh
        # untrusted graph is accepted here, even if the history contains a valid class.
        if job.get("name")=="session":
            received={k:{name:v for name,v in n.items() if name!="is_changed"} for k,n in item[2].items()}
        else:
            received = item[2] if "batch" in job.get("output",{}) else executable(item[2])
        require(item[1]==pid,"prompt_id_mismatch")
        require(item[3].get("client_id")==job["marker"],"ambiguous_owner")
        require(digest(received)==job["payload"],"prompt_payload_mismatch")
        return state,history


class Assignment:
    def __init__(self, directory, client):
        self.directory=Path(directory)
        self.client=client
        self.policy=self.directory/(client+".json")
        grant=read(self.policy)
        self.instance=grant["instance"]
        self.server=Managed(self.directory,self.instance)
        journal=self.directory/"jobs.sqlite"
        require(journal.is_file(), "journal_missing")
        self.db=sqlite3.connect(journal.resolve().as_uri()+"?mode=rw",uri=True,timeout=25,isolation_level=None)
        self.blobs=self.directory/"verified"
        self.blobs.mkdir(exist_ok=True)

    def grants(self):
        config=read(self.policy)
        require(config["instance"]==self.instance and config["client"]==self.client
                and config["expires"]>time.time(),"revoked")
        return config

    def record(self, ticket):
        r=self.db.execute("SELECT record FROM jobs WHERE ticket=?",(ticket,)).fetchone()
        require(r is not None, "journal_missing")
        row=json.loads(r[0])
        require(row["client"]==self.client and row["instance"]==self.instance and row["ticket"]==ticket,"wrong_owner")
        return row

    def write(self, row, event):
        row["events"].append([int(time.time()),event])
        require(self.db.execute("UPDATE jobs SET record=? WHERE ticket=?", (canonical(row),row["ticket"])).rowcount==1, "journal_missing")

    def reserve(self,row,event):
        # The durable reservation precedes a non-idempotent side effect, including on EOF.
        self.write(row,event)
        self.db.commit()
        self.db.execute("BEGIN IMMEDIATE")
        return self.record(row["ticket"])

    def cache(self, key):
        require(re.fullmatch("[a-f0-9]{64}",key),"invalid_digest")
        p=self.blobs/key
        require(p.is_file() and p.stat().st_size<=MAX_FILE,"cache_lost")
        data=p.read_bytes()
        require(sha(data)==key,"cache_changed")
        return data

    def save(self, data, side):
        info=png(data,side)
        return self.persist(data,info)

    def persist(self,data,info):
        p=self.blobs/info["sha256"]
        tmp=p.with_suffix(".tmp")
        with tmp.open("wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(p)
        self.cache(info["sha256"])
        return info

    def call(self, op, args):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            result=self.perform(op,args)
            self.db.commit()
            return result
        except Exception:
            self.db.rollback()
            raise

    def authorize(self, op, args):
        policy=self.grants()
        ticket=args["ticket"]
        grant=policy["tickets"].get(ticket)
        require(grant is not None and grant["graph"] in ("solid","reference","variants"),"not_granted")
        mode=grant["rights"].get(op,"deny")
        require(mode in ("ask","allow"),"not_granted")
        if mode=="ask":
            key=digest([self.client,self.instance,op,args,grant])
            approval=policy.get("confirm",{}).get(key,0)
            require(time.time()<approval<=time.time()+120,"approval_required")
        return grant

    template=staticmethod(load)

    def perform(self, op, a):
        grant=self.authorize(op,a)
        ticket=a["ticket"]
        row=self.record(ticket)
        # The owner grant is authoritative. The journal retains all reservations.
        if grant["graph"]=="user":
            row["budget"]=grant["budget"]
        if op=="status":
            return self.status(row)
        if op=="result":
            self.result_args=a
            return self.result(row,a["stage"],a["index"])
        if op=="cancel":
            return self.cancel(row,a["stage"])
        if op=="free":
            return self.free(row)
        if grant["graph"]=="user":
            return self.user_request(row,op,a,grant)
        require("iteration" not in a,"unexpected_iteration")
        directory=getattr(self,"templates",self.directory/"approved")
        name=grant["graph"]
        require(name==row["graph"] and grant["contract"]==row["contract"],"contract_changed")
        doc,graph=self.template(directory,name)
        require(digest(doc)==grant["contract"],"contract_changed")
        final=None
        if name=="variants":
            final=load(directory,"enlarge")
            require(digest(final[0])==grant["final"],"contract_changed")
        if op=="check":
            version=self.server.check(doc,graph)
            if final:
                self.server.check(*final)
            return dict(contract=doc,comfy=version,next=final[0] if final else None,budget=grant["budget"],
                        selection="delegated" if grant.get("delegate") is True else "owner")
        require(not row.get("halted"),"stopped")
        if op=="input":
            require(name in ("reference","variants","media"), "unexpected_input")
            data=(self.directory/("tone.wav" if name=="media" else "reference.png")).read_bytes()
            require(sha(data)==grant["input_sha256"],"input_changed")
            if name!="media":
                png(data,512)
            if "input" not in row:
                row["input"]=dict(name="nd-"+uuid4().hex+(".wav" if name=="media" else ".png"),sha256=sha(data))
                row=self.reserve(row,"input_reserved")
                require(self.authorize(op,a)==grant,"grant_changed")
                self.server.upload(data,row["input"]["name"])
                self.write(row,"input_verified")
            self.server.download(row["input"]["name"],"input",sha(data))
            return dict(input_sha256=sha(data))
        if op=="run":
            require(a["graph_sha256"]==doc["graph_sha256"],"graph_changed")
            params=a["parameters"]
            ref=row.get("input")
            if ref:
                require(ref["sha256"]==grant["input_sha256"],"input_changed")
            return self.submit(row,"first",doc,graph,params,ref,grant,a)
        require(op=="choose" and final and "first" in row, "no_previews")
        first=row["first"]
        require(first["graph_sha256"]==doc["graph_sha256"] and first.get("set_id")==a["set_id"],"stale_preview_set")
        manifest=first["files"]
        selected=verify_set(manifest,a["index"],first["manifest"],self.cache)
        choice=dict(index=a["index"],set_id=a["set_id"])
        if grant.get("delegate") is not True:
            require(grant.get("selection")==choice,"owner_choice_required")
        return self.submit(row,"final",*final,{},None,grant,a,selected)

    def submit(self,row,stage,doc,graph,params,ref,grant,args,chosen=None):
        if stage in row:
            require(row[stage]["request"]==digest(args),"already_reserved")
            return self.status(row)
        count = args.get("iteration",2 if stage=="final" else 1)
        require(within(row["budget"],count) and within(grant["budget"],count),"budget_exhausted")
        if "policy" not in grant:
            self.server.check(doc,graph)
        if chosen:
            ref=dict(name="nd-"+uuid4().hex+".png",sha256=sha(chosen))
        prefix="nd-"+uuid4().hex
        if doc["name"]=="user":
            from nd_user_graph import bind as binder
        else:
            binder=bind
        payload=binder(doc,graph,{} if "policy" in grant else params,prefix,ref["name"] if ref else None)
        if doc.get("source")=="nd-moss":
            from nd_ndui import apply_profile
            apply_profile(payload,self.server.replacements,params)
        # Match ComfyUI's declared types before reserving the job, never relax
        # the digest comparison against a queue or history response.
        from nd_loader_values import typed_value
        for node in payload.values():
            fields=getattr(self.server,"objects",{}).get(node["class_type"],{}).get("input",{})
            for name,value in node["inputs"].items():
                spec=fields.get("required",{}).get(name) or fields.get("optional",{}).get(name)
                node["inputs"][name]=typed_value(value,spec)
        job=dict(prompt_id=str(uuid4()),marker=uuid4().hex,request=digest(args),graph_sha256=doc["graph_sha256"],
                 version=doc["version"],name=doc["name"],payload=digest(payload),prefix=prefix,output=doc["output"],
                 params={k:v for k,v in params.items() if k not in ("positive","negative")},reference=ref["sha256"] if ref else None)
        if chosen and "index" in args:
            job.update(index=args["index"],set_id=args["set_id"])
        if job["name"]=="user":
            job.update(iteration=count,previous_sha256=args.get("previous_sha256"))
            job["params"]={k:payload[c["node"]]["inputs"][c["input"]] for k,c in doc["controls"].items()
                           if k not in ("positive","negative")}
            if "policy" in grant:
                job["params"]={k:v for k,v in self.plan["changes"].items() if doc["controls"][k]["group"]!="prompt"}
            if "reference_seconds" in grant:
                job["reference_seconds"]=grant["reference_seconds"]
            row.pop("release",None)
        if grant.get("daily") is not None:
            from nd_access import usage
            require(usage(row)<grant["daily"],"daily_limit")
        row[stage]=job
        row=self.reserve(row,stage+"_reserved")
        require(self.authorize("choose" if "set_id" in args else "run",args)==grant,"grant_changed")
        require(not row.get("halted"),"stopped")
        if chosen:
            self.server.upload(chosen,ref["name"])
        if ref:
            if isinstance(ref["name"],dict):
                self.verify_inputs(row)
            else:
                self.server.download(ref["name"],"input",ref["sha256"])
        require(self.authorize("choose" if "set_id" in args else "run",args)==grant,"grant_changed")
        response=self.server.request("/prompt",json=dict(prompt=payload,client_id=job["marker"],prompt_id=job["prompt_id"]))
        require(response.get("prompt_id")==job["prompt_id"],"not_confirmed")
        self.write(row,stage+"_accepted")
        return self.status(row)

    def status(self,row):
        report=dict(ticket=row["ticket"],events=row["events"],halted=bool(row.get("halted")))
        if row["graph"]=="user":
            report["used"] = sum(1 for _ in stages(row))
            report["remaining"] = None if row["budget"] is None else row["budget"]-report["used"]
        for stage in stages(row):
            if stage not in row:
                continue
            job=row[stage]
            state,hist=self.server.locate(job) if not job.get("files") else ("verified",None)
            view={k:v for k,v in job.items() if k not in ("marker","prefix","request","manifest")}
            if state=="unconfirmed" and row.get("cancel_dispatched") and row.get("cancel_id")==job["prompt_id"]:
                state="cancel_dispatched"
            view["state"]=state
            if hist:
                view["server_events"]=[event[0] for event in hist["status"]["messages"]]
            report[stage]=view
        return report

    def result(self,row,stage,index):
        require(stage in row,"unknown_stage")
        job=row[stage]
        outputs=job["output"]
        require(index>=1,"invalid_index")
        if not job.get("files"):
            state,hist=self.server.locate(job)
            require(state=="finished","not_finished")
            items=[]
            for i,node in enumerate(outputs["nodes"]):
                if job["name"]=="user":
                    if "batch" in outputs:
                        items.extend(self.nd_files(job,node,hist["outputs"][node]))
                    else:
                        items.extend(self.user_files(job,node,hist["outputs"][node],outputs["types"][i]))
                    continue
                if job["name"]=="media":
                    items.append(self.media(job,node,hist["outputs"][node]))
                    continue
                images=hist["outputs"][node]["images"]
                require(len(images)==1,"wrong_count")
                img=images[0]
                require(img["type"]=="output" and not img["subfolder"]
                        and img["filename"].startswith(job["prefix"]+"-"+node+"_"),"unexpected_output")
                data=self.server.download(img["filename"],"output")
                entry=self.save(data,outputs["width"])
                if job["name"]=="variants":
                    entry["seed"]=job["params"]["seed"]+i
                items.append(entry)
            job["files"]=items
            if job["name"]=="user":
                from nd_graph_media import timing
                job.update(timing(items,job.get("reference_seconds")))
            if job["name"]=="variants":
                job["manifest"]=digest(items)
                job["set_id"]=digest([row["ticket"],job["prompt_id"],job["graph_sha256"],items])
            self.write(row,stage+"_verified")
        require(index<=len(job["files"]),"invalid_index")
        info=job["files"][index-1]
        if "file_id" in info:
            return dict(self.asset_result(info,stage,index),
                        **{k:job[k] for k in ("warnings","durations") if k in job})
        return dict(stage=stage,index=index,file=info,set_id=job.get("set_id"),
                    **{k:job[k] for k in ("warnings","durations") if k in job},
                    image=self.cache(info["sha256"]))

    def cancel(self,row,stage):
        require(stage in row,"unknown_stage")
        job=row[stage]
        if row.get("halted"):
            return dict(halted=True,dispatched=row.get("cancel_dispatched",False))
        row["halted"]=True
        row=self.reserve(row,"stop_followups")
        try:
            self.authorize("cancel",dict(ticket=row["ticket"],stage=stage))
            state,_=self.server.locate(job)
            if state in ("queued","running"):
                checked_system(self.server, cancelling=True)
                receipt=self.server.request("/api/jobs/"+job["prompt_id"]+"/cancel",json={})
                row["cancel_id"]=job["prompt_id"]
                row["cancel_dispatched"]=isinstance(receipt, dict) and receipt.get("cancelled") is True
                self.write(row,"addressed_cancel" if row["cancel_dispatched"] else "observe_only")
        except (Refused,requests.RequestException,psutil.Error,ValueError,OSError,KeyError):
            self.write(row,"observe_only")
        return dict(halted=True,dispatched=row.get("cancel_dispatched",False))

    def free(self,row):
        if "release" in row:
            return row["release"]
        require(not row.get("halted") and "first" in row,"not_finished")
        for stage in stages(row):
            if stage not in row:
                continue
            job=row[stage]
            require(job.get("files") and (job["name"]!="variants" or "final" in row),"not_finished")
            for item in job["files"]:
                if "file_id" in item:
                    self.verify_asset(item)
                    continue
                data=self.cache(item["sha256"])
                if job["name"] not in ("user","media"):
                    png(data,item["width"])
        before=vram()
        require(before is not None,"measurement_unavailable")
        row["release"]=dict(state="unconfirmed",before_mib=before)
        row=self.reserve(row,"release_reserved")
        self.authorize("free",dict(ticket=row["ticket"]))
        q=self.server.request("/queue")
        if q["queue_running"] or q["queue_pending"]:
            del row["release"]
            self.write(row,"release_skipped_busy")
            return dict(state="busy")
        self.server.request("/free",json=dict(unload_models=True,free_memory=True),raw=True)
        time.sleep(1.5)
        row["release"].update(state="requested",after_mib=vram())
        self.write(row,"release_requested")
        return row["release"]
