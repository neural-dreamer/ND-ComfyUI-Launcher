# SPDX-License-Identifier: GPL-3.0-or-later
"""Structured LiteGraph edits. Apply the whole batch to a detached document."""
from copy import deepcopy
from pathlib import Path
from uuid import uuid4
import base64
import json
import os
import re
import time

import nd_graph_view as view
import nd_editor
from nd_loader_values import bind_widgets
from nd_graphs import canonical, digest, require, Refused, sha
from nd_inventory import local, workflow_label

def sync_named_widget(node,index,old):
    """Update only a proven mirror, including promoted subgraph widgets."""
    named=node.get("widgets_values_named")
    if not isinstance(named,dict) or not named:
        return
    from nd_ndui import background_widgets
    values=node["widgets_values"]
    if node["type"]=="H3Timeline" and index==0 and named.get("sequence")==old:
        named["sequence"]=values[0]
        return
    ports=node.get("inputs",[])
    if len(ports)==len(values) and all(p.get("name") in named for p in ports):
        name=ports[index]["name"]
    else:
        try:
            probe=list(values)
            marker=object()
            probe[index]=marker
            name=next((k for k,v in background_widgets(node,probe).items() if v is marker),None)
        except (Refused,ValueError,TypeError,KeyError,IndexError):
            return
    if name in named and type(named[name]) is type(old) and named[name]==old:
        named[name]=deepcopy(values[index])


LINK=("id","origin_id","origin_slot","target_id","target_slot","type")
PORTS={
    "LoadImage":([],["IMAGE","MASK"]),"PreviewImage":(["images:IMAGE"],[]),
    "SaveImage":(["images:IMAGE"],[]),"ImageInvert":(["image:IMAGE"],["IMAGE"]),
    "EmptyImage":([],["IMAGE"]),"Note":([],[])}
DEFAULT={"LoadImage":["example.png","image"],"EmptyImage":[512,512,1,0],"SaveImage":["ComfyUI"]}


def number(n):
    require(type(n)==int and 0<=n<2**53,"invalid_id")
    return n


def label(s):
    require(isinstance(s,str) and 0<len(s)<=256 and not re.search(r"[\x00-\x1f]",s),"invalid_label")
    return s


def pair(v,minimum=-1000000):
    require(isinstance(v,list) and len(v)==2 and all(type(x) in (int,float) and minimum<=x<=1000000 for x in v),"invalid_geometry")
    return v


def style(node,a):
    if "title" in a:
        node["title"]=label(a["title"])
    for k in ("color","bgcolor"):
        if k in a:
            require(isinstance(a[k],str) and re.fullmatch("#(?:[a-fA-F0-9]{3}|[a-fA-F0-9]{6})",a[k]),"invalid_color")
            node[k]=a[k]
    if "pos" in a:
        node["pos"]=pair(a["pos"])
    if "size" in a:
        node["size"]=pair(a["size"],1)
    return node


def socket(item,out):
    if isinstance(item,str):
        name,_,typ=item.partition(":")
        item=dict(name=name,type=typ or name)
    require(isinstance(item,dict) and item.keys()=={"name","type"},"invalid_port")
    return dict(name=label(item["name"]),type=label(item["type"]),**({"links":[]} if out else {"link":None}))


def node_for(a,index):
    kind=label(a["type"])
    inputs,outputs=PORTS.get(kind,([],[]))
    widgets=a.get("widgets",DEFAULT.get(kind,[]))
    require(isinstance(widgets,list) and isinstance(a.get("inputs",[]),list) and isinstance(a.get("outputs",[]),list),"invalid_node")
    return style(dict(id=number(a["id"]),type=kind,pos=[0,0],size=[320,330] if kind=="LoadImage" else [280,140],
                      order=index,mode=0,flags={},properties={"Node name for S&R":kind},
                      inputs=[socket(p,False) for p in a.get("inputs",inputs)],
                      outputs=[socket(p,True) for p in a.get("outputs",outputs)],widgets_values=deepcopy(widgets)),a)


def bounds(nodes):
    left=min(n["pos"][0] for n in nodes)-30
    top=min(n["pos"][1] for n in nodes)-80
    return [left,top,max(n["pos"][0]+n["size"][0] for n in nodes)-left+30,
            max(n["pos"][1]+n["size"][1] for n in nodes)-top+30]


def slot(n,side,i):
    ports=n.get(side,[])
    require(number(i)<len(ports),"port_missing")
    return ports[i]


