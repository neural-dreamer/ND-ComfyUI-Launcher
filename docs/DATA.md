# Local data and privacy

[ND Launcher 1.4.0](../README.md) · [English](DATA.md) · [Русский](DATA.ru.md) · [中文](DATA.zh-CN.md)

## What stays on this PC

Settings and paths live in `nd_launcher.json` beside the EXE. API grants, key hashes, pending decisions, operation receipts and audit data are stored under `%LOCALAPPDATA%\NeuralDreamer\Launcher` for the configuration path. Keep these files out of repositories and shared builds. Moving the launcher can select a different store.

MCP profiles protect keys using Windows DPAPI. Processes under the same Windows account may have access. The REST key is shown once. Keep it in a protected client store. Never include it in URLs, chat, shell arguments or reports. Wizard backups may contain other applications’ secrets.

## What can leave this PC

The API listens on loopback. A connected client may send the text, file names, diagnostics and media it receives to a remote service. Review client settings and permissions. Workflow prompts may persist in the client, JSON, ComfyUI history and embedded metadata even when API logs use hashes. Downloads, updates and source checks contact their respective services.

Revoke unwanted tasks and clients, remove obsolete client entries and disable the API when unused. Audit cleanup is separate. Keep private copies of wanted outputs before clearing caches or input and output folders. [Browser extension privacy](../PRIVACY.md).
