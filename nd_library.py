# SPDX-License-Identifier: GPL-3.0-or-later
"""Read local template assets, public model metadata and managed node schemas."""
import base64
import json
import os
import psutil
import re
from urllib.parse import urlsplit

import nd_graph_view as view
import nd_inventory as disk
from nd_graphs import digest, require, Refused, sha


def header(file, op):
    from nd_catalog import stamp
    p = file.path
    if p.suffix.lower() != ".safetensors":
        return dict(format="unsupported", sources=[], metadata={})
    if disk.linked(p) or not p.resolve(strict=True).is_relative_to(file.root):
        raise PermissionError
    with p.open("rb") as stream:
        if os.fstat(stream.fileno()).st_nlink!=1 or stamp(os.fstat(stream.fileno())) != file.signature:
            raise PermissionError
        size = int.from_bytes(stream.read(8), "little")
        if not 2 <= size <= min(8 << 20, file.signature[2]-8):
            raise ValueError
        doc = json.loads(stream.read(size))
        if stamp(os.fstat(stream.fileno())) != file.signature or not isinstance(doc, dict):
            raise ValueError
    meta = view.mapping(doc.get("__metadata__"))
    data, urls = {}, set()
    for key, value in meta.items():
        if not isinstance(value, str):
            continue
        if key in ("modelspec.architecture", "modelspec.title", "modelspec.resolution",
                   "modelspec.prediction_type", "ss_base_model_version", "format", "architecture"):
            if disk.label(value)!="[hidden]":
                data[key] = value
        if key in ("modelspec.source", "modelspec.url", "source", "url", "model_url", "repo_url"):
            u = urlsplit(value)
            if (u.scheme == "https" and u.netloc in ("huggingface.co","civitai.com","github.com")
                    and re.fullmatch(r"/[\w./%+-]{1,400}", u.path)):
                urls.add("https://"+u.netloc+u.path)
    if op == "model_sources":
        return dict(sources=sorted(urls), origin="embedded_metadata", verified=False)
    return dict(format="safetensors", header_bytes=size, metadata=data, tensors=len(doc)-int("__metadata__" in doc))


def folder(root):
    return disk.local(root, "python_embeded", "Lib", "site-packages",
                      "comfyui_workflow_templates_json", "templates")


def template(root, name):
    require(re.fullmatch(r"[\w][\w. -]{0,249}\.json", name)
            and not re.match(r"(?i)(con|aux|prn|nul|com\d|lpt\d)\.", name), "invalid_template")
    path = disk.local(folder(root), name)
    require(path.is_file() and path.stat().st_size <= view.MAX_BYTES, "template_unavailable")
    before = path.stat()
    require(before.st_nlink==1 and path.resolve().parent==folder(root).resolve(), "linked_template")
    with path.open("rb") as f:
        require(os.path.samestat(before, os.fstat(f.fileno())), "version_changed")
        raw = f.read(view.MAX_BYTES+1)
    after = path.stat()
    require(os.path.samestat(before,after) and before.st_mtime_ns==after.st_mtime_ns
            and len(raw)==after.st_size, "version_changed")
    require(len(raw) <= view.MAX_BYTES, "graph_too_large")
    doc = json.loads(raw.decode("utf-8-sig"))
    require(isinstance(doc, dict) and isinstance(doc.get("nodes"), list), "ui_workflow_required")
    return raw, doc


def page(rows, args):
    start = args.get("offset", 0)
    end = start + args.get("limit", 16)
    return dict(items=rows[start:end], total=len(rows), next_offset=end if end<len(rows) else None)


def schema(item, args):
    rows = []
    for group in ("required", "optional"):
        for name, spec in view.mapping(view.mapping(item.get("input")).get(group)).items():
            if not isinstance(spec, list) or not spec:
                continue
            options = view.mapping(spec[1]) if len(spec)>1 else {}
            choices = spec[0] if isinstance(spec[0], list) else options.get("options")
            row = dict(name=name[:160], required=group=="required", type=spec[0][:128] if isinstance(spec[0],str) else "COMBO")
            for key in ("min","max","step","default"):
                if type(options.get(key)) in (int,float,bool):
                    row[key] = options[key]
            if isinstance(choices, list):
                row["choice_count"] = len(choices)
                if name in ("type","scheduler","sampler_name","weight_dtype","device"):
                    row["choices"] = [v for v in choices[:100] if isinstance(v,str) and re.fullmatch(r"[\w.+ -]{1,64}",v)]
            rows.append(row)
    return dict(**page(rows,args), outputs=[str(v)[:128] for v in view.seq(item.get("output"))[:128]],
                output_node=bool(item.get("output_node")))


