# SPDX-License-Identifier: GPL-3.0-or-later
"""Compile a bounded subset of ordinary ComfyUI workflows and API exports.

Only reviewed, typed links and widgets enter the prompt. UI metadata is advisory.
"""
import copy
import io
import json
import math
from pathlib import Path
import re

from PIL import Image
import nd_generation_contract as gc
import nd_inventory as disk
from nd_resolution import Catalog, safe_name
from nd_graphs import Refused, require, hints, executable, digest, sha, WEIGHT


# Output types, link types and ordered frontend widgets. '?' means optional.
NODES = {
    "CheckpointLoaderSimple": ("MODEL CLIP VAE","","ckpt_name"),
    "UNETLoader": ("MODEL","","unet_name weight_dtype"),
    "CLIPLoader": ("CLIP","","clip_name type device?"),
    "DualCLIPLoader": ("CLIP","","clip_name1 clip_name2 type device?"),
    "VAELoader": ("VAE","","vae_name"),
    "LoraLoader": ("MODEL CLIP","model:MODEL clip:CLIP","lora_name strength_model strength_clip"),
    "LoraLoaderModelOnly": ("MODEL","model:MODEL","lora_name strength_model"),
    "CLIPTextEncode": ("COND","clip:CLIP","text"),
    "ConditioningZeroOut": ("COND","conditioning:COND",""),
    "FluxGuidance": ("COND","conditioning:COND","guidance"),
    "ModelSamplingAuraFlow": ("MODEL","model:MODEL","shift"),
    "ModelSamplingSD3": ("MODEL","model:MODEL","shift"),
    "EmptyLatentImage": ("LATENT","","width height batch_size"),
    "EmptySD3LatentImage": ("LATENT","","width height batch_size"),
    "EmptyFlux2LatentImage": ("LATENT","","width height batch_size"),
    "KSampler": ("LATENT","model:MODEL positive:COND negative:COND latent_image:LATENT",
                 "seed steps cfg sampler_name scheduler denoise"),
    "VAEEncode": ("LATENT","pixels:IMAGE vae:VAE",""),
    "VAEDecode": ("IMAGE","samples:LATENT vae:VAE",""),
    "LoadImage": ("IMAGE MASK","","image"),
    "EmptyImage": ("IMAGE","","width height batch_size color"),
    "MaskToImage": ("IMAGE","mask:MASK",""),
    "ImageInvert": ("IMAGE","image:IMAGE",""),
    "ImageScale": ("IMAGE","image:IMAGE","upscale_method width height crop"),
    "ImageQuantize": ("IMAGE","image:IMAGE","colors dither"),
    "ImageAddNoise": ("IMAGE","image:IMAGE","seed strength"),
    "UpscaleModelLoader": ("UPSCALE","","model_name"),
    "ImageUpscaleWithModel": ("IMAGE","image:IMAGE upscale_model:UPSCALE",""),
    "SaveImage": ("","images:IMAGE","filename_prefix"),
    "LoadVideo": ("VIDEO","","file"),
    "SaveImageAdvanced": ("","images:IMAGE","filename_prefix format format.bit_depth format.input_color_space"),
    "LoadAudio": ("AUDIO","","audio"),
    "SaveAudio": ("","audio:AUDIO","filename_prefix"),
    "CreateVideo": ("VIDEO","images:IMAGE audio:AUDIO?","fps"),
    "SaveVideo": ("","video:VIDEO","filename_prefix format format.codec"),
}
MODELS = {
    "ckpt_name":("model","checkpoints"), "unet_name":("model","diffusion_models"),
    "clip_name":("encoder","text_encoders"), "clip_name1":("encoder","text_encoders"),
    "clip_name2":("encoder2","text_encoders"), "vae_name":("vae","vae"),
    "model_name":("upscaler","upscale_models"), "lora_name":("lora","loras"),
}
OUTPUTS = {"SaveImageAdvanced":"exr","SaveImage":"png","SaveAudio":"flac","SaveVideo":"mp4"}
MAX_PIXELS = 4096*4096
MAX_FRAMES = 120


def workflow_path(root,relative):
    require(safe_name(relative) and relative.lower().endswith(".json"),"invalid_workflow")
    return disk.local(Path(root),"ComfyUI","user","default","workflows",*relative.replace("\\","/").split("/"))


def unique(pairs):
    require(len(dict(pairs))==len(pairs),"duplicate_key")
    return dict(pairs)


