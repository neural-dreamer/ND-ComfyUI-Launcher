# 客户端会话示例

[ND Launcher 1.4.0](../README.zh-CN.md) · [English](GRAPH_PILOT.md) · [Русский](GRAPH_PILOT.ru.md) · [中文](GRAPH_PILOT.zh-CN.md)
<a id="comfyui-graph-pilot-l12"></a>
<a id="scope-and-trust"></a>
<a id="registration"></a>
<a id="owner-and-client"></a>

首次测试可选内置 `solid`，无需外部权重。所有者按[生成指南](GENERATION.zh-CN.md)注册。请勿公开凭单。以下为 MCP 工具及参数示例，请用前一步响应中的值替换占位符。

本示例使用精简模式。在完整模式下，将前两个调用替换为 `launcher_build {}` 和 `launcher_runtime {}`。

```text
nd_info {"action":"build"}
nd_info {"action":"runtime"}
comfyui_check {}
comfyui_check {"ticket":"<ticket>"}
comfyui_run {"ticket":"<ticket>","graph_sha256":"<contract.graph_sha256>","parameters":{"color":255}}
comfyui_status {"ticket":"<ticket>"}
comfyui_result {"ticket":"<ticket>","stage":"first","index":1}
```

等待受管服务器就绪并核对合同后再运行。轮询状态直至完成。预期为反色的 128 × 128 PNG。按[文件传输说明](MCP.zh-CN.md#files)验证 SHA-256。使用 HTTP 时参考[接口映射](LOCAL_API.zh-CN.md#routes)，每个新操作使用独立请求 ID。
