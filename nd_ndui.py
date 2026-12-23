# SPDX-License-Identifier: GPL-3.0-or-later
"""Restricted LiteGraph expansion and reviewed ND UI export semantics.

No extension code or class names supplied by a workflow are imported.
"""
import json
import re

from nd_graphs import require, digest, Refused

# Positional frontend widgets, including gaps for seed behaviour controls.
WIDGETS = {
    'Any Switch (rgthree)': '',
    'Basic data handling: Boolean And': '',
    'Basic data handling: Boolean Not': '',
    'Basic data handling: CastToBoolean': '',
    'Basic data handling: CastToFloat': '',
    'Basic data handling: CastToInt': '',
    'Basic data handling: CastToString': '',
    'Basic data handling: Equal': '',
    'BatchImagesNode': '',
    'CLIPLoader': 'clip_name type device',
    'CR String To Combo': '',
    'ComfyAndNode': '',
    'ComfyMathExpression': 'expression',
    'ComfyNotNode': '',
    'ComfyOrNode': '',
    'ComfySwitchNode': 'switch',
    'CustomCombo': 'choice index option1 option2 option3 option4',
    'DepthAnything_V2': '',
    'DifferentialDiffusionAdvanced': 'multiplier',
    'DiffusionModelLoaderKJ': 'model_name weight_dtype compute_dtype patch_cublaslinear sage_attention enable_fp16_accumulation',
    'DownloadAndLoadDepthAnythingV2Model': 'model precision',
    'EmptyLatentImage': 'width height batch_size',
    'INTConstant': 'value',
    'ImageExists': '',
    'ImageScaleToMaxDimension': 'upscale_method largest_size',
    'ImageScaleToTotalPixels': 'upscale_method megapixels resolution_steps',
    'ImageSharpenKJ': 'method method.strength',
    'InpaintCropImproved': 'downscale_algorithm upscale_algorithm preresize preresize_mode preresize_min_width preresize_min_height preresize_max_width preresize_max_height mask_fill_holes mask_expand_pixels mask_invert mask_blend_pixels mask_hipass_filter extend_for_outpainting extend_up_factor extend_down_factor extend_left_factor extend_right_factor context_from_mask_extend_factor output_resize_to_target_size output_target_width output_target_height output_padding device_mode',
    'InpaintModelConditioning': 'noise_mask',
    'InpaintStitchImproved': '',
    'KSampler': 'seed _ steps cfg sampler_name scheduler denoise',
    'KSamplerSelect': 'sampler_name',
    'LLMTextProcessor': 'model mmproj mtp system_prompt prompt max_tokens temperature top_p top_k repeat_penalty ctx_size memory_mode n_gpu_layers n_cpu_moe_layers seed _ timeout_seconds reasoning enable_processing extra_args video_ffmpeg_dir',
    'LoraLoaderModelOnly': 'lora_name strength_model',
    'MOSSImageControl': 'strength start_percent end_percent',
    'ModelSamplingAuraFlow': 'shift sampling',
    'MossImagePromptWeight': 'text strength',
    'NDBatchImages': 'fit scale_method',
    'NDCharacterBuilder': 'state',
    'NDLayoutPrompt': 'width height layout output_mode',
    'NDLivePreviewBridge': 'method size',
    'NDLoadImages': 'state',
    'NDLoraStack': 'stack',
    'NDMultiSwitch': 'condition',
    'NDOnOff': 'condition',
    'NDOutfitBuilder': 'state',
    'NDPack': 'names',
    'NDResolution': 'state',
    'NDShowAnyAsText': '',
    'NDUILiveBridge': 'tiny_vae size preview fps interval max_frames',
    'NDUnpack': 'names',
    'NDValueSlider': 'state',
    'NDVariantPreviewSelector': 'multi_variant selected_index upscale_trigger filename_prefix save_previews variant_suffix upscaled_suffix upscale_button preview_metadata',
    'PrimitiveBoolean': 'value',
    'PrimitiveInt': 'value',
    'PrimitiveString': 'value',
    'PrimitiveStringMultiline': 'value',
    'SplitImageWithAlpha': '',
    'StringConcatenate': 'string_a string_b delimiter',
    'TextEncodeMOSSImageEdit': 'prompt edit_format image_strength',
    'VAEDecode': '',
    'VAELoader': 'vae_name',
    'easy cleanGpuUsed': '',
    'easy isMaskEmpty': '',
    'easy seed': 'seed',
}

