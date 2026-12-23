# SPDX-License-Identifier: GPL-3.0-or-later
"""Single-use graph snapshots. No caller-supplied executable or filesystem destination."""
from copy import deepcopy
import json
import re
import time
from uuid import uuid4

import requests
from urllib3.exceptions import ProtocolError, ReadTimeoutError

import nd_graph_view as view
import nd_parameters as params
import nd_user_graph as user
import nd_transfer as transfer
from nd_loader_values import selector, typed_value
from nd_graphs import Refused, require, canonical, digest
from nd_graph_run import checked_system
from nd_ndui import fields_for

LOAD={"LoadImage":("image","PNG"),"LoadAudio":("audio","WAV"),"LoadVideo":("file","MP4")}
H3="H3TrimAndSaveVideoWithMCtx"
VHS="VHS_VideoCombine"
SAVES={**user.OUTPUTS,"NDVariantPreviewSelector":"png",H3:"mp4",VHS:"mp4"}
CORE=set(user.NODES)|{"PrimitiveInt","PrimitiveFloat","PrimitiveBoolean","PrimitiveString","PrimitiveStringMultiline",
                      "ImageBatch","ImageCrop","ImageFlip","InvertMask","CLIPSetLastLayer","ComfySwitchNode"}
FORBIDDEN=re.compile(r"(?i)(?:^|_)(?:path|directory|folder|url|uri|command|script|executable|endpoint|api_key|token|shell|filename)(?:_|$)")
NODE_ID=re.compile(r"[a-zA-Z0-9_-]{1,100}(?::[a-zA-Z0-9_-]{1,100}){0,8}")


def load_copy(snap,p):
    live={}
    if p.get("active"):
        from nd_editor import current
        raw,live=current(snap,parameters=True)
        require(live.get("output"),"editor_conversion_required")
    else:
        raw=view.saved(snap.root,p["path"])
    require(digest(raw)==p["version"],"version_changed")
    g=view.Graph(raw)
    require("duplicate_input" not in g.warnings,"ambiguous_link")
    return raw,g,live


def executable(raw,g,live,output=None):
    if g.format=="api":
        prompt=raw.get("prompt")
        body=prompt if isinstance(prompt,dict) and not isinstance(prompt.get("class_type"),str) else raw
        body={k:v for k,v in body.items() if k in g.rows}
    elif live:
        body=live["output"]
        # Ignore disconnected editor helpers. Walk dependencies before validating
        # the selected branch, never discard a malformed reachable node.
        if output and isinstance(body,dict) and len(body)<=2048:
            pending=[output]
            branch={}
            while pending:
                key=pending.pop()
                if key in branch or key not in body:
                    continue
                item=branch[key]=body[key]
                if isinstance(item,dict) and isinstance(item.get("inputs"),dict):
                    pending.extend(v[0] for v in item["inputs"].values()
                                   if isinstance(v,list) and v and isinstance(v[0],str))
            body=branch
    else:
        # Simple, known stock workflows are also usable offline. All other UI
        # serialization belongs to the editor, never infer widget ordering here.
        try:
            if (raw.get("definitions",{}).get("subgraphs") or raw.get("version")==1 or len(raw.get("nodes",[]))>32
                    or any(n.get("type") in (H3,VHS,"H3Timeline","Reroute","ComfySwitchNode","CreateVideo","SaveVideo")
                           or n.get("mode")==4 for n in raw.get("nodes",[]))):
                from nd_ndui import expand
                body=expand(raw,background=True)
            else:
                body=user.parse(None,raw)[0]
        except (Refused,ValueError,KeyError,IndexError,TypeError,AttributeError) as exc:
            problem=Refused("editor_conversion_required")
            if hasattr(exc,"location"):
                diagnostic(problem,*exc.location,"widgets_values","named widgets",str(exc))
            raise problem from exc
    require(isinstance(body,dict) and 0<len(body)<=2048,"invalid_graph")
    result={}
    for key,item in body.items():
        if not (isinstance(key,str) and NODE_ID.fullmatch(key) and isinstance(item,dict)
                and isinstance(item.get("inputs"),dict) and view.label(item.get("class_type"))):
            raise diagnostic(Refused("invalid_node"),key,item.get("class_type") if isinstance(item,dict) else "",
                             "inputs","node with input mapping","invalid")
        result[key]=dict(class_type=item["class_type"],inputs=deepcopy(item["inputs"]))
    return result


def targets(g,key,field):
    if g.rows[key]["kind"]!="subgraph":
        return [(key.replace("/",":"),field)]
    ports=g.defs[g.rows[key]["type"]]["inputs"]
    slots=[i for i,p in enumerate(ports) if p.get("name")==field]
    require(len(slots)==1,"ambiguous_source")
    result=[]
    for slot,dst,j in g.outputs[key]:
        if slot!=-1-slots[0]:
            continue
        require(dst.startswith(key+"/") and j>=0,"invalid_proxy")
        port=g.raw[dst]["inputs"][j]
        result.extend(targets(g,dst,port["name"]))
    require(result and len(result)<=128,"unbound_proxy")
    return result


