# 本地 REST API 1.18.0

[ND Launcher 1.4.0](../README.zh-CN.md) · [English](LOCAL_API.md) · [Русский](LOCAL_API.ru.md) · [中文](LOCAL_API.zh-CN.md)

<a id="локальный-api-nd-comfyui-launcher--190"></a>
<a id="первый-сеанс"></a>
## 发现目标

1. 在设置中启用 API 并为当前环境创建客户端。以界面显示的端口为准，默认地址为 `http://127.0.0.1:17864/api/v1`。17863 用于浏览器扩展。用 HTTP 客户端直连并关闭代理和重定向。含 Origin 的浏览器请求会被拒绝。
2. 发送 `Authorization: Bearer <key>` 前核对监听程序。请求 `GET /info`，核对 `api_version`、`build_id` 与 `instance_id`。重启后重新发现。通过 `GET /openapi.json` 获取架构。[离线副本](openapi.json)。
3. 其他接口携带 `X-Build-ID` 和 `X-Instance-ID`。每个新 POST 都需要 `X-Request-ID`，即 32 位小写十六进制 UUID。JSON 请求体使用 `Content-Type: application/json`。一般上限 2048 字节，生成启动请求上限 61440 字节。轮询或响应丢失时保持 ID、方法、路径和请求体不变。

<a id="пресеты-прав"></a>
<a id="permissions"></a>
<a id="подтверждения-и-звук"></a>
<a id="подтверждения-и-повторы"></a>
<a id="удаление-клиентов-и-очистка-журнала"></a>
<a id="хранение-и-границы"></a>
## 权限预设

在客户端与日志中双击客户端。选择预设，检查数量及各选项卡的权限，保存后生效。首次连接可用基本权限或只读。也可选择进程控制、确认后维护、始终询问、全部禁止或完全访问。完全访问允许删除包和备份及运行第三方代码。可保存自定义命名预设。旧预设中缺少的新权限默认禁止。

遇到 `403 approval_required` 时，所有者有 120 秒在确认页处理。可通过通知栏或自选提示音获知请求。批准后原样重试，拒绝或超时则停止。撤销客户端会使密钥失效。删除记录与清理日志相互独立，清理仍保留决策与防重放记录。

<a id="чтение-и-диагностика-api-12"></a>
<a id="управление-запуском"></a>
<a id="дополнительные-поля-диагностики"></a>
<a id="прогресс-и-восстановление"></a>
<a id="инвентаризация-файлов-и-зависимости-одного-графа"></a>
<a id="диагностика-корней-с-версии-151"></a>
## 状态与错误

`202` 表示已受理，约每秒轮询一次。即使返回 HTTP 200 也要检查 `state`、`phase`、`reason` 和 `diagnostics`。遇到 `partial` 请查看 `reasons`。`401` 表示密钥问题，`403` 表示权限决定，`404` 表示接口或任务不可用，`409` 表示冲突。核对 `error.code` 与 `request_id`。断开连接不会取消操作。

## 诊断与结果传输