def background_widgets(node, values):
    from nd_user_graph import stock_widgets, NODES
    kind=node["type"]
    if isinstance(values,dict):
        result=dict(values)
        if kind=="VHS_VideoCombine":
            result.pop("videopreview",None)
        return result
    require(isinstance(values,list),"invalid_widget")
    if not values:
        return {}
    layouts={
        "H3Timeline":"sequence base_folder preview_filename export_filename_prefix crf auto_add pin_state restore_groups skip_restore_nodes snap_cuts_to_grid level_lock level_lock_frames level_lock_flicker crossfade crossfade_frames audio_declick level_lock_local duration_seconds upscaling",
        "H3TrimAndSaveVideoWithMCtx":"base_folder filename_prefix crf save_conditioning metadata",
        "ValuePresets (obvpm)":"schema preset values presets names set disabled user_presets",
        "Unbundle (obvpm)":"names get", "NDLoraStackH3Temporal":"stack length _",
        "easy seed":"seed _ _", "CustomCombo":"choice index option1 option2 option3 option4",
        "NDShowAnyAsText":"_", "easy showAnything":"_", "CompatibilityCheck (obvpm)":"_",
        "NDUnpack":"names","NDPack":"names",
    }
    if kind in layouts:
        keys=layouts[kind].split()
    else:
        keys=[p["name"] for p in node.get("inputs",[]) if p.get("widget")]
        if len(values)==len(keys)+1:
            for i,k in enumerate(keys):
                if k in ("noise_seed","seed","value") and values[i+1] in ("fixed","increment","decrement","randomize"):
                    keys.insert(i+1,"_")
                    break
        if kind in NODES and (not keys or len(keys)!=len(values)):
            return stock_widgets(kind,values)
    require(len(keys)==len(values) and len(set(keys)-{"_"})==len(keys)-keys.count("_"),"unmapped_widget")
    return {k:v for k,v in zip(keys,values) if k!="_"}