def apply_changes(g,resolver,graph,changes):
    applied=[]
    changed=set()
    states={}
    for change in changes:
        key,name,value=change["node"],change["parameter"],change["value"]
        require(key in g.rows,"node_missing")
        if g.rows[key]["type"]=="NDH3MediaLoader":
            target=key.replace("/",":")
            require(name=="reference_image" and value is True,"use_input_transfer")
            require((target,name) not in changed,"duplicate_override")
            changed.add((target,name))
            n=graph.get(target,{})
            require(n.get("class_type")=="NDH3MediaLoader" and isinstance(n["inputs"].get("media_state"),str),
                    "editor_binding_changed")
            n["inputs"]["media_state"]=canonical(dict(version=1,items=[]))
            applied.append(dict(node=key,parameter=name,targets=[target],changed=True,value=True))
            continue
        if g.rows[key]["type"]=="H3Timeline":
            require(name in TIMELINE_CONTROLS,"protected_input")
            target=key.replace("/",":")
            current=graph[target]["inputs"]
            require(name in current and not isinstance(current[name],list),"linked_input")
            require((target,name) not in changed,"duplicate_override")
            changed.add((target,name))
            if name=="duration_seconds":
                require(type(value) in (int,float) and 0.2<=value<=150,"invalid_duration")
            elif name in ("level_lock_frames","crossfade_frames","crf"):
                require(type(value)==int and value>=0,"invalid_frames")
            else:
                require(type(value)==bool,"invalid_switch")
            applied.append(dict(node=key,parameter=name,targets=[target],changed=current[name]!=value,value=value))
            current[name]=value
            continue
        matches=[x for x in resolver.describe(key) if x["parameter"]==name]
        require(len(matches)==1,"ambiguous_parameter" if matches else "parameter_missing")
        row=matches[0]
        require(row["status"]=="resolved",row.get("reason","unresolved"))
        source=row.get("source",row)
        original=source["node"]
        field=row["input"]
        require(field not in ("filename_prefix","upscale_trigger","save_previews","variant_suffix","preview_metadata")
                and not FORBIDDEN.search(field),"protected_input")
        ref=(original,field)
        if ref in states:
            row["_state"]=states[ref]
        new=params.preview(row,value)
        if row.get("path"):
            states[ref]=new
        endpoints=targets(g,original,field)
        for dst,input_name in endpoints:
            node=graph.get(dst)
            require(node and input_name in node["inputs"],"editor_binding_changed")
            require(not FORBIDDEN.search(input_name),"protected_input")
            require(node["class_type"] not in LOAD or input_name!=LOAD[node["class_type"]][0],"use_input_transfer")
            current=node["inputs"][input_name]
            require(not isinstance(current,list),"linked_input")
            ident=(dst,input_name,tuple(row.get("path",[])),source["parameter"])
            require(ident not in changed,"duplicate_override")
            changed.add(ident)
            node["inputs"][input_name]=canonical(new) if row.get("path") and isinstance(current,str) else new
            if node["class_type"]=="NDVariantPreviewSelector" and field=="multi_variant":
                for helper in graph.values():
                    if helper["class_type"]=="NDVariantValues":
                        require(sum(n["class_type"]=="NDVariantPreviewSelector" for n in graph.values())==1,
                                "ambiguous_selector")
                        helper["inputs"][field]=value
        applied.append(dict(node=original,parameter=source["parameter"],targets=[k for k,_ in endpoints],
                            changed=value!=row.get("_value"),value=value if not isinstance(value,str) else {"characters":len(value)}))
    return applied


TIMELINE_CONTROLS=("duration_seconds","upscaling","auto_add","level_lock","level_lock_frames",
                   "level_lock_flicker","level_lock_local","crossfade","crossfade_frames","audio_declick","crf")


def video_setup(graph,output):
    """Normalize only the in-memory copy. Preserve the timeline's project identity."""
    sink=graph[output]
    if sink["class_type"] in (H3,VHS,"SaveVideo"):
        sink["inputs"]["filename_prefix"]="nd-preview"
    if sink["class_type"]==VHS:
        args=sink["inputs"]
        require(args.get("format")=="video/h264-mp4","unsupported_format")
        require(not args.get("meta_batch"),"unsupported_video_batch")
        args.update(save_output=True,save_metadata=False)
        args.pop("videopreview",None)
    for n in graph.values():
        if n["class_type"]==H3:
            n["inputs"]["filename_prefix"]="nd-preview"


def project_folder(graph,value):
    if isinstance(value,list):
        source=graph.get(value[0],{})
        require(source.get("class_type")=="PrimitiveString" and value[1]==0,"unsafe_project")
        value=source["inputs"].get("value")
    require(isinstance(value,str) and re.fullmatch(r"[\w -]{1,64}(?:/[\w -]{1,64}){0,4}",value)
            and user.safe_name(value),"unsafe_project")
    return value


def active_graph(graph,output):
    # Traverse only the selected sink. Never queue unrelated Save/Send nodes.
    selected={}
    stack=set()
    def walk(key):
        require(key in graph,"missing_source")
        require(key not in stack and len(stack)<256,"cyclic_or_deep_graph")
        if key in selected:
            return
        stack.add(key)
        node=graph[key]
        args=node["inputs"]
        if node["class_type"]=="ComfySwitchNode" and isinstance(args.get("switch"),list):
            source,slot=args["switch"]
            b=graph.get(source,{})
            if slot==0 and b.get("class_type")=="PrimitiveBoolean" and type(b["inputs"].get("value"))==bool:
                args["switch"]=b["inputs"]["value"]
        if node["class_type"]=="ComfySwitchNode" and type(args.get("switch"))==bool:
            # Both sockets are mandatory. Feed the active source to both instead
            # of leaving an inactive loader in the executable graph.
            on="on_"+str(args["switch"]).lower()
            if on in args:
                args["on_true"]=args["on_false"]=args[on]
        for v in args.values():
            if isinstance(v,list):
                require(len(v)==2 and isinstance(v[0],str) and type(v[1])==int and v[1]>=0,"invalid_link")
                walk(v[0])
        stack.remove(key)
        selected[key]=node
    walk(output)
    return selected