def rebuild(nodes,edges):
    for n in nodes.values():
        for s in n.get("inputs",[]):
            s["link"]=None
        for s in n.get("outputs",[]):
            s["links"]=[]
    seen=set()
    for key,src,out,dst,ix,typ in edges:
        require(key not in seen and src!=dst,"invalid_link")
        seen.add(number(key))
        if src!=-10:
            slot(nodes[src],"outputs",out)["links"].append(key)
        if dst!=-20:
            s=slot(nodes[dst],"inputs",ix)
            require(s["link"] is None,"occupied_input")
            s["link"]=key


def extract(doc,nodes,edges,a,chosen,new_id):
    """Expose crossing links as subgraph pins and retain their outer IDs."""
    key=number(a["id"])
    require(key not in nodes,"duplicate_node")
    name=label(a["title"])
    body={n["id"]:n for n in chosen}
    x,y,w,h=bounds(chosen)
    ident=str(uuid4())
    outer=node_for(dict(a,type=ident),len(nodes))
    outer.setdefault("title",name)
    outer["pos"]=a.get("pos",[x+30,y+80])
    definition=dict(id=ident,name=name,version=1,revision=0,config={},extra={},widgets=[],groups=[],
        inputNode=dict(id=-10,bounding=[x-220,y,165,120]),outputNode=dict(id=-20,bounding=[x+w+50,y,165,120]),
        nodes=chosen,inputs=[],outputs=[])
    internal=[]
    remaining=[]
    for edge in edges:
        link,src,out,dst,ix,typ=edge
        if src in body and dst in body:
            internal.append(edge)
            continue
        if src in body or dst in body:
            inbound=dst in body
            side="inputs" if inbound else "outputs"
            i=len(outer[side])
            title=slot(body[dst if inbound else src],side,ix if inbound else out).get("name","port")
            port=dict(name=f"{title}_{i+1}",type=typ)
            outer[side].append(socket(port,not inbound))
            lid=new_id()
            definition[side].append(dict(port,id=str(uuid4()),linkIds=[lid],label=title,
                pos=[x-55 if inbound else x+w+50,y+30+i*24]))
            if inbound:
                internal.append([lid,-10,i,dst,ix,typ])
                edge[3:5]=[key,i]
            else:
                internal.append([lid,src,out,-20,i,typ])
                edge[1:3]=[key,i]
        remaining.append(edge)
    rebuild(body,internal)
    definition.update(links=[dict(zip(LINK,e)) for e in internal],
                      state=dict(lastNodeId=max(body),lastLinkId=max((e[0] for e in internal),default=0),
                                 lastGroupId=0,lastRerouteId=0))
    doc.setdefault("definitions",{}).setdefault("subgraphs",[]).append(definition)
    for n in body:
        del nodes[n]
    nodes[key]=outer
    edges[:]=remaining


