# SPDX-License-Identifier: GPL-3.0-or-later
"""Optional manager adapter. Never expose paths, settings or arbitrary HTTP routes."""
import base64
import hashlib
import io
import json
import re
import shutil
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import requests

import nd_inventory as disk
from nd_service import Blocked

NAME = "ComfyUI-Lora-Manager"
KINDS = {"loras": "lora", "checkpoints": "checkpoint", "embeddings": "textualinversion",
         "diffusion_models": "checkpoint"}


def check(value, reason):
    if not value:
        raise Blocked(reason)


def request(snap, route, *, payload=None, params=None):
    from nd_generation import LiveServer
    try:
        url = LiveServer(snap, lambda: None).verify() + "/api/lm/" + route
    except Exception as exc:
        raise Blocked("manager_requires_managed_server") from exc
    try:
        with requests.Session() as session:
            session.trust_env = False
            with session.request("POST" if payload else "GET", url, json=payload, params=params,
                                 allow_redirects=False, stream=True,
                                 timeout=(2, 3600 if payload else 3)) as response:
                check(response.status_code not in (401,403), "manager_auth_required")
                if response.status_code != 200:
                    error = next(response.iter_content(8192),b"").lower()
                    if any(x in error for x in (b"unauthorized",b"api key",b"401",b"authentication",b"access denied")):
                        raise Blocked("manager_auth_required")
                    raise Blocked("manager_api_unavailable" if not payload else "manager_verify_before_retry")
                raw = bytearray()
                for chunk in response.iter_content(65536):
                    raw.extend(chunk)
                    check(len(raw) <= 4*1024*1024, "manager_response_too_large")
                data = json.loads(raw)
                check(isinstance(data,dict) and data.get("success") is not False, "manager_failed")
                return data
    except (requests.RequestException, ValueError, RecursionError) as exc:
        raise Blocked("manager_connection_lost") from exc


def status(snap):
    folder = disk.local(snap.root, "ComfyUI", "custom_nodes", NAME)
    info = dict(installed=folder.is_dir(), api=False,
                imported=dict(snap.local.imports).get(NAME.casefold(), "unconfirmed"))
    if not info["installed"]:
        return info
    info["version"] = disk.metadata(folder/"pyproject.toml", r'(?s)^\[project\][^\[]*?^version\s*=\s*["\x27]([^"\x27]+)')
    try:
        listing = request(snap, "loras/list", params={"page":1,"page_size":1})
        info["api"] = isinstance(listing.get("items"),list)
    except Blocked as exc:
        info["reason"] = str(exc)
    return info


def clean(value, limit=120):
    if not isinstance(value,str):
        return ""
    value = re.sub(r"<[^>]*>", " ", value[:4096])
    value = " ".join(value.split())
    if disk.SENSITIVE.search(value) or disk.OPAQUE.search(value) or re.search(r"(?i)([a-z]:[\\/]|file:|\\\\|/home/|/users/)",value):
        return ""
    return value[:limit]


def words(value):
    if isinstance(value,str):
        value = value.split(",")
    return [s for s in map(clean,value[:32]) if s] if isinstance(value,list) else []


def thumbnail(path):
    from PIL import Image
    for suffix in (".preview.webp",".preview.png",".preview.jpg",".webp",".png",".jpg"):
        p = path.with_suffix(suffix)
        try:
            if disk.linked(p) or not p.is_file() or p.stat().st_size > 12*1024*1024:
                continue
            with Image.open(p, formats=["JPEG","PNG","WEBP"]) as image:
                if image.width*image.height > 20000000:
                    continue
                image.thumbnail((320,320))
                buf = io.BytesIO()
                image.convert("RGB").save(buf,format="JPEG",quality=75)
                return base64.b64encode(buf.getvalue()).decode()
        except (OSError,ValueError,Image.DecompressionBombError):
            continue


def gallery(snap, digest):
    # The background batch status is global, not proof about this model.
    if not snap or not isinstance(digest,str) or not re.fullmatch("[a-fA-F0-9]{64}",digest):
        return "unknown"
    try:
        state=request(snap,"has-example-images",params={"model_hash":digest.lower()})
        if state.get("has_images") is True:
            return "local"
        if state.get("has_images") is False:
            return "not_local"
    except Blocked:
        pass
    return "unknown"


