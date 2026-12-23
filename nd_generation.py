# SPDX-License-Identifier: GPL-3.0-or-later
"""Owner registration and live authorization for reviewed ComfyUI workflows."""
from base64 import b64encode
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from uuid import uuid4

import shutil
import psutil

import nd_generation_contract as gc
import nd_transfer as transfer
import nd_access as access
import nd_free_graph as free_graph
import nd_user_graph as user
from nd_graphs import Refused, canonical, digest, executable, issue, load, require, sha
from nd_graph_run import Assignment, Managed, png
from nd_operations import build_id
from nd_resolution import signature

TEMPLATES = Path(__file__).resolve().parent/"examples/automation"
NAMES = ("solid","reference","variants","media")
MODES = ("confirm","generate","delegate")


def tone():
    import io
    import math
    import struct
    import wave
    stream = io.BytesIO()
    with wave.open(stream,"wb") as out:
        out.setparams((1,2,48000,48000,"NONE",""))
        out.writeframes(b"".join(struct.pack("<h",int(1900*math.sin(2*math.pi*i*440/48000))) for i in range(48000)))
    return stream.getvalue()


def template(folder,name):
    if name!="media":
        return load(folder,name)
    graph = executable(json.loads((folder/"media.json").read_text(encoding="utf8")))
    require(digest(graph)=="51bb11590c63bf2e9377acb78f847bf29e7d7166c591da19332456cf4909df4e","graph_changed")
    return dict(name=name,version=1,purpose="One second test clip with a synthetic tone",mode="single",
                controls=dict(seed=dict(nodes=["2"],input="seed",minimum=0,maximum=2147483644,type="integer")),
                reference=dict(type="WAV",source="owner_tone"),graph_sha256=digest(graph),comfy="0.48.0",
                output=dict(nodes=["5","6"],types=["video/mp4","audio/flac"],frames=12,width=192,height=128),
                components=sorted({n["class_type"] for n in graph.values()}),model_sha256=None),graph


class LiveServer(Managed):
    def __init__(self,snap,guard):
        super().__init__(snap.root,snap.target.instance_id)
        self.root,self.snap,self.guard = snap.root,snap,guard

    def verify(self):
        self.guard()
        s = self.snap
        require(s.state=="ready" and s.process_id and s.root and s.local.pid and s.local.port,"not_managed")
        require(build_id(s.root)==s.target.build_id,"build_changed")
        proc = psutil.Process(s.local.pid)
        require(proc.ppid()==os.getpid() and Path(proc.exe()).resolve()==(s.root/"python_embeded/python.exe").resolve()
                and Path(proc.cwd()).resolve()==s.root.resolve(),"not_managed")
        listeners = [x.laddr.ip for x in proc.net_connections(kind="tcp")
                     if x.status=="LISTEN" and x.laddr.port==s.local.port]
        require(listeners==["127.0.0.1"],"not_managed")
        return "http://127.0.0.1:"+str(s.local.port)


