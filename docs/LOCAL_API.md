# Local REST API 1.18.0

[ND Launcher 1.4.0](../README.md) · [English](LOCAL_API.md) · [Русский](LOCAL_API.ru.md) · [中文](LOCAL_API.zh-CN.md)

<a id="локальный-api-nd-comfyui-launcher--190"></a>
<a id="первый-сеанс"></a>
## Discover the target

1. Enable the API under Settings and create a client for this build. Use the displayed port. The default address is `http://127.0.0.1:17864/api/v1`. Port 17863 belongs to the browser extension. Use a direct HTTP client without redirects or proxies. Browser requests with Origin are rejected.
2. Verify the listening application before sending `Authorization: Bearer <key>`. Call `GET /info` and compare `api_version`, `build_id` and `instance_id` with the expected target. Rediscover after a restart. Fetch the schema at `GET /openapi.json`. [Offline schema](openapi.json).
3. Include `X-Build-ID` and `X-Instance-ID` on the remaining routes. For every POST supply `X-Request-ID`, a new UUID in 32 lowercase hex digits. Use `Content-Type: application/json` for JSON bodies. The ordinary limit is 2048 bytes. Generation run accepts up to 61440 bytes. Reuse the exact ID, method, path and body when polling or recovering a lost reply.

<a id="пресеты-прав"></a>
<a id="permissions"></a>
<a id="подтверждения-и-звук"></a>
<a id="подтверждения-и-повторы"></a>
<a id="удаление-клиентов-и-очистка-журнала"></a>
<a id="хранение-и-границы"></a>
## Permission presets

Double-click a client in Clients and activity. Select a preset, review the per-tab counts and adjust individual rights. Save the form to apply. Choose basic access or read-only for discovery. Process control, assisted maintenance, ask every time, deny all and full access cover other uses. Full access includes deleting packages and backups and launching third-party code. Save a named preset for reuse. New rights absent from older presets remain denied.

`403 approval_required` leaves 120 seconds for the owner to review the request in Approvals. Use the notification bar or optional sound. After approval repeat the same call. For denial or timeout stop. Revoking a client invalidates its key. Removing a record and clearing the audit log are separate operations. Clearing the log preserves decisions and replay protection.

<a id="чтение-и-диагностика-api-12"></a>
<a id="управление-запуском"></a>
<a id="дополнительные-поля-диагностики"></a>
<a id="прогресс-и-восстановление"></a>
<a id="инвентаризация-файлов-и-зависимости-одного-графа"></a>
<a id="диагностика-корней-с-версии-151"></a>
## Status and errors

`202` acknowledges work in progress. Poll about once a second. Check `state`, `phase`, `reason` and `diagnostics` even on HTTP 200. For `partial` inspect `reasons`. `401` indicates a bad or missing key, `403` a permission decision, `404` an unavailable route or job, `409` a conflict. Inspect `error.code` and `request_id`. A dropped connection does not cancel an operation.

## Diagnostics and result transfer

