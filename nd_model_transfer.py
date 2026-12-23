# SPDX-License-Identifier: GPL-3.0-or-later
"""Authenticated model sources, bounded metadata, one writer and verified publication."""
import hashlib
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit,quote
from urllib.request import Request, HTTPRedirectHandler, build_opener

import nd_inspection as inspect
import nd_inventory as inv
import nd_resolution as res
import nd_modelpaths as paths
from nd_service import Blocked
from nd_maintenance import require, fingerprint

HF="huggingface.co"
CIV="civitai.com"


class Redirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        url=urlsplit(newurl)
        require(url.scheme=="https" and url.port in (443,None) and not url.username and
                any(url.hostname==h or (url.hostname or "").endswith("."+h)
                    for h in (HF,"hf.co",CIV,"civitai.red","civitai.green","r2.cloudflarestorage.com",
                              "civitai.net","civitai.blue","civitai.work")),"redirect_blocked")
        # Bearer headers are deliberately not forwarded, including to storage CDNs.
        return super().redirect_request(req,fp,code,msg,headers,newurl)


def fetch(url, token):
    require(urlsplit(url).netloc in (HF,CIV) and url.startswith("https://"),"untrusted_source")
    req=Request(url,headers={"User-Agent":"ND-Launcher/1"})
    if token:
        req.add_unredirected_header("Authorization","Bearer "+token)
    return build_opener(Redirect()).open(req,timeout=20)


def metadata(url, token):
    with fetch(url,token) as resp:
        raw=resp.read(8*1024*1024+1)
        require(len(raw)<=8*1024*1024,"metadata_limit")
        return json.loads(raw)


def resolve(args,token):
    if args["source"]=="hf":
        repo=args["repository"]
        meta=metadata("https://"+HF+"/api/models/"+repo+"/revision/"+args["revision"]+"?blobs=true",token)
        version=meta["sha"]
        require(re.fullmatch("[0-9a-f]{40}",version),"unverified_version")
        file=next((v for v in meta["siblings"] if v.get("rfilename")==args["file"]),None)
        require(file and file.get("lfs"),"missing_hash")
        name=Path(args["file"]).name
        size=file["lfs"]["size"]
        sha=file["lfs"]["sha256"]
        url="https://"+HF+"/"+repo+"/resolve/"+version+"/"+quote(args["file"])
        source=repo+"/"+args["file"]
    else:
        version=args["version_id"]
        meta=metadata(f"https://{CIV}/api/v1/model-versions/{version}",token)
        require(meta["id"]==version,"unverified_version")
        file=next((v for v in meta["files"] if v["id"]==args["file_id"]),None)
        require(file and file.get("hashes",{}).get("SHA256"),"missing_hash")
        name=file["name"]
        size=round(float(file["sizeKB"])*1024)
        sha=file["hashes"]["SHA256"]
        url=file["downloadUrl"]
        p=urlsplit(url)
        require(p.scheme=="https" and p.netloc==CIV and p.path==f"/api/download/models/{version}","untrusted_source")
        source=str(args["file_id"])
    require(type(size) is int and 0<size<2**50 and re.fullmatch("[a-fA-F0-9]{64}",sha),"invalid_metadata")
    require(res.safe_name(name) and not re.search(r"[/\\]",name) and not name.startswith(".")
            and name.lower().endswith((".safetensors",".gguf",".onnx")),"invalid_filename")
    return dict(name=name,folder=args["kind"],source=args["source"],origin=source,
                version=version,size=size,sha256=sha.lower()),url


def manager(comfy,kind):
    """Only consume recognised root preferences, never URLs, commands or credentials."""
    key=paths.canonical(kind)
    folder=inv.local(comfy,"custom_nodes","ComfyUI-Lora-Manager")
    if not folder.is_dir():
        return "absent",[]
    override=os.getenv("LORA_MANAGER_SETTINGS_DIR")
    options=([Path(override)/"settings.json"] if override else
             [folder/"settings.json",Path(os.environ.get("LOCALAPPDATA",Path.home()))/"ComfyUI-LoRA-Manager/settings.json"])
    for cfg in options:
        if not cfg.is_absolute() or not cfg.exists():
            continue
        settings=json.loads(inv.read(cfg,2**20))
        library=settings.get("libraries",{}).get(settings.get("active_library"),{}) if isinstance(settings.get("libraries"),dict) else {}
        settings={**settings,**library}
        root_key={"loras":"default_lora_root","checkpoints":"default_checkpoint_root",
                  "embeddings":"default_embedding_root","diffusion_models":"default_unet_root"}.get(key)
        selected=settings.get(root_key) or (settings.get("default_other_roots") or {}).get(key)
        for k in ("download_path_templates","download_root_rules"):
            rules=settings.get(k) or {}
            if not isinstance(rules,dict) or rules.get(key) or rules.get(key.rstrip("s")):
                raise Blocked("manager_rule_requires_manual_download")
        return "local_rules",[selected] if isinstance(selected,str) and selected else []
    return "settings_unavailable",[]