def transform(source,ops,schemas=None):
    doc=deepcopy(source) if source is not None else dict(version=0.4,nodes=[],links=[],groups=[],extra={},config={})
    require(isinstance(doc.get("nodes"),list) and doc.get("version",0.4) in (0.4,1),"ui_workflow_required")
    modern=doc.get("version")==1
    nodes={number(n["id"]):n for n in doc["nodes"]}
    require(len(nodes)==len(doc["nodes"]),"duplicate_node")
    raw=doc.get("links",[])
    edges=[[e[k] for k in LINK] if isinstance(e,dict) else list(e) for e in raw]
    groups=doc.setdefault("groups",[])
    state=doc.setdefault("state",{}) if modern else doc
    nk,lk=("lastNodeId","lastLinkId") if modern else ("last_node_id","last_link_id")
    highest=max([state.get(lk,0)]+[e[0] for e in edges])
    def next_link():
        nonlocal highest
        highest+=1
        return number(highest)
    topology=False
    for a in ops:
        op=a["op"]
        if op in ("add","note"):
            require(number(a["id"]) not in nodes,"duplicate_node")
            if op=="note":
                require(isinstance(a["text"],str),"invalid_note")
                off=bounds(nodes.values()) if nodes else [0,0,0,0]
                a=dict(a,type="Note",widgets=[a["text"]],pos=a.get("pos",[off[0]+off[2]+60,off[1]+80]))
            nodes[a["id"]]=node_for(a,len(nodes))
            bind_widgets(nodes[a["id"]],schemas)
        elif op in ("group","subgraph"):
            selected=a["nodes"]
            require(isinstance(selected,list) and selected and len(selected)==len(set(selected)),"invalid_selection")
            chosen=[nodes[number(k)] for k in selected]
            if op=="group":
                gid=max([state.get("lastGroupId",0)]+[g.get("id",i+1) for i,g in enumerate(groups)])+1
                groups.append(style(dict(id=gid,bounding=bounds(chosen),flags={},font_size=24,title="Group"),a))
                if modern:
                    state["lastGroupId"]=gid
            else:
                topology=True
                extract(doc,nodes,edges,a,chosen,next_link)
        elif op in ("connect","disconnect"):
            topology=True
            dst,i=number(a["target"]),number(a["in"])
            inp=slot(nodes[dst],"inputs",i)
            occupied=[e for e in edges if e[3:5]==[dst,i]]
            if op=="disconnect":
                require(len(occupied)==1,"link_missing")
                edges.remove(occupied[0])
                continue
            require(not occupied,"occupied_input")
            src,j=number(a["source"]),number(a["out"])
            t=slot(nodes[src],"outputs",j)["type"]
            require(t=="*" or inp["type"]=="*" or t in inp["type"].split(","),"incompatible_port")
            edges.append([next_link(),src,j,dst,i,t])
        else:
            k=number(a["id"])
            require(k in nodes,"node_missing")
            if op=="remove":
                topology=True
                del nodes[k]
                edges[:]=[e for e in edges if k not in (e[1],e[3])]
            elif op=="set":
                w=nodes[k]["widgets_values"]
                require(isinstance(w,list) and number(a["index"])<len(w),"widget_missing")
                old=w[a["index"]]
                w[a["index"]]=deepcopy(a["value"])
                bind_widgets(nodes[k],schemas,a["index"])
                sync_named_widget(nodes[k],a["index"],old)
            else:
                if op=="move":
                    require("pos" in a,"invalid_geometry")
                style(nodes[k],a)
    if topology:
        require(not doc.get("reroutes") and not doc.get("extra",{}).get("reroutes"),"reroutes_present")
        rebuild(nodes,edges)
        doc["links"]=[dict(zip(LINK,e)) for e in edges] if modern else edges
    doc["nodes"]=list(nodes.values())
    state[nk]=max([state.get(nk,0)]+list(nodes))
    state[lk]=highest
    doc["id"]=str(uuid4())
    doc["revision"]=0
    checked=view.Graph(doc)
    if topology:
        require(not checked.warnings.intersection({"duplicate_input","missing_source","cycle"}),"invalid_topology")
    return doc


def initialize(hub):
    hub.db.execute("""CREATE TABLE IF NOT EXISTS workflow_edits(
        client TEXT, build TEXT, intent TEXT, signature TEXT, receipt TEXT, backup TEXT,
        PRIMARY KEY(client,build,intent))""")


def atomic(path,raw,replace,guard):
    tmp=path.with_name(".nd-"+uuid4().hex+".tmp")
    with tmp.open("xb") as f:
        try:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        except Exception:
            f.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        guard()
        if replace:
            os.replace(tmp,path)
        elif os.name=="nt":
            tmp.rename(path)  # Windows refuses to replace an existing name.
        else:
            os.link(tmp,path)
    finally:
        tmp.unlink(missing_ok=True)


def timeline_value(source,node_id,clip):
    nodes=[n for n in source["nodes"] if n["id"]==node_id and n["type"]=="H3Timeline"]
    require(len(nodes)==1,"timeline_missing")
    node=nodes[0]
    sequence=node["widgets_values"][0]
    require(isinstance(sequence,str) and node.get("widgets_values_named",{}).get("sequence",sequence)==sequence,
            "timeline_changed")
    require(not any(i.get("name")=="sequence" and i.get("link") is not None for i in node.get("inputs",[])),
            "linked_input")
    entries=[s.strip().replace(chr(92),"/") for s in sequence.splitlines() if s.strip()]
    if clip in entries:
        return sequence,False
    require(all(s.lower().endswith(".mp4") and s.rpartition("/")[0]==clip.rpartition("/")[0]
                for s in entries),"timeline_format_unknown")
    return (sequence.rstrip()+"\n" if entries else "")+clip,True


def verified_clip(hub,client,snap,guard,op):
    from nd_generation import LiveAssignment
    from nd_free_graph import h3_clip
    from nd_transfer import stream_hash
    ticket=op["ticket"]
    with hub.lock:
        guard()
        grant=hub.generation.grant(client,ticket)
        require(grant["graph"]=="session" and not grant.get("paused"),"not_granted")
    job=LiveAssignment(hub.generation.folder/ticket,client,snap,guard)
    try:
        item=job.record(ticket).get("first",{})
        file=next((x for x in item.get("files",[]) if x["file_id"]==op["file_id"]),None)
        require(file and file["mime"]=="video/mp4" and file["kind"]=="original","verified_clip_required")
        _,folder,name=h3_clip(snap.root,item,file["node"])
        require(name==file["name"] and stream_hash(snap.root/"ComfyUI"/"output"/folder/name,guard)[0]==file["sha256"],
                "file_changed")
        return folder+"/"+name
    finally:
        job.db.close()
        job.server.http.close()