def stock_widgets(kind, values):
    require(kind in NODES and isinstance(values, list), "api_export_required")
    values = list(values)
    if kind in ("KSampler","ImageAddNoise") and len(values)>1 and values[1] in ("fixed","randomize","increment","decrement"):
        values.pop(1)
    if kind in ("LoadImage","LoadAudio","LoadVideo") and len(values)==2:
        values.pop()
    names = NODES[kind][2].split()
    require(len(values)<=len(names),"api_export_required")
    return {name.rstrip("?"):value for name,value in zip(names,values)}


def parse(path, raw=None):
    if raw is None:
        raw = json.loads(disk.read(path,4*1024*1024),object_pairs_hook=unique)
    require(isinstance(raw,dict),"invalid_graph")
    if "nodes" not in raw:
        return executable(raw.get("prompt",raw)),[], "api"
    require(raw.get("version",0.4)==0.4 and not raw.get("definitions",{}).get("subgraphs"),"api_export_required")
    links,graph = {},{}
    for link in raw.get("links",[]):
        require(isinstance(link,list) and len(link)>=5 and link[0] not in links,"invalid_link")
        links[link[0]] = link
    used = set()
    for n in raw["nodes"]:
        key,kind = str(n["id"]),n["type"]
        if kind in ("NDUI","Note","MarkdownNote"):
            continue
        require(kind in NODES and n.get("mode",0)==0 and key not in graph,"api_export_required")
        inputs = stock_widgets(kind, n.get("widgets_values",[]))
        for pos,slot in enumerate(n.get("inputs",[])):
            lid = slot.get("link")
            if lid is None:
                continue
            edge = links.get(lid)
            require(edge and str(edge[3])==key and edge[4]==pos and lid not in used
                    and slot["name"] not in inputs,"invalid_link")
            used.add(lid)
            inputs[slot["name"]] = [str(edge[1]),edge[2]]
        graph[key] = dict(class_type=kind,inputs=inputs)
    require(used==set(links),"invalid_link")
    return executable(graph),hints(raw),"workflow"


def model_stamp(catalog,kind,name):
    require(safe_name(name) and len(name)<=255 and name.lower().endswith((".safetensors",".sft") if
            kind!="upscale_models" else (".safetensors",".pth")),"unsafe_model")
    parts = name.replace("\\","/").split("/")
    matches = set()
    roots=list(catalog.roots(kind))
    blocked=False
    for base,_,_ in roots:
        try:
            path = disk.local(base,*parts)
        except PermissionError as exc:
            if str(exc)!="linked":
                raise
            # A linked folder may alias an already configured root of the same kind.
            path=base.joinpath(*parts).resolve(strict=False)
            if not any(path.is_relative_to(root.resolve()) for root,_,_ in roots):
                # A missing candidate in a linked tree must not shadow a real model.
                if not path.exists():
                    blocked=True
                    continue
                raise Refused("model_link_outside_roots")
        if path.is_file():
            matches.add(path.resolve())
    require(len(matches)==1,"model_ambiguous" if matches else "model_link_outside_roots" if blocked else "missing_model")
    path = matches.pop()
    st = path.stat()
    if kind=="upscale_models":
        require(st.st_size==67061725 and sha(path.read_bytes())==WEIGHT,"unsupported_upscaler")
    # Fingerprint the local selection without copying weights or exporting absolute paths.
    return digest([str(path),st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns])


def dimensions(width,height,count=1):
    require(all(type(n)==int and 1<=n<=4096 for n in (width,height)) and width*height*count<=MAX_PIXELS*2,
            "invalid_dimensions")


def png_info(raw):
    require(len(raw)<=gc.MAX_FILE,"oversized")
    try:
        with Image.open(io.BytesIO(raw),formats=["PNG"]) as image:
            dimensions(*image.size)
            require(image.n_frames==1,"invalid_image")
            image.load()
            return dict(width=image.width,height=image.height,sha256=sha(raw),bytes=len(raw),mime="image/png")
    except (ValueError,OSError,Image.DecompressionBombError):
        raise Refused("invalid_image") from None


