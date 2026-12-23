# Connect an application

[ND Launcher 1.4.0](../README.md) · [English](CONNECTIONS.md) · [Русский](CONNECTIONS.ru.md) · [中文](CONNECTIONS.zh-CN.md)
<a id="подключение-приложений"></a>
<a id="варианты"></a>
<a id="состояние-и-проверка"></a>
<a id="запись-и-отмена-изменений"></a>
<a id="границы-доступа"></a>

1. In Settings → API and integrations, enable the local API and choose Connect app. Select the actual portable build, give each application a separate profile and start with basic access. Review the rights on every tab. [Permission presets](LOCAL_API.md#permissions).
2. The wizard previews changes before writing. Close the client first. If you copied a snippet instead, merge it into its existing configuration at the location below. Keep other entries. Restart the client to reload the tool list.

## Where to put the configuration

- **Codex** — use `config.toml` under `CODEX_HOME` or `%USERPROFILE%\.codex`. Add the generated `[mcp_servers.nd_launcher_…]` table once. Check `/mcp` where available.
- For JSON clients, add the generated server inside `mcpServers`. These are the wizard's default paths. Verify the file your installation actually reads.

| Client | JSON |
|---|---|
| Claude Desktop | `%APPDATA%\Claude\claude_desktop_config.json` |
| Claude Code | `%USERPROFILE%\.claude.json` |
| Grok Build | `%USERPROFILE%\.cursor\mcp.json` |

Grok Build uses a shared local file that other clients may read. Grok Bot shows instructions only. A cloud bot cannot start a local Windows EXE over STDIO. For other MCP clients use JSON export. For direct HTTP integrations export [OpenAPI](openapi.json) and supply the key separately as described in [REST](LOCAL_API.md).

## Verify and disconnect

1. In Clients and activity, select the client and open MCP settings. Verify the program path and run the connection test. A matching configuration confirms the entry exists. In compact mode, call `nd_info` with `action=build`. In full mode, use `launcher_build`. Compare both IDs with the launcher. Last activity refers to a successful call in this session.
2. The wizard supports UTF-8 files up to 4 MiB, plain TOML tables and strict JSON. For conflicts or complex documents merge manually. Protect adjacent `.nd-*.bak` copies like the originals. When removing an entry, review the preview and retain unrelated edits. Remove manually added sections yourself.
3. Revoke the key to stop that client's access. Deleting the client can also remove its wizard entry when explicitly selected. To disconnect all applications, turn off the API. [MCP troubleshooting](MCP.md).