def expand(raw, *, inspection=None, background=False):
    """Resolve scoped IDs through group interfaces. Count instances, not definitions."""
    # The read-only inspector can supply widget names for additional node types.
    # Registration uses the strict defaults and never consumes inspector output.
    inspect = inspection is not None
    uncertain = inspection.setdefault("uncertain", set()) if inspect else set()
    defs = raw.get("definitions",{}).get("subgraphs",[])
    require((inspect or raw.get("version") == 0.4 or (background and raw.get("version")==1))
            and isinstance(defs, list) and (inspect or defs or background) and len(defs) <= 64, "invalid_subgraphs")
    groups = {g["id"]: g for g in defs}
    require(len(groups) == len(defs) and all(isinstance(k, str) and k not in WIDGETS for k in groups),
            "duplicate_group")
    graph, sources, targets, used = {}, {}, {}, set()
    remaining = [512, 4096]

    def visit(g, prefix, parents, proxy=None):
        remaining[0] -= len(g["nodes"])
        remaining[1] -= len(g.get("links", []))
        require(min(remaining) >= 0 and len(parents) <= 8, "expansion_limit")
        nodes = {n.get("id", 10**11+j) if inspect else n["id"]: n for j,n in enumerate(g["nodes"])}
        require(len(nodes) == len(g["nodes"]) and all(type(i) is int and 0 <= i < 10**12 for i in nodes),
                "duplicate_node")
        links = {}
        for edge in g.get("links", []):
            if isinstance(edge, dict):
                edge = [edge[f] for f in ("id", "origin_id", "origin_slot", "target_id", "target_slot")]
            require(isinstance(edge, list) and len(edge) >= 5 and all(type(i) is int for i in edge[:5]), "invalid_link")
            lid, src, out, dst, port = edge[:5]
            require(lid not in links and 0 <= min(out, port) and max(out, port) < 512, "invalid_link")
            links[lid] = (src, out, dst, port)
            if dst == -20 and proxy:
                if inspect and (port >= len(g.get("outputs", [])) or (prefix, port) in sources):
                    # Old group exports can leave dangling output links. Do not remap
                    # them onto a different socket or infer a new execution route.
                    uncertain.add(prefix + str(src))
                    if (prefix, port) in sources:
                        sources[prefix, port] = None
                    continue
                require(port < len(g["outputs"]) and (prefix, port) not in sources, "invalid_output")
                sources[prefix, port] = (prefix, src, out)
            else:
                if inspect and (dst not in nodes or port >= len(nodes[dst].get("inputs", []))
                                or nodes[dst]["inputs"][port].get("link") != lid):
                    links.pop(lid)
                    uncertain.update((prefix + str(src), prefix + str(dst)))
                    continue
                require(dst in nodes and nodes[dst]["inputs"][port]["link"] == lid, "invalid_link")
            if src == -10 and proxy:
                if inspect and out >= len(g["inputs"]):
                    links.pop(lid)
                    continue
                require(out < len(g["inputs"]), "invalid_link")
            else:
                if inspect and (src not in nodes or out >= len(nodes[src].get("outputs", []))):
                    links.pop(lid)
                    continue
                require(src in nodes and out < len(nodes[src]["outputs"]), "invalid_link")

        for i, node in nodes.items():
            key = prefix + str(i)
            kind, mode = node["type"], node.get("mode", 0)
            if inspect:
                inspection["nodes"][key] = node
            if kind in ("MarkdownNote", "Note"):
                continue
            slots = node.get("inputs", [])
            inputs = {}
            for pos, slot in enumerate(slots):
                lid = slot.get("link")
                if lid is not None:
                    if inspect and (lid not in links or links[lid][2:] != (i,pos) or slot["name"] in inputs):
                        uncertain.add(key)
                        inputs[slot["name"]] = None
                        continue
                    require(lid in links and links[lid][2:] == (i,pos) and slot["name"] not in inputs, "invalid_link")
                    inputs[slot["name"]] = (prefix, *links[lid][:2])
            values = node.get("widgets_values", [])
            if background:
                if kind=="Reroute" or mode==4:
                    require(mode in (0,4) and len(node["outputs"])==1,"unsupported_bypass")
                    matches=[inputs[p["name"]] for p in slots if p["name"] in inputs and
                             (kind=="Reroute" or p.get("type")==node["outputs"][0].get("type")!="*")]
                    require(len(matches)==1,"unsupported_bypass")
                    sources[key+":",0]=matches[0]
                    continue
                require(mode == 0, "unsupported_group_mode")
                if kind in groups:
                    interface = groups[kind]["inputs"]
                    names = [p["name"] for p in interface]
                    require(len(set(names)) == len(names) and names == [p["name"] for p in slots],
                            "unsupported_proxy")
                    require(not node.get("properties", {}).get("proxyWidgets") or not values,
                            "unsupported_proxy")
                    require(len(node.get("outputs", [])) == len(groups[kind]["outputs"]), "invalid_output")
                    if isinstance(values, dict):
                        require(set(values) <= set(names) and not set(values).intersection(inputs)
                                and all(type(v) in (int,str,float,bool) for v in values.values()), "unsupported_proxy")
                        inputs.update(values)
                        values = []
                    if values:
                        require(isinstance(values,list) and len(values)<=len(names)
                                and all(name in inputs for name in names[:-len(values)]),"unsupported_proxy")
                else:
                    try:
                        widgets=background_widgets(node,values)
                    except Refused as exc:
                        exc.location=(key,kind)
                        raise
                    named = node.get("widgets_values_named", {})
                    require(isinstance(named, dict) and all(k not in widgets or widgets[k] == v
                            for k,v in named.items()), "ambiguous_widget")
                    # Extra named entries include frontend-only buttons and seed controls.
                    if not values:
                        widgets = {k:v for k,v in named.items() if k!="control_after_generate" and v is not None}
                    require(all(type(v) in (int,str,float,bool) for v in widgets.values()), "invalid_widget")
                    graph[key] = dict(class_type=kind, inputs={**widgets, **inputs})
                    continue
            if inspect and isinstance(values, dict):
                if kind in groups:
                    for socket in groups[kind]["inputs"]:
                        name = socket["name"]
                        if name in values and isinstance(values[name], (str, int, float, bool)):
                            inputs.setdefault(name, values[name])
                values = []
            if inspect and (not isinstance(values, list) or len(values) > 128):
                uncertain.add(key)
                values = []
            require(type(values) is list and len(values) <= 128, "invalid_widget")
            if kind in groups:
                require(kind not in parents, "recursive_group")
                if inspect and mode != 0:
                    uncertain.add(key)
                require(inspect or mode == 0, "unsupported_group_mode")
                sub = groups[kind]
                interface = sub["inputs"]
                offset = len(interface) - len(values)
                if inspect and (offset < 0 or not set(inputs) <= {p["name"] for p in interface}):
                    uncertain.add(key)
                    offset = len(interface)
                require(inspect or (offset >= 0 and set(inputs) <= {p["name"] for p in interface}), "unsupported_proxy")
                for j, socket in enumerate(interface):
                    name = socket["name"]
                    if name in inputs:
                        targets[key + ":", j] = inputs[name]
                    elif j >= offset:
                        val = values[j - offset]
                        if inspect and type(val) not in (str, int, float, bool):
                            uncertain.add(key)
                            continue
                        require(type(val) in (str, int, float, bool), "invalid_widget")
                        targets[key + ":", j] = val
                used.add(kind)
                visit(sub, key + ":", parents + (kind,), True)
                if inspect and key in uncertain:
                    uncertain.update(child for child in graph if child.startswith(key + ":"))
            elif mode == 4 and (not inspect or kind in ("SkipLayerGuidanceDiTSimple","TemporalScoreRescaling")):
                require(kind in ("SkipLayerGuidanceDiTSimple", "TemporalScoreRescaling")
                        and len(inputs) == 1 and len(node["outputs"]) == 1, "unsupported_bypass")
                sources[key + ":", 0] = next(iter(inputs.values()))
            else:
                from nd_user_graph import NODES
                require(inspect or ((kind in WIDGETS or kind in NODES) and mode == 0), "unsupported_node_" + str(i))
                if inspect:
                    widgets=inspection["widgets"](node)
                else:
                    names=WIDGETS[kind] if kind in WIDGETS else NODES[kind][2]
                    widgets = {f.rstrip("?"):v for f,v in zip(names.split(),values) if f!="_"}
                require(inspect or all(type(v) in (int, str, float, bool) for v in widgets.values()), "invalid_widget")
                graph[key] = dict(class_type=kind, inputs={**widgets, **inputs})

    visit(raw, "", ())
    require(inspect or background or used == set(groups), "unused_group")
    for owner,node in graph.items():
        args = node["inputs"]
        for name, value in args.items():
            seen = set()
            while isinstance(value, tuple):
                if inspect and (value in seen or len(seen) >= 64):
                    uncertain.add(owner)
                    value = None
                    break
                require(value not in seen and len(seen) < 64, "recursive_link")
                seen.add(value)
                prefix, src, port = value
                key = prefix + str(src)
                if src == -10:
                    value = targets.get((prefix, port))
                    if inspect and not isinstance(value,tuple):
                        inspection["proxies"][owner,name] = prefix[:-1]
                elif key in graph:
                    value = [key, port]
                else:
                    value = sources.get((key + ":", port))
                if inspect and value is None:
                    uncertain.add(owner)
                    break
                require(value is not None, "unresolved_port")
            args[name] = value
        if not inspect and not background and node["class_type"] == "CustomCombo":
            args["index"] = [args["option" + str(i)] for i in range(1, 5)].index(args["choice"])
    return graph