def card(path, detail=False, snap=None, digest=None):
    side = path.with_suffix(".metadata.json")
    try:
        data = json.loads(disk.read(side, 2**21))
        if not isinstance(data,dict):
            raise ValueError()
    except (ValueError,OSError,RecursionError):
        data = {}
    civ = data.get("civitai")
    civ = civ if isinstance(civ,dict) else {}
    version = civ.get("id",data.get("model_version_id"))
    result = dict(metadata=bool(data), version_id=version if type(version) is int else None,
                  title=clean(data.get("model_name") or civ.get("name")),
                  base_model=clean(data.get("base_model") or civ.get("baseModel")),
                  tags=words(data.get("tags")), triggers=words(data.get("trainedWords") or civ.get("trainedWords")))
    if detail:
        urls = []
        images = civ.get("images") or data.get("images")
        for item in images[:12] if isinstance(images,list) else []:
            url = item.get("url") if isinstance(item,dict) else None
            if isinstance(url,str) and re.fullmatch(r"https://image\.civitai\.com/[A-Za-z0-9_./=%-]{1,768}",url):
                urls.append(url)
        result.update(description=clean(data.get("modelDescription") or data.get("description") or civ.get("description"),1500),
                      preview_jpeg_base64=thumbnail(path), examples=urls,
                      gallery="links_only" if urls else "empty" if images==[] else "unknown",
                      gallery_download=gallery(snap,digest or data.get("sha256")))
    return result


def search(snap, files, args, kind, meta, issues):
    meta["manager"] = status(snap)
    query, tag, base = (args.get(k,"").casefold() for k in ("query","tag","base_model"))
    rows = [f for f in files if f.public["kind"] in KINDS and (not kind or f.public["kind"]==kind)]
    offset = args.get("offset",0)
    items = []
    pos = offset
    deadline = time.monotonic()+2
    while pos < len(rows) and len(items)<min(args.get("limit",16),32):
        if time.monotonic()>deadline or pos-offset>=512:
            issues.add("manager_page_limit")
            break
        f = rows[pos]
        pos += 1
        if not f.path.resolve().is_relative_to(f.root):
            continue
        c = card(f.path)
        if tag and tag not in {s.casefold() for s in c["tags"]}:
            continue
        if base and base != c["base_model"].casefold():
            continue
        if query not in " ".join([f.public["path"],c["title"],*c["tags"],*c["triggers"]]).casefold():
            continue
        items.append(dict(f.public,card=c))
    return dict(meta,items=items,scanned=pos-offset,total=len(rows),
                total_bytes=sum(f.public["size_bytes"] for f in rows),
                next_offset=pos if pos<len(rows) else None)


def resolve(snap,args):
    link = urlsplit(args.get("civitai_url",""))
    if link.query:
        version=int(link.query.split("=")[1])
        check(version<=9007199254740991,"invalid_version")
    else:
        version=args["version_id"]
    data = request(snap, f"loras/civitai/model/version/{version}")
    check(data.get("id")==version and (not link.query or data.get("modelId")==int(link.path.split("/")[2])),
          "unverified_version")
    kind = args["kind"]
    model_type = str((data.get("model") or {}).get("type","")).lower()
    check(model_type in ({"lora","locon"} if kind=="loras" else {KINDS[kind]}),"manager_kind_mismatch")
    candidates = [f for f in data.get("files",[]) if isinstance(f,dict) and f.get("type")=="Model"
                  and str(f.get("name")).lower().endswith(".safetensors")
                  and ("file_id" not in args or f.get("id")==args["file_id"])]
    check(len(candidates)==1,"manager_select_file")
    check(re.fullmatch(r"[^/\\:\x00-\x1f]{1,240}",candidates[0]["name"]), "invalid_metadata")
    f = candidates[0]
    name = f["name"]
    digest = f["hashes"]["SHA256"].lower()
    size = round(float(f["sizeKB"])*1024)
    check(type(f["id"]) is int and f["id"]>0 and 0<size<2**50 and
          re.fullmatch("[0-9a-f]{64}",digest) and disk.label(name)!="[hidden]", "invalid_metadata")
    return dict(folder=kind,name=name,size=size,version=version,source="lora_manager",
                sha256=digest,origin=str(f["id"]))