def execute(hub,client,p,snap,epoch,revision,read_models=False):
    mode=p.get("mode","save")
    build=snap.target.build_id
    key=(client,build,p["id"])
    signature=digest(p)
    root=snap.root
    def guard():
        with hub.lock:
            require(hub.online and hub.snapshot.target==snap.target and hub.epoch==epoch and
                    hub.snapshot.process_id==snap.process_id and hub.revisions.get(client,0)==revision,"permissions_changed")
    def lookup(id):
        r=hub.db.execute("SELECT * FROM workflow_edits WHERE client=? AND build=? AND intent=?",
                         (client,build,id)).fetchone()
        return r
    def existing():
        r=lookup(p["id"])
        if r is not None:
            require(r["signature"]==signature,"request_conflict")
            require(r["receipt"],"check_saved_copy")
            return json.loads(r["receipt"])
    def report(data=None,reason=None):
        return dict(**snap.identity(),section="workflow_edit",source="disk+launcher",observed_at=time.time(),
                    status="unavailable" if reason else "ok",reasons=[reason] if reason else [],data=data)
    def record(data):
        with hub.lock,hub.db:
            hub.db.execute("UPDATE workflow_edits SET receipt=? WHERE client=? AND build=? AND intent=?",
                           (canonical(data),*key))
    try:
        guard()
        require(root is not None,"build_unavailable")
        write=mode not in ("read","preview")
        if write:
            with hub.lock:
                result=existing()
                if result:
                    return report(result)
        if mode=="editor_open":
            require(snap.state=="ready" and snap.process_id and snap.local.pid,"managed_server_required")
            dispatch=getattr(hub,"request_editor",None)
            require(dispatch is not None,"browser_unavailable")
            with hub.lock,hub.db:
                guard()
                prior=existing()
                if prior:
                    return report(prior)
                result=dict(state="browser_requested",id=p["id"])
                hub.db.execute("INSERT INTO workflow_edits VALUES(?,?,?,?,?,NULL)",(*key,signature,canonical(result)))
            dispatch(guard)
            return report(result)
        folder=local(root,"ComfyUI","user","default","workflows")
        path=p.get("path")
        source=None
        tab=None
        if p.get("active"):
            source,tab=nd_editor.capture(snap)
        elif p.get("template"):
            from nd_library import template
            original,source=template(root,p["template"])
            require(sha(original)==p["version"],"version_changed")
        elif path:
            source=view.saved(root,path)
            require(isinstance(source,dict),"unsupported_graph")
        if source is not None and not p.get("template"):
            require(digest(source)==p["version"],"version_changed")
        if mode=="read":
            raw=canonical(source).encode()
            start=p.get("offset",0)
            require(0<=start<len(raw),"invalid_offset")
            chunk=raw[start:start+32768]
            return report(dict(version=p["version"],offset=start,bytes=len(raw),sha256=sha(raw),
                               base64=base64.b64encode(chunk).decode(),next_offset=start+len(chunk) if start+len(chunk)<len(raw) else None))
        backup=None
        if mode=="undo":
            with hub.lock:
                prev=lookup(p["previous"])
                require(prev and prev["receipt"],"unknown_edit")
                prior=json.loads(prev["receipt"])
                require(prior["state"] in ("saved","replaced"),"undo_unavailable")
                path=prior["path"]
                dest=local(folder,*path.split("/"))
                require(digest(view.saved(root,path))==prior["version"] and
                        sha(dest.read_bytes())==prior["version"],"version_changed")
                archive=local(dest.parent,prev["backup"])
                require(not archive.exists() if prior["state"]=="saved" else archive.is_file() and
                        sha(archive.read_bytes())==prior["backup_sha256"],"backup_changed")
                guard()
                result=dict(state="undone",path=path,previous=p["previous"])
                with hub.db:
                    require(not lookup(p["id"]),"request_conflict")
                    if prior["state"]=="saved":
                        dest.rename(archive)
                    else:
                        os.replace(archive,dest)
                    hub.db.execute("INSERT INTO workflow_edits VALUES(?,?,?,?,?,NULL)",(*key,signature,canonical(result)))
                return report(result)
        ops=p.get("operations",[])
        timeline=None
        if ops and ops[0]["op"]=="timeline_add":
            op=ops[0]
            clip=verified_clip(hub,client,snap,guard,op)
            value,added=timeline_value(source,op["id"],clip)
            timeline=dict(node=op["id"],added=added,file_id=op["file_id"])
            ops=[dict(op="set",id=op["id"],index=0,value=value)]
        if mode=="open":
            require("nodes" in source,"ui_workflow_required")
            doc=source
        else:
            from functools import cache
            @cache
            def schemas():
                from nd_parameters import schemas as live_schemas
                guard()
                return live_schemas(snap)
            doc=transform(source,ops,schemas if read_models else None)
        if mode=="replace":
            doc["id"]=source.get("id",doc["id"])
            doc["revision"]=number(source.get("revision",0))+1
        raw=canonical(doc).encode()
        require(len(raw)<=view.MAX_BYTES,"graph_too_large")
        result=dict(state="preview",nodes=len(doc["nodes"]),links=len(doc.get("links",[])),
                    groups=len(doc.get("groups",[])),subgraphs=len(doc.get("definitions",{}).get("subgraphs",[])),
                    operations=len(p.get("operations",[])),id=p["id"])
        if timeline:
            result["timeline"]=timeline
        if mode=="preview":
            result["steps"]=[{k:v for k,v in a.items() if k in
                             ("op","id","type","source","out","target","in","pos","size","index","nodes")}
                             for a in p.get("operations",[])]
            return report(result)
        if mode=="save":
            title=re.sub(r'[<>:"/\\|?*\x00-\x1f]',"_",label(p.get("title","Workflow")))[:60].strip(" .")
            # A numeric suffix can resemble a phone number, even when hyphenated.
            suffix=uuid4().hex[:12].translate(str.maketrans("0123456789", "ghijklmnop"))
            path="ND-"+title+"-"+suffix+".json"
            if workflow_label(path) == "[hidden]":
                # Never publish opaque titles or produce an unaddressable copy.
                path="ND-Workflow-"+suffix+".json"
        dest=local(folder,*path.split("/"))
        result.update(path=path,version=digest(doc),state={"open":"existing","replace":"replaced","save":"saved"}[mode])
        if p.get("local"):
            result["uri"]=dest.as_uri()
        show=mode=="open" or p.get("show")
        if show:
            result["editor"]="open_unconfirmed"
        if p.get("active"):
            current,latest=nd_editor.capture(snap)
            require(tab==latest and digest(current)==p["version"],"version_changed")
        with hub.lock:
            guard()
            if timeline:
                latest=hub.generation.grant(client,op["ticket"])
                require(not latest.get("paused"),"not_granted")
            found=existing()
            if found:
                return report(found)
            if p.get("path"):
                require(digest(view.saved(root,p["path"]))==p["version"],"version_changed")
            if mode!="open":
                folder.mkdir(parents=True,exist_ok=True)
                require(local(root,"ComfyUI","user","default","workflows")==folder,"invalid_path")
                backup=".nd-"+uuid4().hex+".undo"
            if mode=="replace":
                old=dest.read_bytes()
                require(digest(json.loads(old))==p["version"],"version_changed")
                result["backup_sha256"]=sha(old)
                atomic(dest.with_name(backup),old,False,guard)
            with hub.db:
                hub.db.execute("INSERT INTO workflow_edits VALUES(?,?,?,?,?,?)",(*key,signature,None,backup))
            if mode!="open":
                def commit_guard():
                    guard()
                    if mode=="replace":
                        require(digest(view.saved(root,path))==p["version"] and
                                dest.read_bytes()==old,"version_changed")
                atomic(dest,raw,mode=="replace",commit_guard)
                if timeline:
                    saved=view.saved(root,path)
                    require(digest(saved)==digest(doc) and timeline_value(saved,op["id"],clip)==(value,False),
                            "timeline_not_verified")
                    timeline["verified"]=True
            record(result)
        if show:
            try:
                guard()
                if not tab:
                    _,tab=nd_editor.capture(snap)
                guard()
                title=re.sub(r"[^\w .-]","_",dest.stem)[:52]
                result["editor"]=nd_editor.open_copy(snap,tab,doc,title+"-"+p["id"][:6],guard)
            except (Refused,view.Invalid) as exc:
                result["editor"]=str(exc)
            record(result)
        return report(result)
    except (Refused,view.Invalid) as exc:
        return report(reason=str(exc))
    except (TypeError,ValueError,OverflowError,IndexError,KeyError,AttributeError,RecursionError):
        return report(reason="invalid_edit")
    except OSError:
        return report(reason="workflow_io_error")