通过 `GET /diagnostics` 查看最近的受管启动和停止事件。[进程、监测与目录](OPERATIONS.zh-CN.md) · [维护](SERVICE.zh-CN.md)。REST 的 `POST /generation/result` 默认返回完整 Base64，按块读取请指定 `offset=0`。仅 [MCP 适配器](MCP.zh-CN.md#files) 会自动对大文件返回元数据。

<a id="маршруты-относительно-apiv1"></a>
<a id="диагностика-управления-comfyui"></a>
<a id="routes"></a>
## 接口、工具与所需权限

以下路径相对于 `/api/v1`。最后一列列出 MCP 参数名。必填项、替代参数和范围见 `tools/list`。HTTP 将请求 ID 放在请求头中，监测任务 ID 放在 URL 中。

| REST | MCP | 权限 | 工具参数 |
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

## 文件传输

角色为输入节点 ID。开始时提供字节数和 SHA-256。每块最多 32768 字节，包含 offset、base64 和 chunk_sha256。中断后通过 progress 获取 next_offset 以续传。finish 校验整个文件后安装。cancel 取消未完成上传。空闲 24 小时后下次访问时清理。reuse 需要读取权限和本任务中兼容的结果。先按阶段和索引获取结果，再列出已验证文件并按 ID 读取。验证每块和完整 SHA-256。大文件可用二进制范围请求或已授权的本地副本。

- `comfyui_input` · `begin / chunk / progress / finish / cancel / reuse` · `ticket, role, file_id`
- `comfyui_result` · `list / read / link` · `ticket, file_id, offset, length`
- `GET /api/v1/generation/files/{ticket}/{file_id}/{link_id}` · `Authorization` · `X-Build-ID` · `X-Instance-ID` · `Range: bytes=0-262143` · `206` · `X-Chunk-SHA256`

## 工作流访问权限

已注册任务可使用[预览示例](preview_workflow.mjs)。先只传 ticket 查看 contract.controls。带上 parameters（可为空对象）即可预览变更，不入队也不消耗次数。只使用提供的字段键及目录 ID。若支持， multi_variant 可切换一个或四个输出。loras 数组按应用顺序包含 name（目录 ID 或可选名称）、on（布尔值）、sm 和 sc（权重）。架构和文件检查无法保证权重兼容或显存足够。运行仍需图哈希和相应确认。

`comfyui_check({ticket, parameters})` · `POST /api/v1/generation/check`

[只读查看工作流](MCP.zh-CN.md) · [read_graph.mjs](read_graph.mjs)

## 运行工作流副本

请为受信任的客户端选择自由生成预设。已有客户端保留原有权限。运行第三方节点时，预设会请求确认。节点代码以 ComfyUI 的系统权限运行。副本保护源文档，但不会隔离 Python。需要限制参数时仍可使用已注册任务。

读取目录中的工作流或当前可见的编辑器标签页并选择支持的输出节点。使用 path 和 version 可在后台运行已保存的工作流，包括连接明确且参数受支持的嵌套子图，无需打开标签页。若返回 editor_conversion_required，请在受管编辑器中打开并读取当前版本。参阅[客户端示例](run_copy.mjs)。第一次调用预览所选分支。检查改动、操作及输入文件后，第二次调用提交副本。重试时保持意图 ID 和请求体不变。仅在需要再次运行时创建新的 ID。

`comfyui_check` → `comfyui_input` → `comfyui_run` → `comfyui_status` → `comfyui_result` → `comfyui_choose`

```json
{"prepare":{"id":"0123456789abcdef0123456789abcdef","path":"Demo.json","version":"0000000000000000000000000000000000000000000000000000000000000000","output":"2","changes":[{"node":"1","parameter":"color","value":2263244}],"wait_for_choice":true}}
```

每个临时任务在同一启动器和服务器会话中最多可用 24 小时，只允许提交一次。发送前保存任务 ID。断线后查询状态。可从最多四个结果中选择一个，不会再次生成。PreviewImage 保存为 PNG。还支持 SaveImage、SaveImageAdvanced (EXR)、SaveAudio (FLAC)、SaveVideo (MP4) 及兼容的 NDVariantPreviewSelector 预览。遇到未知输出或有歧义的连接将拒绝执行。

请替换示例 ID 和版本。编辑器中用 `active: true` 替换 `path`。输入和选择步骤按需使用。上传角色取自 `references[].node`。读取 `first` 时索引从 1 开始。遇到 `waiting_choice` 时发送 `set_id` 和索引。大文件请使用 `transfer=list` 和 `transfer=read`。

允许客户端读取或打开标签页后，启动器会自动安装或更新 `ND_Launcher_Editor`。如果 ComfyUI 正在运行，更改将在下次通过启动器启动时生效。API 格式的文件无需编辑器模块。

## 编辑工作流而不运行

“工作流完全访问”预设允许创建副本、打开新标签页并获取本地链接。覆盖、撤销和运行第三方代码需要确认。已有客户端的权限保持不变。仅保留一个可见的浏览器标签页。离线文件编辑无需浏览器。

参阅[客户端示例](edit_workflow.mjs)。此操作创建界面工作流。每个新操作使用新的意图 ID，重试时保持参数不变。默认保存为新文件。读取磁盘文件或未保存的图时需提供读取工具返回的版本。显式覆盖时，原文件保留在同一目录下，后缀为 .undo。撤销时传入原操作 ID。如果文件已改动，则拒绝撤销。撤销创建会将副本移出 JSON 列表。可关闭新标签页返回原标签页。如果浏览器不可用，仍可保留已保存的路径，稍后单独打开。

端口和控件的索引从零开始。对于未知节点类型请指定端口和控件值。连接已占用的输入前请先断开。子图包含所选的顶层节点并保留外部连接。带重路由点的连接需要手动检查。超过 500 个操作或 64,000 字节 UTF-8 时请拆分请求。读取返回规范化 JSON 的 base64 分块。请校验 SHA-256 是否与版本一致。

REST `POST /api/v1/catalog/workflow_edit` · MCP `launcher_workflow_edit` · `nd_workflows` + `action=workflow_edit`

```json
{"edit":{"id":"0123456789abcdef0123456789abcdef","title":"Example","show":true,"local":true,"operations":[{"op":"add","id":1,"type":"LoadImage","pos":[0,0]},{"op":"note","id":2,"text":"Source"}]}}
```

- `mode` → `preview`, `save`, `open`, `replace`, `undo` + `previous`, `read` + `offset`
- `path` + `version` / `active=true` + `version`
- `op` → `add`, `note`, `move`, `style`, `set`, `connect`, `disconnect`, `remove`, `group`, `subgraph`
- `graph.edit`, `graph.overwrite`, `editor.open`, `graph.local`, `graph.text`, `graph.read`, `editor.read`


## LoRA Manager

通过启动器管理的 ComfyUI 中安装的 LoRA Manager 搜索模型卡片并从 Civitai 下载。 按标签或基础模型筛选。使用模型 ID 获取触发词、缩略图和示例链接。卡片内容是不受信任的文本。有本地元数据时也可以离线读取。

- `nd_models` → `find_models` · `manager=true` · `kind=loras` · `tag` · `base_model` · `next_offset`
- `nd_models` → `model_info` · `manager=true` · `model_id`
- `nd_download` → `download_model` · `source=lora_manager` · `kind=loras` · `version_id` / `civitai_url` · `file_id` · `preview=true` (MCP)

提供版本链接或版本 ID。若存在多个权重文件，请指定文件 ID。先检查计划。REST 和完整 MCP 使用计划 ID 执行。轮询时保持请求 ID 不变。管理器使用自己的凭据和存放规则。授权失败时请检查管理器的 Civitai 设置。中断后先核对模型库。不会自动切换下载器。Hugging Face 使用启动器下载器。

[为选中的模型连接和提示词创建工作流副本的示例](apply_lora.mjs) · `LoraLoaderModelOnly`

对于子文件夹中的模型，将 `loader_name` 传给节点，用 `path` 显示路径。允许读取模型和节点包时，启动器会根据受管 ComfyUI 的实际选项检查已知加载器。离线时使用系统路径分隔符，不移动文件。

提交前，启动器将 `FLOAT` 输入中的整数转换为浮点数。遇到 `ambiguous_owner`、`prompt_id_mismatch` 或 `prompt_payload_mismatch` 时，请保留原任务 ID，并在 ComfyUI 中检查任务状态。请勿重复提交。