def inspect_graph(graph,alternatives,catalog):
    controls,outputs,models,refs = {},[],{},[]
    visited,active = set(),set()
    def control(key,node,field,value):
        alias=key
        if key in controls:
            if controls[key]["node"]==node and controls[key]["input"]==field:
                return key
            key="p"+node+"__"+alias
            require(key not in controls,"ambiguous_control")
        require(gc.value_ok(key,value),"invalid_"+key)
        controls[key] = dict(gc.FIELDS[alias],node=node,input=field)
        if key!=alias:
            controls[key]["alias"]=alias
        if alias not in ("positive","negative"):
            controls[key]["default"] = value
        return key

    def walk(key):
        require(key in graph and key not in active and re.fullmatch(r"[0-9]{1,12}(?::[0-9]{1,12}){0,8}",key),"invalid_link")
        if key in visited:
            return
        active.add(key)
        node = graph[key]
        kind,args = node["class_type"],node["inputs"]
        require(kind in NODES,"unsupported_node")
        _,ports,widgets = NODES[kind]
        names = {x.rstrip("?") for x in widgets.split()}
        required = {x for x in widgets.split() if not x.endswith("?")}
        for edge in ports.split():
            field,expected = edge.split(":")
            names.add(field)
            if expected.endswith("?") and field not in args:
                continue
            link = args.get(field)
            require(isinstance(link,list) and len(link)==2 and isinstance(link[0],str)
                    and type(link[1])==int and link[1]>=0,"invalid_link")
            walk(link[0])
            types = NODES[graph[link[0]]["class_type"]][0].split()
            require(link[1]<len(types) and types[link[1]]==expected.rstrip("?"),"invalid_link")
        require(required<=args.keys()<=names,"unsupported_fields")
        for field in [x.rstrip("?") for x in widgets.split()]:
            if field not in args:
                continue
            val = args[field]
            if field in MODELS:
                alias,folder = MODELS[field]
                require(isinstance(val,str),"unsafe_model")
                val = args[field] = val.replace("/", "\\")
                alias=control(alias,key,field,val)
                choices = list(dict.fromkeys([val]+[x.replace("/","\\") for x in alternatives.get(alias,[])]))
                require(len(choices)<=16,"model_limit")
                models[alias] = {v:model_stamp(catalog,folder,v) for v in choices}
                controls[alias]["enum"] = choices
            elif field in gc.FIELDS:
                control(field,key,field,val)
                if gc.FIELDS[field]["type"]=="number":
                    args[field]=float(val)
            elif field=="text":
                require(gc.value_ok("positive",val),"invalid_text")
            elif field=="batch_size":
                require(type(val)==int and 1<=val<=(MAX_FRAMES if kind=="EmptyImage" else 1),"invalid_batch")
            elif field in ("guidance","shift","strength","fps"):
                require(type(val) in (float,int) and math.isfinite(val) and
                        (1<=val<=60 if field=="fps" else 0<=val<=(1 if field=="strength" else 30)),"invalid_number")
                args[field]=float(val)
            elif field in ("image","audio","file"):
                require(isinstance(val,str),"invalid_reference")
                refs.append((key,field))
            elif field=="filename_prefix":
                require(isinstance(val,str),"invalid_output")
            else:
                require(isinstance(val,str) and re.fullmatch(r"[\w .+-]{1,64}",val),"invalid_widget")
        if kind=="KSampler":
            for role in ("positive","negative"):
                source = args[role][0]
                while graph[source]["class_type"]=="FluxGuidance":
                    source = graph[source]["inputs"]["conditioning"][0]
                if graph[source]["class_type"]=="CLIPTextEncode":
                    control(role,source,"text",graph[source]["inputs"]["text"])
        if kind=="SaveImageAdvanced":
            require(args["format"]=="exr" and args["format.bit_depth"] in ("16-bit float","32-bit float") and
                    args["format.input_color_space"] in ("sRGB","linear","HDR","linear ACEScg"),"unsupported_codec")
        if kind=="SaveVideo":
            require(args["format"]=="mp4" and args["format.codec"]=="h264","unsupported_codec")
        if kind in OUTPUTS:
            outputs.append(key)
        active.remove(key)
        visited.add(key)

    for key,n in graph.items():
        require(n["class_type"] in NODES,"unsupported_node")
        if n["class_type"] in OUTPUTS:
            walk(key)
    require(1<=len(outputs)<=4 and len(visited)==len(graph),"disconnected_graph")
    require(len(refs)<=8,"multiple_references")
    require(set(alternatives)<=set(models),"invalid_choice")
    require(sum(n["class_type"]=="ImageUpscaleWithModel" for n in graph.values())<=1,"invalid_dimensions")
    return controls,outputs,models,refs


