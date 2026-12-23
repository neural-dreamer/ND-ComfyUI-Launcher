# Example client session

[ND Launcher 1.4.0](../README.md) · [English](GRAPH_PILOT.md) · [Русский](GRAPH_PILOT.ru.md) · [中文](GRAPH_PILOT.zh-CN.md)
<a id="comfyui-graph-pilot-l12"></a>
<a id="scope-and-trust"></a>
<a id="registration"></a>
<a id="owner-and-client"></a>

Use the built-in `solid` template for a first test without external weights. The owner registers it as described in [Generation](GENERATION.md). Keep the ticket private. The following illustrates MCP tool names and arguments. Substitute values from the previous replies.

The example uses compact mode. In full mode, replace the first two calls with `launcher_build {}` and `launcher_runtime {}`.

```text
nd_info {"action":"build"}
nd_info {"action":"runtime"}
comfyui_check {}
comfyui_check {"ticket":"<ticket>"}
comfyui_run {"ticket":"<ticket>","graph_sha256":"<contract.graph_sha256>","parameters":{"color":255}}
comfyui_status {"ticket":"<ticket>"}
comfyui_result {"ticket":"<ticket>","stage":"first","index":1}
```

Wait for the managed server to be ready and inspect the returned contract before running. Poll status until finished. Expect an inverted 128 × 128 PNG. Verify SHA-256 as described in [file transfer](MCP.md#files). For HTTP use [the mapping](LOCAL_API.md#routes) and send fresh request IDs for distinct actions.
