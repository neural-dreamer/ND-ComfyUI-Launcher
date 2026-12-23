# 连接应用

[ND Launcher 1.4.0](../README.zh-CN.md) · [English](CONNECTIONS.md) · [Русский](CONNECTIONS.ru.md) · [中文](CONNECTIONS.zh-CN.md)
<a id="подключение-приложений"></a>
<a id="варианты"></a>
<a id="состояние-и-проверка"></a>
<a id="запись-и-отмена-изменений"></a>
<a id="границы-доступа"></a>

1. 在设置的 API 与集成区域启用本地 API，选择连接应用。核对便携版目录，给各应用单独建配置，从基本权限开始，检查所有选项卡。[权限预设](LOCAL_API.zh-CN.md#permissions)。
2. 向导写入前会显示更改。先退出客户端。若选择复制片段，请将其合并到下列配置文件中，保留其他条目。重启客户端刷新工具列表。

## 配置位置

- **Codex** — 在 `CODEX_HOME` 或 `%USERPROFILE%\.codex` 下的 `config.toml` 中添加一次生成的 `[mcp_servers.nd_launcher_…]` 表。若支持，可用 `/mcp` 检查。
- 对于 JSON 客户端，将生成的服务器条目放在 `mcpServers` 对象内。下列为向导默认路径，请核对实际配置文件。

| Client | JSON |
|---|---|
| Claude Desktop | `%APPDATA%\Claude\claude_desktop_config.json` |
| Claude Code | `%USERPROFILE%\.claude.json` |
| Grok Build | `%USERPROFILE%\.cursor\mcp.json` |

Grok Build 使用其他客户端也可能读取的共享文件。Grok Bot 仅显示说明。云端机器人无法通过 STDIO 启动本机 Windows EXE。其他 MCP 客户端可导出 JSON。直接使用 HTTP 时可导出 [OpenAPI](openapi.json)，按 [REST 指南](LOCAL_API.zh-CN.md) 单独提供密钥。

## 验证与断开

1. 在客户端与日志中选择记录，打开 MCP 设置，检查路径并测试连接。已配置状态表示条目存在。精简模式下调用 `nd_info` 并指定 `action=build`，完整模式下调用 `launcher_build`，对照启动器中的两个 ID。最后活动指当前会话内成功的调用。
2. 向导支持最大 4 MiB 的 UTF-8 文件、普通 TOML 表和严格 JSON。遇到冲突或复杂结构时请手动合并。旁边的 `.nd-*.bak` 备份也要妥善保管。删除前预览并保留无关更改，手工添加的配置需自行移除。
3. 撤销密钥可终止此客户端的访问。删除客户端时可选择同时移除向导创建的记录。关闭 API 即可断开所有应用。[MCP 故障排查](MCP.zh-CN.md)。
