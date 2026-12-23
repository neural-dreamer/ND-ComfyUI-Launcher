# SPDX-License-Identifier: GPL-3.0-or-later
"""Single source for the packaged OpenAPI document and repository copy."""
from nd_api import VERSION, PREFIX, SCOPES
from nd_inspection import READS
import nd_runtime as runtime
import nd_service_contract as sc
import nd_generation_contract as gc
import nd_catalog_contract as catalog


def ref(name):
    return {"$ref": "#/components/schemas/" + name}


def obj(**fields):
    return dict(type="object", required=list(fields), properties=fields, additionalProperties=False)


def specification():
    text = {"type": "string"}
    ident = dict(type="string", pattern="^[0-9a-f]{32}$")
    integer = dict(type="integer", minimum=0)
    identity = dict(build_id=ident, instance_id=ident)
    nullable = dict(type=["string", "null"])
    interval = dict(type="integer", minimum=250, maximum=5000)
    samples = dict(type="integer", minimum=2, maximum=61)
    schemas = dict(
        Info=obj(**identity, workflow_library={"type":"boolean"}, api_version=text, client_id=ident, events={"const": "sse"},
                 approval_seconds=integer, permissions=dict(type="object", additionalProperties=False,
                 properties={name: {"enum": ["ask", "allow"]} for name in SCOPES})),
        Build=obj(**identity, launcher_version=text, build_channel=text, development_stage=text,
                  api_version=text, mcp_version=text),
        Runtime=obj(**identity, state=text, process_id=nullable),
        Observation=obj(samples=samples, interval_ms=interval),
        Job=obj(**identity, job_id=ident, request_id=ident, completed=integer,
                total=samples, interval_ms=interval, last_state=nullable, revision=integer,
                state={"enum": ["running", "cancelled", "completed", "interrupted"]}),
        Error=obj(error=obj(code=text, request_id=ident)),
    )
    paths = {}

    def response(description, schema, mime="application/json"):
        return {"description": description, "content": {mime: {"schema": schema}},
                "headers": {"X-Request-ID": {"schema": ident}, "X-ND-API": {"schema": text}}}

    def endpoint(method, path, name, scope, result, summary):
        params = [dict(name="X-Request-ID", required=method == "post", schema=ident,
                       description="New UUID hex per operation. Reuse after timeout or approval.",
                       **{"in": "header"})]
        if scope:
            params += [dict(name=k, required=True, schema=ident, **{"in": "header"})
                       for k in ("X-Build-ID", "X-Instance-ID")]
        if "{job_id}" in path:
            params.append(dict(name="job_id", required=True, schema=ident, **{"in": "path"}))
        responses = {"200": response("OK", ref(result) if result else {"type": "object"})}
        op = dict(operationId=name, summary=summary, parameters=params, responses=responses)
        if scope:
            op["x-required-permission"] = scope
        if name in gc.RIGHTS:
            op["requestBody"] = {"required":True, "content":{"application/json":{"schema":gc.schema(name)}}}
        if name in sc.RIGHTS:
            op["requestBody"] = {"required":True, "content":{"application/json":{"schema":sc.schema(name)}}}
            responses["202"] = response("Queued. Poll using identical ID and body.", ref("ServiceReceipt"))
        if name in catalog.OPERATIONS:
            op["requestBody"] = {"required": True, "content": {"application/json": {"schema": catalog.schema(name)}}}
        if name in runtime.ACTIONS:
            op["requestBody"] = {"required": True, "content": {"application/json": {"schema": runtime.contract(name)}}}
            responses["202"] = response("Queued. Repeat the identical POST and ID to read progress.", ref("Control"))
            responses["200"]["description"] = "Stored receipt. Check state and reason. No new action."
        if name == "observe":
            op["requestBody"] = {"required": True, "content": {"application/json": {"schema": ref("Observation")}}}
            responses["202"] = response("Accepted. Poll by job_id or subscribe to events.", ref("Job"))
            responses["200"]["description"] = "Replay of an accepted request, same job ID."
        if name == "events":
            params.append(dict(name="Last-Event-ID", required=False, schema=integer, **{"in": "header"}))
            responses["200"] = response("SSE progress snapshots, id = revision, data = JSON Job. "
                                        "Reconnect after 30 seconds with the last id or poll.",
                                        {"type": "string"}, "text/event-stream")
        for status, reason in {400:"Invalid parameters or request ID", 401:"Invalid or revoked bearer key",
                               403:"Forbidden, wrong build, untrusted origin or approval_required. "
                                   "For approval retry with the same ID within 120 seconds.",
                               404:"Unknown route or job not owned by this client",
                               409:"Wrong target, invalid cursor or request_conflict",
                               413:"Body exceeds 2048 bytes", 415:"JSON required",
                               429:"Observation, concurrent inspection or stream limit", 500:"Internal error",
                               503:"Offline or local storage unavailable"}.items():
            responses[str(status)] = response(reason, ref("Error"))
        paths[path] = {method: op}

    endpoint("get", "/info", "discover", None, "Info", "Check API major version, own permissions and target")
    endpoint("get", "/openapi.json", "schema", None, None, "OpenAPI document")
    endpoint("get", "/build", "build", "build.read", "Build", "Read Launcher version and identity")
    endpoint("get", "/runtime", "runtime", "runtime.read", "Runtime", "Read local runtime status")
    number_or_null = {"type": ["integer", "null"]}
    schemas["Control"] = obj(**identity, origin_instance_id=ident, operation={"enum": list(runtime.ACTIONS)},
        request_id=ident, process_id=nullable, profile=nullable, port=number_or_null, reason=nullable,
        state={"enum": sorted(runtime.FINAL | {"queued","checking","starting","stopping"})})
    for action in runtime.ACTIONS:
        endpoint("post", "/runtime/"+action, action, runtime.RIGHTS[action], "Control", action.title()+" ComfyUI")
    schemas["ServiceReceipt"] = dict(type="object",
        required=["build_id","instance_id","origin_instance_id","request_id","operation","state"],
        properties=dict(**identity,origin_instance_id=ident,request_id=ident,operation={"enum":list(sc.RIGHTS)},
            state={"enum":["queued","running","paused","planned","expired","interrupted","cancelled","completed","failed"]},
            phase=text,reason=text,next_action=text,update_available={"type":"boolean"},
            blockers=dict(type="array",items=text),plan_id=ident,plan={"type":"object"},expires_at={"type":"number"},
            progress_pct=dict(type="integer",minimum=0,maximum=100)))
    schemas["UpdatePlan"] = dict(type="object", properties=dict(
        source=text, mode=sc.FIELDS["update_plan"]["mode"], current_tag=text, current_commit=text,
        target_tag=text, target_commit=text, latest_tag=text, local_changes=integer, changed_files=integer,
        requirements_added=dict(type="array",items=text),requirements_removed=dict(type="array",items=text),
        risks=dict(type="array",items=text),blockers=dict(type="array",items=text),
        free_bytes=integer,backup_free_bytes=integer,required_bytes=integer,backup_bytes=integer,
        shared_volume={"type":"boolean"},enough_space={"type":"boolean"},update_available={"type":"boolean"}))
    schemas["UpdateReceipt"] = {"allOf":[ref("ServiceReceipt"),dict(type="object",properties=dict(
        plan=ref("UpdatePlan"),point=sc.POINT,rollback=sc.POINT,diagnostics={"type":"object"},
        recovery={"enum":["not_needed","unchanged","restored","manual_restore_required"]}))]}
    def optional(schema):
        return {"anyOf": [schema, {"type": "null"}]}

    failure = ["timeout", "incomplete", "check_failed", "launch_failed"]
    issue = obj(kind={"enum": ["conflict", "missing"]}, package=text, version=text, dependency=text,
                required=nullable, installed=nullable)
    pip = obj(status={"enum": ["ok", "issues", "pip_missing", *failure]},
              issues=dict(type="array", maxItems=64, items=issue))
    native = dict(status={"enum": ["ok", "missing", "import_failed", *failure]}, version=nullable,
                  attribution={"enum": ["verified", "ambiguous", "unverified"]}, supplier=nullable,
                  candidates=dict(type="array", items=obj(name=text, version=nullable,
                                  record={"enum": ["match", "different", "unknown"]})))
    onnx_fields = dict(native)
    record = {"enum": ["match", "different", "unknown"]}
    onnx_fields["candidates"] = dict(type="array", items=obj(name=text, version=nullable, record=record, dll_record=record))
    onnx = obj(**onnx_fields, providers=optional(dict(type="array", items=text)), cuda=dict(type=["boolean","null"]))
    schemas["PythonDiagnostics"] = obj(status={"enum": ["ok", "partial", "unavailable"]}, reason=nullable,
                                       pip=optional(pip), onnxruntime=optional(onnx), cv2=optional(obj(**native)))
    schemas["PythonDiagnostics"]["properties"]["warnings"]=dict(type="array",items={"enum":[
        "onnxruntime_overlap","cv2_overlap","onnxruntime_cuda_unavailable"]})
    schemas["EnvironmentReceipt"] = {"allOf": [ref("ServiceReceipt"), {
        "properties": {"operation": {"const": "environment_check"}, "diagnostics": ref("PythonDiagnostics")},
        "if": {"properties": {"state": {"const": "completed"}}}, "then": {"required": ["diagnostics"]}}]}
    for action in gc.RIGHTS:
        endpoint("post","/generation/"+action[8:],action,gc.RIGHTS[action],None,gc.HELP[action])
    paths["/generation/check"]["post"]["x-temporary-graph"]={
        "source":{"path":"graph.read","active":"editor.read"},
        "returns":["ticket","contract","temporary"],"runs":1,
        "inputAndRun":"graph.execute","thirdPartyRun":"graph.custom","originals":"graph.text"}
    for action in sc.RIGHTS:
        receipt = "EnvironmentReceipt" if action == "environment_check" else "ServiceReceipt"
        if action in sc.UPDATES:
            receipt="UpdateReceipt"
        endpoint("post","/service/"+action,action,sc.RIGHTS[action],receipt,sc.help_text(action))
    boolean = {"type": "boolean"}
    def array(**fields):
        return dict(type="array", items=obj(**fields))
    def listing(**fields):
        return obj(items=array(**fields))
    schemas["JobHistory"] = obj(**schemas["Job"]["properties"], events=array(
        revision=integer, ts={"type": "number"}, state=text, completed=integer, last_state=nullable))
    section_data = dict(
        environment=obj(versions=dict(type="object", additionalProperties=nullable), os=text,
                        architecture=text, os_release=text, portable=boolean),
        profiles=obj(items=array(kind=text, name=text, selected=boolean), configured_port=number_or_null),
        process=obj(state=text, process_id=nullable, pid=number_or_null, port=number_or_null,
                    device=nullable, flags=dict(type="array", items=text)),
        queue=obj(remaining=integer, includes_running={"const": True}),
        hardware=obj(gpu=array(measured_at={"type":"number"}, name=text, vram_used_mib=integer,
                               vram_total_mib=integer, utilization_pct=number_or_null, temperature_c=number_or_null),
                     ram={"anyOf":[obj(total_bytes=integer, available_bytes=integer), {"type":"null"}]},
                     disks=array(role=text, volume=nullable, space={"enum":["ok","low","critical"]},
                                 total_bytes=integer, free_bytes=integer)),
        workflows=listing(path=text, match={"enum":["exact","name","none","ambiguous"]},
                          ndesc={"anyOf":[obj(version={"const":1}, title=nullable, category=nullable,
                                              model_count=number_or_null), {"type":"null"}]}),
        packages=obj(python=array(name=text, version=nullable),
                     custom_nodes=array(name=text, version=nullable, disabled=boolean, import_status=text, version_source=text),
                     potential_conflicts=array(module=text, providers=dict(type="array", items=text))),
        models=listing(path=text, kind=text, source=text, enabled=boolean, available={"type":["boolean","null"]}, priority=boolean),
        downloads=listing(state=text, size_bytes=number_or_null, progress_pct=number_or_null),
        backups=listing(id=text, areas=dict(type="array",items=text), files=number_or_null,
                        bytes=number_or_null, errors=number_or_null),
        diagnostics=obj(explanations=array(code=text,next_action=text),findings=array(category=text, count=integer), missing=dict(type="array",items=text),
                        coverage=text, events=array(ts={"type":"number"}, code=text)))
    model = section_data["models"]
    model["properties"].update(pending=boolean, source=text)
    model["required"].extend(["pending","source"])
    order = dict(expected_order=number_or_null, live_order=number_or_null, pending=boolean)
    model_row = model["properties"]["items"]["items"]
    model_row["properties"].update(order, reason=nullable)
    model_row["required"].extend(order)
    wf = section_data["workflows"]["properties"]["items"]["items"]
    wf["properties"].update(automation_verified=boolean, models=array(
        name=text, kind=text, status=text, priority=number_or_null, matches=integer,
        different={"type":["boolean","null"]}, pending=boolean, unavailable=integer),
        classes=array(name=text, status=text, package=nullable, version=nullable, expected=nullable,
                      missing=dict(type="array", items=text), registered={"type":["boolean","null"]}))
    reason = obj(node=text,field=text,origin=text,role=text)
    reason["properties"].update(via=text,gate=text,nd_ui=boolean)
    model_item = wf["properties"]["models"]["items"]
    model_item["properties"].update(role=text,profile_required=boolean,reasons=dict(type="array",items=reason))
    model_item["required"].extend(["role","profile_required","reasons"])
    wf["required"].append("automation_verified")
    from copy import deepcopy
    details = deepcopy(wf)
    details["properties"]["models"]["items"]["properties"].update(relative=text, source=nullable,
        candidates=array(priority=number_or_null, size_bytes=integer))
    details["properties"].update(coverage=obj(models=boolean, classes=boolean),
        summary=dict(type="object", additionalProperties=dict(type="object", additionalProperties=integer)))
    details["required"].extend(["summary","coverage"])
    common = dict(cached=boolean, scanned_at={"type":"number"}, pending=boolean,
                  root_issues_total=integer, root_issues=array(kind=text, root=text,
                      reasons=dict(type="array", items=text), affects_query=boolean))
    page = dict(**common, total=integer, next_offset=number_or_null)
    file = dict(model_id=ident, kind=text, name=text, path=text, loader_name=text, root=text, source=text, size_bytes=integer,
                expected_order=integer, live_order=number_or_null)
    catalog_data = dict(find_models=obj(**page, total_bytes=integer, items=array(**file)),
        model_info=obj(**common, item=obj(**file), sha256=nullable),
        model_duplicates=obj(**page, items=array(count=integer, comparison=text, copies=array(**file, sha256=nullable))),
        workflow_dependencies=details)
    found = catalog_data["find_models"]["properties"]
    found.update(manager=dict(type="object"), scanned=integer)
    found["items"]["items"]["properties"]["card"]=dict(type="object")
    catalog_data["model_info"]["properties"].update(manager=dict(type="object"),card=dict(type="object"))
    catalog_data["workflow_edit"]=dict(type="object",description="Preview counts, saved path and version, optional uri and editor state, undo receipt or canonical JSON chunk.")
    for op in catalog.LIBRARY:
        catalog_data[op]=dict(type="object",description=catalog.LIBRARY[op][2])
    for op in catalog.GRAPH:
        catalog_data[op]=obj(version=dict(type="string",pattern="^[a-f0-9]{64}$"),format=text,
            total=integer,next_offset=number_or_null,items=dict(type="array",items=dict(type="object")),
            warnings=dict(type="array",items=text))
    for name, (scope, _, description) in catalog.OPERATIONS.items():
        result = name.title().replace("_","") + "Report"
        schemas[result] = obj(**identity, section={"const":name}, source=({"enum":["disk","editor"]} if name in catalog.GRAPH else {"const":"disk+launcher"}),
            observed_at={"type":"number"}, status={"enum":["ok","partial","unavailable"]},
            reasons=dict(type="array",items=text), data={"anyOf":[catalog_data[name],{"type":"null"}]})
        endpoint("post", "/catalog/"+name, name, scope, result, description)
    for name, (source, _) in READS.items():
        schema = name.title() + "Report"
        schemas[schema] = obj(**identity, section={"const": name}, source={"const": source},
                              observed_at=dict(type="number", description="Unix time in seconds"),
                              status={"enum": ["ok", "partial", "unavailable"]},
                              reasons=dict(type="array", items=text),
                              data={"anyOf":[section_data[name], {"type":"null"}]})
        endpoint("get", "/"+name, name, name+".read", schema, "Read "+name+" metadata only")
    endpoint("post", "/jobs", "observe", "monitor.read", "Job", "Observe runtime state without starting ComfyUI")
    endpoint("get", "/jobs/{job_id}", "job", "monitor.read", "JobHistory", "Read own observation with retained event history")
    endpoint("get", "/jobs/{job_id}/events", "events", "monitor.read", "Job", "Follow own observation over SSE")
    endpoint("post", "/jobs/{job_id}/cancel", "cancel", "monitor.cancel", "Job", "Cancel own observation only")
    return dict(openapi="3.1.0", info=dict(title="ND ComfyUI Launcher local API", version=VERSION,
                description="Use the configured loopback port. Bearer tokens in Authorization only. "
                "Discover first and compare target IDs. Do not forward credentials or follow redirects. "
                "Socket read timeout 5 s. A disconnect does not cancel a job. "
                "Reuse the request ID after an ambiguous POST, then poll or reconnect. "
                "After process restart rediscover the instance and check interrupted observations."),
                servers=[dict(url="http://127.0.0.1:{port}"+PREFIX,
                              variables={"port": {"default": "17864", "description": "Configured local port"}})],
                security=[{"Bearer": []}], paths=paths,
                **{"x-result-range":{"method":"GET","path":"/generation/files/{ticket}/{file_id}/{link_id}",
                      "permission":"generation.result","headers":["Authorization","X-Build-ID","X-Instance-ID","Range"],
                      "range":"bytes=start-end","maxBytes":gc.CHUNK,"expiresInSeconds":600,
                      "response":"206 application/octet-stream, Content-Range, X-Chunk-SHA256"}},
                components={"securitySchemes":{"Bearer":{"type":"http","scheme":"bearer"}}, "schemas":schemas})
