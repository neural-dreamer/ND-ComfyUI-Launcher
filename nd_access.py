# SPDX-License-Identifier: GPL-3.0-or-later
"""Local owner policy for catalog assignments. No paths or graph fragments from clients."""
import copy
from datetime import datetime, timezone
import json
import math
import re
import time

import nd_generation_contract as gc
from nd_graphs import digest, require, Refused

PRESETS=("prompt","image","creative","test")
GROUPS=("prompt","size","sampling","models","variants","other")


def preset(fields, name):
    groups={"prompt":{"prompt"},"image":{"prompt","size","sampling","variants"},
            "creative":set(GROUPS)-{"other"},"test":set(GROUPS)}
    return [k for k,c in fields.items() if c["group"] in groups[name]]


def day(ts):
    return datetime.fromtimestamp(ts,timezone.utc).date()


def usage(row,now=None):
    today=day(time.time() if now is None else now)
    return sum(1 for ts,event in row["events"] if re.fullmatch(r"(first|round\d+)_reserved",event) and day(ts)==today)


def describe(doc,graph):
    from nd_user_graph import MODELS
    fields=copy.deepcopy(doc["controls"])
    moss=doc["source"]=="nd-moss"
    def add(key,node,field,**kw):
        fields[key]=dict(gc.FIELDS[key],node=node,input=field,**kw)
    def args(k):
        return graph[k]["inputs"]
    if moss:
        for k in ("width","height"):
            add(k,"10005","state",default=doc["fixed"][k],multipleOf=32)
        add("ratio","10005","state",default="custom")
        for k,n in (("steps","10139"),("cfg","10140"),("control_strength","9309")):
            s=json.loads(args(n)["state"])
            add(k,n,"state",minimum=max(gc.FIELDS[k]["minimum"],s["min"]),
                maximum=min(gc.FIELDS[k]["maximum"],s["max"]),step=s["step"],origin=s["min"],default=s["value"])
        add("multi_variant","10163","multi_variant",default=args("10163")["multi_variant"])
        for k,f in (("model","model_name"),("encoder","clip_name"),("vae","vae_name"),("lora","lora_name")):
            n={"model":"165:164","encoder":"165:162","vae":"165:163","lora":"165:10024"}[k]
            add(k,n,f,default=args(n)[f])
        add("strength_model","165:10024","strength_model",default=args("165:10024")["strength_model"])
        stack=json.loads(args("10125")["stack"])
        add("loras","10125","stack",default=[{k:r[k] for k in ("name","on","sm","sc")} for r in stack])
        for k in ("sampler_name","scheduler","denoise"):
            targets=[n for n,v in graph.items() if v["class_type"] in ("KSampler","KSamplerSelect")
                     and k in args(n) and not isinstance(args(n)[k],list)]
            if targets:
                add(k,targets[0],k,default=args(targets[0])[k],targets=targets)
    for key,c in fields.items():
        node,field=c["node"],c["input"]
        alias=c.get("alias",key)
        folder=("diffusion_models" if moss and key=="model" else "loras" if key=="loras"
                else MODELS[field][1] if field in MODELS else None)
        if folder:
            c["folder"]=folder
        c.update(id=node+"."+field+("."+key if field=="state" else ""),
                 title=graph[node]["class_type"],group=(
                     "prompt" if alias in ("positive","negative") else "size" if alias in ("width","height","ratio")
                     else "models" if folder or alias.startswith("strength") else "variants" if key=="multi_variant"
                     else "sampling" if alias in ("steps","cfg","seed","sampler_name","scheduler","denoise") else "other"),
                 unit="px" if alias in ("width","height") else "")
        c["depends_on"]=[x for x in ("width","height","ratio") if x!=key and x in fields] if c["group"]=="size" else []
        if "default" not in c and c["group"]!="prompt":
            c["default"]=args(node)[field]
    if moss:
        for k,c in fields.items():
            if c["input"] in ("stack","state","multi_variant"):
                c["adapter"]=c["title"]
            if k=="multi_variant":
                c["counts"]=[1,4]
    for key,c in fields.items():
        routes=c.get("targets",[c["node"]])
        c["consumers"]=[n+"."+f for n,node in graph.items() for f,v in node["inputs"].items()
                        if isinstance(v,list) and v[0] in routes]
    return fields


def locked_fields(graph,fields):
    known={(target,c["input"]) for c in fields.values() for target in c.get("targets",[c["node"]])}
    for k,n in graph.items():
        if k.startswith("nd_"):
            continue
        for f,v in n["inputs"].items():
            if (k,f) in known:
                continue
            if isinstance(v,list):
                reason="← "+str(v[0])+" ["+str(v[1])+"]"
            elif f in ("state","stack","layout","block","names") or isinstance(v,dict):
                reason="opaque"
            elif n["class_type"]=="LLMTextProcessor":
                reason="inactive"
            else:
                reason="fixed"
            yield k+"."+f,n["class_type"],reason