def diagnostic(exc,key,kind,name,expected,actual):
    def public(v):
        return v if isinstance(v,str) and re.fullmatch(r"[\w .():/-]{1,96}",v) else "unknown"
    exc.diagnostic=dict(node=public(key),node_type=public(kind),parameter=public(name),
                        expected=public(expected) if isinstance(expected,str) else "enum",actual=public(actual))
    return exc


def input_fields(kind,info,args):
    if kind=="ValuePresets (obvpm)":
        # Browser widgets may add display-only strings. Never forward them.
        spec=info["input"]
        known=set(spec.get("required",{})) | set(spec.get("optional",{}))
        if {"schema","preset","values"} <= known:
            for key in args.keys()-known:
                if isinstance(args[key],str) and not FORBIDDEN.search(key):
                    del args[key]
    # V3 containers can nest several levels, e.g. format.codec.encoding.crf.
    # Resolve only the selected branch. Optional legacy siblings may be absent.
    expanded={"required":{},"optional":{}}
    def add(group,field,spec,depth):
        require(depth<=12 and all(field not in table for table in expanded.values()),"ambiguous_schema")
        if spec[0]!="COMFY_DYNAMICCOMBO_V3":
            expanded[group][field]=spec
            return
        if group=="optional" and field not in args:
            return
        choices=[opt for opt in spec[1]["options"] if opt["key"]==args.get(field)]
        if len(choices)!=1:
            exc=Refused("schema_changed")
            exc.field,exc.expected=field,"dynamic option"
            raise exc
        expanded[group][field]=[[choices[0]["key"]]]
        for section in expanded:
            for name,sub in choices[0]["inputs"].get(section,{}).items():
                add(section,field+"."+name,sub,depth+1)
    for group in expanded:
        for field,spec in info["input"].get(group,{}).items():
            add(group,field,spec,0)
    if kind==VHS and args.get("format")=="video/h264-mp4":
        for name,spec in {"pix_fmt":[["yuv420p","yuv420p10le"]],"crf":["INT",{"min":0,"max":51}],
                          "save_metadata":["BOOLEAN"],"trim_to_audio":["BOOLEAN"]}.items():
            if name not in expanded["required"]:
                expanded["optional"].setdefault(name,spec)
    return fields_for(kind,{"input":expanded},args)


def packed_model(args,name,value):
    require(isinstance(value,str) and user.safe_name(value) and value.lower().endswith(".safetensors"),
            "unsafe_model")
    slots=json.loads(args.get("names","[]"))
    matches=[x.get("name") for x in slots if isinstance(x,dict) and x.get("slot")==name]
    require(len(matches)==1 and matches[0] in ("upscaler_model","2k_refiner_lora","sharp_curve_lora"),
            "unknown_model_slot")
    return "latent_upscale_models" if matches[0]=="upscaler_model" else "loras"


def media_reference(name):
    require(isinstance(name,str) and re.fullmatch(r"nd-[a-f0-9]{32}\.png",name),"invalid_reference")
    return canonical(dict(version=1,items=[dict(kind="picture",file=name,uid="p1",enabled=True)],
                          blocks=dict(pictures=True,video=False,audio=False)))


def checked_stamp(catalog,folder,value,key,kind,name):
    try:
        return user.model_stamp(catalog,folder,value)
    except PermissionError as exc:
        raise diagnostic(Refused("model_access_denied"),key,kind,name,folder,"access denied") from exc
    except Refused as exc:
        raise diagnostic(exc,key,kind,name,folder,"model selection")