def extensions(graph):
    """Apply ND selector cycle splitting and the per-field image loader rewrite."""
    selectors = [k for k,n in graph.items() if n["class_type"] == "NDVariantPreviewSelector"]
    require(len(selectors) == 1 and selectors[0].isdigit(), "unsupported_outputs")
    key = selectors[0]
    a = graph[key]["inputs"]
    values = "nd_vals_" + key
    extra = {
        values: dict(class_type="NDVariantValues", inputs=dict(multi_variant=a["multi_variant"],
                     value=a["selected_index"], upscale=a["upscale_trigger"], value_name="selected_index")),
        "nd_free_" + key: dict(class_type="NDFreeVRAM", inputs=dict(after=[key, 0], target_id=key))
    }

    def unpack(edge):
        n = graph.get(edge[0], {})
        if n.get("class_type") != "NDUnpack":
            return None
        fields = json.loads(n["inputs"]["names"])
        return n["inputs"]["params"], fields[edge[1]]

    parts = {}
    for node in graph.values():
        for name, v in node["inputs"].items():
            if not isinstance(v, list):
                continue
            if v == [key, 0]:
                v[0] = values
                continue
            child = unpack(v)
            if not child or child[1] not in ("enabled", "image", "mask"):
                continue
            parent = unpack(child[0])
            if not parent or graph[parent[0][0]]["class_type"] != "NDLoadImages":
                continue
            owner = parent[0][0]
            loader = graph[owner]["inputs"]
            index = child[0][1]
            field = child[1]
            block = json.loads(loader["state"])["blocks"][index]
            part = "nd_li_%s_%d_%s" % (owner, index + 1, field)
            args = dict(field=field)
            if field == "enabled":
                data = dict(enabled=block["enabled"])
            else:
                data = {f:block[f] for f in ("image", "masked", "edit")}
                data["settings"] = {f:block["settings"][f] for f in ("keepEnabled", "keepApply", "scaleMethod")}
                data["keep"] = block["keep"]
                args.update(params=loader["params"], owner=owner)
            args["block"] = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
            part = parts.setdefault(digest(args), part)
            extra[part] = dict(class_type="NDLoadImagesPart", inputs=args)
            node["inputs"][name] = [part, 0]
    graph.update(extra)
    return graph