def models(root,folders):
    from nd_catalog import scan
    from nd_user_graph import Catalog
    if not folders:
        return {}
    rows,_,_=scan(Catalog(root/"ComfyUI"))
    out={f:{} for f in folders}
    duplicates=set()
    for file in rows:
        item=file.public
        folder=item["kind"]
        name=item["path"].replace("/","\\")
        if folder not in out or not name.lower().endswith((".safetensors",".sft",".pth" if folder=="upscale_models" else ".safetensors")):
            continue
        if name in out[folder]:
            duplicates.add((folder,name))
        out[folder][name]=dict(id=item["model_id"],bytes=item["size_bytes"])
    for folder,name in duplicates:
        del out[folder][name]
    return out


def authorize(fields,policy):
    """Owner selection is a snapshot. Never grant new fields or files via a wildcard."""
    allowed=policy["keys"]
    require(isinstance(allowed,list) and set(allowed)<=fields.keys(),"unknown_field")
    for key in allowed:
        c=fields[key]
        bounds=policy.get("bounds",{}).get(key)
        if bounds:
            lo,hi=bounds
            require(c["type"] in ("integer","number") and
                    all(type(v) in (int,float) and math.isfinite(v) for v in bounds)
                    and c["minimum"]<=lo<=hi<=c["maximum"],"invalid_limits")
            c.update(minimum=lo,maximum=hi)
        if c.get("folder") and key in policy.get("choices",{}):
            options=policy["choices"][key]
            if key!="loras" and c.get("default") not in options:
                c.pop("default",None)
            c["catalog"]=options
            if key!="loras":
                c["enum"]=list(options)
            else:
                c["default"]=[r for r in c["default"] if r["name"] in options]
    return {k:fields[k] for k in allowed}


def seal(root,doc,graph,policy):
    fields=describe(doc,graph)
    selected=authorize(fields,policy)
    index=models(root,{s["folder"] for s in selected.values() if s.get("folder")})
    choices={}
    for k,s in selected.items():
        if not s.get("folder"):
            continue
        catalog=index[s["folder"]]
        chosen=policy.get("choices",{}).get(k)
        if chosen is None:
            chosen=([r["name"] for r in s["default"] if r["on"]] if k=="loras" else s.get("enum",[s["default"]]))
        require(chosen or k=="loras","invalid_choice_"+k)
        require(all(n in catalog for n in chosen),"model_changed_"+k)
        if isinstance(chosen,dict):
            require(all(chosen[n]["id"]==catalog[n]["id"] for n in chosen),"model_changed_"+k)
        choices[k]={n:catalog[n] for n in chosen}
    return dict(keys=list(selected),bounds={k:v for k,v in policy.get("bounds",{}).items() if k in selected},
                choices=choices,ids={k:c["id"] for k,c in selected.items()})


def project(doc,graph,policy):
    fields=authorize(describe(doc,graph),policy)
    require(all(s["id"]==policy["ids"][k] for k,s in fields.items()),"field_changed")
    result=dict(doc,controls=fields,nd_ui=[k for k in doc["nd_ui"] if k in fields])
    result.pop("fixed",None)
    return result


def validate_value(key,c,v):
    require(gc.value_ok(c.get("alias",key),v),"invalid_"+key)
    if "minimum" in c:
        require(c["minimum"]<=v<=c["maximum"],"limit_"+key)
        if "multipleOf" in c:
            require(v%c["multipleOf"]==0,"invalid_"+key)
        if c.get("step"):
            ticks=(v-c.get("origin",0))/c["step"]
            require(abs(ticks-round(ticks))<1e-7,"invalid_"+key)
    if "enum" in c:
        require(v in c["enum"],"invalid_choice_"+key)