def analyze(root,relative,alternatives=None):
    try:
        path = workflow_path(root,relative)
        raw = json.loads(disk.read(path,4*1024*1024),object_pairs_hook=unique)
        catalog = Catalog(Path(root)/"ComfyUI")
        require(catalog.sections is not None,"invalid_model_paths")
        if isinstance(raw,dict) and raw.get("definitions",{}).get("subgraphs"):
            from nd_ndui import analyze as analyze_nd
            if any(n.get("type")=="NDVariantPreviewSelector" for n in raw.get("nodes",[])):
                return analyze_nd(raw,relative,catalog,alternatives)
            from nd_ndui import expand
            graph,bindings,source=expand(raw),hints(raw),"workflow"
            require(len(graph)<=32,"invalid_graph")
        else:
            graph,bindings,source = parse(path,raw)
        controls,outputs,models,refs = inspect_graph(graph,alternatives or {},catalog)
        visible = {k for k,v in controls.items() if [v["node"],v["input"]] in bindings}
        references=[dict(node=k,input=field,type={"image":"PNG","audio":"WAV","file":"MP4"}[field]) for k,field in refs]
        ref=references[0] if refs else None
        doc = dict(name="user",purpose=relative,version=1,comfy="0.48.0",source=source,controls=controls,
                   graph_sha256=digest(graph),model_sha256=None,local_models=digest(models),reference=ref,
                   output=dict(nodes=outputs,types=[OUTPUTS[graph[k]["class_type"]] for k in outputs]),
                   components=sorted({n["class_type"] for n in graph.values()}),nd_ui=sorted(visible),
                   max_file_bytes=gc.MAX_FILE,iteration_required=True)
        if len(references)>1:
            doc["references"]=references
        validate_sizes(graph)
        return doc,graph
    except (KeyError,TypeError,AttributeError,IndexError,OSError,ValueError,OverflowError,RecursionError):
        raise Refused("invalid_workflow") from None


def validate_sizes(graph,reference=None):
    count = 1
    upscale = any(n["class_type"]=="ImageUpscaleWithModel" for n in graph.values())
    limit = 2048 if upscale else 4096
    if reference:
        if all(n["class_type"] in ("LoadImage","MaskToImage","ImageInvert","ImageScale","SaveImage","SaveImageAdvanced","LoadAudio","SaveAudio","LoadVideo","SaveVideo") for n in graph.values()):
            limit=8192
        require(max(reference["width"],reference["height"])<=limit,"invalid_dimensions")
    for node in graph.values():
        args = node["inputs"]
        if "width" in args:
            count = max(count,args.get("batch_size",1))
            dimensions(args["width"],args["height"],count)
            require(max(args["width"],args["height"])<=limit,"invalid_dimensions")
            if node["class_type"]=="EmptyFlux2LatentImage":
                require(args["width"]%16==args["height"]%16==0,"invalid_dimensions")
    if count>1:
        require(all(n["class_type"] not in ("SaveImage","ImageUpscaleWithModel","VAEEncode") for n in graph.values()),
                "invalid_batch")


def bind(doc,template,params,prefix,reference):
    graph = copy.deepcopy(template)
    for k,v in params.items():
        field = doc["controls"].get(k)
        require(field and gc.value_ok(k,v) and ("enum" not in field or v in field["enum"]),"invalid_parameters")
        graph[field["node"]]["inputs"][field["input"]] = float(v) if field["type"]=="number" else v
    if doc["reference"]:
        require(reference,"input_required")
        for ref in doc.get("references",[doc["reference"]]):
            graph[ref["node"]]["inputs"][ref["input"]] = (reference[ref["node"]] if isinstance(reference,dict) else reference)
    for key in doc["output"]["nodes"]:
        graph[key]["inputs"]["filename_prefix"] = prefix+"-"+key
    if doc.get("source")!="nd-moss":
        validate_sizes(graph)
    return graph

def validate_audio(raw):
    import wave
    require(len(raw)<=gc.MAX_FILE,"oversized")
    try:
        with wave.open(io.BytesIO(raw)) as wav:
            frames=wav.getnframes()
            require(wav.getnchannels() in (1,2) and wav.getsampwidth()==2 and 8000<=wav.getframerate()<=96000
                    and 0<frames<=120*wav.getframerate(),"invalid_audio")
            require(len(wav.readframes(frames))==frames*2*wav.getnchannels(),"invalid_audio")
            return frames/wav.getframerate()
    except (wave.Error,EOFError,OSError,ValueError):
        raise Refused("invalid_audio") from None