def inspect_library(snap, op, args, issues, *, check_models=False):
    import nd_editor
    from nd_generation import LiveServer
    query = args.get("query","").casefold()
    try:
        if op=="template_search":
            directory = folder(snap.root)
            require(directory.is_dir(), "templates_not_installed")
            names = sorted(p.name for p in directory.iterdir() if query in p.name.casefold()
                           and p.suffix==".json" and not disk.linked(p) and p.is_file())
            return page(names,args)
        if op=="template_read":
            raw, doc = template(snap.root,args["template"])
            version = sha(raw)
            require(args.get("version",version)==version, "version_changed")
            start = args.get("offset",0)
            require(start<len(raw), "invalid_offset")
            chunk = raw[start:start+32768]
            end = start+len(chunk)
            refs = []
            if not start:
                for node in view.Graph(doc).raw.values():
                    for model in view.seq(view.mapping(node.get("properties")).get("models")):
                        if isinstance(model,dict) and len(refs)<32:
                            refs.append({k:str(model[k])[:512] for k in ("name","directory","url") if k in model})
            return dict(version=version, bytes=len(raw), sha256=sha(raw), models=refs,
                        base64=base64.b64encode(chunk).decode(),offset=start,next_offset=end if end<len(raw) else None)
        if op=="editor_status":
            try:
                nd_editor.current(snap,binding=True)
                return dict(connected=True)
            except view.Invalid as e:
                return dict(connected=False, reason=str(e))
        require(snap.state=="ready","managed_server_required")
        server = LiveServer(snap,lambda:None)
        try:
            objects = server.request("/object_info")
        finally:
            server.http.close()
        require(isinstance(objects,dict),"schema_changed")
        if op=="node_search":
            return page(sorted(k for k in objects if len(k)<=512 and query in k.casefold()),args)
        if op=="node_schema":
            require(isinstance(objects.get(args["node"]),dict),"missing_component")
            return schema(objects[args["node"]],args)
        doc = view.saved(snap.root,args["path"])
        require(digest(doc)==args["version"],"version_changed")
        graph = view.Graph(doc)
        if check_models:
            from nd_parameters import Resolver
            from nd_user_graph import MODELS, NODES
            bindings=Resolver(graph,doc,objects,{})
            for key,node in graph.rows.items():
                if node["type"] not in NODES or not set(NODES[node["type"]][2].split()).intersection(MODELS):
                    continue
                for field in bindings.raw_fields(key):
                    if (field.get("input") in MODELS and field.get("_choices")
                            and isinstance(field.get("_value"),str) and field["_value"] not in field["_choices"]):
                        graph.warnings.add("model_choice_mismatch")
        for (dst, slot), (source, port) in graph.inputs.items():
            if dst not in graph.rows:
                graph.warnings.add("missing_target")
                continue
            start = graph.rows.get(source,{})
            end = graph.rows[dst]
            if port < 0 or slot < 0 or not start:
                continue
            outputs = view.seq(view.mapping(objects.get(start["type"])).get("output"))
            inputs = view.seq(graph.raw[dst].get("inputs"))
            if start["type"] in objects and port >= len(outputs):
                graph.warnings.add("invalid_output_port")
            if graph.format=="ui" and slot >= len(inputs):
                graph.warnings.add("invalid_input_port")
            elif slot < len(inputs) and port < len(outputs):
                expected = view.mapping(inputs[slot]).get("type")
                actual = outputs[port]
                if (isinstance(expected,str) and isinstance(actual,str) and "*" not in (actual,expected)
                        and actual!="COMFY_MATCHTYPE_V3" and expected!="COMFY_MATCHTYPE_V3"
                        and actual not in expected.split(",")):
                    graph.warnings.add("port_type_mismatch")
        missing = sorted({r["type"] for r in graph.rows.values() if r["kind"]=="node"
                          and r["type"] not in objects and r["type"] not in ("Note","MarkdownNote","Reroute")})
        return dict(**page(missing,args), nodes=len(graph.rows), warnings=sorted(graph.warnings),
                    structural_only=True, compatible=bool(graph.rows) and not missing and not graph.warnings)
    except (Refused,view.Invalid) as e:
        issues.add(str(e))
    except (OSError,ValueError,KeyError,TypeError,AttributeError,psutil.Error):
        issues.add("library_unavailable")