def validate_graph(graph,output,objects,root,changes=()):
    refs,custom,assets,schemas=[],set(),{},{}
    catalog=None
    for k,node in graph.items():
        kind,args=node["class_type"],node["inputs"]
        info=objects.get(kind)
        require(info and "input" in info,"missing_component_"+k)
        sink_kind=graph.get(output,{}).get("class_type")
        auxiliary=kind==H3 and sink_kind==VHS and graph[output]["inputs"].get("images")==[k,1]
        helper=(sink_kind in (H3,VHS,"SaveVideo") and
                kind in ("CleanVRAM (obvpm)","easy cleanGpuUsed","NDH3ReferenceMap"))
        require(bool(info.get("output_node"))==(k==output or auxiliary) or
                (helper and k!=output),"unreviewed_side_effect_"+k)
        if kind in (H3,"H3Timeline"):
            project_folder(graph,args.get("base_folder"))
        if kind=="H3Timeline":
            for field in ("preview_filename","export_filename_prefix"):
                require(isinstance(args.get(field),str) and re.fullmatch(r"[\w -]{1,96}",args[field]),"unsafe_project")
            if args.get("auto_add",False) is not False:
                require(args["auto_add"] is True and sink_kind in (H3,VHS) and
                        any(c["parameter"]=="auto_add" and c["targets"]==[k] and c["value"] is True
                            for c in changes),"timeline_auto_add")
        if kind=="NDH3MediaLoader" and any(c["parameter"]=="reference_image" and c["targets"]==[k] for c in changes):
            require(re.fullmatch(r"[0-9]{1,12}(?::[0-9]{1,12}){0,8}",k),"invalid_input_role")
            refs.append(dict(node=k,input="media_state",type="PNG"))
        if kind not in CORE or str(info.get("python_module","")).startswith("custom_nodes"):
            custom.add(kind)
        require(not re.search(r"(?i)(?:shell|subprocess|execcommand|runpython|webhook|filedelete|uploadfile)",kind),
                "unsafe_component_"+k)
        try:
            allowed=input_fields(kind,info,args)
        except Refused as exc:
            name=getattr(exc,"field","input")
            raise diagnostic(exc,k,kind,name,getattr(exc,"expected","server schema"),
                             type(args[name]).__name__ if name in args else "missing")
        schema={name:info.get(name) for name in ("input","output","output_node","python_module")}
        if kind in LOAD:
            schema=deepcopy(schema)
            for group in ("required","optional"):
                file_spec=schema["input"].get(group,{}).get(LOAD[kind][0])
                if file_spec and isinstance(file_spec[0],list):
                    file_spec[0]=[]
                elif file_spec and file_spec[0]=="COMBO":
                    file_spec[1].pop("options",None)
        schemas[kind]=digest(schema)
        for name,v in args.items():
            spec=allowed[name]
            managed=(name=="filename_prefix" and (k==output or auxiliary) or
                     name=="base_folder" and kind in (H3,"H3Timeline") or
                     kind=="H3Timeline" and name in ("preview_filename","export_filename_prefix"))
            require(managed or not FORBIDDEN.search(name),"protected_input_"+k)
            if kind in LOAD and name==LOAD[kind][0]:
                require(re.fullmatch(r"[0-9]{1,12}(?::[0-9]{1,12}){0,8}",k) and isinstance(v,str),"invalid_input_role")
                refs.append(dict(node=k,input=name,type=LOAD[kind][1]))
                args[name]=""
                continue
            if isinstance(v,list):
                src=objects.get(graph[v[0]]["class_type"])
                require(src and v[1]<len(src.get("output",[])),"invalid_output_slot_"+k)
                wire=src["output"][v[1]]
                t="COMBO" if isinstance(spec[0],list) else spec[0]
                if not (isinstance(t,str) and (wire in ("*","COMFY_MATCHTYPE_V3") or
                        t in ("*","COMFY_MATCHTYPE_V3") or wire in t.split(","))):
                    raise diagnostic(Refused("incompatible_port_"+k),k,kind,name,t,wire)
                continue
            t,options,choices=params.unpack(spec)
            if (kind,name,spec[0])==("NDH3RefPrompt","text","ND_H3_MENTION_TEXT"):
                t="string"
            if kind=="NDPack" and spec[0]=="*" and name.startswith("in_"):
                folder=packed_model(args,name,v)
                if not catalog:
                    catalog=user.Catalog(root/"ComfyUI")
                assets[k+"."+name]=checked_stamp(catalog,folder,v,k,kind,name)
                t="string"
            if t=="opaque" or not params.scalar(v):
                raise diagnostic(Refused("unverified_input_"+k),k,kind,name,spec[0],type(v).__name__)
            if name in user.MODELS and t=="enum":
                v=selector(v,choices)
            try:
                params.validate(dict(type=t,_opts=options,_choices=choices),v)
            except (Refused,view.Invalid) as exc:
                raise diagnostic(Refused(str(exc)),k,kind,name,t,type(v).__name__) from exc
            args[name]=typed_value(v,spec)
            if name in user.MODELS and isinstance(v,str):
                folder=user.MODELS[name][1]
                if name=="model_name":
                    folder={"LatentUpscaleModelLoader":"latent_upscale_models",
                            "MinimaxH3LatentUpscaler3D":"latent_upscale_models",
                            "FrameInterpolationModelLoader":"frame_interpolation"}.get(kind,folder)
                if name=="model_name" and kind=="DiffusionModelLoaderKJ":
                    folder="diffusion_models"
                if not catalog:
                    catalog=user.Catalog(root/"ComfyUI")
                assets[k+"."+name]=checked_stamp(catalog,folder,v,k,kind,name)
            if kind=="NDLoraStack" and name=="stack":
                layers=json.loads(v)
                require(isinstance(layers,list),"invalid_stack")
                for i,layer in enumerate(layers):
                    if layer.get("on",True):
                        if not catalog:
                            catalog=user.Catalog(root/"ComfyUI")
                        assets[k+".stack."+str(i)]=checked_stamp(catalog,"loras",layer["name"],k,kind,name)
    return refs,sorted(custom),assets,schemas


