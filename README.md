<div align="center">

<img src="docs/logo.png" width="180" alt="ND · ComfyUI Launcher">

# ND · ComfyUI Launcher

**A one-window launcher for any portable ComfyUI build on Windows**

[![Release](https://img.shields.io/github/v/release/neural-dreamer/ND-ComfyUI-Launcher?color=00c8e0)](https://github.com/neural-dreamer/ND-ComfyUI-Launcher/releases/latest)
[![License: GPL-3.0](https://img.shields.io/badge/license-GPL--3.0-ff2bd6)](LICENSE)
![Windows](https://img.shields.io/badge/Windows-10%20%7C%2011-555)

**English** · [Русский](README.ru.md) · [中文](README.zh-CN.md)

</div>

ND Launcher was originally developed for **Neural Dreamer** builds ([Patreon](https://www.patreon.com/neural_dreamer/posts/dreamer-build-171026216) · [Boosty](https://boosty.to/neural_dreamer/posts/8ab08a6b-3adc-4379-a8b9-93acc816d57d) — Dreamer Build Pro), but it is compatible with any portable ComfyUI build.

Once installed, you can start ComfyUI without editing launch scripts or remembering command-line options. ND Launcher starts ComfyUI with the right settings, updates it and your custom nodes, installs new nodes and models, moves everything over from an old build, and keeps the console, GPU stats and your workflows in one place.

Official browser extension for Chromium-based browsers: [install from the Chrome Web Store](https://chromewebstore.google.com/detail/ikiegihpjhkejmbbbdiiombnaihannca) · [usage](BROWSER_EXTENSION.md).

## 1.4.0

ND Launcher is distributed as source code. [Build both EXEs on your PC](#installation) with `build_exe_EN.bat`. Start `ND_Launcher.exe` for desktop use. If you use MCP, your client starts `ND_Launcher_MCP.exe` automatically.

[Install, upgrade or roll back](docs/SETUP.md) · [Release notes](docs/RELEASE.md) · [Connect an application](docs/CONNECTIONS.md)

![ND Launcher 1.4.0](docs/screenshots/launch.png)

## Features

- **Launch** — ready-made presets (Standard, Save VRAM, Maximum speed, Video & large models, CPU only) plus your own. VRAM mode, attention (SageAttention, FlashAttention), fp8 / fp16, reserved VRAM, LAN access and port as simple controls. One-click desktop shortcut that starts ComfyUI right away, optionally minimized to the tray.
- **Console** — ComfyUI output inside the window with errors highlighted, generation progress, and a GPU monitor (VRAM, load, temperature).
- **Workflows** — every workflow in the build, searchable, with a description panel: what it does, how to use it, and which models it needs, checked against the models you actually have. Drag in `.json` files or a `.zip` archive to install a workflow together with its custom nodes and models.
- **Updates** — update ComfyUI (with or without dependencies) and all custom nodes in one click; enable or disable nodes without deleting them.
- **Install nodes** — paste one or more repository links (GitHub, GitLab, a branch, or the short `author/repo` form); the node is cloned and its dependencies installed, with live progress, speed and **Reconnect** / **Skip step** buttons when a download hangs.
- **Model downloads** — paste a Hugging Face or Civitai link, pick files and destination folders, and see free disk space before you start. Downloads can be paused and resumed, even after restarting the launcher.
  - Files download straight into the chosen folder over up to 16 parallel connections, with no extra tools needed. Hugging Face files are verified with SHA-256.
  - Optionally, Hugging Face can use the official `hf download` with Xet instead.
  - Destination roots can come from your `extra_model_paths.yaml`.
- **Platform (experimental)** — switch the portable build between NVIDIA (CUDA) and AMD (ROCm) from the Launch tab. The second `python_embeded` environment is taken from the official ComfyUI archive and kept side by side; models, custom nodes, workflows, input and output are not touched, and a failed switch rolls back. Windows only; not yet tested on a real Radeon.
- **Backups** — restore points share unchanged files. Compare points and set a retention limit. A full restore creates a safety copy. Back up models, input and output separately.
- **Model paths** — connect models from other builds and folders without copying: a visual editor for `extra_model_paths.yaml` (any model type — checkpoints, loras, LLM, TTS, sam3 or folders created by nodes), plus folder links for nodes that only look in `ComfyUI\models`. Shows where ComfyUI will look for each model type and keeps hand-written sections and a `.bak` copy.
- **Transfer** — move settings, workflows, models, Input / Output, `extra_model_paths.yaml` and custom nodes from another ComfyUI build. Missing nodes are detected automatically. Models can be copied, moved, hard-linked instantly, or linked without copying.
- **Comfort** — a Focus mode switch in the header that leaves only the tabs you choose in Settings (Settings itself always stays); 6 themes (Neon, Foggy Night, Classic, Sakura, Frost, Lime Noir), 3 languages (English, Russian, Chinese), your browser of choice (or app mode), minimize to tray, single instance.

<p align="center">
  <img src="docs/screenshots/transfer.png" width="49%" alt="Transfer">
  <img src="docs/screenshots/models.png" width="49%" alt="Model downloads">
</p>

## Installation

1. Install [Python for Windows](https://www.python.org/downloads/windows/) (3.10 or later, tested with 3.12 x64). Enable **Add python.exe to PATH**. Use a regular Python installation for the build, separate from ComfyUI’s embedded Python.
2. Open the [latest release](https://github.com/neural-dreamer/ND-ComfyUI-Launcher/releases/latest), download **Source code (zip)** and extract the entire source tree to a writable folder. You can also clone the repository and check out the release tag.
3. In the source folder, double-click `build_exe_EN.bat`. An internet connection is required. The script installs dependencies in `.build_venv` and builds both programs in `dist`.
4. Copy `ND_Launcher.exe` and `ND_Launcher_MCP.exe` from `dist` to the root of your portable build, next to `ComfyUI` and `python_embeded`. Run `ND_Launcher.exe`.

[Install, upgrade or roll back](docs/SETUP.md) · [Release notes](docs/RELEASE.md)

### REST API · MCP 1.18.0

The compact MCP catalog exposes up to 20 tools. The full catalog exposes up to 69. Actual access depends on the client’s permissions. Start with [connection setup](docs/CONNECTIONS.md) and [the MCP guide](docs/MCP.md).

Find installed ComfyUI templates, download their JSON or open a copy in the editor. Inspect model references, Safetensors metadata and live node schemas. Check graph wiring without starting generation. The launcher installs or updates `ND_Launcher_Editor` automatically for clients allowed to read or open tabs. If ComfyUI is running, the change takes effect on the next launch from the launcher.

For a one-off run, a client with permission can use a saved workflow without registering it. The launcher selects a single supported output automatically when requested. With multiple outputs, choose the one you need. Supported graphs run in the background. For graphs that require the editor, the client can open a separate copy.

Search LoRA Manager cards and request Civitai downloads through the manager installed in managed ComfyUI. [LoRA Manager](docs/MCP.md#lora-manager)

- [Connect an application](docs/CONNECTIONS.md)
- [REST and permissions](docs/LOCAL_API.md)
- [MCP and file transfer](docs/MCP.md)
- [Process and model diagnostics](docs/OPERATIONS.md)
- [Package recovery and backups](docs/SERVICE.md)
- [Workflows and generation](docs/GENERATION.md)
- [Example session](docs/GRAPH_PILOT.md)
- [Privacy](docs/DATA.md)

## Good to know

- **Launch flags.** `--enable-manager` and `--max-upload-size 999` are on by default, `--enable-manager-legacy-ui` (the classic Manager window) is off; all can be changed on the Launch tab. `--enable-manager` needs a recent ComfyUI with the pip version of ComfyUI-Manager: if it is missing, an **Install** button appears next to the option; for older builds turn the option off.
- **Settings** are stored in `nd_launcher.json` next to the launcher.
- Review client permissions before enabling the local API.
- Online features include update checks, downloads and fetching repository information.
- **Example image.** After every ComfyUI update, the launcher replaces `ComfyUI/input/example.png` with the Neural Dreamer logo. In Settings you can choose your own image or turn this off.
- **Workflow descriptions** live in `utils/*.ndesc` (plain JSON). Without a description, select a workflow to see details from the graph and manage API access. To generate them with an AI model (Claude, ChatGPT and others), use the [ndesc-writer skill](skills/ndesc-writer/SKILL.md). See also the [format spec](docs/NDESC_FORMAT.md) (in Russian) and the [example](utils/workflows.ndesc.example).

## For developers

- Build both programs locally with `build_exe_EN.bat` from the same release tag.
- **Fork branding.** Run `ND_Links_Editor.bat` to change the links shown in the launcher, and replace `brand\example.png` with your own logo. Then build with `build_exe.bat`.

## License

[GPL-3.0-or-later](LICENSE) © 2026 Neural Dreamer. You may use, study, share and modify the launcher; modified versions must stay open under the same license.

ND Launcher is an independent project and is not affiliated with ComfyUI or Comfy Org.

## Links

[YouTube](https://www.youtube.com/@neural_dreamer) · [VK Video](https://vkvideo.ru/@neural_dreamer) · [Boosty](https://boosty.to/neural_dreamer) · [Patreon](https://www.patreon.com/cw/neural_dreamer) · [Civitai](https://civitai.red/user/Neural_Dreamer) · [Hugging Face](https://huggingface.co/NeuralDreamer)
