# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared generation requests. Only catalog entries or a managed editor, never raw code."""
import json
import re
import math

LABELS = {
    "comfyui_check": "Проверка заданий",
    "comfyui_input": "Передача входного файла",
    "comfyui_run": "Запуск генерации",
    "comfyui_status": "Статус задания",
    "comfyui_result": "Получение медиа",
    "comfyui_choose": "Финал по превью",
    "comfyui_cancel": "Отмена своего задания",
    "comfyui_free": "Выгрузка моделей из памяти",
}
RIGHTS = {op:"generation."+op[8:] for op in LABELS}
READ = {"comfyui_check","comfyui_status","comfyui_result"}
HELP = dict(zip(LABELS, (
    "Use prepare for an unregistered file or open graph. Returns a temporary ticket. Omit arguments to list registered assignments. With ticket, check controls and quota. Add parameters for a preview only. Use allowed control keys and model IDs.",
    "Prepare fixed input, or upload to approved role: begin (bytes,sha256), chunk (base64,offset,chunk_sha256), progress, finish or cancel with file_id. No paths.",
    "For a prepared graph use ticket, graph_sha256, iteration=1, parameters={}. For other jobs read contract first. Registered user graphs require sequential iteration from 1 (null budget means unlimited), previous_sha256 from a verified prior output after iteration 1. Use only listed parameters. Retry identical arguments only.",
    "Check your ticket, execution events, verified outputs and owner selection. Never resubmit an uncertain job.",
    "Verify stage and index, or use transfer=list, then transfer=read with file_id, offset and optional length. For approved temporary links use transfer=link. Use first, final or roundN for iteration N >= 2. MCP may return chunked=true and metadata only. Read the same ticket, stage and index with offset=0, then next_offset until null. Decode each base64 chunk (up to 256 KiB) separately. Check file.bytes and SHA-256. Resume reads without re-running generation.",
    "For a temporary graph record the selected verified file without running again. Otherwise render one final from the exact verified set. Follow owner_choice unless delegated, then assess all four previews.",
    "Halt follow-ups and request addressed cancellation only for this verified job.",
    "Request model unloading on the idle managed server after verification. May unload shared cached models.",
)))
ID = dict(type="string",pattern="^[0-9a-f]{32}$")
HASH = dict(type="string",pattern="^[0-9a-f]{64}$")
STAGE = dict(type="string", pattern=r"^(first|final|round([2-9]|[1-9][0-9]{1,14}))$")
# Keep iteration identifiers exactly representable by JSON clients.
MAX_ITERATION = 10**15 - 1
MAX_HOURS = 9_999_999


def stages(row):
    """Walk only existing reservations in numeric order, regardless of the grant."""
    if "first" in row:
        yield "first"
    yield from sorted((k for k in row if k.startswith("round") and re.fullmatch(STAGE["pattern"],k)),
                      key=lambda k:int(k[5:]))
    if "final" in row:
        yield "final"


def within(limit, count):
    return limit is None or count <= limit

INDEX = dict(type="integer",minimum=1,maximum=4)
LIMITS = {"seed":(0,2147483644),"color":(0,16777215),"colors":(4,128)}


SAMPLERS = ["euler","euler_ancestral","heun","lms","dpm_2","dpmpp_2m","dpmpp_2m_sde","dpmpp_sde","dpmpp_2s_ancestral","ddim","uni_pc","res_multistep","er_sde"]
SCHEDULES = ["normal","karras","exponential","sgm_uniform","simple","ddim_uniform","beta","linear_quadratic","kl_optimal"]
MAX_FILE = 32*1024*1024
CHUNK = 256*1024
FIELDS = {k:dict(type="integer",minimum=a,maximum=b) for k,(a,b) in LIMITS.items()}
FIELDS.update(seed=dict(type="integer",minimum=0,maximum=9007199254740991),
              steps=dict(type="integer",minimum=1,maximum=100),
              cfg=dict(type="number",minimum=0,maximum=30),
              denoise=dict(type="number",minimum=0,maximum=1),
              sampler_name=dict(type="string",enum=SAMPLERS),
              scheduler=dict(type="string",enum=SCHEDULES))
for field in ("positive","negative"):
    FIELDS[field] = dict(type="string",maxLength=4096)
for field in ("width","height"):
    FIELDS[field] = dict(type="integer",minimum=64,maximum=4096,multipleOf=8)
for field in ("model","lora","vae","encoder","encoder2","upscaler"):
    FIELDS[field] = dict(type="string",minLength=1,maxLength=255)
for field in ("strength_model","strength_clip"):
    FIELDS[field] = dict(type="number",minimum=-2,maximum=2)


