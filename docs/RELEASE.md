# ND ComfyUI Launcher 1.4.0

[ND Launcher 1.4.0](../README.md) · [English](RELEASE.md) · [Русский](RELEASE.ru.md) · [中文](RELEASE.zh-CN.md)

**Installation** — This release contains source code only. Run **build_exe_EN.bat** in the source folder to build both EXEs. [Build and update instructions](SETUP.md).

The compact MCP catalog exposes up to 20 tools. The full catalog exposes up to 69. Actual access depends on the client’s permissions. Start with [connection setup](CONNECTIONS.md) and [the MCP guide](MCP.md).

Find installed ComfyUI templates, download their JSON or open a copy in the editor. Inspect model references, Safetensors metadata and live node schemas. Check graph wiring without starting generation. The launcher installs or updates `ND_Launcher_Editor` automatically for clients allowed to read or open tabs. If ComfyUI is running, the change takes effect on the next launch from the launcher.

For recurring tasks, register a workflow and select the parameters the client can change. For a one-off run, a client with separate permission can check a temporary copy, select an output and run it without registration. Inspect the contract before submitting. Reuse the same intent ID on retries. Running custom code needs a separate permission.

To edit without generating, use `workflow_edit`. Save a new JSON by default or open a separate tab with the editor module. Overwriting an existing file requires explicit permission. See [editing](edit_workflow.mjs) and [temporary runs](run_copy.mjs).

Review ComfyUI updates before applying them. Check model sources in the workflow installer. Transfer large files in chunks, verify SHA-256 and retrieve OpenEXR originals. A video contact sheet helps review long clips without transferring the entire original.

Manage a portable ComfyUI build from Windows or grant a client just the operations it needs. The desktop launcher works with the API disabled.

## Changes since 1.3.3

- For a one-off run, a client with permission can use a saved workflow without registering it. The launcher selects a single supported output automatically when requested. With multiple outputs, choose the one you need. Supported graphs run in the background. For graphs that require the editor, the client can open a separate copy.
- Retrieve verified MP4 files and run video upscaling in workflows that support it.
- Search LoRA Manager cards and request Civitai downloads through the manager installed in managed ComfyUI. [LoRA Manager](MCP.md#lora-manager)
- Fixed subfolder paths for model loaders and result verification for graphs with whole-number float inputs.

- Graph classes start collapsed in the installer and workflow details. The custom node list starts expanded. Folding it preserves your choices.
- Local REST API and MCP adapter 1.18.0 with up to 69 tools, permission presets, a setup wizard, approval notifications and an audit log. Inspect the build, control managed ComfyUI and review models, duplicates and workflow dependencies.
- Register workflows, limit runs, review previews and retrieve PNG, MP4 and FLAC. Large results support resumable reads and SHA-256 checks. Start ComfyUI locally from the launcher. API generation requires ComfyUI 0.48.0 or later. Development and local builds are supported when their API is compatible. Tested with ComfyUI 0.48.0 and 0.49.3.
- Manage entire custom node packages, inspect dependencies and recover packages from trash. Restore points protect shared backup objects and create a safety copy before rollback.
- Added Sakura, Frost and Lime Noir, adjustable tables and dividers, and compact disk indicators. Fixed duplicate browser launches, accidental wheel changes and unintended approval with Enter.

[Installation and rollback](SETUP.md) · [Connect a client](CONNECTIONS.md) · [Local data](DATA.md)