def prepare(root,doc,graph,policy,params):
    """Compile a one-run copy. The local UI, REST preview and submit use the same checks."""
    from nd_user_graph import Catalog, model_stamp, validate_sizes
    fields=doc["controls"]
    require(params.keys()<=fields.keys(),"field_not_allowed")
    out=copy.deepcopy(graph)
    moss=doc["source"]=="nd-moss"
    output=doc["output"].copy()
    def args(k):
        return out[k]["inputs"]
    def put(node,k,v):
        args(node)[k]=json.dumps(v,ensure_ascii=False,separators=(",",":"))
    def value(k):
        return params.get(k,fields[k].get("default"))
    def resolve(k,v):
        choices=policy["choices"][k]
        return next((n for n,r in choices.items() if r["id"]==v),v)
    edited={}
    for k,v in params.items():
        c=fields[k]
        node,field=c["node"],c["input"]
        if c.get("folder") and k!="loras":
            v=resolve(k,v)
        validate_value(k,c,v)
        edited[k]=v
        if not moss:
            args(node)[field]=float(v) if c["type"]=="number" else v
        elif k in ("width","height","ratio"):
            continue
        elif k=="multi_variant":
            args(node)[field]=args("nd_vals_10163")[field]=v
            output["batch"]=4 if v else 1
        elif field=="state":
            state=json.loads(args(node)[field])
            state["value"]=v
            put(node,field,state)
        elif k=="loras":
            stack=[]
            original={r["name"]:r for r in json.loads(args(node)[field])}
            for r in v:
                name=resolve(k,r["name"])
                require(name in c["catalog"],"invalid_lora")
                stack.append(dict(r,name=name,link=r["sm"]==r["sc"],words=original.get(name,{}).get("words",[])))
            put(node,field,stack)
        else:
            for target in c.get("targets",[node]):
                args(target)[field]=v
    if moss:
        state=json.loads(args("10005")["state"])
        w,h=(params.get(k,output[k]) for k in ("width","height"))
        if "ratio" in params and params["ratio"]!="custom":
            require("width" in fields and "height" in fields,"dimensions_not_allowed")
            a,b=map(int,params["ratio"].split(":"))
            if "width" in params or "height" in params:
                if "width" not in params:
                    w=h*a//b
                if "height" not in params:
                    h=w*b//a
                require(w*b==h*a,"ratio_conflict")
            else:
                unit=32*max(1,round(max(w,h)/(max(a,b)*32)))
                w,h=a*unit,b*unit
        for k,x in (("width",w),("height",h)):
            if k in fields:
                validate_value(k,fields[k],x)
        if (w,h)!=(output["width"],output["height"]):
            state.update(custom=f"{w}:{h}",long=max(w,h))
            put("10005","state",state)
            output.update(width=w,height=h)
    else:
        validate_sizes(out)
    for k in policy["bounds"]:
        if k not in ("width","height") or not moss:
            validate_value(k,fields[k],value(k))
    manifest={}
    chosen=policy["choices"]
    if chosen:
        catalog=Catalog(root/"ComfyUI")
        index=models(root,{fields[k]["folder"] for k in chosen})
        for k,choices in chosen.items():
            c=fields[k]
            v=args(c["node"])[c["input"]]
            folder=c["folder"]
            active=[r["name"] for r in json.loads(v) if r["on"]] if k=="loras" else [v]
            for name in active:
                require(name in choices and index[folder].get(name)==choices[name],"model_changed_"+k)
                model_stamp(catalog,folder,name)
                item=choices[name]
                manifest[item["id"]]=item["bytes"]
    changes={k:v if fields[k]["group"]!="prompt" else {"characters":len(v)} for k,v in edited.items()}
    count=output.get("batch",sum(args(n)["batch_size"]-1 for n in graph if graph[n]["class_type"]=="EmptyImage")+len(output["nodes"]))
    summary=dict(changes=changes,outputs=count,models=list(manifest),model_bytes=sum(manifest.values()))
    if moss:
        summary.update(width=w,height=h,output_tensor_bytes=w*h*count*12)
    require(not moss or 1<=count<=4,"invalid_batch")
    return dict(doc,output=output),out,summary


def baseline(doc,graph):
    stamps={k:digest([c,graph[c["node"]]["inputs"][c["input"]]]) for k,c in describe(doc,graph).items()}
    return dict(graph=doc["graph_sha256"],models=doc["local_models"],fields=stamps)


def diff(old,doc,graph):
    now=baseline(doc,graph)
    before=old.get("fields",{})
    after=now["fields"]
    return dict(added=sorted(after.keys()-before.keys()),removed=sorted(before.keys()-after.keys()),
                changed=sorted(k for k in after.keys() & before.keys() if after[k]!=before[k]),
                graph=now["graph"]!=old.get("graph"),models=now["models"]!=old.get("models"))


def schema_spec(objects,kind,key):
    inputs=objects.get(kind,{}).get("input",{})
    return inputs.get("required",{}).get(key) or inputs.get("optional",{}).get(key)


def live_fields(doc,server):
    objects=getattr(server,"objects",{})
    for c in doc["controls"].values():
        spec=schema_spec(objects,c["title"],c["input"])
        if not spec or c["input"] in ("state","stack"):
            continue
        opts=spec[1] if len(spec)>1 and isinstance(spec[1],dict) else {}
        if spec[0] in ("INT","FLOAT") and "minimum" in c:
            c["minimum"]=max(c["minimum"],opts.get("min",c["minimum"]))
            c["maximum"]=min(c["maximum"],opts.get("max",c["maximum"]))
            require(c["minimum"]<=c["maximum"],"schema_changed_"+c["id"])
        choices=spec[0] if isinstance(spec[0],list) else opts.get("options")
        if choices is not None and "enum" in c:
            c["enum"]=[v for v in c["enum"] if v in choices]
            if "catalog" in c:
                c["catalog"]={n:r for n,r in c["catalog"].items() if n in c["enum"]}


def validate_live(server,doc,candidate):
    objects=getattr(server,"objects",{})
    if doc["source"]=="nd-moss":
        from nd_ndui import check_live
        _,server.replacements=check_live(candidate,objects)
        return
    live_fields(doc,server)
    for k,c in doc["controls"].items():
        validate_value(k,c,candidate[c["node"]]["inputs"][c["input"]])