def moss_copy(snap,p,raw,g,objects,version):
    """Use the same reviewed ND topology, model stamps and schema as registration."""
    import nd_ndui as nd
    graph=nd.extensions(nd.expand(raw))
    require(nd.topology(graph)==nd.MOSS_TOPOLOGY,"editor_conversion_required")
    allowed={("10005","width"),("10005","height"),("165/164","model_name"),
             ("10943/10846","value"),("6781","value"),("195","seed"),("10163","multi_variant")}
    edits=p.get("changes",[])
    require(all((e["node"],e["parameter"]) in allowed for e in edits),"unsupported_override")
    changes=apply_changes(g,params.Resolver(g,raw,objects,{}),graph,edits)
    doc,_=nd.analyze(raw,p["path"],user.Catalog(snap.root/"ComfyUI"),{},reviewed_copy=graph)
    signature,replacements=nd.check_live(graph,objects)
    nd.apply_profile(graph,replacements,{"positive"} if any(e["node"]=="10943/10846" for e in edits) else set())
    graph["10163"]["inputs"]["filename_prefix"]="nd-preview"
    summary=dict(version=p["version"],source="catalog",output="10163",kind="NDVariantPreviewSelector",
                 format="png",nodes=len(graph),models=len(doc["fixed"]["models"]),references=[],
                 converted_preview=False,custom=doc["components"],changes=changes,
                 effects=["run_nodes","write_output","execute_third_party_code"],
                 wait_for_choice=p.get("wait_for_choice",False))
    return graph,dict(summary,graph_sha256=digest([p,graph,doc["local_models"],signature,version,summary]))


def select_output(g, requested):
    candidates=[k for k,row in g.rows.items()
                if (row["type"] in SAVES or row["type"]=="PreviewImage") and not row.get("mode") and
                not any(g.rows[a].get("mode") for a in g.parents(row))]
    if requested=="auto" and requested not in g.rows and len(candidates)==1:
        return candidates[0]
    if requested in g.rows and g.rows[requested].get("kind") not in ("group","subgraph"):
        return requested
    error=Refused("output_missing" if requested!="auto" or not candidates else "multiple_outputs")
    error.diagnostic=dict(outputs=[k for k in candidates if re.fullmatch(r"[0-9/]{1,96}",k)][:32])
    raise error


def compile_plan(snap,p,guard):
    from nd_generation import LiveServer
    guard()
    server=LiveServer(snap,guard)
    started=time.monotonic()
    retried=False

    def read_live(stage, read):
        # Only GETs before reservation. Recheck the original instance and rights
        # on each attempt. Leave time for submission within the MCP deadline.
        nonlocal retried
        while True:
            guard()
            try:
                return read()
            except (requests.Timeout, requests.ConnectionError, TimeoutError, ReadTimeoutError, ProtocolError) as exc:
                if not retried and time.monotonic()-started < 20:
                    retried=True
                    continue
                problem=Refused("preflight_unavailable")
                problem.diagnostic=dict(stage=stage,error_type=type(exc).__name__,submitted=False,
                                        retried=retried)
                raise problem from exc
    try:
        stage="runtime"
        system=read_live("system_stats",lambda:checked_system(server))
        version=system["comfyui_version"]
        stage="workflow"
        raw,g,live=load_copy(snap,p)
        p=dict(p,output=select_output(g,p["output"]))
        if (not live and g.format=="ui" and p["output"]=="10163" and
                g.rows.get("10163",{}).get("type")=="NDVariantPreviewSelector" and "10943/10846" in g.rows):
            stage="node_schema"
            objects=read_live(stage,lambda:server.request("/object_info"))
            result=moss_copy(snap,p,raw,g,objects,version)
            guard()
            return result
        graph=executable(raw,g,live,p["output"].replace("/",":"))
        stage="node_schema"
        objects=read_live(stage,lambda:server.request("/object_info"))
        output=p["output"].replace("/",":")
        require(p["output"] in g.rows and output in graph,"output_missing")
        sink=graph[output]
        require(g.rows[p["output"]]["type"]==sink["class_type"],"editor_binding_changed")
        resolver=params.Resolver(g,raw,objects,live)
        changes=apply_changes(g,resolver,graph,p.get("changes",[]))
        if (sink["class_type"]=="NDVariantPreviewSelector" and
                not any(n["class_type"]=="NDVariantValues" for n in graph.values()) and
                any(v==[output,0] for n in graph.values() for v in n["inputs"].values())):
            from nd_ndui import extensions
            require("nd_vals_"+output not in graph and "nd_free_"+output not in graph,"ambiguous_selector")
            extensions(graph)
        video_setup(graph,output)
        graph=active_graph(graph,output)
        require(all(any(k in graph for k in change["targets"]) for change in changes),"inactive_override")
        if sink["class_type"]=="PreviewImage":
            sink["class_type"]="SaveImage"
        kind=sink["class_type"]
        require(kind in SAVES,"unsupported_output")
        args=sink["inputs"]
        args["filename_prefix"]="nd-preview"
        if kind=="NDVariantPreviewSelector":
            require("--disable-metadata" not in system.get("argv",[]),"metadata_required")
            require(args.get("upscale_trigger") is False and type(args.get("multi_variant"))==bool,"unsupported_selector")
            args.update(save_previews=True,variant_suffix="")
        if kind=="SaveImageAdvanced":
            require(str(args.get("format","")).lower()=="exr","unsupported_format")
        if kind=="SaveVideo":
            require(str(args.get("format","")).lower()=="mp4","unsupported_format")
        stage="assets"
        refs,custom,assets,schemas=validate_graph(graph,output,objects,snap.root,changes)
        require(not any(c in ("LoadImageMask","LoadImageOutput","LoadLatent","Load3D") for c in custom),
                "unsupported_reference")
        guard()
        summary=dict(version=p["version"],source="editor" if p.get("active") else "catalog",
                     output=output,kind=kind,format=SAVES[kind],nodes=len(graph),models=len(assets),
                     converted_preview=g.rows[p["output"]]["type"]=="PreviewImage",
                     references=refs,custom=custom,changes=changes,
                     effects=["run_nodes","write_output"]+(["install_input"] if refs else [])+
                             (["execute_third_party_code"] if custom else []),
                     wait_for_choice=p.get("wait_for_choice",False))
        timelines=[dict(node=k,controls=[name for name in TIMELINE_CONTROLS if name in n["inputs"]],
                        upscaling=n["inputs"].get("upscaling") is True,
                        has_sequence=bool(n["inputs"].get("sequence"))) for k,n in graph.items()
                   if n["class_type"]=="H3Timeline"]
        if timelines:
            summary["timelines"]=timelines
            if any(n["class_type"]=="H3Timeline" and n["inputs"].get("auto_add") for n in graph.values()):
                summary["effects"].append("timeline_auto_add")
        if set(custom).intersection(("CleanVRAM (obvpm)","easy cleanGpuUsed")):
            summary["effects"].append("release_vram")
        if "NDH3ReferenceMap" in custom:
            summary["effects"].append("reference_previews")
        if kind in (H3,VHS):
            summary["video_stages"]=[output]+[k for k,n in graph.items() if k!=output and n["class_type"]==H3]
            if H3 in custom:
                summary["effects"].append("write_h3_context")
        contract=digest([p,graph,assets,schemas,version,summary])
        return graph,dict(summary,graph_sha256=contract)
    except PermissionError as exc:
        problem=Refused("prepare_access_denied")
        problem.diagnostic=dict(stage=stage,error_type="PermissionError")
        raise problem from exc
    except view.Invalid as exc:
        raise Refused(str(exc)) from exc
    except (TypeError,KeyError,ValueError,IndexError,AttributeError,RecursionError,OverflowError) as exc:
        raise Refused("invalid_graph") from exc
    except Refused:
        raise
    except Exception as exc:
        problem=Refused("preflight_failed")
        problem.diagnostic=dict(stage=stage,error_type=type(exc).__name__,submitted=False)
        raise problem from exc
    finally:
        server.http.close()


