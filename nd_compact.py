# SPDX-License-Identifier: GPL-3.0-or-later
"""Short, permission-filtered client vocabulary over the same validated REST operations."""
import hashlib
import json
import time
from uuid import uuid4

import nd_runtime as runtime
import nd_generation_contract as gc
import nd_service_contract as sc

GROUPS = {
    "nd_info": ("Inspect the launcher or machine.", "build runtime profiles process environment hardware diagnostics queue"),
    "nd_server": ("Manage ComfyUI. Stop/restart targets the current managed instance.", "connect start stop restart"),
    "nd_watch": ("Observe runtime. Read events or cancel by job_id.", "observe job events cancel"),
    "nd_workflows": ("template_search query → template_read template → workflow_edit edit.template+version+show. node_search query, node_schema node. editor_status then workflow_edit mode editor_open. workflow_validate path+version. Find workflows. workflow_graph reads path, editor_graph reads visible tab. Search query/group then pass node + version. With node set parameters=true for inputs and sources. workflow_text reads private values and previews proposed scalars. workflow_edit creates or edits UI JSON with edit. Only dependency checks may start ComfyUI.", "workflows workflow_dependencies workflow_graph editor_graph workflow_text workflow_edit template_search template_read node_search node_schema editor_status workflow_validate"),
    "nd_models": ("Search model files. Use loader_name for widgets. manager=true searches LoRA cards with tag/base_model or reads a card by model_id.", "models find_models model_info model_duplicates model_metadata model_sources"),
    "nd_packages": ("List packages or node trash.", "packages node_trash"),
    "nd_check_python": ("Check pip and imports using the build Python.", "environment_check"),
    "nd_versions": ("Read only. Check core, check one Git node by package, or preview a core update by mode. No installation.", "update_check node_check update_plan"),
    "nd_update": ("Apply a core update by mode after review in nd_versions.", "update_apply"),
    "nd_nodes": ("Manage one node. Install requires an exact GitHub owner/repo.", "node_install node_update node_reinstall node_dependencies node_script node_enable node_disable node_remove node_restore node_purge"),
    "nd_points": ("List or compare restore points.", "backups backup_compare"),
    "nd_backup": ("Create, restore or delete a restore point.", "backup_create backup_restore backup_delete"),
    "nd_downloads": ("List downloads. For control use download_id.", "downloads download_pause download_resume download_cancel"),
    "nd_download": ("Download a model. HF needs repository, revision, file, kind. Civitai needs version_id, file_id, kind. source=lora_manager: Civitai version_id or civitai_url, kind, optional file_id.", "download_model"),
    "comfyui_check": ("Preview via prepare (id, path, version, output=auto or sink ID, auto_editor=true for frontend fallback). May start ComfyUI. Omit arguments to list tickets.", "comfyui_check"),
    "comfyui_input": ("Transfer a reference using the role in the checked contract.", "comfyui_input"),
    "comfyui_run": ("Run a checked ticket. Temporary graph: iteration=1, parameters={}. May start ComfyUI.", "comfyui_run"),
    "comfyui_status": ("Read ticket status and outputs.", "comfyui_status"),
    "comfyui_result": ("Read verified output. For chunks use offset and next_offset.", "comfyui_result"),
    "nd_generation": ("Choose a preview, cancel a job or release models.", "comfyui_choose comfyui_cancel comfyui_free"),
}
LIVE = {"workflow_dependencies","comfyui_check","comfyui_input","comfyui_run"}
BUSY = {"queued","starting","stopping","checking","running"}
MUTATE = sc.WRITE | sc.CONTROL | (gc.RIGHTS.keys()-gc.READ) | {"start","stop","restart","cancel","observe","workflow_edit"}
HINTS = {
    "unconfirmed": "Outcome unknown. Read comfyui_status with the same ticket. Do not resubmit or create another ticket.",
    "preflight_unavailable": "No submission. Check runtime and repeat the same request when ready. Keep this ticket.",
    "preflight_failed": "No submission. Inspect diagnostic.stage and error_type before retrying.",
    "ambiguous_output": "Multiple MP4 files match this submission. Review the project folder. Do not submit again.",
    "project_unavailable": "Check access to the recorded H3 project folder, then read the same ticket.",
    "missing_output": "Verify the clip in Director and retry the same result ticket. Do not run a replacement.",
    "model_access_denied": "Inspect diagnostic.node and parameter. Check permissions on the configured model roots.",
    "model_link_outside_roots": "Register the model folder for this model type before using its linked files.",
    "prepare_access_denied": "Inspect diagnostic.stage and folder permissions. Nothing was queued.",
    "unverified_launcher": "Check the running launcher path and selected MCP profile. No key was sent.",
    "launcher_unavailable": "Open the launcher and check API status. After replacing the EXE, confirm tray startup again if needed.",
    "invalid_node": "Inspect diagnostic.node in the selected output branch. Check the saved workflow before submitting.",
    "preparation_failed": "Preparation failed before queue submission. Inspect diagnostic.error_type and the selected graph.",
    "forbidden": "Check the client preset in Launcher.",
    "plan_expired": "Check the previous result before preparing another operation.",
    "approval_required": "Confirm in Launcher and repeat the same call within 120 seconds.",
    "instance_changed_reconnect": "Check nd_info build or refresh tools/list. Inspect state before any new command.",
    "backup_permission_required": "Grant backup creation before changing nodes.",
    "server_running": "Stop managed ComfyUI when the queue is idle.",
    "no_owned_start": "Only a process started by this session can be restored.",
    "runtime_changed": "Refresh runtime state. Do not stop another process.",
    "not_granted": "List registered tickets with comfyui_check.",
    "managed_server_required": "Check start permission and the managed server.",
    "check_failed_review_runtime": "Check server state. Use nd_server restore only after confirming the queue is idle.",
    "editor_conversion_required": "For saved files try prepare with auto_editor=true and the verified output ID. Keep the copy active until submission.",
    "output_missing": "Use diagnostic.outputs to select an output node, or output=auto for a unique output.",
    "multiple_outputs": "Select the intended output ID from diagnostic.outputs and prepare again.",
    "schema_changed": "Inspect diagnostic.node and diagnostic.parameter with node_schema. Check the workflow version before preparing again.",
    "unsafe_project": "Use a relative H3 project name without traversal or a drive prefix.",
    "timeline_auto_add": "Disable automatic timeline insertion in the saved copy before background execution.",
    "model_choice_missing": "Refresh find_models and use the exact loader_name of an installed model.",
    "ambiguous_owner": "Cannot verify queue ownership. Keep this ticket. Do not submit again.",
    "prompt_id_mismatch": "History returned another prompt ID. Keep this ticket. Do not submit again.",
    "prompt_payload_mismatch": "The recorded graph differs from the submitted prompt. Keep this ticket. Do not submit again.",
    "plan_changed": "Inspect the active dependencies and prepare a new copy with a new intent id.",
    "plan_expired": "Check the original ticket status before preparing a new intent.",
    "input_required": "Upload each missing role using comfyui_input before submitting.",
    "bad_parameters": "Check the action and supply only its fields. Do not send a plan ID.",
    "ambiguous_source": "Ask for the exact repository, file, revision or model version.",
}


