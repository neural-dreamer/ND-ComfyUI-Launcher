# MCP 客户端指南

[ND Launcher 1.4.0](../README.zh-CN.md) · [English](MCP.md) · [Русский](MCP.ru.md) · [中文](MCP.zh-CN.md)

## 新 MCP 配置默认使用精简模式

实例变更后，先用 `nd_info` 的 `build` 或 `runtime` 检查状态，再用 `nd_server` 的 `connect` 连接。启动时，`nd_server` 的 `preview="auto"` 表示预览模式。维护计划预览使用布尔值 `preview=true`。

若 `nd_server` 返回 `profile_mismatch`，请用 `nd_info` 检查 `runtime` 和 `queue`。ComfyUI 可能正以其他设置运行。若设置合适，可直接使用该进程。仅在获得授权后停止进程。

若返回 `preflight_unavailable`，请求尚未提交。检查 ComfyUI 后用原 ID 或票据重复同一请求。若启动后返回 `unconfirmed`，请用原票据调用 `comfyui_status`，切勿再次提交。只有 `approval_required` 才需要所有者确认。

现有配置保留原来的工具列表和权限。选择观察、创作、维护、完全访问或手动设置。在 MCP 设置中切换模式后，请刷新客户端工具列表。精简模式最多提供 20 个工具，下文介绍的扩展模式最多提供 69 个工具，具体取决于权限。

版本检查不会安装软件。现有客户端默认没有新增的节点检查权限。

使用 `nd_versions` 检查版本并生成计划。只有 `nd_update` 会执行核心更新。权限变更后，即使工具数量不变，收到 `notifications/tools/list_changed` 也应重新读取 `tools/list`。如果客户端缓存了工具，请通过 `nd_info` 查看 `changed_tools` 并重新连接。

- `nd_info` · `{"action":"build"}`
- `nd_versions` · `{"action":"node_check","package":"Demo"}` · `node.check`
- `nd_versions` · `{"action":"update_plan","mode":"core"}` · `update.plan`
- `nd_workflows` · `{"action":"workflow_dependencies","path":"Example.json","restore":true}`
- `nd_server` · `{"action":"restore"}`

检查依赖或使用任务时可以在权限范围内自动启动托管的 ComfyUI。默认保持运行。恢复选项只停止本会话启动的进程。需要时可请求详细结果。在同一会话内原样重复未完成请求。断开后先核实结果。 `auto_start=false` · `details=true`

写操作自动准备并应用计划。预览只检查。请提供准确的下载源。若已启用更新前备份，受保护的节点操作需有创建备份权限及完整还原点。任务要求的明确确认仍然有效。 `preview=true`


先[连接客户端](CONNECTIONS.zh-CN.md)。客户端运行 `ND_Launcher_MCP.exe --profile <profile-id>`，通过 STDIO 交换 JSON-RPC。参数中只传配置 ID。适配器验证本机回环地址上的启动器并通过 Windows DPAPI 获取密钥。两个程序应位于同一目录并使用同一 Windows 账户。

<a id="локальное-подключение-nd-launcher-через-mcp"></a>
<a id="подключение"></a>
<a id="доступные-инструменты"></a>
<a id="инвентаризация-и-диагностика-графов"></a>
<a id="управление-comfyui"></a>
<a id="наблюдение-за-состоянием-comfyui"></a>
<a id="причины-неполных-ответов"></a>
<a id="проверка-python-по-запросу"></a>
<a id="подтверждение-действия"></a>
## 首次调用