class LiveAssignment(Assignment):
    template = staticmethod(template)
    templates = TEMPLATES

    def __init__(self,directory,client,snap,guard):
        self.client,self.instance = client,snap.target.build_id
        self.directory = directory
        self.blobs = directory/"verified"
        self.blobs.mkdir(exist_ok=True)
        self.server = LiveServer(snap,guard)
        self.guard = guard
        journal = directory/"jobs.sqlite"
        require(journal.is_file(),"journal_missing")
        self.db = sqlite3.connect(journal.resolve().as_uri()+"?mode=rw",uri=True,timeout=2,isolation_level=None)

    def authorize(self,op,args):
        return self.guard()

    def vault(self):
        return transfer.Vault(self.directory,self.limits,self.guard)

    def verify_asset(self,item):
        with self.vault() as vault:
            r=vault.row(item["file_id"])
            require(transfer.stream_hash(vault.verified(r),self.guard)[0]==item["sha256"],"file_changed")

    def verify_inputs(self,row):
        self.server.verify()
        for entry in row["inputs"].values():
            path=self.server.root/"ComfyUI"/"input"/transfer.safe_name(entry["name"])
            require(transfer.stream_hash(path,self.guard)[0]==entry["sha256"],"input_changed")

    def input_files(self,row,a,grant,doc,graph):
        refs={r["node"]:r for r in doc.get("references",[doc["reference"]]) if r}
        require(refs,"unexpected_input")
        roles=row.setdefault("inputs",{})
        with self.vault() as vault:
            if "transfer" in a:
                role=a["role"]
                require(grant.get("client_files") and role in refs,"input_not_granted")
                if a["transfer"]=="reuse":
                    require(self.can_reuse,"result_permission_required")
                    r=vault.row(a["file_id"])
                    require(r["role"]=="output","unknown_file")
                    result=dict(file=vault.info(r))
                else:
                    result=vault.incoming(a,"input:"+role,refs[role]["type"].lower())
                    if a["transfer"]!="finish":
                        return result
                ids={role:result["file"]["file_id"]}
            else:
                ids=grant.get("fixed_files")
                require(ids,"input_required")
            self.server.verify()
            for role,key in ids.items():
                require(role not in roles or roles[role]["file_id"]==key,"input_already_bound")
                roles[role]=vault.install(vault.row(key),self.server.root,refs[role],graph)
            if set(roles)==set(refs):
                names={k:v["name"] for k,v in roles.items()}
                row["input"]=dict(name=names,sha256=digest(names))
            self.write(row,"input_verified")
            return dict(state="ready",inputs=roles,missing_roles=sorted(set(refs)-set(roles)))

    def asset_result(self,info,stage,index):
        a=self.result_args
        with self.vault() as vault:
            r=vault.row(info["file_id"])
            require(r["role"]=="output","unknown_file")
            p=vault.verified(r)
            result=dict(stage=stage,index=index,file=info,set_id=None)
            if "offset" in a:
                return dict(result,**vault.read(r["id"],a["offset"]))
            if r["size"]>6*transfer.MIB or info["mime"] not in ("image/png","audio/flac","video/mp4"):
                return dict(result,chunked=True,chunk_bytes=gc.CHUNK,next_offset=0)
            content=p.read_bytes()
            require(sha(content)==r["hash"],"file_changed")
            return dict(result,image=content)

    def perform(self,op,a):
        grant=self.authorize(op,a)
        if grant["graph"]=="session":
            return free_graph.perform(self,self.record(a["ticket"]),op,a,grant)
        return super().perform(op,a)

    def user_request(self,row,op,a,grant):
        require(row["graph"]=="user" and row["contract"]==grant["contract"],"contract_changed")
        root = self.server.root
        doc,graph = user.analyze(root,grant["workflow"],grant["alternatives"])
        if "allowed" in grant:
            from nd_ndui import restrict
            doc=restrict(doc,grant["allowed"])
        require(digest(doc)==grant["contract"],"contract_changed")
        if doc.get("source")=="nd-moss":
            self.server.expected_schema=grant["schema"]
            self.server.expected_fields=grant.get("schema_fields")
        policy=grant.get("policy")
        if policy is not None:
            doc=access.project(doc,graph,policy)
        if self.server.snap.state=="ready" and (doc.get("source")=="nd-moss" or any("enum" in c and c["input"] in user.MODELS for c in doc["controls"].values())):
            launched=self.server.snap.local.yaml_signature
            require(launched and launched==signature(root/"ComfyUI"),"model_paths_changed_restart_required")
        if op=="check":
            version=self.server.check(doc,graph)
            usage=self.status(row)
            preview=None
            if "parameters" in a:
                require(policy is not None,"review_access_required")
                _,candidate,preview=access.prepare(root,doc,graph,policy,a["parameters"])
                access.validate_live(self.server,doc,candidate)
            if policy is not None:
                access.live_fields(doc,self.server)
                if doc["source"]=="nd-moss":
                    # Output sizes are private unless both dimensions have been shared.
                    if not {"width","height"}<=doc["controls"].keys():
                        doc["output"]={k:v for k,v in doc["output"].items() if k not in ("width","height")}
                        if preview:
                            for k in ("width","height","output_tensor_bytes"):
                                preview.pop(k,None)
            limits=transfer.policy(self.limits)
            from nd_graph_run import vram
            resources=dict(ram_available_bytes=psutil.virtual_memory().available,vram_available_mib=vram(),
                           disk_free_bytes=shutil.disk_usage(self.directory).free)
            return dict(resources=resources,preview=preview,daily=grant.get("daily"),used_today=access.usage(row),contract=dict(doc,max_file_bytes=limits[0]),comfy=version,budget=row["budget"],mode=grant["mode"],
                        transfers=dict(client_files=grant.get("client_files",False),links=grant.get("links",False),
                                       file_bytes=limits[0],ticket_bytes=limits[1],cache_bytes=limits[2],
                                       input_chunk=transfer.UPLOAD,output_chunk=gc.CHUNK),
                        used=usage["used"],remaining=usage["remaining"])
        require(not row.get("halted"),"stopped")
        if op=="input":
            if "transfer" in a or grant.get("fixed_files") or grant.get("client_files"):
                return self.input_files(row,a,grant,doc,graph)
            require(doc["reference"],"unexpected_input")
            suffix = ".wav" if doc["reference"]["type"]=="WAV" else ".png"
            data = (self.directory/("tone.wav" if suffix==".wav" else "reference.png")).read_bytes()
            require(sha(data)==grant["input_sha256"],"input_changed")
            if "input" not in row:
                row["input"]=dict(name="nd-"+uuid4().hex+suffix,sha256=sha(data))
                row=self.reserve(row,"input_reserved")
                require(self.guard()==grant,"grant_changed")
                self.server.upload(data,row["input"]["name"])
                self.write(row,"input_verified")
            self.server.download(row["input"]["name"],"input",sha(data))
            return dict(input_sha256=sha(data))
        require(op=="run" and "iteration" in a,"iteration_required")
        require(a["graph_sha256"]==doc["graph_sha256"],"graph_changed")
        step=a["iteration"]
        require(gc.within(row["budget"],step),"budget_exhausted")
        stage="first" if step==1 else "round"+str(step)
        if stage not in row:
            require(gc.within(grant.get("daily"),access.usage(row)+1),"daily_limit")
        elif grant.get("policy") is not None:
            require(row[stage]["request"]==digest(a),"already_reserved")
            return self.status(row)
        if policy is not None:
            self.server.check(doc,graph)
            doc,graph,self.plan=access.prepare(root,doc,graph,policy,a["parameters"])
            access.validate_live(self.server,doc,graph)
        ref=row.get("input")
        selected=None
        if step>1:
            prior=row.get("first" if step==2 else "round"+str(step-1),{})
            match=next((f for f in prior.get("files",[]) if f["sha256"]==a["previous_sha256"]),None)
            require(match,"previous_result_required")
            if "file_id" in match:
                self.verify_asset(match)
                if a.get("reuse_image"):
                    require(doc["reference"] and doc["reference"]["type"]=="PNG" and not doc.get("references")
                            and match["mime"]=="image/png","invalid_reference")
                    with self.vault() as vault:
                        r=doc["reference"]
                        bound=vault.install(vault.row(match["file_id"]),self.server.root,r,graph)
                        ref=dict(name={r["node"]:bound["name"]},sha256=bound["sha256"])
                        row["inputs"]={r["node"]:bound}
                        row["input"]=ref
                data=None
            else:
                data=self.cache(match["sha256"])
            if a.get("reuse_image") and data is not None:
                require(doc["reference"] and doc["reference"]["type"]=="PNG" and match["mime"]=="image/png",
                        "invalid_reference")
                user.validate_sizes(graph,user.png_info(data))
                selected=data
        if doc["reference"] and not selected:
            require(ref and (isinstance(ref["name"],dict) or ref["sha256"]==grant.get("input_sha256")),"input_required")
        return self.submit(row,stage,doc,graph,a["parameters"],ref,grant,a,selected)

    def nd_files(self,job,node,outputs):
        # The selector reports temporary previews, not its saved originals. Use only
        # our unique prefix, exact count and metadata-bound originals in output/.
        from PIL import Image
        previews=outputs.get("nd_batch",[])
        spec=job["output"]
        require(len(previews)==spec["batch"] and outputs.get("nd_mode")==[False],"wrong_count")
        for i,preview in enumerate(previews,1):
            require(preview["type"]=="temp" and not preview["subfolder"] and
                    [preview["width"],preview["height"]]==[spec["width"],spec["height"]],"unexpected_output")
            name=job["prefix"]+"-"+node+f"_{i:05}_.png"
            def inspect(p):
                info=transfer.inspect_file(p,"png")
                require((info["width"],info["height"])==(spec["width"],spec["height"]),"invalid_dimensions")
                with Image.open(p,formats=["PNG"]) as im:
                    saved=json.loads(im.info.get("prompt","{}"))
                    for entry in saved.values():
                        entry.pop("is_changed",None)
                    require(digest(saved)==job["payload"],"missing_or_changed_metadata")
                return info
            self.server.verify()
            with self.vault() as vault:
                path=self.server.root/"ComfyUI"/"output"/name
                yield vault.capture(path,"output",digest([job["prompt_id"],node,name,job["payload"]]),
                                    dict(node=node,iteration=job.get("iteration",1),kind="original"),inspect)

    def user_files(self,job,node,outputs,ext):
        items=[f for v in outputs.values() if isinstance(v,list) for f in v if isinstance(f,dict) and "filename" in f]
        require(len(items)==1 or (ext=="exr" and 1<=len(items)<=120),"wrong_count")
        self.server.verify()
        with self.vault() as vault:
            for item in items:
                name=transfer.safe_name(item["filename"])
                require(item["type"]=="output" and not item["subfolder"] and name.startswith(job["prefix"]+"-"+node+"_")
                        and name.endswith("."+ext),"unexpected_output")
                src=self.server.root/"ComfyUI"/"output"/name
                info=vault.capture(src,"output",digest([job["prompt_id"],node,name]),
                                   dict(node=node,iteration=job.get("iteration",1),kind="original"),
                                   lambda p:transfer.inspect_file(p,ext))
                if ext=="mp4":
                    try:
                        info["preview_id"]=transfer.contact_sheet(vault,info)
                    except (Refused,OSError,ValueError,RuntimeError,ImportError):
                        info["preview_unavailable"]=True
                yield info

    def media(self,job,node,outputs):
        from nd_graph_media import playback
        video = node=="5"
        ext = "mp4" if video else "flac"
        items = [f for v in outputs.values() if isinstance(v,list) for f in v if isinstance(f,dict) and "filename" in f]
        require(len(items)==1,"wrong_count")
        item = items[0]
        name = item["filename"]
        require(item["type"]=="output" and not item["subfolder"] and name.startswith(job["prefix"]+"-"+node+"_")
                and name.endswith("."+ext),"unexpected_output")
        data = self.server.download(name,"output")
        props = playback(data,audio_rate=48000,seconds=1,**(dict(video_size=(192,128),frames=12) if video else {}))
        return self.persist(data,dict(sha256=sha(data),bytes=len(data),mime="video/mp4" if video else "audio/flac",**props))