FIELDS.update(multi_variant=dict(type="boolean"),control_strength=dict(type="number",minimum=0,maximum=1),
              ratio=dict(type="string",enum=["custom","1:1","2:3","3:2","9:16","16:9","4:3","3:4","4:5","5:4"]),
              loras=dict(type="array",maxItems=64,items=dict(type="object",additionalProperties=False,
                  required=["name","on","sm","sc"],properties=dict(name=FIELDS["lora"],on=dict(type="boolean"),
                  sm=FIELDS["strength_model"],sc=FIELDS["strength_clip"]))))
DYNAMIC=r"^p[0-9:]{1,128}__[a-z0-9_]{1,32}$"
PARAMETERS=dict(type="object",properties=FIELDS,patternProperties={DYNAMIC:{"type":["string","integer","number"]}},
                additionalProperties=False,maxProperties=128)


def value_ok(field,value):
    if re.fullmatch(DYNAMIC,field):
        field=field.split("__",1)[1]
    if field=="multi_variant":
        return type(value)==bool
    if field=="loras":
        return isinstance(value,list) and len(value)<=64 and all(
            isinstance(r,dict) and set(r)=={"name","on","sm","sc"} and type(r["on"])==bool and
            value_ok("lora",r["name"]) and all(value_ok("strength_model",r[k]) for k in ("sm","sc"))
            for r in value)
    spec = FIELDS.get(field)
    if not spec:
        return False
    if spec["type"]=="string":
        return (isinstance(value,str) and spec.get("minLength",0)<=len(value)<=spec.get("maxLength",255)
                and not re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]",value)
                and ("enum" not in spec or value in spec["enum"]))
    return (type(value) in ((int,) if spec["type"]=="integer" else (int,float))
            and spec["minimum"]<=value<=spec["maximum"] and math.isfinite(value)
            and ("multipleOf" not in spec or value%spec["multipleOf"]==0))


CHANGE=dict(type="object",required=["node","parameter","value"],additionalProperties=False,
            properties=dict(node=dict(type="string",minLength=1,maxLength=512),
                            parameter=dict(type="string",minLength=1,maxLength=192),
                            value=dict(type=["string","number","boolean"],maxLength=48000)))
PREPARE=dict(type="object",additionalProperties=False,required=["id","version","output"],
    oneOf=[{"required":["path"]},{"required":["active"]}],
    properties=dict(id=ID,version=HASH,output=dict(type="string",minLength=1,maxLength=512),
        path=dict(type="string",minLength=1,maxLength=512),active=dict(type="boolean",enum=[True]),
        changes=dict(type="array",maxItems=128,items=CHANGE),wait_for_choice=dict(type="boolean"),
        auto_editor=dict(type="boolean")),
    description="Use path or active=true, version and output node ID (auto for a unique output). For saved files auto_editor=true permits opening a separate copy if conversion requires the frontend. No queue submission.")


def valid_prepare(p):
    if not isinstance(p,dict) or not set(PREPARE["required"])<=p.keys()<=PREPARE["properties"].keys():
        return False
    if "auto_editor" in p and ("path" not in p or type(p["auto_editor"]) is not bool):
        return False
    if ("path" in p)==("active" in p) or p.get("active",True) is not True or type(p.get("wait_for_choice",False))!=bool:
        return False
    def text(v,n):
        return isinstance(v,str) and 0<len(v)<=n and not re.search(r"[\x00-\x1f\ud800-\udfff]",v)
    if not (text(p["id"],32) and re.fullmatch(ID["pattern"],p["id"]) and
            text(p["version"],64) and re.fullmatch(HASH["pattern"],p["version"]) and
            text(p["output"],512) and text(p.get("path","active"),512)):
        return False
    changes=p.get("changes",[])
    if not isinstance(changes,list) or len(changes)>128:
        return False
    for entry in changes:
        if not isinstance(entry,dict) or entry.keys()!=CHANGE["properties"].keys():
            return False
        v=entry["value"]
        if (not text(entry["node"],512) or not text(entry["parameter"],192) or
                type(v) not in (str,int,float,bool) or isinstance(v,str) and (len(v)>48000 or "\x00" in v)):
            return False
    try:
        return len(json.dumps(p,allow_nan=False,ensure_ascii=False).encode())<=60000
    except ValueError:
        return False