# Only this reviewed wiring is executable. Coordinates, titles and notes are immaterial.
# The digest includes scoped IDs, class names, field names and every source port.
MOSS_TOPOLOGY = "15c30b28920701efcedd9f2ff9adc0b1d35987c47c208a87dc33d0c09dbebf4a"
OUTPUT_CLASSES = {"NDVariantPreviewSelector", "NDFreeVRAM", "NDShowAnyAsText",
                  "NDLayoutPrompt", "easy cleanGpuUsed"}


def topology(graph):
    visiting, done = set(), set()

    def walk(k):
        require(k in graph and k not in visiting, "cyclic_or_missing_link")
        if k in done:
            return
        visiting.add(k)
        for v in graph[k]["inputs"].values():
            if isinstance(v, list):
                walk(v[0])
        visiting.remove(k)
        done.add(k)

    for k in graph:
        walk(k)
    return digest({k:[n["class_type"], {f:v if isinstance(v, list) else None for f,v in n["inputs"].items()}]
                   for k,n in graph.items()})


def analyze(raw, relative, catalog, alternatives, *, reviewed_copy=None):
    import nd_generation_contract as gc
    from nd_graphs import hints
    from nd_user_graph import model_stamp, dimensions, disk, safe_name
    require(not alternatives, "invalid_choice")
    graph = extensions(expand(raw)) if reviewed_copy is None else reviewed_copy
    require(topology(graph) == MOSS_TOPOLOGY, "unreviewed_topology")

    require(digest({k:n["inputs"]["names"] for k,n in graph.items()
                    if n["class_type"] in ("NDPack","NDUnpack")}) ==
            "bcae5a88ca25282bb09417191c9fd262e463e21e31e98fdc630d61cd43d1f9ac","unsupported_mapping")

    def args(key):
        return graph[key]["inputs"]

    def state(key):
        return json.loads(args(key)["state"])

    for k in ("10943:10356", "10943:10906"):
        require(args(k)["value"] is False, "disable_prompt_processors")
    for k in ("10149", "10160"):
        require(state(k)["enabled"] is False, "disable_prompt_builders")
    layout = json.loads(args("10164")["layout"])
    require(not layout["boxes"] and not layout["caption"], "disable_prompt_builders")
    require(args("10943:10849")["string_b"] in ("", "\n\n") and
            all(not args(k)["delimiter"] for k in ("10943:10849", "10943:10850")), "unsupported_prompt")
    blocks = state("9213")["blocks"]
    require(len(blocks) == 4 and all(b["enabled"] is False and b["image"] == "example.png"
            and not b["masked"] for b in blocks), "disable_image_inputs")
    for node in graph.values():
        kind, fields = node["class_type"], node["inputs"]
        if kind == "ComfyMathExpression":
            require(fields["expression"] == "a + b", "unsupported_expression")
        elif kind == "LLMTextProcessor":
            require(not fields["extra_args"] and not fields["video_ffmpeg_dir"], "unsafe_llm_arguments")
        elif kind == "EmptyLatentImage":
            require(fields["batch_size"] == 1, "invalid_batch")
    res = state("10005")
    require(res["ratio"] == "custom" and res["method"] == "long side" and res["multiple"] == 32,
            "unsupported_resolution")
    width,height = map(int, res["custom"].split(":"))
    dimensions(width, height)
    require(width % 32 == height % 32 == 0 and res["long"] == max(width,height), "invalid_dimensions")
    steps,cfg = state("10139")["value"], state("10140")["value"]
    require(gc.value_ok("steps",steps) and gc.value_ok("cfg",cfg), "invalid_sampler")
    out = args("10163")
    require(type(out["multi_variant"]) is bool and out["upscale_trigger"] is False and
            out["save_previews"] is True and out["variant_suffix"] == "" and
            out["selected_index"] == 0, "unsupported_outputs")
    # Never let a workflow supply a path for an output or an executable.
    stamps = []
    files = []
    def model(folder,name):
        stamps.append(model_stamp(catalog,folder,name))
        files.append(name)
    model("diffusion_models",args("165:164")["model_name"])
    model("text_encoders",args("165:162")["clip_name"])
    model("vae",args("165:163")["vae_name"])
    model("loras",args("165:10024")["lora_name"])
    stack = json.loads(args("10125")["stack"])
    require(isinstance(stack,list) and len(stack) <= 64, "model_limit")
    for entry in stack:
        require(type(entry["on"]) is bool, "unsafe_model")
        if entry["on"]:
            model("loras",entry["name"])
    # This loader ignores extra_model_paths.yaml and otherwise starts a download.
    depth = args("165:9659")["model"]
    require(safe_name(depth) and re.fullmatch(r"depth_anything_v2_\w+\.safetensors",depth), "unsafe_model")
    folder = disk.local(catalog.comfy,"models") / "depthanything"
    if folder.exists() and disk.linked(folder):
        # Read-only junctions must point to another explicitly configured model root.
        target = folder.resolve(strict=True)
        require(not str(target).startswith(("//",chr(92)*2)) and
                any(base == target and base != folder for base,_,_ in catalog.roots("depthanything")),
                "missing_local_depth")
        folder = target
    path = disk.local(folder,depth)
    require(path.is_file(), "missing_local_depth")
    st = path.stat()
    stamps.append([str(path),st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns])
    files.append(depth)
    controls, visible = {}, []
    ui = hints(raw)
    for name,k,f in (("positive","10943:10846","value"),("negative","6781","value"),("seed","195","seed")):
        v = args(k)[f]
        require(gc.value_ok(name,v),"invalid_"+name)
        controls[name] = dict(gc.FIELDS[name], node=k, input=f)
        if name == "seed":
            controls[name]["default"] = v
        if [k.split(":")[0], f] in ui:
            visible.append(name)

    count = 4 if out["multi_variant"] else 1
    require(args("165:164")["sage_attention"] in ("disabled","auto"), "unsupported_attention")
    fixed = dict(models=files,width=width,height=height,steps=steps,cfg=cfg,
                 prompt_enhancer=False,prompt_converter=False,sage_attention="disabled")
    return dict(name="user",purpose=relative,version=2,comfy="0.48.0",source="nd-moss",
                controls=controls,graph_sha256=digest(graph),workflow_sha256=digest(raw),
                model_sha256=None,local_models=digest(stamps),reference=None, fixed=fixed,
                output=dict(nodes=["10163"],types=["png"],batch=count,width=width,height=height),
                components=sorted({n["class_type"] for n in graph.values()}),nd_ui=sorted(visible),
                max_file_bytes=gc.MAX_FILE,iteration_required=True),graph


