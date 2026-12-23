# 运行与诊断 ComfyUI

[ND Launcher 1.4.0](../README.zh-CN.md) · [English](OPERATIONS.md) · [Русский](OPERATIONS.ru.md) · [中文](OPERATIONS.zh-CN.md)
<a id="операции-nd-comfyui-launcher"></a>
<a id="управление-сервером-в-l7"></a>
<a id="граница-l3"></a>
<a id="идентификация-и-результат"></a>
<a id="совместимость"></a>
<a id="карта-действий-и-побочных-эффектов"></a>

## 识别服务器

1. 读取 `launcher_build` 和 `launcher_runtime`。用新 `request_id` 调用 `launcher_connect` 检查端口。外部服务器仅可查看。端口被占用时先核对所属进程。
2. 从 `launcher_profiles` 选择 ID，调用 `launcher_start`。覆盖选项仅本次有效。处于 `queued`、`checking`、`starting` 或 `stopping` 时用相同 ID 和参数轮询。等待 `ready` 后再提交任务。启动时会加载已启用的第三方节点代码。
3. 用 `comfyui_queue` 检查含运行中任务的队列。调用 `launcher_stop` 或 `launcher_restart` 时使用启动器当前的 32 位 `process_id`，不要传 Windows PID。仅停止空闲的受管服务器。重启保留原始选项。核对新的进程 ID 或确认 `stopped`。强制停止权归所有者。

## 监测进程

使用 [REST 请求头](LOCAL_API.zh-CN.md) 将下列 JSON 发到 `POST /jobs`。使用 `launcher_observe` 时另加 `request_id`。可采样 2–61 次，间隔 250–5000 毫秒，每个客户端最多同时监测四项。五分钟监测用 61 次，每次间隔 5000 毫秒。

```json
{"samples":12,"interval_ms":500}
```

保留 `job_id`。轮询 `launcher_observation_status` 或读取 `launcher_observation_events`。REST 可携带 Authorization 在 `/jobs/{job_id}/events` 使用 SSE 并跟踪 revision。断开后按原 ID 重连。`launcher_cancel_observation` 只能取消自己的监测，服务器继续运行。

## 阅读部分报告

- 在 `launcher_diagnostics` 和 `launcher_process` 中查看启动、就绪、关闭事件。共享 Python 库的版本可能不在 `launcher_environment` 内。[主动检查](SERVICE.zh-CN.md#python-check) 会运行代码，需要单独授权。
- 用 `launcher_find_models` 搜索，按 `next_offset` 翻页，再用 `model_id` 查询 `launcher_model_info`。在 `launcher_model_duplicates` 按 `name` 或 `size` 分组并用 SHA-256 确认。大文件计算哈希可能耗时。断言缺失前检查 `root_issues` 和 `affects_query`。30 秒缓存过期前可用 `refresh` 刷新。
- 将 `launcher_find_workflows` 返回的准确相对路径交给 `launcher_workflow_dependencies`。包和模型详情各有权限。安装前先检查路径与已禁用的包。更改模型目录后重启受管的 ComfyUI。
- 磁盘指示器显示环境及备份所在卷。低于 50 GiB 提醒，低于 10 GiB 严重警告。可关闭后台检查。下载前仍检查目标磁盘空间。
