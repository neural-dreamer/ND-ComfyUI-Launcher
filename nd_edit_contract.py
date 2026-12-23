# SPDX-License-Identifier: GPL-3.0-or-later
"""Portable graph editing contract. No Qt or server imports."""
import json
import re

HELP=("Edit ComfyUI workflow copies. edit needs id (32 lowercase hex), optional path or active=true with version, "
      "operations and optional show=true. Default save creates a new JSON. Modes preview, save, open, replace, undo, read, editor_open (id only, opens managed browser). Import installed template using template + version with save and optional show. "
      "Use op add/note (id,type,pos,size,widgets,inputs,outputs), move, style, set, connect/disconnect "
      "(source,out,target,in), remove, group or subgraph (nodes,title). For a verified Director MP4 use "
      "timeline_add (id=H3Timeline node, ticket, file_id from comfyui_result list) alone on a copy. No queue.")
RIGHTS=("graph.edit","graph.overwrite","editor.open","graph.local")
STR={"type":"string"}
ID=dict(type="string",pattern="^[a-f0-9]{32}$")
HASH=dict(type="string",pattern="^[a-f0-9]{64}$")
FLAG={"type":"boolean"}
INT={"type":"integer","minimum":0}
PAIR=dict(type="array",minItems=2,maxItems=2,items={"type":"number"})
PORT=dict(type="array",items=dict(type="object",properties=dict(name=STR,type=STR),required=["name","type"],additionalProperties=False))
OPS={
    "timeline_add":"id ticket file_id",
    "add":"id type pos size title widgets inputs outputs color bgcolor",
    "note":"id pos size title text color bgcolor",
    "move":"id pos size","style":"id color bgcolor title size",
    "set":"id index value","connect":"source out target in","disconnect":"target in",
    "remove":"id","group":"nodes title color","subgraph":"nodes id title pos size color bgcolor"}
OP=dict(type="object",required=["op"],additionalProperties=False,properties={
    "op":dict(type="string",enum=list(OPS)),"id":INT,"type":STR,"pos":PAIR,"size":PAIR,
    "ticket":ID,"file_id":ID,
    "title":STR,"text":STR,"color":STR,"bgcolor":STR,"widgets":{"type":"array"},
    "inputs":PORT,"outputs":PORT,"index":INT,"value":{},"source":INT,"target":INT,"out":INT,"in":INT,
    "nodes":dict(type="array",items=INT,minItems=1,uniqueItems=True)})
SCHEMA=dict(type="object",properties=dict(edit=dict(type="object",description=HELP,required=["id"],
    additionalProperties=False,properties=dict(id=ID,mode=dict(type="string",enum=["save","open","preview","replace","undo","read","editor_open"]),
    path=STR,template=STR,active=FLAG,version=HASH,title=STR,show=FLAG,local=FLAG,previous=ID,offset=INT,
    operations=dict(type="array",items=OP,maxItems=500)))),required=["edit"],additionalProperties=False)


def valid(args):
    if not isinstance(args,dict) or args.keys()!={"edit"}:
        return False
    p=args["edit"]
    keys=SCHEMA["properties"]["edit"]["properties"]
    if not isinstance(p,dict) or p.keys()-keys.keys() or not re.fullmatch(ID["pattern"],str(p.get("id",""))) or not isinstance(p["id"],str):
        return False
    mode=p.get("mode","save")
    if mode not in keys["mode"]["enum"] or any(type(p.get(k,False))!=bool for k in ("active","show","local")):
        return False
    if mode=="editor_open":
        return set(p)=={"id","mode"}
    if "template" in p and (mode not in ("preview","save") or "active" in p or "path" in p
                            or not isinstance(p["template"],str) or not 1<=len(p["template"])<=255):
        return False
    if "active" in p and (not p["active"] or "path" in p):
        return False
    if any(not isinstance(p[k],str) or not 1<=len(p[k])<=512 for k in ("title","path","version","previous") if k in p):
        return False
    if ("path" in p or "active" in p or "template" in p)!=("version" in p) or "version" in p and not re.fullmatch(HASH["pattern"],p["version"]):
        return False
    if mode in ("open","replace","read") and "path" not in p:
        return False
    if mode=="preview" and ("show" in p or "local" in p):
        return False
    if mode=="undo":
        return not p.keys()-{"mode","id","previous"} and bool(re.fullmatch(ID["pattern"],p.get("previous","")))
    if "previous" in p or "offset" in p and (mode!="read" or type(p["offset"])!=int or p["offset"]<0):
        return False
    if mode in ("read","open") and p.keys()-{"mode","id","path","version","offset","local"}:
        return False
    ops=p.get("operations",[])
    if not isinstance(ops,list) or len(ops)>500 or mode=="replace" and not ops:
        return False
    for a in ops:
        if not isinstance(a,dict) or not isinstance(a.get("op"),str) or a["op"] not in OPS or a.keys()-{"op",*OPS[a["op"]].split()}:
            return False
        if a["op"]=="timeline_add":
            if (len(ops)!=1 or mode not in ("save","preview","replace") or not (p.get("active") or p.get("path"))
                    or type(a.get("id")) is not int or a["id"]<0
                    or any(not isinstance(a.get(k),str) or not re.fullmatch(ID["pattern"],a[k])
                           for k in ("ticket","file_id"))):
                return False
    try:
        return len(json.dumps(args,allow_nan=False,ensure_ascii=False).encode())<=64000
    except (ValueError,TypeError,RecursionError):
        return False


def scopes(p):
    mode=p.get("mode")
    rights=[]
    if any(a.get("op")=="timeline_add" for a in p.get("operations",[])):
        rights.append("generation.result")
    if mode=="editor_open":
        return ["editor.open"]
    if p.get("template"):
        rights+=["workflows.read","graph.text"]
    if p.get("path") or p.get("active"):
        rights+=["editor.read" if p.get("active") else "graph.read","graph.text"]
    if mode in ("replace","undo"):
        rights.append("graph.overwrite")
    if mode=="open" or p.get("show"):
        rights.append("editor.open")
    if p.get("local"):
        rights.append("graph.local")
    return rights