def apply_profile(graph, replacements, supplied):
    # Effects disclosed by the owner review. Never modify the source JSON.
    graph["165:164"]["inputs"]["sage_attention"] = "disabled"
    if "positive" in supplied:
        graph["10943:10849"]["inputs"]["string_b"] = ""
    for k, fields in replacements.items():
        graph[k]["inputs"].update(fields)


def fields_for(kind, schema, args):
    fields = schema["input"]
    required = set(fields.get("required",{}))
    allowed = {**fields.get("required",{}), **fields.get("optional",{})}
    for field,spec in list(allowed.items()):
        if spec[0] == "COMFY_AUTOGROW_V3":
            template = spec[1]["template"]
            names = template.get("names") or [template["prefix"]+str(i) for i in range(min(template["max"],512))]
            actual = [field+"."+name for name in names if field+"."+name in args]
            require(template.get("min",0) <= len(actual) <= template.get("max",512), "invalid_dynamic_inputs")
            required.discard(field)
            inner = template["input"]
            desc = list({**inner.get("required",{}), **inner.get("optional",{})}.values())[0]
            allowed.update(dict.fromkeys(actual,desc))
        elif spec[0] == "COMFY_DYNAMICCOMBO_V3":
            choices = [x for x in spec[1]["options"] if x["key"] == args[field]]
            require(len(choices) == 1, "schema_changed")
            for sub,desc in choices[0]["inputs"]["required"].items():
                required.add(field+"."+sub)
                allowed[field+"."+sub] = desc
    if kind == "Any Switch (rgthree)":
        allowed.update(dict.fromkeys(("any_01","any_02"),["*"]))
    elif kind == "CustomCombo":
        allowed["choice"] = ["STRING"]
        allowed.update(dict.fromkeys(("index","option1","option2","option3","option4"),["*"]))
    if not required <= args.keys() <= allowed.keys():
        exc=Refused("schema_changed")
        exc.field=sorted(required-args.keys() or args.keys()-allowed.keys())[0]
        exc.expected=allowed.get(exc.field,["absent"])[0]
        raise exc
    return allowed