def actions(name, allowed):
    ops = [op for op in GROUPS[name][1].split() if op in allowed and
           (op != "update_apply" or "update_plan" in allowed)]
    if name == "nd_server" and {"stop","runtime","start"} <= allowed:
        ops.append("restore")
    return ops


def catalog_names(allowed):
    return {name for name in GROUPS if actions(name, allowed)}


def fields(op, schema):
    if op == "restore":
        return {}
    raw = schema("update_plan" if op=="update_apply" else op)
    result = {k:v for k,v in raw["properties"].items() if k not in ("request_id","plan_id")}
    if op in {"stop","restart"}:
        result["process_id"] = dict(runtime.ID, description="Optional if runtime.read granted.")
    return result


def tools(allowed, schema, ask=()):
    result=[]
    for name, (desc, _) in GROUPS.items():
        ops=actions(name, allowed)
        if not ops:
            continue
        props={}
        required=[]
        if name.startswith("nd_"):
            props["action"]=dict(type="string",enum=ops)
            required.append("action")
        else:
            required.extend(schema(name)["required"])
            if name=="comfyui_run" and "comfyui_check" in allowed:
                required.remove("graph_sha256")
                desc+=" Graph hash is resolved from the ticket if omitted."
        for op in ops:
            props.update(fields(op,schema))
        if sc.WRITE.intersection(ops):
            props["preview"]=dict(type="boolean", default=False)
            desc+=" Writes automatically plan then apply. Set preview=true to inspect only."
        starts=bool(LIVE.intersection(ops) and {"runtime","start"} <= allowed)
        if starts:
            props["auto_start"]=dict(type="boolean",default=True)
        if "workflow_dependencies" in ops and starts and "stop" in allowed:
            props["restore"]=dict(type="boolean", default=False,description="Stop only after this check started the server.")
        if name in ("nd_info","nd_workflows","nd_models","nd_packages","nd_points","nd_downloads"):
            props["details"]=dict(type="boolean",default=False)
        if set(ops).intersection(ask):
            desc+=" Some actions require owner approval."
        write=bool(MUTATE.intersection(ops) or starts)
        result.append(dict(name=name,description=desc,
            inputSchema=dict(type="object",properties=props,required=required,additionalProperties=False),
            annotations=dict(readOnlyHint=not write and "environment_check" not in ops,
                             destructiveHint=bool(set(ops)&(sc.WRITE|{"workflow_edit","stop","restart","comfyui_cancel","comfyui_free"})) or "restore" in props,
                             idempotentHint=not write,openWorldHint=bool(set(ops)&(sc.WRITE|sc.UPDATES|{"node_check"})))))
    return result