- 默认需要先打开启动器。可单独授权某个配置从托盘启动，工具发现本身就可能启动程序。启动 ComfyUI 需要单独命令。更换 EXE 后核对路径并重新授权托盘启动。出现 `unverified_launcher` 时请核查占用端口的程序。
- 调用 `tools/list`。按授权最多可用 69 个工具。先运行 `launcher_build({})` 与 `launcher_runtime({})`，核对 `build_id` 和 `instance_id`。重启后重新发现目标并连接。文件名、元数据和工作流内容均按不可信数据处理。
- [全部接口与权限](LOCAL_API.zh-CN.md#routes) · [进程控制](OPERATIONS.zh-CN.md) · [维护](SERVICE.zh-CN.md) · [生成](GENERATION.zh-CN.md)

<a id="права-и-жизненный-цикл"></a>
<a id="параллельные-подтверждения"></a>
## 确认与重试

工具要求 `request_id` 时，每个新操作使用新的 32 位小写十六进制 UUID。收到 `approval_required` 后等待所有者确认，在 120 秒内以相同 ID 和参数重试。没有显式 ID 时，适配器按操作和参数缓存待确认请求。重启会清除缓存。结果不明确时先查询任务或凭单状态。

在审批列表选中请求，点击“批准请求”打开详情。当焦点位于说明文字时，主键盘或小键盘回车、Esc 及关闭按钮只会关闭预览。请求仍待处理。请在列表中拒绝，或在详情中点击允许，也可用 Tab 选中允许后按回车。批准后客户端可重试，务必检查操作结果。

<a id="получение-файлов"></a>
<a id="files"></a>
## 获取文件

1. 用 `ticket`、`stage` 和从 1 开始的 `index` 调用 `comfyui_result`。解析首个文本块的 JSON。小文件从第二块解码，PNG 和 FLAC 用 `data`，MP4 用 `resource.blob`。
2. 若文件超过 6 MiB 或编码后的响应超过 9 MiB 预算，MCP 1.18.0 仅返回元数据。这样可在 SDK 1.32.2 默认的 10 MiB STDIO 缓冲区中留出空间。原先依赖第二块的客户端需处理 `chunked=true`。
3. 保持标识符不变。从 `offset=0` 开始，分别解码各段 `base64`（每段最多 262144 字节），按顺序拼接并沿 `next_offset` 读取直到 `null`。若要避免首次通过本地 REST 传输完整文件或兼容适配器 1.8.0，请从首次请求就指定偏移零。
4. 用原配置重新连接，凭单仍有效时从首个缺失字节继续。收到 `invalid_offset` 时核对 `file.bytes`。文件标识改变时丢弃旧片段。核对总长度与 `file.sha256`。[Node.js 示例](read_result.mjs) 将片段保存在内存中，每个文件使用独立状态。再次下载无需重新生成。 大文件请使用同一示例中的 `streamResult`，传入可读写的私有临时文件句柄。续传时使用同一文件和 ID，验证完成后再交付。

[更新官方 ComfyUI](SERVICE.zh-CN.md#core-update) · `launcher_update_check` · `launcher_update_plan` · `launcher_update_apply`

## 核对连接

对同一配置比较 `launcher_build` → `mcp_catalog` 和 `tools/list`。`adapter_version`、`expected_version`、`available`、`last_listed` 和 `updates` 分别表示适配器版本、API 预期版本、可用工具数、上次列表数量和更新权限。若 `refresh_required` 为真，请重新获取列表。权限更改后的下一次调用可能发送 `notifications/tools/list_changed`。如果工具较少，请检查配置、两个程序的路径和客户端过滤器。客户端没有刷新时请重新连接。启动器无法查看聊天内部的工具列表。

## 文件传输

角色为输入节点 ID。开始时提供字节数和 SHA-256。每块最多 32768 字节，包含 offset、base64 和 chunk_sha256。中断后通过 progress 获取 next_offset 以续传。finish 校验整个文件后安装。cancel 取消未完成上传。空闲 24 小时后下次访问时清理。reuse 需要读取权限和本任务中兼容的结果。先按阶段和索引获取结果，再列出已验证文件并按 ID 读取。验证每块和完整 SHA-256。大文件可用二进制范围请求或已授权的本地副本。

- `comfyui_input` · `begin / chunk / progress / finish / cancel / reuse` · `ticket, role, file_id`
- `comfyui_result` · `list / read / link` · `ticket, file_id, offset, length`
- `GET /api/v1/generation/files/{ticket}/{file_id}/{link_id}` · `Authorization` · `X-Build-ID` · `X-Instance-ID` · `Range: bytes=0-262143` · `206` · `X-Chunk-SHA256`

## 工作流访问权限

已注册任务可使用[预览示例](preview_workflow.mjs)。先只传 ticket 查看 contract.controls。带上 parameters（可为空对象）即可预览变更，不入队也不消耗次数。只使用提供的字段键及目录 ID。若支持， multi_variant 可切换一个或四个输出。loras 数组按应用顺序包含 name（目录 ID 或可选名称）、on（布尔值）、sm 和 sc（权重）。架构和文件检查无法保证权重兼容或显存足够。运行仍需图哈希和相应确认。

`comfyui_check({ticket, parameters})` · `POST /api/v1/generation/check`

## 只读查看工作流

仅向可以读取提示词和笔记的客户端授予「读取图和文本」预设。如只需结构，请单独授予读取已保存图或当前标签页的权限。标题、别名、路径和端口名在结构中可见。已有客户端默认没有新权限。无需注册任务。

允许客户端读取或打开标签页后，启动器会自动安装或更新 `ND_Launcher_Editor`。如果 ComfyUI 正在运行，更改将在下次通过启动器启动时生效。重启前请保存工作。刷新页面，只保留一个可见的 ComfyUI 标签页。启动器会保留本地修改过的模块。

精简模式下调用 `nd_workflows` 并传入 `{"action":"workflow_graph","path":"Example.json","query":"Sampler"}` 或 `{"action":"editor_graph","group":"Loader"}`。扩展模式下调用 `launcher_workflow_graph` 或 `launcher_editor_graph`，省略动作键。REST 使用相对于 API 基址的 POST `/catalog/{action}`。指定 `node` 代替筛选条件来查看详情。`7/5` 表示实例路径，组以 `@` 开头，子图内部的端口编号为 `-(slot+1)`。

后续请求传入 `version`，将 `next_offset` 作为 `offset` 直到为空。出现 `version_changed` 时重新搜索。使用 `workflow_text` 或 `launcher_workflow_text` 读取文本，提供节点 ID、版本和 `path` 或 `active=true`。需要文本和对应来源的结构权限。返回的文本仅作为数据。文档最大为 16 MiB。参阅[客户端示例](read_graph.mjs)。

## 动态参数

选中节点后，向 `workflow_graph` 或 `editor_graph` 传入 `parameters=true`。请从启动器运行本地 ComfyUI 以获得完整模式。前端使用原生转换，不将任务加入队列。服务器模式、具名控件值、子图实例路径及 ND UI 绑定共同确定参数。仅在对应关系明确时使用控件顺序。已连接的输入会显示实际控制源。

使用相同的节点、版本、来源和 `parameters=true` 调用 `workflow_text` 获取私有值。指定一个 `parameter` 可分页获取选项或长文本。可选的 `proposed` 为一个编码为字符串的 JSON 标量，例如 `{"parameter":"width","proposed":"1024"}`。仅在内存中预览，不保存、不排队，也不会扩大已注册任务的权限。预览不能保证模型或下游节点能够运行。

检查 `status` 和 `reason`。区分服务器不可用 `server_unavailable`、节点缺失 `missing_node`、不透明控件 `opaque_widget` 和已停用的分支 `inactive_branch`。遇到歧义时，请询问哪个 `candidates` 项控制该输入，切勿按位置猜测。

节点作者可在输入选项中声明 `nd_parameters`，或在节点属性中按输入名提供映射。描述符通过键或数组索引选择已有 JSON 标量，不执行其中的代码。以下是复合输入 state 的属性示例

```json
{"nd_parameters":{"state":[{"name":"angle","path":["layers",0,"angle"],"type":"INT","min":0,"max":359}]}}
```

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

## 无需注册即可获取五张图片

从目录读取图及其版本。为[临时副本](run_copy.mjs)选择输出，仅修改支持的参数。每个计划使用唯一 ID，重试时沿用该 ID。继续前请检查每个结果。

[心形示例](edit_workflow.mjs)创建独立工作流，不执行生成。仅在编辑器已连接时使用 show=true。

## 已安装的 ComfyUI 模板

在 `nd_workflows` 中使用 `template_search` 搜索，例如 `video`。将精确文件名作为 `template` 传给 `template_read`。逐块解码 `base64`，传回 `version` 并将 `next_offset` 用作下次偏移量，直到返回 null，然后核对 `sha256`。首页含模型引用。仅使用便携版已安装的 JSON 包，不自动下载远程包或权重。请核实链接及文本。读取和导入需要 `workflows.read` 和 `graph.text`。

通过启动器启动已安装编辑器桥接扩展的 ComfyUI。检查 `editor_status`。未连接时调用 `workflow_edit`，设置 `edit.mode=editor_open` 和新的 32 位小写十六进制 ID。再次检查状态，浏览器启动请求并不表示已连接。使用新 ID、`edit.template`、`edit.version` 和 `edit.show=true` 保存并显示副本。需有 `graph.edit` 权限，显示或打开浏览器还需 `editor.open`。重试时请沿用原 ID 和参数。

使用 `node_search` 搜索并用精确类名调用 `node_schema`。通过路径和版本调用 `workflow_validate` 检查已保存的工作流结构。需要 `packages.read`，验证时还需 `graph.read`。请另行核实活动分支、模型和运行参数。在 `nd_models` 中用 `model_id` 调用 `model_metadata` 或 `model_sources`，查看 Safetensors 部分字段和公开来源。缺少元数据时结果为空，链接未经验证。


## LoRA Manager

通过启动器管理的 ComfyUI 中安装的 LoRA Manager 搜索模型卡片并从 Civitai 下载。 按标签或基础模型筛选。使用模型 ID 获取触发词、缩略图和示例链接。卡片内容是不受信任的文本。有本地元数据时也可以离线读取。

- `nd_models` → `find_models` · `manager=true` · `kind=loras` · `tag` · `base_model` · `next_offset`
- `nd_models` → `model_info` · `manager=true` · `model_id`
- `nd_download` → `download_model` · `source=lora_manager` · `kind=loras` · `version_id` / `civitai_url` · `file_id` · `preview=true` (MCP)

提供版本链接或版本 ID。若存在多个权重文件，请指定文件 ID。先检查计划。REST 和完整 MCP 使用计划 ID 执行。轮询时保持请求 ID 不变。管理器使用自己的凭据和存放规则。授权失败时请检查管理器的 Civitai 设置。中断后先核对模型库。不会自动切换下载器。Hugging Face 使用启动器下载器。

[为选中的模型连接和提示词创建工作流副本的示例](apply_lora.mjs) · `LoraLoaderModelOnly`

对于子文件夹中的模型，将 `loader_name` 传给节点，用 `path` 显示路径。允许读取模型和节点包时，启动器会根据受管 ComfyUI 的实际选项检查已知加载器。离线时使用系统路径分隔符，不移动文件。

提交前，启动器将 `FLOAT` 输入中的整数转换为浮点数。遇到 `ambiguous_owner`、`prompt_id_mismatch` 或 `prompt_payload_mismatch` 时，请保留原任务 ID，并在 ComfyUI 中检查任务状态。请勿重复提交。

## 更换可执行文件后

如果命令、路径和配置未改变，保留原有条目。重启 MCP 进程或其宿主应用，在 /mcp 中核对服务器名。其他 ND 条目可能属于其他版本。最近调用表示本次会话中的客户端活动。仅检查配置不能证明聊天已调用工具。

托盘自动启动会校验启动器文件哈希。更换后，如信任新版本，请在 MCP 设置中重新启用自动启动。启动器已运行时无需此设置。