# Only these inputs identify files by name (never by list index). Other combo
# widgets, including dynamic/index-based controls, retain the original order.
_FILE_CHOICES = {
    ("LoraLoaderModelOnly", "lora_name"), ("LoraLoader", "lora_name"),
    ("NDUILiveBridge", "tiny_vae"),
    ("DiffusionModelLoaderKJ", "model_name"), ("VAELoader", "vae_name"),
    ("CLIPLoader", "clip_name"), ("DownloadAndLoadDepthAnythingV2Model", "model"),
    ("LLMTextProcessor", "model"), ("LLMTextProcessor", "mmproj"), ("LLMTextProcessor", "mtp"),
}


def _location(node, field):
    # Error codes cross the local API boundary. Never include arbitrary values.
    safe = lambda v: v if re.fullmatch(r"[A-Za-z0-9_.:]{1,96}", str(v)) else "unknown"
    return str(safe(node)) + "." + str(safe(field))


def _fingerprint(kind, schema, args, allowed, replacements):
    # Store only digests. The catalog, private paths and prompt text stay local.
    fields = schema["input"]
    parts = {k:digest(schema.get(k)) for k in ("output", "output_node", "python_module", "output_is_list")}
    parts["hidden"] = digest(fields.get("hidden"))
    for field, value in args.items():
        spec = allowed[field]
        if (kind,field) in _FILE_CHOICES and isinstance(value,str):
            # check_live has already checked actual membership. Preserve both
            # the selected value and any fallback used for a disabled LLM.
            t = spec[0]
            if isinstance(t,list) or (t=="COMBO" and len(spec)>1 and "options" in spec[1]):
                extras = dict(spec[1]) if len(spec)>1 else {}
                extras.pop("options", None)
                extras.pop("default", None)
                spec = ["file" if isinstance(t,list) else "COMBO",
                        extras, replacements.get(field, value), *spec[2:]]
        parts["input."+field] = digest([field in fields.get("required",{}), spec])
    return parts