def check_grant(registry,client,ticket):
    try:
        g=registry.grant(client,ticket)
        return g if g["graph"]=="session" else None
    except Refused:
        return None


def scopes(registry,client,op,args):
    p=args.get("prepare")
    if p:
        if p.get("auto_editor"):
            return ["graph.read","graph.edit","graph.text","editor.read","editor.open"]
        return ["editor.read" if p.get("active") else "graph.read"]
    if not args.get("ticket"):
        return []
    grant=check_grant(registry,client,args["ticket"])
    if not grant:
        return []
    spec=grant["summary"]
    rights=["editor.read" if spec["source"]=="editor" else "graph.read"]
    if spec.get("editor_copy"):
        rights.extend(["graph.read","graph.edit","graph.text","editor.open"])
    if op in ("comfyui_input","comfyui_run"):
        rights.append("graph.execute")
    if op=="comfyui_run" and spec["custom"]:
        rights.append("graph.custom")
    if op=="comfyui_result":  # originals can include prompts in their metadata
        rights.append("graph.text")
    return rights


def editor_copy(h,snap,p,guard):
    import nd_editor
    try:
        guard()
        try:
            _,tab=nd_editor.capture(snap)
        except view.Invalid as exc:
            if str(exc)!="editor_tab_unavailable" or not hasattr(h,"request_editor"):
                raise
            guard()
            h.request_editor(guard)
            for attempt in range(3):
                guard()
                try:
                    _,tab=nd_editor.capture(snap)
                    break
                except view.Invalid as retry:
                    if str(retry)!="editor_tab_unavailable" or attempt==2:
                        raise
        doc=deepcopy(view.saved(snap.root,p["path"]))
        require(digest(doc)==p["version"],"version_changed")
        marker=uuid4().hex
        require(isinstance(doc.setdefault("extra",{}),dict),"invalid_graph")
        doc["extra"]["nd_conversion"]=marker
        guard()
        state=nd_editor.open_copy(snap,tab,doc,"ND Preview "+marker[:8],guard)
        require(state=="opened",state)
        guard()
        current=nd_editor.current(snap)
        require(isinstance(current.get("extra"),dict) and current["extra"].get("nd_conversion")==marker,"editor_binding_changed")
        require(digest(view.saved(snap.root,p["path"]))==p["version"],"version_changed")
        return dict({k:v for k,v in p.items() if k not in ("path","auto_editor")},
                    active=True,version=digest(current))
    except view.Invalid as exc:
        raise Refused(str(exc)) from exc


def prepare(registry,client,p,snap,guard):
    h=registry.hub
    key=(client,snap.target.build_id,p["id"])
    signature=digest(p)
    def previous():
        r=h.db.execute("SELECT ticket,signature FROM graph_intents WHERE client=? AND build=? AND intent=?",key).fetchone()
        if r is None:
            return None
        require(r[1]==signature,"request_conflict")
        grant=check_grant(registry,client,r[0])
        require(grant,"plan_expired")
        require(r[0] in registry.prepared and grant["instance"]==snap.target.instance_id
                and grant["process"]==snap.process_id,"plan_expired")
        return dict(ticket=r[0],contract=grant["summary"],temporary=True)
    with h.lock:
        guard()
        found=previous()
        if found:
            return found
    try:
        _,summary=compile_plan(snap,p,guard)
    except Refused as exc:
        if str(exc)!="editor_conversion_required" or not p.get("auto_editor"):
            raise
        p=editor_copy(h,snap,p,guard)
        _,summary=compile_plan(snap,p,guard)
        summary["editor_copy"]=True
    with h.lock:
        guard()
        found=previous()
        if found:
            return found
        grant=dict(graph="session",mode="delegate",delegate=True,contract=summary["graph_sha256"],
                   summary=summary,budget=1,client_files=True,links=False,process=snap.process_id,
                   instance=snap.target.instance_id)
        ticket=registry._issue(client,"session","delegate",None,grant)
        with h.db:
            h.db.execute("INSERT INTO graph_intents VALUES(?,?,?,?,?)",(*key,ticket,signature))
        registry.prepared[ticket]=(time.monotonic(),deepcopy(p))
        return dict(ticket=ticket,contract=summary,temporary=True)