def brief(op, data):
    if not isinstance(data.get("data"),dict):
        return data
    body=data["data"].copy()
    if op=="workflow_dependencies":
        body={k:body[k] for k in ("path","summary","coverage") if k in body}
    if op=="workflows":
        body["items"]=[{k:v for k,v in row.items() if k in ("path","match")} for row in body.get("items",[])]
    if op=="diagnostics":
        body.pop("events",None)
    return dict(status=data.get("status"),reasons=data.get("reasons",[]),data=body,
                **({"restoration":data["restoration"]} if "restoration" in data else {}))


class Assistant:
    """Keep a single request ID per step, including across polls and owner approvals."""
    def __init__(self, bridge, names, validate, failure):
        self.bridge=bridge
        self.names=names
        self.validate=validate
        self.failure=failure
        self.pending={}
        self.started=None
        self.finished={}

    def run(self, name, args):
        spec=next((x["inputSchema"] for x in self.bridge.available if x["name"]==name),None)
        if not spec:
            raise self.failure("forbidden")
        if not isinstance(args,dict):
            raise self.failure("bad_parameters")
        op=args.get("action",name)
        if not isinstance(op,str):
            raise self.failure("bad_parameters")
        if name.startswith("nd_") and op not in spec["properties"]["action"]["enum"]:
            raise self.failure("forbidden")
        if args.keys()-spec["properties"].keys():
            raise self.failure("bad_parameters")
        flags={"details","preview","auto_start","restore"}
        if op=="start":
            flags.remove("preview")  # ComfyUI preview mode, not a service dry run.
        if any(type(args[k]) is not bool for k in flags & args.keys()):
            raise self.failure("bad_parameters")
        params={k:v for k,v in args.items() if k not in flags|{"action"}}
        if ("restore" in args and args.get("auto_start") is False):
            raise self.failure("bad_parameters")
        if (("preview" in args and op!="start" and op not in sc.WRITE) or ("restore" in args and op!="workflow_dependencies")
                or ("auto_start" in args and op not in LIVE)):
            raise self.failure("bad_parameters")
        check="update_plan" if op=="update_apply" else op
        probe=params.copy()
        resolve_hash=op=="comfyui_run" and "graph_sha256" not in params and "comfyui_check" in self.bridge.ops
        if resolve_hash:
            probe["graph_sha256"]="0"*64
        if op in ("stop","restart"):
            probe.setdefault("process_id","0"*32)
        if check in sc.RIGHTS or check in runtime.ACTIONS:
            probe["request_id"]="0"*32
        if (op=="restore" and params) or (op!="restore" and not self.validate(check,probe)):
            raise self.failure("ambiguous_source" if op in ("node_install","download_model") else "bad_parameters")
        key=hashlib.sha256(json.dumps([name,args],sort_keys=True).encode()).digest()
        now=time.monotonic()
        self.finished={k:v for k,v in self.finished.items() if v>now}
        if key in self.finished:
            return dict(state="duplicate",next_action="Already submitted. Inspect status before a new request.")
        if len(self.pending)>=128 and key not in self.pending:
            raise self.failure("job_limit")
        if op in ("connect","build","runtime") and self.pending.get(key,{}).get("target") != self.bridge.target:
            self.pending.pop(key,None)
        state=self.pending.setdefault(key,{"target":self.bridge.target})
        if state["target"]!=self.bridge.target:
            raise self.failure("instance_changed_reconnect")
        until=time.monotonic()+12

        def step(tag, action, values):
            rid=state.setdefault(tag,uuid4().hex)
            payload=dict(values)
            if action in runtime.ACTIONS or action in sc.RIGHTS or action=="observe":
                payload["request_id"]=rid
            while True:
                out=self.bridge.call(self.names[action],payload,internal_id=rid)
                if action not in runtime.ACTIONS and action not in sc.RIGHTS:
                    return out
                if out.get("state") not in BUSY or time.monotonic()>=until:
                    return out
                time.sleep(.25)

        def finish(out, keep=False):
            if not keep:
                self.pending.pop(key,None)
                if (op in sc.WRITE or op=="restart") and not args.get("preview") and out.get("state") in ("completed","ready"):
                    self.finished[key]=time.monotonic()+120
            if keep:
                return dict(out,next_action="Repeat this exact call to continue.")
            if out.get("state") in ("failed","interrupted","expired"):
                out.setdefault("next_action",HINTS.get(out.get("reason"),"Inspect diagnostics before retrying."))
            return out if args.get("details") else brief(op,out)

        try:
            if op in LIVE and args.get("auto_start",True) and "auto_start" in spec["properties"] and (op!="comfyui_check" or params):
                if "launch" not in state and "online" not in state:
                    status=step("before","runtime",{})
                    state["online"]=status["state"]!="stopped"
                if not state.get("online") and "owned" not in state:
                    result=step("launch","start",{})
                    if result["state"]!="ready":
                        return finish(result,result["state"] in BUSY)
                    state["owned"]=None if result.get("reason")=="already_running" else result["process_id"]
                    if state["owned"]:
                        self.started=(self.bridge.target,state["owned"])
            if resolve_hash:
                if "graph" not in state:
                    grant=step("contract","comfyui_check",dict(ticket=params["ticket"]))
                    state["graph"]=(grant.get("contract") or {}).get("graph_sha256")
                params["graph_sha256"]=state["graph"]
                if not self.validate(op,params):
                    raise self.failure("check_ticket_contract")
            if op=="restore":
                if not self.started or self.started[0]!=self.bridge.target:
                    raise self.failure("no_owned_start")
                params["process_id"]=self.started[1]
                check="stop"
            if check in ("stop","restart") and "process_id" not in params:
                if "pid" not in state:
                    state["pid"]=step("current","runtime",{}).get("process_id")
                if not state["pid"]:
                    raise self.failure("managed_server_required")
                params["process_id"]=state["pid"]
            if op in sc.WRITE and "apply" not in state:
                plan=step("plan",check,params)
                if plan["state"]!="planned" or args.get("preview"):
                    return finish(plan,plan["state"] in BUSY)
                state["apply"]=plan["plan_id"]
            if "apply" in state:
                params={"plan_id":state["apply"]}
                check=op
            if check in ("workflows","packages","models","backups","downloads","find_models","model_duplicates") and not args.get("details"):
                params.setdefault("limit",8)
            if "answer" not in state:
                result=step("main",check,params)
                if check in sc.RIGHTS or check in runtime.ACTIONS:
                    if result.get("state") in BUSY:
                        return finish(result,True)
                if check=="stop" and result.get("state")=="stopped" and self.started==(self.bridge.target,params["process_id"]):
                    self.started=None
                if check=="start" and result.get("state")=="ready" and result.get("reason")!="already_running":
                    self.started=(self.bridge.target,result["process_id"])
                if not (args.get("restore") and state.get("owned")):
                    return finish(result)
                state["answer"]=brief(op,result) if not args.get("details") else result
            restored=step("cleanup","stop",dict(process_id=state["owned"]))
            if restored["state"] in BUSY:
                return finish(restored,True)
            if restored["state"]=="stopped":
                self.started=None
            return finish(dict(state["answer"],restoration=restored))
        except self.failure as exc:
            if str(exc) not in ("approval_required","launcher_unavailable","api_error","unverified_launcher"):
                self.pending.pop(key,None)
            if state.get("owned") and args.get("restore") and "cleanup" not in state and str(exc) not in ("approval_required","api_error","launcher_unavailable","unverified_launcher"):
                try:
                    cleanup=step("cleanup","stop",dict(process_id=state["owned"]))
                except self.failure:
                    raise self.failure("check_failed_review_runtime") from exc
                if cleanup.get("state")=="stopped":
                    self.started=None
                else:
                    raise self.failure("check_failed_review_runtime") from exc
            raise