def schema(op):
    props = dict(ticket=ID)
    if op=="comfyui_check":
        props.update(parameters=PARAMETERS,prepare=PREPARE)
    if op == "comfyui_run":
        props.update(graph_sha256=HASH,parameters=PARAMETERS,
                     iteration=dict(type="integer",minimum=1,maximum=MAX_ITERATION),previous_sha256=HASH,
                     reuse_image=dict(type="boolean"))
    if op in ("comfyui_result","comfyui_cancel"):
        props["stage"] = STAGE
    if op in ("comfyui_choose","comfyui_result"):
        props["index"] = INDEX if op=="comfyui_choose" else dict(INDEX,maximum=480)
    if op == "comfyui_choose":
        props["set_id"] = HASH
    if op in ("comfyui_result","comfyui_input"):
        props.update(offset=dict(type="integer",minimum=0,maximum=2**40-1),file_id=ID)
        if op=="comfyui_input":
            props.update(transfer=dict(type="string",enum=["begin","chunk","progress","cancel","finish","reuse"]),
                role=dict(type="string",pattern="^[0-9]{1,12}(?::[0-9]{1,12}){0,8}$"),bytes=dict(type="integer",minimum=1,maximum=2**40),
                sha256=HASH,chunk_sha256=HASH,base64=dict(type="string",maxLength=43692))
        else:
            props.update(transfer=dict(type="string",enum=["list","read","link"]),
                         length=dict(type="integer",minimum=1,maximum=CHUNK),link_id=ID)
        return dict(type="object",properties=props,required=["ticket"],additionalProperties=False)
    required = [k for k in props if k not in ("iteration","previous_sha256","reuse_image","offset")]
    return dict(type="object",properties=props,required=[] if op=="comfyui_check" else required,
                additionalProperties=False)


def valid(op,args):
    if op not in RIGHTS or not isinstance(args,dict):
        return False
    if op=="comfyui_check" and "prepare" in args:
        return args.keys()=={"prepare"} and valid_prepare(args["prepare"])
    if not args and op=="comfyui_check":
        return True
    if op=="comfyui_check" and args and "ticket" not in args:
        return False
    fields = schema(op)["properties"]
    if args.keys()-fields.keys() or not set(schema(op)["required"])<=args.keys():
        return False
    if op in ("comfyui_result","comfyui_input"):
        action=args.get("transfer")
        if "transfer" in args:
            if not isinstance(action,str) or action not in fields["transfer"]["enum"]:
                return False
            keys=set(("ticket","transfer"))
            if op=="comfyui_input":
                keys.add("role")
                keys.update(("bytes","sha256") if action=="begin" else ("file_id",))
                if action=="chunk":
                    keys.update(("offset","base64","chunk_sha256"))
            elif action=="list":
                keys.update(args.keys() & {"offset","length"})
            else:
                keys.add("file_id")
                if action=="read":
                    keys.add("offset")
                    keys.update(args.keys() & {"length","link_id"})
            if args.keys()!=keys:
                return False
            for key,val in args.items():
                spec=fields[key]
                if spec["type"]=="integer":
                    if type(val)!=int or not spec["minimum"]<=val<=spec["maximum"]:
                        return False
                elif not isinstance(val,str) or ("pattern" in spec and not re.fullmatch(spec["pattern"],val)):
                    return False
            return "base64" not in args or 0<len(args["base64"])<=43692
        if op=="comfyui_input" and args.keys()!={"ticket"}:
            return False
        if op=="comfyui_result" and args.keys()-{"offset"}!={"ticket","stage","index"}:
            return False
    if op=="comfyui_run":
        step=args.get("iteration",1)
        if type(step)!=int or not 1<=step<=MAX_ITERATION or (step>1)!=("previous_sha256" in args):
            return False
        if "reuse_image" in args and (step==1 or type(args["reuse_image"])!=bool):
            return False
    for name,value in args.items():
        if name in ("iteration","reuse_image"):
            continue
        if name=="offset":
            if type(value)!=int or not 0<=value<2**40:
                return False
            continue
        if name=="parameters" and ("iteration" in args or op=="comfyui_check"):
            if not isinstance(value,dict) or len(value)>128 or not all(isinstance(k,str) and value_ok(k,v) for k,v in value.items()):
                return False
            continue
        if name=="parameters":
            if not isinstance(value,dict) or len(value)!=1:
                return False
            k,v = next(iter(value.items()))
            if k not in LIMITS or type(v)!=int or not LIMITS[k][0]<=v<=LIMITS[k][1]:
                return False
        elif name=="stage":
            if not isinstance(value,str) or not re.fullmatch(STAGE["pattern"],value):
                return False
        elif name=="index":
            if type(value)!=int or not 1<=value<=fields["index"]["maximum"]:
                return False
        elif not isinstance(value,str) or not re.fullmatch(fields[name]["pattern"],value):
            return False
    return True