def run(job,row,a,grant):
    ticket=a["ticket"]
    spec=grant["summary"]
    require(a.keys()=={"ticket","iteration","parameters","graph_sha256"} and a.get("iteration")==1
            and a["parameters"]=={} and a["graph_sha256"]==grant["contract"],
            "plan_mismatch")
    if "first" in row:
        require(row["first"]["request"]==digest(a),"already_reserved")
        return status(job,row,grant)
    require(not row.get("halted"),"stopped")
    require(job.intent and job.server.snap.target.instance_id==grant["instance"] and
            job.server.snap.process_id==grant["process"],"plan_expired")
    graph,fresh=compile_plan(job.server.snap,job.intent,job.guard)
    if spec.get("editor_copy"):
        fresh["editor_copy"]=True
    require(fresh==spec,"plan_changed")
    prefix="nd-"+uuid4().hex
    output=spec["output"]
    tag=output.replace(":","-")
    graph[output]["inputs"]["filename_prefix"]=prefix+"-"+tag
    for key in spec.get("video_stages",[]):
        graph[key]["inputs"]["filename_prefix"]=prefix+"-"+key.replace(":","-")
    folders={key:project_folder(graph,graph[key]["inputs"]["base_folder"])
             for key in spec.get("video_stages",[]) if graph[key]["class_type"]==H3}
    for ref in spec["references"]:
        k=ref["node"]
        require(k in row.get("inputs",{}),"input_required")
        name=row["inputs"][k]["name"]
        graph[k]["inputs"][ref["input"]]=media_reference(name) if ref["input"]=="media_state" else name
    if spec["references"]:
        job.verify_inputs(row)
    item=dict(prompt_id=str(uuid4()),marker=uuid4().hex,request=digest(a),graph_sha256=grant["contract"],
              name="session",payload=digest(graph),prefix=prefix,output=dict(nodes=[output],types=[spec["format"]]))
    row["first"]=item
    if folders:
        item["manifest"]=folders
    row=job.reserve(row,"first_reserved")
    job.guard()
    require(not row.get("halted"),"stopped")
    try:
        response=job.server.request("/prompt",json=dict(prompt=graph,client_id=item["marker"],prompt_id=item["prompt_id"]))
        require(response.get("prompt_id")==item["prompt_id"] and not response.get("node_errors"),"not_confirmed")
    except Exception:
        # Never retry the POST, even if the user still has a valid preview.
        job.write(row,"submission_uncertain")
        return dict(ticket=ticket,first=dict(prompt_id=item["prompt_id"],state="unconfirmed"),
                    next_action="Poll comfyui_status with this ticket. Do not submit again.")
    job.write(row,"first_accepted")
    return status(job,row,grant)


def status(job,row,grant):
    report=job.status(row)
    jobinfo=report.get("first",{})
    if jobinfo.get("state") in ("finished","verified") and grant["summary"]["wait_for_choice"]:
        if "selection" in row:
            report["selection"]=row["selection"]
        else:
            jobinfo["state"]="waiting_choice"
    if "first" not in report:
        report["state"]="cancelled" if row.get("halted") else "prepared"
        report["missing_roles"]=[r["node"] for r in grant["summary"]["references"] if r["node"] not in row.get("inputs",{})]
    return report


def h3_clip(root,item,key):
    """Resolve only a recorded project and the per-submission random prefix."""
    folder=item.get("manifest",{}).get(key)
    require(folder and project_folder({},folder)==folder,"missing_output")
    prefix=item.get("prefix","")
    require(re.fullmatch(r"nd-[a-f0-9]{32}",prefix) and NODE_ID.fullmatch(key),"unexpected_output")
    pattern=re.compile(re.escape(prefix+"-"+key.replace(":","-"))+r"_[0-9]{5,12}_?\.mp4")
    try:
        base=root/"ComfyUI"/"output"/folder
        transfer.check_path(base,folder=True)
        matches=[]
        for i,p in enumerate(base.iterdir()):
            require(i<100000,"project_scan_limit")
            if pattern.fullmatch(p.name):
                transfer.check_path(p)
                matches.append(p.name)
                require(len(matches)==1,"ambiguous_output")
        require(matches,"missing_output")
        return key,folder,matches[0]
    except OSError as exc:
        raise Refused("project_unavailable") from exc


