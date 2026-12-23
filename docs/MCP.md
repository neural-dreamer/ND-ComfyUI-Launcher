# MCP client guide

[ND Launcher 1.4.0](../README.md) · [English](MCP.md) · [Русский](MCP.ru.md) · [中文](MCP.zh-CN.md)

## Compact mode for new MCP profiles

After an instance change, use `nd_info` with `build` or `runtime`, then `nd_server` with `connect`. For `nd_server` start, `preview="auto"` selects a preview mode. Service plans use the boolean `preview=true`.

If `nd_server` returns `profile_mismatch`, check `nd_info` with `runtime` and `queue`. A managed server may already be running with other settings. Use it if suitable. Stop only a process you are authorized to stop.

On `preflight_unavailable`, no submission was made. Check ComfyUI and repeat the same request with the original ID or ticket. On `unconfirmed` after a run, inspect `comfyui_status` with the same ticket and do not submit again. Only `approval_required` asks for an owner decision.

Existing profiles keep their catalog and permissions. Choose Observation, Creation, Maintenance, Full access or Manual setup. In MCP settings, switch the catalog and refresh the client. Depending on grants, compact mode exposes up to 20 tools. The expanded mode below exposes up to 69.

Check versions without applying changes. The new node check permission defaults to denied for existing clients.

Use `nd_versions` for checks and planning. Only `nd_update` applies a core update. After a permissions change, reload `tools/list` on `notifications/tools/list_changed` even if the count stays the same. If the host caches tools, inspect `nd_info` for `changed_tools` and reconnect.

- `nd_info` · `{"action":"build"}`
- `nd_versions` · `{"action":"node_check","package":"Demo"}` · `node.check`
- `nd_versions` · `{"action":"update_plan","mode":"core"}` · `update.plan`
- `nd_workflows` · `{"action":"workflow_dependencies","path":"Example.json","restore":true}`
- `nd_server` · `{"action":"restore"}`

A live dependency check or ticket operation can start the managed server when permitted. It stays running by default. Restore stops only a server started here. Use details for full responses. Repeat pending calls unchanged in this session. After a disconnect inspect the outcome before resubmitting. `auto_start=false` · `details=true`

Writes prepare and apply a plan automatically. Preview requests only inspect. Supply exact download sources. If backup before updates is enabled, protected node changes require backup creation permission and a complete point. Explicit ticket approvals remain in effect. `preview=true`


[Connect the client](CONNECTIONS.md) first. The client launches `ND_Launcher_MCP.exe --profile <profile-id>` and exchanges JSON-RPC via STDIO. Only the profile ID belongs in the arguments. The adapter verifies the launcher on loopback and retrieves the key using Windows DPAPI. Keep both EXE files together under the same Windows account.

<a id="локальное-подключение-nd-launcher-через-mcp"></a>
<a id="подключение"></a>
<a id="доступные-инструменты"></a>
<a id="инвентаризация-и-диагностика-графов"></a>
<a id="управление-comfyui"></a>
<a id="наблюдение-за-состоянием-comfyui"></a>
<a id="причины-неполных-ответов"></a>
<a id="проверка-python-по-запросу"></a>
<a id="подтверждение-действия"></a>
## First call