def transfer(task,model):
    snap = task.snapshot
    ident = hashlib.sha256((task.client+task.rid).encode()).hexdigest()[:32]
    payload = dict(model_version_id=model["version"],file_params={"id":int(model["origin"])},
                   download_id=ident,use_default_paths=True)
    result = {}
    done = threading.Event()
    def post():
        try:
            result.update(request(snap,"download-model",payload=payload))
        except Blocked as exc:
            result["failure"] = str(exc)
        finally:
            done.set()
    task.check()
    task.phase="downloading"
    threading.Thread(target=post,daemon=True).start()
    paused = False
    while not done.wait(.6):
        try:
            task.check()
        except Blocked:
            request(snap,"cancel-download-get",params={"download_id":ident})
            raise
        try:
            if task.pause.is_set()!=paused:
                command = "resume" if paused else "pause"
                request(snap,command+"-download",params={"download_id":ident})
                paused = not paused
            task.phase = "paused" if paused else "downloading"
            value = request(snap,"download-progress/"+ident).get("progress")
            if type(value) in (int,float) and 0<=value<=100:
                task.progress=min(99,int(value))
        except Blocked:
            task.phase="manager_status_unknown"
    task.check()
    if result.get("failure") in ("manager_connection_lost","manager_verify_before_retry"):
        task.phase="manager_status_unknown"
        for _ in range(60):
            task.check()
            try:
                state=request(snap,"download-progress/"+ident)
            except Blocked:
                break
            if state.get("status") not in ("progress","downloading","pending","paused"):
                break
            time.sleep(1)
        return  # Reconcile on disk, never resubmit a POST.
    check(result.get("success") is True and result.get("download_id",ident)==ident,
          result.get("failure","manager_verify_before_retry"))


def download(task,config):
    import nd_catalog
    import nd_inspection
    from nd_maintenance import fingerprint
    from nd_model_transfer import check_destination
    snap=task.snapshot
    task.phase="manager"
    info=status(snap)
    check(info["api"],info.get("reason","manager_unavailable"))
    model=resolve(snap,task.args)
    catalog,_=nd_inspection.context(snap,classes=False)
    check_destination(catalog.lookup(model))
    kind=model["folder"]
    roots=[Path(row[0]) for row in catalog.roots(kind) if Path(row[0]).is_dir()]
    free=min((shutil.disk_usage(p).free for p in roots),default=0)
    check(free>model["size"],"insufficient_space_or_unavailable")
    def scan():
        files,issues,warnings=nd_catalog.scan(catalog)
        for key,_,reasons in warnings:
            if key==kind:
                issues.update(reasons)
        check(not issues.intersection({"limit","directory_timeout"}),"model_scan_incomplete")
        return [f for f in files if f.public["kind"]==kind]
    files=scan()
    task.check()
    check(not any(card(f.path)["version_id"]==model["version"] for f in files),"model_already_exists")
    check(not any(Path(str(q.get("dest",""))).name.casefold()==model["name"].casefold() for q in config["queue"]),"download_busy")
    public=dict(model,action=task.op,executor="lora_manager",manager=info["version"],
                destination=kind+"/<manager rules>",rollback="manual_file_removal",risks=["external_model"])
    sig=fingerprint(public,snap.process_id,[str(p) for p in roots])
    if not task.expected:
        return dict(public,free_bytes=free),sig
    check(sig==task.expected,"plan_changed")
    task.size=model["size"]
    before={(f.identity,f.signature) for f in files}
    transfer(task,model)
    task.check()
    task.phase="diagnostics"
    for f in scan():
        if (f.identity,f.signature) in before or not f.path.resolve().is_relative_to(f.root):
            continue
        if f.path.stat().st_size!=model["size"]:
            continue
        with f.path.open("rb") as stream:
            sha=hashlib.file_digest(stream,"sha256").hexdigest()
        if sha!=model["sha256"]:
            continue
        meta=card(f.path,True,snap,sha)
        names=nd_inspection.RuntimeFolders(snap,[kind]).get(kind)
        relative=f.public["path"]
        visible=relative.casefold() in {n.replace("\\","/").casefold() for n in names or []}
        return dict(download_id=task.rid,progress_pct=100,executor="lora_manager",
                    diagnostics=dict(file="verified",sha256=sha,relative=relative,
                                     version_confirmed=meta["version_id"]==model["version"],
                                     metadata=meta["metadata"],triggers=bool(meta["triggers"]),
                                     cover=bool(meta["preview_jpeg_base64"]),gallery=meta["gallery"],
                                     gallery_download=meta["gallery_download"],
                                     comfyui="visible" if visible else "unknown" if names is None else "not_listed"))
    raise Blocked("manager_verify_before_retry")