def media_files(hist,spec,item,root=None):
    stages=spec.get("video_stages",[spec["output"]])
    files=[]
    for key in stages:
        result=hist["outputs"].get(key,{})
        require(isinstance(result,dict),"missing_output")
        for values in result.values():
            if not isinstance(values,list):
                continue
            for f in values:
                if not isinstance(f,dict) or "filename" not in f:
                    continue
                name=transfer.safe_name(f["filename"])
                if "video_stages" in spec and not name.endswith(".mp4"):
                    continue
                prefix=item["prefix"]+"-"+key.replace(":","-")+"_"
                folder=f.get("subfolder") or ""
                permitted=item.get("manifest",{}).get(key,"")
                require(isinstance(folder,str) and folder.replace(chr(92),"/") in ("",permitted)
                        and f.get("type")=="output" and name.startswith(prefix)
                        and name.endswith("."+spec["format"]),"unexpected_output")
                files.append((key,folder,name))
        if root is not None and key in item.get("manifest",{}) and not any(x[0]==key for x in files):
            try:
                files.append(h3_clip(root,item,key))
            except Refused as exc:
                if key==spec["output"] or str(exc) not in ("missing_output","project_unavailable"):
                    raise
        if key==spec["output"]:
            require(files,"wrong_count")
    return files


def collect(job,row,grant):
    item=row.get("first")
    require(item,"unknown_stage")
    if item.get("files"):
        return item
    spec=grant["summary"]
    state,hist=job.server.locate(item)
    if (state=="unconfirmed" and spec["kind"]==H3 and spec["output"] in item.get("manifest",{})
            and any(e[1]=="first_accepted" for e in row.get("events",[])) and not row.get("halted")):
        # History may have expired after a server restart. Never submit again.
        state,hist="finished",{"outputs":{}}
    require(state=="finished","not_finished")
    key=spec["output"]
    result=hist["outputs"].get(key)
    require(isinstance(result,dict) or (result is None and spec["kind"]==H3),"missing_output")
    ext=spec["format"]
    if spec["kind"]=="NDVariantPreviewSelector":
        batch=result.get("nd_batch",[])
        require(1<=len(batch)<=4 and result.get("nd_mode")==[False],"wrong_count")
        desc=dict(item,output=dict(batch=len(batch),width=batch[0]["width"],height=batch[0]["height"]))
        items=list(job.nd_files(desc,key.replace(":","-"),result))
        for entry in items:
            entry["node"]=key
        return verified(job,row,item,items)
    else:
        files=media_files(hist,spec,item,job.server.root)
    require(1<=len(files)<=480,"wrong_count")
    if spec["wait_for_choice"]:
        require(len(files)<=4,"too_many_previews")
    job.server.verify()
    items=[]
    seen=set()
    with job.vault() as vault:
        for key,folder,name in files:
            require(name not in seen,"unexpected_output")
            seen.add(name)
            path=job.server.root/"ComfyUI"/"output"/folder/name
            result=vault.capture(path,"output",digest([item["prompt_id"],key,name]),
                                dict(node=key,iteration=1,kind="original"),lambda p:transfer.inspect_file(p,ext))
            if ext=="mp4":
                try:
                    result["preview_id"]=transfer.contact_sheet(vault,result)
                except (Refused,OSError,ValueError,RuntimeError,ImportError):
                    result["preview_unavailable"]=True
            items.append(result)
    return verified(job,row,item,items)


def verified(job,row,item,items):
    item.update(files=items,set_id=digest([row["ticket"],item["prompt_id"],items]))
    job.write(row,"first_verified")
    return item


def perform(job,row,op,a,grant):
    if op=="check":
        require("parameters" not in a,"plan_mismatch")
        if "first" not in row:
            require(job.intent and job.server.snap.target.instance_id==grant["instance"] and
                    job.server.snap.process_id==grant["process"],"plan_expired")
        return dict(ticket=a["ticket"],contract=grant["summary"],temporary=True)
    if op=="status":
        return status(job,row,grant)
    if op=="cancel":
        require(a["stage"]=="first","unknown_stage")
        if "first" not in row:
            row["halted"]=True
            job.write(row,"cancelled_before_submission")
            return dict(halted=True,dispatched=False)
        return job.cancel(row,a["stage"])
    if op=="input":
        require(job.intent and job.server.snap.target.instance_id==grant["instance"] and
                job.server.snap.process_id==grant["process"],"plan_expired")
        require("first" not in row and "transfer" in a and not row.get("halted"),"unexpected_input")
        refs=grant["summary"]["references"]
        require(refs,"unexpected_input")
        return job.input_files(row,a,grant,dict(references=refs,reference=refs[0]),{})
    if op=="run":
        return run(job,row,a,grant)
    if op=="result":
        require(a.get("stage","first")=="first","unknown_stage")
        item=collect(job,row,grant)
        if "transfer" in a:
            with job.vault() as vault:
                return vault.deliver(a,grant)
        require(a["index"]<=len(item["files"]),"invalid_index")
        job.result_args=a
        data=job.asset_result(item["files"][a["index"]-1],"first",a["index"])
        data.update(set_id=item["set_id"],count=len(item["files"]))
        return data
    if op=="choose":
        require(not row.get("halted"),"stopped")
        item=row.get("first",{})
        require(grant["summary"]["wait_for_choice"] and item.get("set_id")==a["set_id"],"stale_preview_set")
        require(1<=a["index"]<=len(item["files"]),"invalid_index")
        require(row.get("selection",a["index"])==a["index"],"already_selected")
        if "selection" not in row:
            row["selection"]=a["index"]
            job.write(row,"selected")
        return dict(ticket=a["ticket"],selection=row["selection"],state="selected")
    raise Refused("unexpected_operation")
