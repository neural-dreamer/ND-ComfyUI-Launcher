# 维护便携环境

[ND Launcher 1.4.0](../README.zh-CN.md) · [English](SERVICE.md) · [Русский](SERVICE.ru.md) · [中文](SERVICE.zh-CN.md)
<a id="обслуживание-через-rest-и-mcp"></a>
<a id="как-проходит-запрос"></a>
<a id="операции"></a>
<a id="загрузка-моделей"></a>
<a id="пример-проверки-на-временном-пакете"></a>
<a id="диагностика-с-api-151"></a>
<a id="явная-проверка-python-с-api-160"></a>

## 执行前预览

1. 修改包和维护备份前停止受管 ComfyUI。在[接口表](LOCAL_API.zh-CN.md#routes)核对权限。调用 `POST /service/{operation}` 或 `launcher_{operation}`。写入时先发送目标参数。预览可能访问远程来源。
2. 使用相同 ID 轮询至 `planned`。检查目标、风险、相关工作流和回退方案。一次性计划仅限当前客户端、环境、实例和操作，10 分钟有效。执行时仅发送 `plan_id` 与**新的**请求 ID。目标变更可能使计划失效。
3. 收到 `approval_required` 后按[确认说明](MCP.zh-CN.md)操作，沿用执行 ID。`queued`、`running` 和 `paused` 均未结束。完成后查看诊断，失败、取消或中断后检查实际文件。撤销权限无法撤回已写入的数据。

## 包与恢复

- 使用 `launcher_packages` 列出的 `ComfyUI/custom_nodes` 直属目录名。例如，向 `launcher_node_disable` 传入 `{"package":"Demo","request_id":"<uuid-hex>"}` 预览禁用测试包。恢复启用时对 `Demo.disabled` 使用 `node_enable`。未找到依赖并不能证明没有工作流使用此包。
- `node_install` 需要可验证的 GitHub 仓库。核对提交。更新或重装要求干净的 Git 工作树。安装依赖和运行 `install.py` 是单独操作，可能执行第三方代码。仅向可信客户端授权。
- `node_remove` 将整个包移到回收站。保存 `diagnostics.previous_slot` 或查询 `node_trash`。将 `slot` 传给 `node_restore`。同名目录会阻止恢复。回退更新时先把新版移入回收站，再恢复旧记录。`node_purge` 永久清除指定记录。

## 还原点

用 `backup_create` 创建完整还原点。通过 `launcher_backups` 列出记录，用 `backup_compare` 比较 `point` 和 `other`。只能应用完整还原点。`backup_restore` 会先创建安全备份。保存 `rollback` 中的 ID。模型、input、output 和 API 凭据需另行保存。

各还原点共享数据对象。删除旧点时保留其他点仍引用的对象。创建完整点后执行保留策略，零表示无限制。通过 API 自动清理需要允许 `backup.delete`，否则推迟。`backup_delete` 永久删除所选还原点。

## 模型下载

向 `download_model` 传入 `source=hf`、`repository`、`revision`、`file`、`kind`，或 `source=civitai`、`version_id`、`file_id`、`kind`。凭据保留在本机。核对 `destination` 和 `root_index`。需要已发布的 SHA-256，格式为 safetensors、GGUF 或 ONNX。已有文件受保护。暂停、继续或取消自己的下载时将执行请求 ID 用作 `download_id`，无需再次规划。请在本次会话内恢复。

<a id="python-check"></a>
## 检查 Python

仅对可信环境授予 `environment.check`。`launcher_environment_check` 接收请求 ID，运行 Python、pip check 及原生模块导入，不安装软件。即使检查完成，也可能存在 `pip.issues`、OpenCV 或 ONNX 包重叠或缺少 CUDA 提供程序。修改前检查实际模块来源、提供程序和警告。

<a id="core-update"></a>
## 更新官方 ComfyUI

在“更新”选项卡中分别授予三项权限。现有客户端默认不具备这些权限。示例按顺序列出 REST 请求体。每项操作都使用新的 32 位十六进制 X-Request-ID。使用 MCP 时将这个值作为 request_id 加入相应工具的参数。轮询、确认或断线后重试时保持 ID 和请求体不变。

| REST | MCP | Scope |
| --- | --- | --- |
| `POST /service/update_check` | `launcher_update_check` | `update.check` |
| `POST /service/update_plan` | `launcher_update_plan` | `update.plan` |
| `POST /service/update_apply` | `launcher_update_apply` | `update.apply` |

```json
{}
```

```json
{"mode":"core_dependencies"}
```

```json
{"plan_id":"PLAN_ID"}
```

`core` · `core_dependencies` · `dependencies`

检查会访问 GitHub，比较当前 Git 版本与 Comfy-Org/ComfyUI 最新稳定版本。开发版本、无法核实的提交、核心代码改动或文件冲突可能阻止更新。应用前请先确认队列为空，再停止受管服务器。不要停止外部服务器。

可以只更新核心、更新核心及 Python 依赖，或只安装当前版本的依赖。节点包、安装脚本和用户自定义的更新后命令单独管理。请核对目标提交、依赖变化、本地修改、GPU 风险和两处可用空间。预留空间不保证能容纳所有软件包。计划只供当前客户端使用，有效期为 10 分钟。用返回的 plan_id 替换 PLAN_ID。应用失败也会消耗计划。

应用前创建经过验证的还原点，保留已有备份。检查提交、依赖和 PyTorch，在 CUDA 版本上测试显存分配。失败时检查 recovery 和 point。如需手动恢复或会话中断，请停止写入，核对状态，必要时在“备份”选项卡使用记录的还原点。服务器保持停止状态。使用单独的权限启动服务器后检查导入及工作流依赖。无需生成内容。

若 `core` 或节点包已是最新，返回 `completed` 和 `already_current`，不提供 `plan_id`。安装依赖仍为独立操作。有本地修改或子模块时仍可比较提交。`blockers` 列出替换限制，`next_action` 给出建议。__pycache__ 下未跟踪的标准 Python 字节码不计为修改。诊断通过 `explanations` 解释导入信号。不可用目录通过 `reason` 说明原因，不显示绝对路径。

出现 git_ownership_mismatch 时，请核对仓库所有者和启动账户。请保留 Git 所有权检查。


## LoRA Manager

通过启动器管理的 ComfyUI 中安装的 LoRA Manager 搜索模型卡片并从 Civitai 下载。 按标签或基础模型筛选。使用模型 ID 获取触发词、缩略图和示例链接。卡片内容是不受信任的文本。有本地元数据时也可以离线读取。

- `nd_models` → `find_models` · `manager=true` · `kind=loras` · `tag` · `base_model` · `next_offset`
- `nd_models` → `model_info` · `manager=true` · `model_id`
- `nd_download` → `download_model` · `source=lora_manager` · `kind=loras` · `version_id` / `civitai_url` · `file_id` · `preview=true` (MCP)

提供版本链接或版本 ID。若存在多个权重文件，请指定文件 ID。先检查计划。REST 和完整 MCP 使用计划 ID 执行。轮询时保持请求 ID 不变。管理器使用自己的凭据和存放规则。授权失败时请检查管理器的 Civitai 设置。中断后先核对模型库。不会自动切换下载器。Hugging Face 使用启动器下载器。

[为选中的模型连接和提示词创建工作流副本的示例](apply_lora.mjs) · `LoraLoaderModelOnly`