class Registry:
    def __init__(self,hub,folder):
        self.hub,self.folder = hub,folder
        self.prepared={}
        hub.db.execute("""CREATE TABLE IF NOT EXISTS graph_intents(
            client TEXT,build TEXT,intent TEXT,ticket TEXT,signature TEXT,PRIMARY KEY(client,build,intent))""")
        hub.db.execute("CREATE TABLE IF NOT EXISTS field_profiles(build TEXT, title TEXT, data TEXT, PRIMARY KEY(build,title))")
        hub.db.execute("CREATE TABLE IF NOT EXISTS transfer_limits(id INTEGER PRIMARY KEY, limits TEXT)")
        row=hub.db.execute("SELECT limits FROM transfer_limits WHERE id=1").fetchone()
        self.limits=tuple(json.loads(row[0])) if row else transfer.DEFAULT
        hub.db.executescript("""
            CREATE TABLE IF NOT EXISTS generation_rights(client TEXT PRIMARY KEY, modes TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS generation_tickets(ticket TEXT PRIMARY KEY, client TEXT NOT NULL,
              build TEXT NOT NULL, expires REAL NOT NULL, grant_json TEXT NOT NULL, previews TEXT);
            CREATE TRIGGER IF NOT EXISTS reset_generation AFTER UPDATE OF modes ON clients
                BEGIN DELETE FROM generation_rights WHERE client=OLD.id; END;
            CREATE TRIGGER IF NOT EXISTS rotate_generation AFTER UPDATE OF digest ON clients
                BEGIN DELETE FROM generation_tickets WHERE client=OLD.id; END;
            CREATE TRIGGER IF NOT EXISTS delete_generation AFTER DELETE ON clients
                BEGIN DELETE FROM generation_rights WHERE client=OLD.id;
                      DELETE FROM generation_tickets WHERE client=OLD.id; END;
        """)
        with hub.db:
            hub.db.execute("DELETE FROM generation_tickets WHERE expires<=?",(time.time(),))
        if folder.is_dir():
            active = {r[0] for r in hub.db.execute("SELECT ticket FROM generation_tickets")}
            for p in folder.iterdir():
                if p.name not in active and re.fullmatch("[0-9a-f]{32}",p.name):
                    self.clean(p)

    def profiles(self):
        with self.hub.lock:
            return {r[0]:json.loads(r[1]) for r in self.hub.db.execute(
                "SELECT title,data FROM field_profiles WHERE build=? ORDER BY title",(self.hub._target().build_id,))}

    def profile(self,title,policy=None):
        require(isinstance(title,str) and 0<len(title.strip())<=60 and title.isprintable(),"invalid_profile")
        with self.hub.lock,self.hub.db:
            build=self.hub._target().build_id
            if policy is None:
                self.hub.db.execute("DELETE FROM field_profiles WHERE build=? AND title=?",(build,title))
            else:
                self.hub.db.execute("INSERT OR REPLACE INTO field_profiles VALUES(?,?,?)",(build,title,canonical(policy)))

    def revise(self,client,ticket,policy,expected,approved_schema=None):
        h=self.hub
        with h.lock:
            original=self.grant(client,ticket)
            snap=h.snapshot
        require("policy" in original,"not_granted")
        doc,graph=user.analyze(snap.root,original["workflow"],original["alternatives"])
        require(expected==digest(doc)==original["contract"],"contract_changed")
        proposed=access.seal(snap.root,doc,graph,policy)
        g=dict(original,policy=proposed,revision=original.get("revision",0)+1)
        if "schema" in original:
            server=LiveServer(snap,lambda:None)
            try:
                server.check(doc,graph)
                if server.schema!=original["schema"]:
                    from nd_ndui import changed_field
                    if server.schema!=approved_schema:
                        exc=Refused("schema_changed_"+changed_field(original["schema_fields"],server.schema_fields))
                        exc.proposed=server.schema
                        raise exc
                    g.update(schema=server.schema,schema_fields=server.schema_fields)
            finally:
                server.http.close()
        with h.lock,h.db:
            require(snap.target==h.snapshot.target and original==self.grant(client,ticket),"grant_changed")
            h.db.execute("UPDATE generation_tickets SET grant_json=? WHERE ticket=?",(canonical(g),ticket))
            h._audit(client,ticket,"owner.fields",canonical(dict(fields=proposed["keys"])),"approved")

    def manage(self,client,ticket,*,paused=None,hours=0,daily=0):
        h=self.hub
        with h.lock,h.db:
            g=self.grant(client,ticket)
            require(g["graph"]=="user","not_granted")
            if paused is not None:
                g["paused"]=bool(paused)
            if hours!=0:
                require(hours is None or type(hours)==int and 1<=hours<=gc.MAX_HOURS,"invalid_duration")
                expiry=time.time()+hours*3600 if hours is not None else float("inf")
                h.db.execute("UPDATE generation_tickets SET expires=? WHERE ticket=?",(expiry,ticket))
            if daily!=0:
                require(daily is None or type(daily)==int and 1<=daily<=gc.MAX_ITERATION,"invalid_budget")
                g["daily"]=daily
            g["revision"]=g.get("revision",0)+1
            h.db.execute("UPDATE generation_tickets SET grant_json=? WHERE ticket=?",(canonical(g),ticket))
            h._audit(client,ticket,"owner.access",canonical(dict(paused=paused,hours=hours,daily=daily)),"approved")

    def set_limits(self,values):
        transfer.policy(values)
        with self.hub.lock,self.hub.db:
            self.hub.db.execute("INSERT OR REPLACE INTO transfer_limits VALUES(1,?)",(json.dumps(values),))
            self.limits=tuple(values)

    def clean(self,p):
        # Only launcher-created files. Unknown contents and redirected folders are left alone.
        try:
            if p.resolve()!=self.folder.resolve()/p.name:
                return
            transfer.purge(p)
            cache = p/"verified"
            if cache.is_dir() and cache.resolve()==p.resolve()/"verified":
                for f in cache.iterdir():
                    if re.fullmatch("[0-9a-f]{64}",f.name):
                        f.unlink()
                cache.rmdir()
            for name in ("reference.png","tone.wav","jobs.sqlite","jobs.sqlite-journal"):
                (p/name).unlink(missing_ok=True)
            p.rmdir()
        except OSError:
            pass

    def rights(self,client):
        r = self.hub.db.execute("SELECT modes FROM generation_rights WHERE client=?",(client,)).fetchone()
        return json.loads(r[0]) if r else {}

    @staticmethod
    def extract(modes):
        return {k:modes.pop(k) for k in gc.RIGHTS.values()}

    def save(self,client,rights):
        self.hub.db.execute("INSERT INTO generation_rights VALUES(?,?)",(client,canonical(rights)))

    def register(self,client,name,mode,reference=None,*,workflow=None,budget=1,alternatives=None,expected=None,allowed=None,hours=24,client_files=False,fixed_files=None,links=False,local_links=False,policy=None,daily=None):
        if name=="user":
            require(hours is None or (type(hours)==int and 1<=hours<=gc.MAX_HOURS),"invalid_duration")
            require(mode in MODES and (budget is None or (type(budget)==int and 1<=budget<=gc.MAX_ITERATION)),"invalid_budget")
            require(daily is None or type(daily)==int and 1<=daily<=gc.MAX_ITERATION,"invalid_budget")
            root=self.hub.snapshot.root
            require(root,"build_unavailable")
            doc,graph=user.analyze(root,workflow,alternatives)
            require(not expected or digest(doc)==expected,"contract_changed")
            if allowed is not None:
                from nd_ndui import restrict
                doc=restrict(doc,allowed)
            grant=dict(graph=name,mode=mode,workflow=workflow,alternatives=alternatives or {},
                       contract=digest(doc),budget=budget,delegate=mode=="delegate")
            if doc.get("source")=="nd-moss":
                import requests
                snap=self.hub.snapshot
                server=LiveServer(snap,lambda:None)
                try:
                    require(snap.state=="ready","managed_server_required")
                    require(snap.local.yaml_signature==signature(root/"ComfyUI"),"model_paths_changed_restart_required")
                    server.check(doc,graph)
                    require(self.hub.snapshot.target==snap.target and self.hub.snapshot.process_id==snap.process_id,
                            "runtime_changed")
                    grant["schema"]=server.schema
                    grant["schema_fields"]=server.schema_fields
                    grant["allowed"]=sorted(doc["controls"])
                except (requests.RequestException,psutil.Error,OSError,KeyError,ValueError,TypeError,IndexError):
                    raise Refused("preflight_failed") from None
                finally:
                    server.http.close()
            if policy is not None:
                require(allowed is None,"invalid_parameters")
                grant.pop("allowed",None)
                grant["policy"]=access.seal(root,doc,graph,policy)
                grant["baseline"]=access.baseline(doc,graph)
            if daily is not None:
                grant["daily"]=daily
            if links:
                grant.update(links=True,local_links=bool(local_links))
            if client_files or fixed_files:
                require(doc["reference"] and reference is None and not (client_files and fixed_files),"unexpected_input")
                refs=doc.get("references",[doc["reference"]])
                if fixed_files:
                    require(set(fixed_files)=={r["node"] for r in refs},"input_required")
                else:
                    grant["client_files"]=True
            elif doc["reference"]:
                require(not doc.get("references") and doc["reference"]["type"] in ("WAV","PNG"),"input_required")
                require(isinstance(reference,bytes),"input_required")
                if doc["reference"]["type"]=="PNG":
                    user.validate_sizes(graph,user.png_info(reference))
                else:
                    grant['reference_seconds']=user.validate_audio(reference)
                    grant["audio"]=True
            else:
                require(reference is None,"unexpected_input")
            require(root==self.hub.snapshot.root,"build_changed")
            return self._issue(client,name,mode,reference,grant,hours,fixed_files)

        require(name in NAMES and mode in MODES,"unknown_template")
        doc,_ = template(TEMPLATES,name)
        grant = dict(graph=name,mode=mode,contract=digest(doc),budget=2 if name=="variants" else 1,
                     delegate=mode=="delegate")
        if name=="variants":
            grant["final"] = digest(load(TEMPLATES,"enlarge")[0])
        if name=="media":
            reference = tone()
        elif doc["reference"]:
            require(isinstance(reference,bytes),"input_required")
            png(reference,512)
        else:
            require(reference is None,"unexpected_input")
        return self._issue(client,name,mode,reference,grant)

    def _issue(self,client,name,mode,reference,grant,hours=24,fixed_files=None):
        ticket = uuid4().hex
        folder = self.folder/ticket
        h = self.hub
        if fixed_files:
            folder.mkdir(parents=True)
            try:
                with transfer.Vault(folder,self.limits) as store:
                    grant["fixed_files"]={role:store.capture(Path(path),"input:"+role,"fixed-"+role)["file_id"]
                                          for role,path in fixed_files.items()}
            except Exception:
                self.clean(folder)
                raise
        with h.lock,h.db:
            build = h._target().build_id
            require(any(c["id"]==client and c["build"]==build and not c["revoked"] for c in h.clients()),"wrong_owner")
            try:
                if name=="session":
                    now=time.monotonic()
                    self.prepared={k:v for k,v in self.prepared.items() if now-v[0]<transfer.TTL}
                    require(len(self.prepared)<1024,"session_capacity")
                else:
                    require(len(self.list(client))<32,"ticket_limit")
                if not fixed_files:
                    folder.mkdir(parents=True)
                if reference:
                    grant["input_sha256"] = sha(reference)
                    (folder/("tone.wav" if name=="media" or grant.get("audio") else "reference.png")).write_bytes(reference)
                issue(folder,client,build,grant,ticket=ticket)
                # Preserve the REAL NOT NULL column and indexed expiry comparisons.
                # Only SQLite sees infinity. Clients get a JSON null for no expiry.
                expires = float("inf") if hours is None else time.time()+3600*hours
                h.db.execute("INSERT INTO generation_tickets VALUES(?,?,?,?,?,NULL)",
                             (ticket,client,build,expires,canonical(grant)))
                h._audit(client,ticket,"graph.prepare" if name=="session" else "owner.register",canonical(dict(graph=name,mode=mode)),"ok")
            except Exception:
                self.clean(folder)
                raise
        return ticket

    def remove(self,client,ticket):
        with self.hub.lock,self.hub.db:
            require(self.hub.db.execute("DELETE FROM generation_tickets WHERE client=? AND ticket=?",
                                        (client,ticket)).rowcount==1,"not_granted")
            self.prepared.pop(ticket,None)
            self.hub._audit(client,ticket,"owner.unregister","{}","ok")
        self.clean(self.folder/ticket)

    def list(self,client,*,owner=False):
        with self.hub.lock:
            rows = self.hub.db.execute("SELECT * FROM generation_tickets WHERE client=? AND build=? AND expires>? "
                                       "ORDER BY expires",(client,self.hub.snapshot.target.build_id,time.time()))
            items = []
            for row in rows:
                grant = json.loads(row["grant_json"])
                if grant["graph"]=="session":
                    continue
                item = dict(ticket=row["ticket"], expires=None if row["expires"]==float("inf") else row["expires"],
                            **{k:v for k,v in grant.items() if k in ("graph","mode","budget","selection","workflow")})
                if owner:
                    item["recheck"] = "schema" in grant and ("allowed" in grant or "policy" in grant)
                    item["policy"]=bool(grant.get("policy"))
                    item["legacy_schema"] = item["recheck"] and "schema_fields" not in grant
                item.update(paused=grant.get("paused",False),daily=grant.get("daily"))
                items.append(item)
            return items

    def journal(self,client,ticket):
        """Local owner view. No server requests or creation of missing journals."""
        with self.hub.lock:
            grant=self.grant(client,ticket)
            build=self.hub.snapshot.target.build_id
        path=self.folder/ticket/"jobs.sqlite"
        require(path.resolve()==self.folder.resolve()/ticket/"jobs.sqlite","journal_missing")
        db=sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=0)
        try:
            found=db.execute("SELECT record FROM jobs WHERE ticket=?",(ticket,)).fetchone()
            require(found,"journal_missing")
            row=json.loads(found[0])
            require(row["client"]==client and row["ticket"]==ticket and row["instance"]==build
                    and row["contract"]==grant["contract"],"wrong_owner")
            return row
        finally:
            db.close()

    def history(self,client,ticket):
        row=self.journal(client,ticket)
        stages=[]
        times={event:ts for ts,event in row["events"]}
        for name in gc.stages(row):
            if name not in row:
                continue
            job=row[name]
            stages.append(dict(stage=name,ts=times.get(name+"_reserved"),params=job.get("params",{}),
                verified=bool(job.get("files")),accepted=name+"_accepted" in times,
                previous=job.get("previous_sha256"),files=job.get("files",[]),
                warnings=job.get("warnings",[]),durations=job.get("durations",{})))
        return stages,bool(row.get("halted"))

    def thumbnail(self,client,ticket,key):
        stages,_=self.history(client,ticket)
        require(re.fullmatch("[a-f0-9]{64}",key) and any(
            f["sha256"]==key and f.get("mime","image/png")=="image/png"
            for stage in stages for f in stage["files"]),"invalid_digest")
        item=next((f for s in stages for f in s["files"] if f.get("sha256")==key),{})
        if item.get("file_id"):
            with transfer.Vault(self.folder/ticket,self.limits) as vault:
                r=vault.row(item["file_id"])
                require(r["size"]<=gc.MAX_FILE,"oversized")
                path=vault.verified(r)
        else:
            path=self.folder/ticket/"verified"/key
        require(path.resolve()==path and
                path.stat().st_size<=gc.MAX_FILE,"cache_lost")
        data=path.read_bytes()
        require(sha(data)==key,"cache_changed")
        return data

    def attach(self,client,ticket,paths):
        # The owner alone selects additional originals or sidecars.
        with self.hub.lock:
            grant=self.grant(client,ticket)
            require(grant["graph"]=="user" and not grant.get("paused"),"not_granted")
        def guard():
            with self.hub.lock:
                require(self.grant(client,ticket)==grant,"grant_changed")
        with transfer.Vault(self.folder/ticket,self.limits,guard) as vault:
            for path in paths:
                guard()
                vault.capture(path,"attachment",digest(["attachment",path.name,transfer.identity(path)]),
                              dict(kind="owner_attachment"))

    def revalidate(self, client, ticket, *, expected_runtime=None):
        """Local owner action only. A legacy grant may be upgraded, never widened."""
        from nd_ndui import restrict, changed_field
        h = self.hub
        with h.lock:
            grant = self.grant(client, ticket)
            require(grant.get("graph") == "user" and "schema" in grant and ("allowed" in grant or "policy" in grant), "unsupported_profile")
            snap = h.snapshot
            revision = h.revisions.get(client, 0)
            require(snap.state == "ready" and snap.process_id, "managed_server_required")
            if expected_runtime is not None:
                require((snap.target, snap.process_id) == expected_runtime, "runtime_changed")
            require(not self.journal(client, ticket).get("halted"), "stopped")
        doc, graph = user.analyze(snap.root, grant["workflow"], grant["alternatives"])
        if "allowed" in grant:
            doc = restrict(doc, grant["allowed"])
        require(digest(doc) == grant["contract"], "contract_changed")
        require(snap.local.yaml_signature == signature(snap.root/"ComfyUI"), "model_paths_changed_restart_required")
        server = LiveServer(snap, lambda: None)
        try:
            server.check(doc, graph)
            if "schema_fields" in grant and grant["schema"] != server.schema:
                raise Refused("schema_changed_"+changed_field(grant["schema_fields"], server.schema_fields))
        finally:
            server.http.close()
        with h.lock, h.db:
            require(h.snapshot.target == snap.target and h.snapshot.process_id == snap.process_id
                    and h.snapshot.state == "ready", "runtime_changed")
            require(h.revisions.get(client, 0) == revision and self.grant(client, ticket) == grant,
                    "permissions_changed")
            require(not self.journal(client, ticket).get("halted"), "stopped")
            updated = dict(grant, schema=server.schema, schema_fields=server.schema_fields)
            h.db.execute("UPDATE generation_tickets SET grant_json=? WHERE client=? AND ticket=?",
                         (canonical(updated), client, ticket))
            h._audit(client, ticket, "owner.revalidate", canonical(dict(legacy="schema_fields" not in grant)), "ok")

    def increase(self,client,ticket,limit):
        h=self.hub
        with h.lock,h.db:
            grant=self.grant(client,ticket)
            require(grant["graph"]=="user" and grant["budget"] is not None and
                    (limit is None or (type(limit)==int and grant["budget"]<limit<=gc.MAX_ITERATION)),"invalid_budget")
            row=self.journal(client,ticket)
            require(not row.get("halted"),"stopped")
            before=grant["budget"]
            grant["budget"]=limit
            h.db.execute("UPDATE generation_tickets SET grant_json=? WHERE client=? AND ticket=?",
                         (canonical(grant),client,ticket))
            h._audit(client,ticket,"owner.budget",canonical(dict(before=before,after=limit)),"ok")

    def grant(self,client,ticket):
        r = self.hub.db.execute("SELECT grant_json FROM generation_tickets WHERE ticket=? AND client=? AND build=? "
                                "AND expires>?",(ticket,client,self.hub.snapshot.target.build_id,time.time())).fetchone()
        require(r,"not_granted")
        return json.loads(r[0])

    def additional_scopes(self,client,op,args):
        return free_graph.scopes(self,client,op,args)

    def approval(self,client,op,args):
        if "prepare" in args:
            p=args["prepare"]
            return dict(source=p.get("path","editor"),output=p["output"],version=p["version"],
                        changes=len(p.get("changes",[])),preview=True,auto_editor=p.get("auto_editor",False))
        if op=="comfyui_run":
            g=free_graph.check_grant(self,client,args["ticket"])
            if g:
                return dict(ticket=args["ticket"],**g["summary"])
            return args
        return None

    def requires_owner(self,client,op,args):
        if op in gc.READ:
            return False
        try:
            g = self.grant(client,args["ticket"])
            # An impossible follow-up must not prompt the owner for permission.
            if op=="comfyui_run" and g["graph"]=="user" and not gc.within(g["budget"],args.get("iteration",1)):
                return False
            return g["mode"]=="confirm" or (op=="comfyui_run" and args.get("iteration",1)>1 and not g["delegate"])
        except Refused:
            return False

    def pending(self):
        with self.hub.lock:
            rows = self.hub.db.execute("SELECT t.*,c.name FROM generation_tickets t JOIN clients c ON t.client=c.id "
                                       "WHERE t.previews IS NOT NULL AND t.build=? AND t.expires>?",
                                       (self.hub.snapshot.target.build_id,time.time()))
            return [dict(client=r["client"],name=r["name"],build=r["build"],rid=r["ticket"],expires=r["expires"],
                         operation="owner.preview",params="1 · 2 · 3 · 4") for r in rows]

    def previews(self,client,ticket):
        with self.hub.lock:
            self.grant(client,ticket)
            r = self.hub.db.execute("SELECT previews FROM generation_tickets WHERE ticket=?",(ticket,)).fetchone()
            require(r and r[0],"stale_preview_set")
            preview = json.loads(r[0])
        files = []
        for item in preview["files"]:
            key = item["sha256"]
            require(re.fullmatch("[0-9a-f]{64}",key),"invalid_digest")
            data = (self.folder/ticket/"verified"/key).read_bytes()
            require(png(data,224)["sha256"]==key,"cache_changed")
            files.append(data)
        require(len(files)==4,"wrong_count")
        return preview["set_id"],files

    def choose(self,client,ticket,set_id,index):
        with self.hub.lock,self.hub.db:
            require(type(index)==int and 1<=index<=4,"invalid_index")
            require(self.previews(client,ticket)[0]==set_id,"stale_preview_set")
            grant = self.grant(client,ticket)
            grant["selection"] = dict(index=index,set_id=set_id)
            self.hub.db.execute("UPDATE generation_tickets SET grant_json=?,previews=NULL WHERE ticket=?",
                                (canonical(grant),ticket))
            self.hub._audit(client,ticket,"owner.preview",canonical(grant["selection"]),"approved")

    def execute(self,client,op,args,rid,snap,epoch,revision,can_reuse=False):
        h = self.hub
        ticket = args.get("ticket")
        answer = dict(**snap.identity(),request_id=rid,operation=op,status="ok")

        initial=None
        def guard():
            with h.lock:
                require(h.online and h.epoch==epoch and snap.target==h.snapshot.target,"offline")
                require(h.revisions.get(client,0)==revision,"permissions_changed")
                require(snap.process_id==h.snapshot.process_id and snap.state==h.snapshot.state,"runtime_changed")
                if not ticket:
                    return None
                current=self.grant(client,ticket)
                require(not current.get("paused") or op in ("comfyui_cancel","comfyui_status"),"paused")
                if initial is not None:
                    require(current.get("revision")==initial.get("revision"),"grant_changed")
                # A concurrent increase must not invalidate an already reserved submission.
                if initial and current["graph"]=="user" and initial["budget"] is not None and (
                        current["budget"] is None or current["budget"]>initial["budget"]):
                    current["budget"]=initial["budget"]
                return current

        try:
            if "prepare" in args:
                return dict(answer,**free_graph.prepare(self,client,args["prepare"],snap,guard))
            if not ticket:
                return dict(answer,tickets=self.list(client))
            initial = grant = guard()
            dynamic=grant["graph"]=="session"
            require("transfer" not in args or grant["graph"]=="user" or dynamic,"unexpected_transfer")
            if op=="comfyui_check" and "parameters" in args:
                require("policy" in grant,"review_access_required")
            if op=="comfyui_result" and "transfer" in args and not dynamic:
                with transfer.Vault(self.folder/ticket,self.limits,guard) as vault:
                    data=vault.deliver(args,grant)
                    if data.get("route"):
                        data["url"]="http://127.0.0.1:"+str(h.preferences()[1])+data["route"]
                    guard()
                    return dict(answer,**data)
            job = LiveAssignment(self.folder/ticket,client,snap,guard)
            job.limits=self.limits
            job.can_reuse=can_reuse
            if dynamic:
                job.intent=self.prepared.get(ticket,(None,None))[1]
            try:
                data = job.call(op[8:],args)
                with h.lock,h.db:
                    current = guard()
                    if op=="comfyui_status":
                        data["owner_choice"] = current.get("selection")
                    if op=="comfyui_cancel":
                        h.db.execute("UPDATE generation_tickets SET previews=NULL WHERE ticket=?",(ticket,))
                    if op=="comfyui_result" and "image" in data:
                        content=data.pop("image")
                        if "offset" in args:
                            pos=args["offset"]
                            require(pos<len(content),"invalid_offset")
                            data["offset"]=pos
                            data["next_offset"]=pos+gc.CHUNK if pos+gc.CHUNK<len(content) else None
                            content=content[pos:pos+gc.CHUNK]
                        data["base64"] = b64encode(content).decode("ascii")
                        data["chunk_sha256"]=sha(content)
                        data["file"].setdefault("mime","image/png")
                        if not dynamic and data["set_id"] and args["stage"]=="first" and not grant["delegate"] and "selection" not in current:
                            record = job.record(ticket)
                            if not record.get("halted"):
                                previews = dict(set_id=data["set_id"],files=record["first"]["files"])
                                h.db.execute("UPDATE generation_tickets SET previews=? WHERE ticket=?",(canonical(previews),ticket))
                    answer.update(data)
            finally:
                job.db.close()
                job.server.http.close()
        except Refused as exc:
            answer.update(status="error",reason=str(exc))
            if hasattr(exc,"diagnostic"):
                answer["diagnostic"]=exc.diagnostic
        except Exception as exc:
            if op=="comfyui_check" and "prepare" in args:
                answer.update(status="error",reason="preparation_failed",
                              diagnostic=dict(stage="prepare",error_type=type(exc).__name__))
            else:
                # Never replay a submission after a lost response.
                answer.update(status="error",reason="unconfirmed")
        return answer