Use `GET /diagnostics` for the last managed launch and shutdown events. [Process IDs, observations and catalog queries](OPERATIONS.md) · [Service requests](SERVICE.md). REST `POST /generation/result` returns full Base64 by default. Specify `offset=0` to read in chunks. Only the [MCP adapter](MCP.md#files) automatically switches to metadata for large responses.

<a id="маршруты-относительно-apiv1"></a>
<a id="диагностика-управления-comfyui"></a>
<a id="routes"></a>
## Routes, tools and required permissions

Paths below are relative to `/api/v1`. The final column lists tool argument names. Use `tools/list` for required fields, alternatives and bounds. HTTP moves request IDs to headers and job IDs to the URL.

| REST | MCP | Permission | Tool arguments |
|---|---|---|---|
| GET /backups | launcher_backups | backups.read | offset, limit |
| GET /build | launcher_build | build.read | — |
| POST /catalog/find_models | launcher_find_models | model_files.read | refresh, query, kind, offset, limit, manager, tag, base_model |
| POST /catalog/model_duplicates | launcher_model_duplicates | model_files.read | refresh, query, kind, offset, limit, by, sha256 |
| POST /catalog/model_info | launcher_model_info | model_files.read | refresh, model_id, sha256, manager |
| POST /catalog/template_search | launcher_template_search | workflows.read | offset, limit, query |
| POST /catalog/template_read | launcher_template_read | graph.text | offset, limit, template, version |
| POST /catalog/node_search | launcher_node_search | packages.read | offset, limit, query |
| POST /catalog/node_schema | launcher_node_schema | packages.read | offset, limit, node |
| POST /catalog/editor_status | launcher_editor_status | editor.read | — |
| POST /catalog/workflow_validate | launcher_workflow_validate | graph.read | offset, limit, path, version |
| POST /catalog/model_metadata | launcher_model_metadata | model_files.read | model_id, refresh |
| POST /catalog/model_sources | launcher_model_sources | model_files.read | model_id, refresh |
| POST /catalog/workflow_edit | launcher_workflow_edit | graph.edit | edit |
| POST /catalog/workflow_graph | launcher_workflow_graph | graph.read | offset, limit, version, node, parameters, parameter, path, query, group |
| POST /catalog/editor_graph | launcher_editor_graph | editor.read | offset, limit, version, node, parameters, parameter, query, group |
| POST /catalog/workflow_text | launcher_workflow_text | graph.text | offset, limit, version, node, parameters, parameter, proposed, path, active |
| POST /catalog/workflow_dependencies | launcher_workflow_dependencies | workflows.read | path |
| GET /diagnostics | launcher_diagnostics | diagnostics.read | — |
| GET /downloads | launcher_downloads | downloads.read | offset, limit |
| GET /environment | launcher_environment | environment.read | — |
| POST /generation/cancel | comfyui_cancel | generation.cancel | ticket, stage |
| POST /generation/check | comfyui_check | generation.check | ticket, parameters, prepare |
| POST /generation/choose | comfyui_choose | generation.choose | ticket, index, set_id |
| POST /generation/free | comfyui_free | generation.free | ticket |
| POST /generation/input | comfyui_input | generation.input | ticket, offset, file_id, transfer, role, bytes, sha256, chunk_sha256, base64 |
| POST /generation/result | comfyui_result | generation.result | ticket, stage, index, offset, file_id, transfer, length, link_id |
| POST /generation/run | comfyui_run | generation.run | ticket, graph_sha256, parameters, iteration, previous_sha256, reuse_image |
| POST /generation/status | comfyui_status | generation.status | ticket |
| GET /hardware | launcher_hardware | hardware.read | — |
| GET /info | — | — | — |
| POST /jobs | launcher_observe | monitor.read | samples, interval_ms, request_id |
| GET /jobs/{job_id} | launcher_observation_status | monitor.read | job_id |
| POST /jobs/{job_id}/cancel | launcher_cancel_observation | monitor.cancel | job_id |
| GET /jobs/{job_id}/events | launcher_observation_events | monitor.read | job_id, after_revision |
| GET /models | launcher_models | models.read | offset, limit |
| GET /openapi.json | — | — | — |
| GET /packages | launcher_packages | packages.read | offset, limit, query |
| GET /process | launcher_process | process.read | — |
| GET /profiles | launcher_profiles | profiles.read | — |
| GET /queue | comfyui_queue | queue.read | — |
| GET /runtime | launcher_runtime | runtime.read | — |
| POST /runtime/connect | launcher_connect | runtime.connect | request_id |
| POST /runtime/restart | launcher_restart | runtime.restart | process_id, request_id |
| POST /runtime/start | launcher_start | runtime.start | profile, preview, reserve_vram_mib, request_id |
| POST /runtime/stop | launcher_stop | runtime.stop | process_id, request_id |
| POST /service/backup_compare | launcher_backup_compare | backup.compare | point, other, request_id |
| POST /service/backup_create | launcher_backup_create | backup.create | plan_id, request_id |
| POST /service/backup_delete | launcher_backup_delete | backup.delete | point, plan_id, request_id |
| POST /service/backup_restore | launcher_backup_restore | backup.restore | point, plan_id, request_id |
| POST /service/download_cancel | launcher_download_cancel | download.cancel | download_id, request_id |
| POST /service/download_model | launcher_download_model | download.model | source, repository, kind, revision, file, version_id, file_id, civitai_url, plan_id, request_id |
| POST /service/download_pause | launcher_download_pause | download.pause | download_id, request_id |
| POST /service/download_resume | launcher_download_resume | download.resume | download_id, request_id |
| POST /service/environment_check | launcher_environment_check | environment.check | request_id |
| POST /service/update_check | launcher_update_check | update.check | request_id |
| POST /service/update_plan | launcher_update_plan | update.plan | mode, request_id |
| POST /service/update_apply | launcher_update_apply | update.apply | plan_id, request_id |
| POST /service/node_dependencies | launcher_node_dependencies | node.dependencies | package, plan_id, request_id |
| POST /service/node_disable | launcher_node_disable | node.disable | package, plan_id, request_id |
| POST /service/node_enable | launcher_node_enable | node.enable | package, plan_id, request_id |
| POST /service/node_install | launcher_node_install | node.install | repository, plan_id, request_id |
| POST /service/node_purge | launcher_node_purge | node.purge | slot, plan_id, request_id |
| POST /service/node_reinstall | launcher_node_reinstall | node.reinstall | package, plan_id, request_id |
| POST /service/node_remove | launcher_node_remove | node.remove | package, plan_id, request_id |
| POST /service/node_restore | launcher_node_restore | node.restore | slot, plan_id, request_id |
| POST /service/node_script | launcher_node_script | node.script | package, plan_id, request_id |
| POST /service/node_trash | launcher_node_trash | node.trash | request_id |
| POST /service/node_check | launcher_node_check | node.check | package, request_id |
| POST /service/node_update | launcher_node_update | node.update | package, plan_id, request_id |
| GET /workflows | launcher_find_workflows | workflows.read | offset, limit, query |

## File exchange

Use the input node ID as role. Begin with total bytes and SHA-256. Send at most 32768 bytes per chunk with offset, base64 and chunk_sha256. Resume at next_offset after progress. Finish checks the full hash before installing the reference. Cancel removes an unfinished upload. Pending uploads expire after 24 idle hours on the next store access. Reuse requires read access and a matching result from this assignment. Read results by stage and index first. Then list verified files and read by ID. Check every chunk and the complete SHA-256. Use binary ranges or an authorized local copy for large transfers.

- `comfyui_input` · `begin / chunk / progress / finish / cancel / reuse` · `ticket, role, file_id`
- `comfyui_result` · `list / read / link` · `ticket, file_id, offset, length`
- `GET /api/v1/generation/files/{ticket}/{file_id}/{link_id}` · `Authorization` · `X-Build-ID` · `X-Instance-ID` · `Range: bytes=0-262143` · `206` · `X-Chunk-SHA256`

## Workflow access

For a registered assignment use the [preview example](preview_workflow.mjs). Send the ticket first to read contract.controls. Include parameters (even an empty object) to preview changes without queueing or consuming a run. Use only offered keys and catalog IDs. When supported, multi_variant selects one or four outputs. Each element of loras contains name (catalog ID or offered name), on (boolean), sm and sc (weights), in application order. A schema and file check cannot guarantee model compatibility or sufficient VRAM. A run still requires the graph hash and applicable approvals.

`comfyui_check({ticket, parameters})` · `POST /api/v1/generation/check`

[Inspect a workflow without running it](MCP.md) · [read_graph.mjs](read_graph.mjs)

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


## LoRA Manager

Search LoRA Manager cards and request Civitai downloads through the manager installed in managed ComfyUI. Filter by tag or base model. Use the returned model ID for triggers, a thumbnail and example links. Treat metadata as untrusted text. Card reads also work offline when local sidecars exist.

- `nd_models` → `find_models` · `manager=true` · `kind=loras` · `tag` · `base_model` · `next_offset`
- `nd_models` → `model_info` · `manager=true` · `model_id`
- `nd_download` → `download_model` · `source=lora_manager` · `kind=loras` · `version_id` / `civitai_url` · `file_id` · `preview=true` (MCP)

Use a version link or ID, plus a file ID for ambiguous weights. Review the plan first. REST and full MCP apply the plan ID. Keep the same request ID when polling. The manager uses its own credentials and location rules. If authorization fails, check its Civitai settings. Check the library after an interruption. No automatic fallback. Hugging Face uses the launcher downloader.

[Model-only example for a selected edge and prompt in a new copy](apply_lora.mjs) · `LoraLoaderModelOnly`

When a model is in a subfolder, use `loader_name` in its node and `path` for display. The editor adapter checks known loader widgets against the managed server when model and package reads are allowed. If the server is offline, the launcher uses native path separators. No files are moved.

The launcher converts integer literals on `FLOAT` inputs before submission so the recorded graph matches the request. If you see `ambiguous_owner`, `prompt_id_mismatch` or `prompt_payload_mismatch`, keep the original ticket and check the run in ComfyUI. Do not submit it again.
