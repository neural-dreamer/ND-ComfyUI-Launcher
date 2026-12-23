# SPDX-License-Identifier: GPL-3.0-or-later
"""Experimental graph contracts. Only the local owner can register an executable."""
import copy
import hashlib
import json
from uuid import uuid4
import sqlite3


class Refused(Exception):
    """Stable, non-sensitive protocol error."""


def require(condition, code):
    if not condition:
        raise Refused(code)


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False, ensure_ascii=False)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def digest(value):
    return sha(canonical(value).encode())


def executable(graph):
    require(isinstance(graph, dict) and 0 < len(graph) <= 32, "invalid_graph")
    out = {}
    for key, node in graph.items():
        require(key.isdigit() and isinstance(node, dict) and not set(node)-{"class_type","inputs","_meta"}
                and isinstance(node.get("class_type"), str) and isinstance(node.get("inputs"), dict),
                "api_export_required")
        out[key] = {"class_type": node["class_type"], "inputs": node["inputs"]}
    return out


def hints(workflow):
    """Only unambiguous direct bindings. Never use them to grant write access."""
    sources = {}
    for node in workflow.get("nodes", []):
        uid = node.get("properties", {}).get("nd_ui_src", {}).get("uid")
        if uid:
            sources.setdefault(uid, []).append(str(node["id"]))
    pairs = []
    for widget in workflow.get("extra", {}).get("nd_ui", {}).get("widgets", []):
        for slot in widget.get("slots", {}).values():
            ids = sources.get(slot.get("src"), [])
            if len(ids) == 1 and slot.get("kind","widget") == "widget":
                pairs.append([ids[0], slot.get("name")])
    return pairs


WEIGHT = "c830d067d54fc767b9543a8432f36d91bc2de313584e8bbfe4ac26a47339e899"
# The grant explicitly names a reviewed executable and its contract. No arbitrary
# graph, file name, widget ID or model is accepted from a protocol caller.
SPECS = {
    "solid": ("Invert a solid colour", 128, ["3"], {"color": (["1"], "color", 0, 16777215)}),
    "reference": ("Quantize a reference", 256, ["4"], {"colors": (["3"], "colors", 4, 128)}),
    "variants": ("Four seeded palettes", 224, ["5","8","11","14"],
                 {"seed": (["3","6","9","12"], "seed", 0, 2147483644)}),
    "enlarge": ("RealESRGAN x2 on one approved preview", 448, ["4"], {}),
}


def issue(directory, client, instance, grant, *, ticket=None):
    """Trusted local owner only. Losing the journal must never re-enable a ticket."""
    ticket = ticket or uuid4().hex
    db = sqlite3.connect(directory/"jobs.sqlite", timeout=25)
    try:
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS jobs (ticket TEXT PRIMARY KEY,record TEXT NOT NULL)")
            row = dict(ticket=ticket, client=client, instance=instance, events=[],
                       contract=grant["contract"], graph=grant["graph"], budget=grant["budget"])
            db.execute("INSERT INTO jobs VALUES (?,?)",(ticket,canonical(row)))
    finally:
        db.close()
    return ticket


def register_manual(raw, capture, workflow, *, source, invert, output, minimum, maximum):
    """Owner maps a bare stock workflow to the reviewed solid-colour recipe."""
    graph = executable(raw)
    require(set(graph)=={source,invert,output} and len(graph)==3, "unexpected_nodes")
    src = graph[source]
    require(src["class_type"]=="EmptyImage" and
            src["inputs"]==dict(width=128,height=128,batch_size=1,color=src["inputs"].get("color")) and
            graph[invert]==dict(class_type="ImageInvert",inputs=dict(image=[source,0])) and
            graph[output]["class_type"]=="SaveImage" and graph[output]["inputs"].get("images")==[invert,0]
            and set(graph[output]["inputs"])=={"images","filename_prefix"}, "unsupported_manual_mapping")
    require(type(minimum) is int and type(maximum) is int and 0<=minimum<=maximum<=16777215,
            "invalid_control")
    return register("solid",graph,capture,workflow,
                    mapping=([output],{"color":([source],"color",minimum,maximum)}))


def register(name, raw, capture, workflow, *, mapping=None):
    """Owner operation, not exposed as an MCP tool. Pin the returned record separately."""
    require(name in SPECS, "unknown_template")
    graph = executable(raw)
    require(capture.get("status") == "success" and
            all(digest(executable(capture[k])) == digest(graph) for k in ("submitted","executed")),
            "frontend_required")
    purpose, side, saves, controls = SPECS[name]
    if mapping is not None:
        saves,controls = mapping
    bindings = hints(workflow)
    if name == "reference":
        require(["3","colors"] in bindings and capture.get("nd") == [16,32,True], "frontend_required")
    for ids, key, lo, hi in controls.values():
        for i in ids:
            require(type(graph[i]["inputs"][key]) is int and lo <= graph[i]["inputs"][key] <= hi+len(ids)-1,
                    "invalid_control")
    require(sorted(k for k,n in graph.items() if n["class_type"] == "SaveImage") == sorted(saves), "outputs_changed")
    return dict(name=name, purpose=purpose, version=1, graph_sha256=digest(graph),
                registration="manual" if mapping is not None else "reviewed", hints=bindings,
                mode={"variants":"preview","enlarge":"selection"}.get(name,"single"),
                controls={k:dict(nodes=v[0],input=v[1],minimum=v[2],maximum=v[3],type="integer")
                          for k,v in controls.items()},
                reference=None if name=="solid" else dict(type="PNG",size=224 if name=="enlarge" else 512,
                    source="verified_preview" if name=="enlarge" else "owner_input"),
                fixed="all other graph inputs except generated storage names",
                output=dict(nodes=saves,type="PNG",width=side,height=side,frames=1),
                components=sorted({node["class_type"] for node in graph.values()}),
                model_sha256=WEIGHT if name=="enlarge" else None, comfy="0.48.0",
                success="completed + matching prompt + decoded PNG per output + persisted digest")


def load(directory, name):
    require(name in SPECS, "unknown_template")
    doc = json.loads((directory/"registry.json").read_text(encoding="utf8"))[name]
    graph = executable(json.loads((directory/(name+".json")).read_text(encoding="utf8")))
    require(digest(graph)==doc["graph_sha256"] and doc["name"]==name, "graph_changed")
    return doc,graph


def bind(doc, template, args, prefix, reference=None):
    require(digest(template)==doc["graph_sha256"], "graph_changed")
    graph = copy.deepcopy(template)
    require(set(args)==set(doc["controls"]), "invalid_parameters")
    for key,value in args.items():
        field = doc["controls"][key]
        require(type(value) is int and field["minimum"] <= value <= field["maximum"], "out_of_range")
        for offset,i in enumerate(field["nodes"]):
            graph[i]["inputs"][field["input"]] = value + offset
    if doc["reference"]:
        require(reference, "input_required")
        if doc["name"]=="media":
            graph["3"]["inputs"]["audio"] = reference
        else:
            graph["1"]["inputs"]["image"] = reference
    for i in doc["output"]["nodes"]:
        graph[i]["inputs"]["filename_prefix"] = prefix+"-"+i
    return graph


def verify_set(manifest, chosen, expected, read):
    require(type(chosen) is int and 1 <= chosen <= 4 and len(manifest)==4 and
            digest(manifest)==expected, "stale_preview_set")
    files = [read(r["sha256"]) for r in manifest]
    require(all(sha(b)==r["sha256"] for b,r in zip(files,manifest)), "stale_preview_set")
    return files[chosen-1]
