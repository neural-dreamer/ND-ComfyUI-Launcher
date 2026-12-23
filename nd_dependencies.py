# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only model provenance for UI and API graphs. Never import graph code."""
from collections import deque
from copy import deepcopy
from functools import lru_cache
import json
import re

import nd_modelpaths as mp
import nd_ndui as nd
import nd_wfinstall as wf
from nd_graphs import Refused
import nd_workflow_downloads as downloads

ACTIVE = ("required", "enabled")
ROLES = ACTIVE + ("uncertain", "disabled", "alternative", "documentation")
LOADERS = {
    "CheckpointLoaderSimple": ("checkpoints", "ckpt_name"),
    "CheckpointLoader": ("checkpoints", "ckpt_name"),
    "UNETLoader": ("diffusion_models", "unet_name"),
    "DiffusionModelLoaderKJ": ("diffusion_models", "model_name"),
    "CLIPLoader": ("text_encoders", "clip_name"),
    "DualCLIPLoader": ("text_encoders", "clip_name1", "clip_name2"),
    "TripleCLIPLoader": ("text_encoders", "clip_name1", "clip_name2", "clip_name3"),
    "VAELoader": ("vae", "vae_name"),
    "LoraLoader": ("loras", "lora_name"),
    "LoraLoaderModelOnly": ("loras", "lora_name"),
    "CLIPVisionLoader": ("clip_vision", "clip_name"),
    "ControlNetLoader": ("controlnet", "control_net_name"),
    "UpscaleModelLoader": ("upscale_models", "model_name"),
    "DownloadAndLoadDepthAnythingV2Model": ("depthanything", "model"),
    "LLMTextProcessor": ("LLM", "model", "mmproj", "mtp"),
}
SINKS = nd.OUTPUT_CLASSES | {"SaveImage", "PreviewImage", "SaveVideo", "SaveAudio", "SaveAnimatedWEBP"}
SWITCHES = {"ComfySwitchNode", "NDMultiSwitch", "NDOnOff"}


def widgets(node):
    kind = node["type"]
    names = nd.WIDGETS.get(kind, "").split()
    if not names and kind in LOADERS:
        names = LOADERS[kind][1:]
    if kind in ("PrimitiveNode", "PrimitiveString", "PrimitiveBoolean"):
        names = ["value"]
    if kind == "CheckpointLoader":
        names = ["_", "ckpt_name"]
    values = node.get("widgets_values") or []
    if isinstance(values,dict):
        return {k:values[k] for k in names if k in values}
    return {f:v for f,v in zip(names,values) if f != "_"}


def read_graph(raw):
    index = dict(nodes={}, proxies={}, widgets=widgets)
    if wf.is_api_workflow(raw):
        if len(raw)>2048:
            raise Refused("expansion_limit")
        for k,n in raw.items():
            index["nodes"][k] = dict(type=n["class_type"], properties=n.get("properties"))
        return raw,index
    graph = nd.expand(raw, inspection=index)
    return graph,index


def is_moss(graph):
    if "10163" not in graph or graph["10163"]["class_type"]!="NDVariantPreviewSelector":
        return False
    try:
        return nd.topology(nd.extensions(deepcopy(graph))) == nd.MOSS_TOPOLOGY
    except (Refused,ValueError,TypeError,KeyError,IndexError,AttributeError,RecursionError):
        return False


def data(value):
    if isinstance(value,str):
        return json.loads(value)
    return value


def wire(v):
    return (isinstance(v,list) and len(v)==2 and type(v[0]) in (str,int)
            and type(v[1]) is int and 0<=v[1]<512)