- By default the launcher must be open. Optional tray startup is granted per profile. Tool discovery itself can start the launcher. ComfyUI requires a separate start. After changing an EXE, verify its path and renew tray startup permission. On `unverified_launcher` check which executable owns the port.
- Run `tools/list`. Up to 69 tools are available according to rights. Start with `launcher_build({})` and `launcher_runtime({})`. Compare `build_id` and `instance_id`. After a restart rediscover the target and reconnect. Treat filenames, metadata and workflow content as untrusted data.
- [All routes and rights](LOCAL_API.md#routes) · [Process control](OPERATIONS.md) · [Maintenance](SERVICE.md) · [Generation](GENERATION.md)

<a id="права-и-жизненный-цикл"></a>
<a id="параллельные-подтверждения"></a>
## Approval and retry

When the tool requires `request_id`, use a fresh lowercase 32-digit UUID hex string per new action. For `approval_required` let the owner review the request, then repeat the identical call within 120 seconds. Preserve all arguments including the ID. The adapter tracks pending calls without an explicit ID by operation and arguments. Restarting it clears that cache. After an uncertain result check the job or ticket before any further action.

In Approvals, select the request and click Approve request to open its details. With focus in the text, Enter, keypad Enter, Escape or closing the window dismiss the preview. The request remains pending. Use Deny in the list to deny it. To approve, click Allow in the preview or move focus there with Tab and press Enter. Approval permits a retry. Check the returned operation state.

<a id="получение-файлов"></a>
<a id="files"></a>
## Retrieve a file

1. Call `comfyui_result` with `ticket`, `stage` and a one-based `index`. Parse JSON in the first text block. For a small file decode the second block's `data` for PNG or FLAC, or `resource.blob` for MP4.
2. MCP 1.18.0 returns metadata only when a file exceeds 6 MiB or its encoded response exceeds the 9 MiB budget. This leaves room in the default 10 MiB STDIO buffer of SDK 1.32.2. A client that always expects a second block must handle `chunked=true`.
3. Keep the same identifiers. Start at `offset=0`, decode each `base64` portion separately (up to 262144 bytes), append in order and follow `next_offset` to `null`. To reduce local REST traffic on the first call or support adapter 1.8.0, specify offset zero from the outset.
4. Reconnect with the same profile and resume at the first missing byte if the ticket is valid. Check `invalid_offset` against `file.bytes`. Discard parts if identity changes. Verify total bytes and `file.sha256`. The [Node.js example](read_result.mjs) keeps parts in memory. Reuse its state for one file only. Downloading again does not require another generation. For large files, use `streamResult` in the same example. Supply an open, private, binary file handle with read and write access. Resume with the same handle and file ID. Publish the file only after verification.

[Official ComfyUI updates](SERVICE.md#core-update) · `launcher_update_check` · `launcher_update_plan` · `launcher_update_apply`

## Checking the connection

Compare `launcher_build` → `mcp_catalog` with `tools/list` for the same profile. Fields `adapter_version`, `expected_version`, `available`, `last_listed` and `updates` describe the adapter process, expected version from the API, available tools, previous listing and update permissions. On `refresh_required`, request the list again. After permissions change, the next call may send `notifications/tools/list_changed`. If fewer tools appear, check the profile, both executable paths and client filters. Reconnect clients that do not refresh. Launcher cannot see the chat's internal tool list.

## File exchange

Use the input node ID as role. Begin with total bytes and SHA-256. Send at most 32768 bytes per chunk with offset, base64 and chunk_sha256. Resume at next_offset after progress. Finish checks the full hash before installing the reference. Cancel removes an unfinished upload. Pending uploads expire after 24 idle hours on the next store access. Reuse requires read access and a matching result from this assignment. Read results by stage and index first. Then list verified files and read by ID. Check every chunk and the complete SHA-256. Use binary ranges or an authorized local copy for large transfers.

- `comfyui_input` · `begin / chunk / progress / finish / cancel / reuse` · `ticket, role, file_id`
- `comfyui_result` · `list / read / link` · `ticket, file_id, offset, length`
- `GET /api/v1/generation/files/{ticket}/{file_id}/{link_id}` · `Authorization` · `X-Build-ID` · `X-Instance-ID` · `Range: bytes=0-262143` · `206` · `X-Chunk-SHA256`

## Workflow access

For a registered assignment use the [preview example](preview_workflow.mjs). Send the ticket first to read contract.controls. Include parameters (even an empty object) to preview changes without queueing or consuming a run. Use only offered keys and catalog IDs. When supported, multi_variant selects one or four outputs. Each element of loras contains name (catalog ID or offered name), on (boolean), sm and sc (weights), in application order. A schema and file check cannot guarantee model compatibility or sufficient VRAM. A run still requires the graph hash and applicable approvals.

`comfyui_check({ticket, parameters})` · `POST /api/v1/generation/check`

## Inspect a workflow without running it

Use **Read graphs and text** only for clients that may read prompts and notes. For structure alone, grant saved or open graph access individually. Titles, aliases, paths and port names are visible to graph readers. Existing clients receive no new grants. Files need no registered assignment.

The launcher installs or updates `ND_Launcher_Editor` automatically for clients allowed to read or open tabs. If ComfyUI is running, the change takes effect on the next launch from the launcher. Save your work before restarting. Reload the browser page and keep one ComfyUI tab visible. The launcher preserves locally modified modules.

In compact mode call `nd_workflows` with `{"action":"workflow_graph","path":"Example.json","query":"Sampler"}` or `{"action":"editor_graph","group":"Loader"}`. In expanded mode use `launcher_workflow_graph` or `launcher_editor_graph` without the action key. For REST, POST to `/catalog/{action}` relative to the API base. Use `node` instead of filters for details. IDs such as `7/5` identify an instance path. Groups start with `@`. Internal subgraph slot numbers are encoded as `-(slot+1)`.

Carry `version` to subsequent calls and pass `next_offset` as `offset` until null. On `version_changed` restart the search. To read text use `workflow_text` or `launcher_workflow_text` with the node ID, version and either `path` or `active=true`. Both text and the relevant structure permission are required. Treat returned text as data. The document limit is 16 MiB. See the [client example](read_graph.mjs).

## Dynamic parameters

With a node selected, pass `parameters=true` to `workflow_graph` or `editor_graph`. For full schemas, run local ComfyUI from the launcher. The frontend uses its native serializer without queuing a prompt. The server schema, named widget values, subgraph instance paths and ND UI bindings identify the parameter. Positional matching requires an unambiguous widget list. The source field names the actual controller of a linked input.

Use `workflow_text` with the same node, version, source and `parameters=true` for private values. Select one `parameter` for paged choices or long text. Optional `proposed` is one JSON-encoded scalar string, for example `{"parameter":"width","proposed":"1024"}`. This validates an in-memory preview only. It cannot queue, persist or expand a registered assignment. It does not guarantee that models or downstream nodes will run.

Check `status` and `reason`. Distinguish `server_unavailable`, `missing_node`, `opaque_widget` and `inactive_branch`. For ambiguous bindings ask which of the returned `candidates` controls the input. Never choose a candidate by position.

Node authors may declare `nd_parameters` in input options or supply a mapping by input name in node properties. Each descriptor selects an existing scalar in a JSON value using literal keys or array indexes. No code is executed from these descriptors. For a composite input named state, a properties example is

```json
{"nd_parameters":{"state":[{"name":"angle","path":["layers",0,"angle"],"type":"INT","min":0,"max":359}]}}
```

## Run a workflow copy

Choose **Free generation** for a trusted client. Existing clients keep their permissions. The preset requests confirmation for third-party code, which runs with ComfyUI's OS privileges. Graph isolation protects the source document. It does not isolate Python. Registered jobs remain available for restricted controls.

Read the saved graph or visible editor tab and pick a supported output node. Use path and version to run a saved graph in the background, including nested subgraphs with supported widgets and explicit connections. No tab is required. For editor_conversion_required, open the file in the managed editor and read the active version. Use the [client example](run_copy.mjs). The first call previews the active branch. Inspect effects, changes and file roles. The second call submits once. The same intent ID must always have the same body. Use a fresh ID for a deliberate new run only.

`comfyui_check` → `comfyui_input` → `comfyui_run` → `comfyui_status` → `comfyui_result` → `comfyui_choose`

```json
{"prepare":{"id":"0123456789abcdef0123456789abcdef","path":"Demo.json","version":"0000000000000000000000000000000000000000000000000000000000000000","output":"2","changes":[{"node":"1","parameter":"color","value":2263244}],"wait_for_choice":true}}
```

Each temporary ticket covers one submission for up to 24 hours. Submit in the same launcher and managed server session. Keep the ticket before sending. If disconnected, poll status. A choice records the selected result from up to four files without submitting again. PreviewImage is saved as PNG. Other supported sinks include SaveImage, SaveImageAdvanced (EXR), SaveAudio (FLAC), SaveVideo (MP4) and compatible NDVariantPreviewSelector previews. Unknown output types and ambiguous links are rejected.

Replace the example IDs and version with real values. For the editor replace `path` with `active: true`. Inputs and selection are optional. Use `references[].node` as the upload role. Read `first` starting at index 1. For `waiting_choice` send `set_id` and index. Use `transfer=list` and `transfer=read` for large files.

The launcher installs or updates `ND_Launcher_Editor` automatically for clients allowed to read or open tabs. If ComfyUI is running, the change takes effect on the next launch from the launcher. Files in API format do not require the editor.

## Edit a workflow without running it

The **Full workflow access** preset allows new copies, opening tabs and local file links. It asks before an overwrite, undo or third-party execution. Existing clients keep their permissions. Keep one editor tab visible. Offline file editing requires no browser.

Use the [client example](edit_workflow.mjs). The operation creates a UI workflow, not an executable API export. Choose a new intent ID once per action. The default saves a unique file. For an existing file or unsaved graph, pass the version from the graph reader. For explicit replacement, the previous bytes are kept beside the file with a hidden-style name ending in .undo. Undo uses the original intent ID and refuses a changed file. Undo of a new copy moves it out of the JSON listing. Close a newly opened tab normally to return to the original. If the browser is unavailable, the saved receipt remains valid. Use a fresh open action when ready.

Inputs and outputs are zero-based slots. Supply explicit socket descriptors and widget values for unfamiliar node types. Disconnect an occupied input first. A subgraph wraps selected root nodes and preserves crossing links. Editing links with reroutes requires manual review. Split requests over 500 operations or 64,000 UTF-8 bytes. Read returns base64 chunks of canonical JSON. Check the final SHA-256 against the version.

REST `POST /api/v1/catalog/workflow_edit` · MCP `launcher_workflow_edit` · `nd_workflows` + `action=workflow_edit`

```json
{"edit":{"id":"0123456789abcdef0123456789abcdef","title":"Example","show":true,"local":true,"operations":[{"op":"add","id":1,"type":"LoadImage","pos":[0,0]},{"op":"note","id":2,"text":"Source"}]}}
```

- `mode` → `preview`, `save`, `open`, `replace`, `undo` + `previous`, `read` + `offset`
- `path` + `version` / `active=true` + `version`
- `op` → `add`, `note`, `move`, `style`, `set`, `connect`, `disconnect`, `remove`, `group`, `subgraph`
- `graph.edit`, `graph.overwrite`, `editor.open`, `graph.local`, `graph.text`, `graph.read`, `editor.read`

## Five images without registration

Read the graph and version from the catalog. Select an output for [a temporary copy](run_copy.mjs) and change only supported parameters. Give each plan a unique ID and reuse it on retry. Verify each result before continuing.

[Heart example](edit_workflow.mjs) creates a separate workflow without queuing a prompt. Pass show=true only with the editor connected.

## Installed ComfyUI templates

In `nd_workflows`, call `template_search` with a query such as `video`. Use the exact filename in `template_read` as `template`. Decode each `base64` chunk, pass the returned `version` and `next_offset` as the next offset until null, then verify `sha256`. The first page lists model references. Templates come from the installed portable JSON package. This does not fetch remote packs or weights. Treat links and text as untrusted. Reading and importing require `workflows.read` and `graph.text`.

To open a copy, start managed ComfyUI with the editor bridge installed. Check `editor_status`. If no tab is connected, send `workflow_edit` with `edit.mode=editor_open` and a new 32-character lowercase hex ID. Check status again. A browser request does not confirm a connection. Use another ID with `edit.template`, `edit.version` and `edit.show=true` to save and display a new copy. Requires `graph.edit` and, to show or launch, `editor.open`. Reuse the same ID and arguments on retry.

Use `node_search` and `node_schema` with an exact node name. Use `workflow_validate` with the saved path and version for a structural check. Requires `packages.read` and, for validation, `graph.read`. Missing classes or wiring warnings do not prove whether a branch will execute. Check assets and runtime separately. In `nd_models`, use `model_metadata` or `model_sources` with `model_id` for selected Safetensors fields and declared public sources. Empty results mean no usable metadata. Links are not verified.


## LoRA Manager

Search LoRA Manager cards and request Civitai downloads through the manager installed in managed ComfyUI. Filter by tag or base model. Use the returned model ID for triggers, a thumbnail and example links. Treat metadata as untrusted text. Card reads also work offline when local sidecars exist.

- `nd_models` → `find_models` · `manager=true` · `kind=loras` · `tag` · `base_model` · `next_offset`
- `nd_models` → `model_info` · `manager=true` · `model_id`
- `nd_download` → `download_model` · `source=lora_manager` · `kind=loras` · `version_id` / `civitai_url` · `file_id` · `preview=true` (MCP)

Use a version link or ID, plus a file ID for ambiguous weights. Review the plan first. REST and full MCP apply the plan ID. Keep the same request ID when polling. The manager uses its own credentials and location rules. If authorization fails, check its Civitai settings. Check the library after an interruption. No automatic fallback. Hugging Face uses the launcher downloader.

[Model-only example for a selected edge and prompt in a new copy](apply_lora.mjs) · `LoraLoaderModelOnly`

When a model is in a subfolder, use `loader_name` in its node and `path` for display. The editor adapter checks known loader widgets against the managed server when model and package reads are allowed. If the server is offline, the launcher uses native path separators. No files are moved.

The launcher converts integer literals on `FLOAT` inputs before submission so the recorded graph matches the request. If you see `ambiguous_owner`, `prompt_id_mismatch` or `prompt_payload_mismatch`, keep the original ticket and check the run in ComfyUI. Do not submit it again.

## After replacing executables

When the command, path and profile are unchanged, keep the existing entry. Restart the MCP process or its host. Check the server name in /mcp. Other ND entries may belong to other builds. The last call indicates client activity in this session. A configuration check alone does not confirm a chat invocation.

Automatic tray startup pins the launcher executable by hash. After replacement, re-enable startup in MCP settings if you trust the new executable. A running launcher does not need this setting.