def changed_field(before, after):
    for key in sorted(before.keys() | after.keys()):
        if before.get(key) == after.get(key):
            continue
        if key not in before or key not in after:
            return _location(key,"node")
        for field in sorted(before[key].keys() | after[key].keys()):
            if before[key].get(field) != after[key].get(field):
                return _location(key, field)
    return "structure"


def check_live(graph, info, *, details=None):
    """Report incompatible server metadata without leaking lookup errors to clients."""
    try:
        return _check_live(graph, info, details=details)
    except (AttributeError, IndexError, KeyError, TypeError) as exc:
        raise Refused("schema_changed") from exc


def _check_live(graph, info, *, details):
    """Bind only the reviewed components. Include dynamic definitions and output flags."""
    schemas, signatures, replacements = {}, {}, {}
    for k,n in graph.items():
        kind,args = n["class_type"], n["inputs"]
        schema = info.get(kind)
        require(schema and "input" in schema, "missing_component_"+k)
        require(bool(schema.get("output_node")) == (kind in OUTPUT_CLASSES), "output_changed_"+k)
        schemas[kind] = [schema.get(f) for f in ("input","output","output_node","python_module","output_is_list")]
        try:
            allowed = fields_for(kind,schema,args)
        except Refused as exc:
            fields = schema["input"]
            missing = set(fields.get("required", {})) - args.keys()
            unknown = args.keys() - fields.get("required", {}).keys() - fields.get("optional", {}).keys()
            key = min(missing or unknown or {"inputs"})
            raise Refused(str(exc)+"_"+_location(k,key)) from None
        for field,v in args.items():
            at = "_"+_location(k,field)
            spec = allowed[field]
            t = spec[0]
            if isinstance(v,list):
                src = graph[v[0]]["class_type"]
                require(src in info and 0 <= v[1] < len(info[src]["output"]), "schema_changed"+at)
                source_type = info[src]["output"][v[1]]
                require(isinstance(t,str) and (source_type in ("*","COMFY_MATCHTYPE_V3")
                        or t in ("*","COMFY_MATCHTYPE_V3") or source_type in t.split(",")), "incompatible_port"+at)
                continue
            choices = t if isinstance(t,list) else (spec[1].get("options") if t=="COMBO" and len(spec)>1 else None)
            if choices is not None and v not in choices:
                # Comfy validates combos even with the LLM branch switched off.
                require(kind=="LLMTextProcessor" and field in ("model","mmproj","mtp","system_prompt")
                        and choices, "invalid_choice"+at)
                replacements.setdefault(k,{})[field] = "none" if "none" in choices else choices[0]
            if t in ("INT","FLOAT"):
                require(type(v) in ((int,) if t=="INT" else (int,float)), "invalid_number"+at)
                if t == "FLOAT" and type(v) is int:
                    replacements.setdefault(k,{})[field] = float(v)
                bounds = spec[1] if len(spec)>1 else {}
                require(bounds.get("min",v) <= v <= bounds.get("max",v), "invalid_number"+at)
            if t == "BOOLEAN":
                require(type(v) is bool,"schema_changed"+at)
            if t == "STRING":
                require(isinstance(v,str),"schema_changed"+at)
        signatures[k] = _fingerprint(kind, schema, args, allowed, replacements.get(k,{}))
    if details is not None:
        details.update(legacy=digest(schemas), fields=signatures)
    return digest(signatures),replacements

def restrict(doc, allowed):
    """Narrow the public controls while retaining the signed-off graph defaults."""
    if allowed is None:
        return doc
    require(doc.get("source")=="nd-moss" and isinstance(allowed,list)
            and set(allowed) <= doc["controls"].keys(), "invalid_parameters")
    return dict(doc, controls={k:v for k,v in doc["controls"].items() if k in allowed},
                nd_ui=[k for k in doc["nd_ui"] if k in allowed])