class Routes:
    """Resolve literal switches only. Keep unresolved alternatives indeterminate."""
    def __init__(self, graph, nodes):
        self.graph = graph
        self.nodes = nodes
        self.visiting = set()
        self.resolve = lru_cache(maxsize=4096)(self._resolve)

    def value(self,v):
        if wire(v):
            return self.resolve(str(v[0]),v[1])
        return v if isinstance(v,(bool,int,str)) else None

    def _resolve(self,key,port):
        if key not in self.graph or key in self.visiting or len(self.visiting)>48:
            return None
        self.visiting.add(key)
        try:
            node = self.graph[key]
            kind, a = node["class_type"], node["inputs"]
            if self.nodes[key].get("mode",0) != 0:
                return None
            if kind in ("PrimitiveBoolean","PrimitiveNode","PrimitiveString","PrimitiveInt"):
                return self.value(a.get("value"))
            if kind == "CustomCombo":
                return a.get("choice")
            if kind == "Reroute":
                return self.value(next(iter(a.values()),None))
            if kind == "NDUnpack":
                name = data(a["names"])[port]
                source = a["params"]
                if not wire(source):
                    return None
                parent = self.graph[str(source[0])]
                if parent["class_type"] == "NDPack":
                    params = parent["inputs"]
                    for entry in data(params["names"]):
                        if entry["name"] == name:
                            return self.value(params.get(entry["slot"]))
                if name=="enabled" and parent["class_type"]=="NDUnpack":
                    p = parent["inputs"]
                    label = data(p["names"])[source[1]]
                    match = re.fullmatch(r"Image ([1-9][0-9]?) Parameters",label)
                    loader = self.graph[str(p["params"][0])]
                    if match and loader["class_type"]=="NDLoadImages":
                        return data(loader["inputs"]["state"])["blocks"][int(match[1])-1]["enabled"]
            if kind in SWITCHES:
                flag = self.flag(node)
                if type(flag) is bool:
                    if kind=="NDOnOff":
                        return self.value(a.get("value")) if flag else False
                    field = "on_"+str(flag).lower() if kind=="ComfySwitchNode" else str(flag).lower()+"_"+str(port+1)
                    return self.value(a.get(field))
            if kind == "Any Switch (rgthree)":
                if a and all(self.value(v) is False for v in a.values()):
                    return False
            if kind=="ImageExists" and port==1 and self.value(a.get("image")) is False:
                return False
            if kind in ("Basic data handling: CastToBoolean","Basic data handling: Boolean Not","ComfyNotNode"):
                val = self.value(a.get("input",a.get("value")))
                if type(val) is bool:
                    return val if kind.endswith("CastToBoolean") else not val
            if kind in ("ComfyAndNode","ComfyOrNode","Basic data handling: Boolean And","Basic data handling: Boolean Or"):
                vals = [self.value(v) for v in a.values()]
                decisive = kind in ("ComfyOrNode","Basic data handling: Boolean Or")
                if any(v is decisive for v in vals):
                    return decisive
                if vals and all(type(v) is bool for v in vals):
                    return not decisive
        except (ValueError,TypeError,AttributeError,IndexError,KeyError):
            return None
        finally:
            self.visiting.remove(key)
        return None

    def flag(self,node):
        field = "switch" if node["class_type"]=="ComfySwitchNode" else "condition"
        return self.value(node["inputs"].get(field))

    def classify(self,objects, uncertain=()):
        # Walk backwards from output nodes. A shared active path wins over a disabled one.
        roots = [k for k,n in self.graph.items() if n["class_type"] in SINKS or
                 (objects or {}).get(n["class_type"],{}).get("output_node")]
        referenced = {str(v[0]) for n in self.graph.values() for v in n["inputs"].values() if wire(v)}
        ends = [k for k in self.graph if k not in referenced and k not in roots]
        queue = deque((k,2,None) for k in roots)
        queue.extend((k,1 if roots else 2,None) for k in ends)
        ranks = {}
        self.gates = {}
        while queue:
            k,rank,gate = queue.popleft()
            if k not in self.graph:
                continue
            node = self.graph[k]
            kind = node["class_type"]
            mode = self.nodes[k].get("mode",0)
            if k in uncertain:
                rank = min(rank, 1)
            if rank <= ranks.get(k, -1):
                continue
            # Track the incoming rank separately from the bypassed loader's own role.
            ranks[k] = rank
            incoming = rank
            if mode in (2, 4):
                rank = 0
            self.gates[k] = gate
            flag = self.flag(node) if kind in SWITCHES else None
            for f,v in node["inputs"].items():
                if not wire(v):
                    continue
                r = rank
                if kind in SWITCHES and f not in ("switch","condition"):
                    if type(flag) is not bool:
                        r = min(r,1)
                    elif kind=="NDOnOff" and not flag:
                        r = 0
                    elif kind!="NDOnOff" and not (f=="on_"+str(flag).lower() or f.startswith(str(flag).lower()+"_")):
                        r = 0
                trigger = gate
                if r<rank and re.fullmatch(r"[0-9:]{1,116}",k):
                    trigger = k+"."+("switch" if kind=="ComfySwitchNode" else "condition")
                if mode==4:
                    # A bypassed loader still forwards its incoming model.
                    r = incoming if f in ("model","clip","vae") else min(incoming,1)
                queue.append((str(v[0]),r,trigger))
        return {k: "disabled" if self.nodes[k].get("mode") in (2, 4)
                else ("disabled", "uncertain", "required")[ranks.get(k, 1)] for k in self.graph}