def card(dest):
    def exists(p):
        return p.is_file() and not inv.linked(p)
    info=dest.with_suffix(".metadata.json")
    data={}
    if exists(info):
        try:
            data=json.loads(inv.read(info,2**20))
            if not isinstance(data,dict):
                data={}
        except (OSError,ValueError):
            pass
    preview=any(exists(dest.with_suffix(s)) for s in
                (".preview.png",".preview.jpg",".preview.webp",".png",".jpg",".webp"))
    civ=data.get("civitai") if isinstance(data.get("civitai"),dict) else {}
    return dict(metadata="present" if data else "unreadable" if exists(info) else "missing",
                triggers="present" if data.get("trainedWords") or civ.get("trainedWords") else "unknown",
                cover="present" if preview else "missing",
                examples="listed" if data.get("images") or civ.get("images") else "unknown")


def stream(task,model,url,token,job):
    dest=job["dest"]
    dest.parent.mkdir(parents=True,exist_ok=True)
    require(res.still_valid(job),"destination_changed")
    tmp=dest.with_name(".nd-"+task.rid+".ndpart")
    h=hashlib.sha256()
    total=0
    task.transfer()
    out=tmp.open("xb")
    try:
        with out,fetch(url,token) as resp:
            require(resp.status==200,"source_unavailable")
            while True:
                task.transfer()
                chunk=resp.read(1024*1024)
                if not chunk:
                    break
                total+=len(chunk)
                require(total<=model["size"]+1024,"size_mismatch")
                h.update(chunk)
                out.write(chunk)
                task.update(min(total/model["size"],.99),"downloading")
            out.flush()
            os.fsync(out.fileno())
        task.transfer()
        require(h.hexdigest()==model["sha256"],"hash_mismatch")
        require(abs(total-model["size"])<=(1024 if model["source"]=="civitai" else 0),"size_mismatch")
        require(res.still_valid(dict(job,reserve=0)),"destination_changed")
        task.check()
        if os.name=="nt":
            tmp.rename(dest)  # no overwrite on Windows
        else:
            os.link(tmp,dest)
        return total
    finally:
        tmp.unlink(missing_ok=True)


def check_destination(state):
    """Only a confirmed absence permits a new download."""
    if state.get("matches") or state["status"] in ("found","different","multiple"):
        raise Blocked("model_already_exists")
    if state["pending"] or state.get("incomplete") or state["status"]=="restart":
        raise Blocked("model_scan_incomplete")
    if state.get("unavailable") or state["status"]=="unavailable":
        raise Blocked("model_location_unavailable")
    require(state["status"]=="missing","model_status_unknown")


def download(task,config):
    args,snap=task.args,task.snapshot
    if args["source"]=="lora_manager":
        from nd_lora_manager import download as managed_download
        return managed_download(task,config)
    token=config[args["source"]]
    task.phase="metadata"
    model,url=resolve(args,token)
    task.phase="catalog"
    kind=model["folder"]
    catalog,_=inspect.context(snap,classes=False)
    state=catalog.lookup(model)
    check_destination(state)
    task.phase="manager"
    status,rules=manager(catalog.comfy,kind)
    task.phase="destination"
    preferred=config["pin"]
    saved=preferred.get("path") if preferred.get("kind")==kind else None
    ranks=config["rules"].get(paths.canonical(kind),[])
    try:
        job=res.Planner(catalog,config["queue"]).choose(model,saved=saved or (rules[0] if rules else None),
                                                     manager=ranks if isinstance(ranks,list) else [])
    except ValueError as exc:
        raise Blocked("insufficient_space_or_unavailable" if str(exc)=="space" else "destination_unavailable")
    dest=job["dest"]
    root_index=next(i for i,r in enumerate(catalog.roots(kind),1) if r[0]==job["allowed"])
    public=dict(**model,action=task.op,executor="launcher",manager=status,root_index=root_index,
                destination=f'{kind}/{model["name"]}',rollback="manual_file_removal",risks=["external_model"],
                card=card(dest))
    sig=fingerprint(public,job["actual"],job["device"],saved,rules)
    if not task.expected:
        return public,sig
    require(sig==task.expected,"plan_changed")
    task.size=model["size"]
    total=stream(task,model,url,token,job)
    task.phase="diagnostics"
    fresh,_=inspect.context(snap,classes=False)
    probe=fresh.lookup(dict(model,sha256=None,size=total))
    names=inspect.RuntimeFolders(snap,[kind]).get(kind) if snap.state=="ready" else None
    visible=("visible" if model["name"].casefold() in names else "not_listed") if isinstance(names,set) else (
             "offline" if snap.state=="stopped" else "unknown")
    require(dest.is_file() and dest.stat().st_size==total,"verification_failed")
    return dict(download_id=task.rid,progress_pct=100,rollback=public["rollback"],
                diagnostics=dict(file="verified",size=total,sha256=model["sha256"],comfyui=visible,
                                 lookup=probe["status"],**card(dest)))