def combine(rows):
    """Deduplicate per category and relative name without promoting note URLs."""
    merged = {}
    for row in rows:
        key = mp.canonical(row.get("folder") or ""), row["name"].replace("\\","/").casefold()
        current = merged.get(key)
        if current is None:
            merged[key] = dict(row, reasons=list(row["reasons"]))
            continue
        if ROLES.index(row["role"]) < ROLES.index(current["role"]):
            merged[key] = dict(row,reasons=list(row["reasons"]))
            current,row = merged[key],current
        current["profile_required"] |= row["profile_required"]
        for source in row.get("sources", []):
            if source not in current["sources"] and len(current["sources"]) < 32:
                current["sources"].append(source)
        for reason in row["reasons"]:
            if reason not in current["reasons"] and len(current["reasons"])<32:
                current["reasons"].append(reason)
    return downloads.attach_sources(sorted(merged.values(),key=lambda r:ROLES.index(r["role"])))


def analyze(raw,card=None,*,objects=None,include_manual=False):
    from nd_resolution import safe_name
    raw = raw.get("prompt") if wf.is_api_workflow(raw.get("prompt")) else raw
    rows = []
    moss = False
    gates = {}
    bindings = set()
    def mapping(value):
        return value if isinstance(value, dict) else {}

    controls = mapping(mapping(raw.get("extra")).get("nd_ui")).get("widgets")
    for widget in (controls[:4096] if isinstance(controls, list) else []):
        for slot in mapping(mapping(widget).get("slots")).values():
            if isinstance(slot, dict) and isinstance(slot.get("src"), str):
                field = slot.get("name") if slot.get("kind", "widget") == "widget" else slot.get("kind")
                if isinstance(field, str):
                    bindings.add((slot["src"], field))


    def add(name,folder,role,node,field,source,meta=None,proxy=None):
        m = meta or {}
        if not isinstance(name,str) or not name or len(rows)>=2048:
            return
        if not safe_name(name) or (folder and (not safe_name(folder) or "/" in folder or "\\" in folder)):
            return
        node = str(node)
        if not re.fullmatch(r"(?:[0-9]{1,12}:){0,8}[0-9]{1,12}|NDESC",node):
            node = "[hidden]"
        ref = dict(node=node,field=field,origin=source,role=role)
        if source in ("loader","proxy","stack"):
            props = mapping(index["nodes"].get(proxy or node, {}).get("properties"))
            uid = mapping(props.get("nd_ui_src")).get("uid")
            if isinstance(uid, str) and (uid,"lorastack" if source=="stack" else field) in bindings:
                ref["nd_ui"]=True
            if gates.get(node):
                ref["gate"]=gates[node]
            if folder=="LLM":
                ref["gate"]=node+".enable_processing"
        if proxy and re.fullmatch(r"[0-9:]{1,116}",proxy):
            ref["via"]=proxy
        profile = moss and ((source in ("loader","proxy") and node in
                    {"165:162","165:163","165:164","165:9659","165:10024"}) or
                    (source=="stack" and role=="enabled"))
        link = downloads.inspect_link(m.get("url"))
        sources = []
        if link:
            src = dict(url=link[0],kind="page" if m.get("manual") else link[1],remote=link[2],
                       origin=source,node=node,field=field)
            if type(m.get("size")) is int and m["size"] > 0:
                src["size"] = m["size"]
            if isinstance(m.get("sha256"), str) and re.fullmatch(r"[0-9a-fA-F]{64}",m["sha256"]):
                src["sha256"] = m["sha256"].lower()
            sources.append(src)
        rows.append(dict(name=name,folder=folder,role=role,reasons=[ref],source=source,profile_required=profile,sources=sources,
                         url=m.get("url"),manual=bool(m.get("manual")),
                         **{k:m[k] for k in ("size","sha256","note") if k in m}))

    try:
        graph,index = read_graph(raw)
        routes = Routes(graph,index["nodes"])
        roles = routes.classify(objects, index.get("uncertain", set()))
        gates = routes.gates
        moss = is_moss(graph)
    except (Refused,KeyError,TypeError,ValueError,AttributeError,IndexError,RecursionError):
        # Unresolved graph wiring must never authorize a download.
        graph,index,roles = {},dict(nodes={},proxies={}),{}
        for i,node in enumerate(wf.walk_nodes(raw)[:512]):
            key = str(node.get("id", 10**11 + i))
            if key in index["nodes"]:
                key = f"ambiguous-{i}"
            index["nodes"][key]=node
            graph[key]=dict(class_type=node.get("type"),inputs=widgets(node))
            roles[key]="uncertain"
        routes=Routes(graph,index["nodes"])

    for k,n in index["nodes"].items():
        kind=n.get("type")
        if kind in wf.NOTE_TYPES:
            for note in wf.documented_models({"nodes":[n]}):
                if include_manual or not note["manual"]:
                    add(note["name"],note["folder"],"documentation",k,"note","note",note)
            continue
        a=graph.get(k,{}).get("inputs",{})
        base=roles.get(k,"uncertain")
        props = mapping(n.get("properties")).get("models")
        if not isinstance(props, list):
            props = []
        meta=[m for m in props if isinstance(m,dict) and isinstance(m.get("name"),str)]
        if kind in LOADERS:
            folder,*fields=LOADERS[kind]
            local=widgets(n)
            for field in fields:
                if kind == "LLMTextProcessor" and field in ("mmproj", "mtp") and field not in a:
                    continue
                value=routes.value(a.get(field))
                role=base
                if kind=="LLMTextProcessor":
                    on=routes.value(a.get("enable_processing"))
                    if on is False:
                        role="disabled"
                    elif on is not True and base!="disabled":
                        role="uncertain"
                if role=="required" and folder in ("loras","LLM"):
                    role="enabled"
                via=index["proxies"].get((k,field))
                if safe_name(value) and value.lower().endswith(wf.MODEL_EXT):
                    metadata=next((m for m in meta if m["name"]==value and
                                   (m.get("directory") or m.get("folder"))==folder),None)
                    add(value,folder,role,k,field,"proxy" if via else "loader",metadata,via)
                elif not safe_name(value) or value.lower() not in ("none", "pixel_space", "disabled"):
                    add("(unresolved)",folder,"disabled" if role=="disabled" else "uncertain",k,field,"dynamic")
                old=local.get(field)
                if old!=value and isinstance(old,str) and old.lower().endswith(wf.MODEL_EXT):
                    add(old,folder,"alternative",k,field,"widget")
        elif kind and kind not in nd.WIDGETS:
            # Unknown loader semantics: report likely model inputs without guessing their category.
            for key in ("model_name","lora_name","ckpt_name","unet_name","vae_name","clip_name"):
                val=a.get(key)
                if isinstance(val,str) and val.lower().endswith(wf.MODEL_EXT):
                    add(val,None,"uncertain",k,key,"dynamic")
        if kind=="NDLoraStack":
            try:
                stack=data(a["stack"])
                if not isinstance(stack,list) or len(stack)>128:
                    raise ValueError()
                for i,entry in enumerate(stack):
                    if not safe_name(entry.get("name")):
                        raise ValueError()
                    on=entry.get("on")
                    role=("disabled" if on is False or base=="disabled" else
                          "enabled" if on is True and base=="required" else "uncertain")
                    add(entry.get("name"),"loras",role,k,f"stack[{i}].name","stack")
            except (KeyError,ValueError,TypeError,AttributeError):
                add("(unresolved)","loras","uncertain",k,"stack","dynamic")
        for m in meta:
            folder=m.get("directory") or m.get("folder")
            role="alternative" if kind in LOADERS else "uncertain"
            add(m["name"],folder,role,k,"properties.models","metadata",m)
    for i,m in enumerate((card or {}).get("models") or []):
        if isinstance(m,dict):
            add(m.get("name"),m.get("folder") or m.get("directory"),"documentation",
                "NDESC",f"models[{i}]","card",m)
    return combine(rows)
