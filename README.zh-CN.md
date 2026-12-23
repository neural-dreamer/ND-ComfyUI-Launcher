<div align="center">

<img src="docs/logo.png" width="180" alt="ND · ComfyUI Launcher">

# ND · ComfyUI Launcher

**适用于 Windows 上任意便携版 ComfyUI 的一站式启动器**

[![Release](https://img.shields.io/github/v/release/neural-dreamer/ND-ComfyUI-Launcher?color=00c8e0)](https://github.com/neural-dreamer/ND-ComfyUI-Launcher/releases/latest)
[![License: GPL-3.0](https://img.shields.io/badge/license-GPL--3.0-ff2bd6)](LICENSE)
![Windows](https://img.shields.io/badge/Windows-10%20%7C%2011-555)

[English](README.md) · [Русский](README.ru.md) · **中文**

</div>

本启动器最初为 **Neural Dreamer** 整合包开发（[Patreon](https://www.patreon.com/neural_dreamer/posts/dreamer-build-171026216) · [Boosty](https://boosty.to/neural_dreamer/posts/8ab08a6b-3adc-4379-a8b9-93acc816d57d) — Dreamer Build Pro），同时兼容任何 ComfyUI 便携整合包。

安装完成后，无需编辑启动脚本或记住命令行参数即可启动 ComfyUI。ND Launcher 会用合适的设置启动 ComfyUI，更新 ComfyUI 和自定义节点，安装新节点和模型，从旧整合包迁移全部内容，并把控制台、显卡监控和工作流集中在一个窗口里。

适用于基于 Chromium 的浏览器的官方扩展：[从 Chrome 应用商店安装](https://chromewebstore.google.com/detail/ikiegihpjhkejmbbbdiiombnaihannca) · [使用说明](BROWSER_EXTENSION.zh-CN.md)。

## 1.4.0

启动器以源代码形式发布。请运行 `build_exe_ZH.bat` [在本机生成两个 EXE](#安装)。平时只需运行 `ND_Launcher.exe`。使用 MCP 时，客户端会自动启动 `ND_Launcher_MCP.exe`。

[安装、升级与回退](docs/SETUP.zh-CN.md) · [更新说明](docs/RELEASE.zh-CN.md) · [连接应用](docs/CONNECTIONS.zh-CN.md)

![ND Launcher 1.4.0](docs/screenshots/launch.zh-CN.png)

## 功能

- **启动** — 内置预设（标准、节省显存、最高速度、视频与大模型、仅 CPU），也可保存自己的预设。显存模式、attention（SageAttention、FlashAttention）、fp8 / fp16、预留显存、局域网访问和端口都以简单选项呈现。一键创建桌面快捷方式，可直接启动 ComfyUI，也可最小化到托盘启动。
- **控制台** — 在窗口内显示 ComfyUI 输出并高亮错误，显示生成进度，以及显卡监控（显存、占用、温度）。
- **工作流** — 整合包中的全部工作流，支持搜索，并有描述面板：用途、使用方法、所需模型，并检查哪些模型已经存在。拖入 `.json` 文件或 `.zip` 压缩包，即可连同所需的自定义节点和模型一并安装工作流。
- **更新** — 一键更新 ComfyUI（可选是否安装依赖）和全部自定义节点；无需删除即可启用或禁用节点。
- **安装节点** — 粘贴一个或多个仓库链接（GitHub、GitLab、分支，或简写 `作者/仓库`），节点会被克隆，依赖会自动安装；显示进度和速度，下载卡住时可使用“重新连接”和“跳过此步”按钮。
- **模型下载** — 粘贴 Hugging Face 或 Civitai 链接，选择文件和目标文件夹，开始前即可查看磁盘剩余空间。下载可以暂停和继续，即使重启启动器后也可以。
  - 文件通过最多 16 个并行连接直接下载到所选文件夹，无需额外工具。Hugging Face 文件会进行 SHA-256 校验。
  - 也可选择使用官方的 `hf download`（Xet）下载 Hugging Face 文件。
  - 目标根目录可读取自 `extra_model_paths.yaml`。
- **平台（实验性）** — 在“启动”页将便携整合包在 NVIDIA (CUDA) 与 AMD (ROCm) 之间切换。第二个 `python_embeded` 环境取自 ComfyUI 官方压缩包并并存保留；模型、自定义节点、工作流、input 和 output 都不受影响，切换失败会自动回滚。仅限 Windows；尚未在真实 Radeon 上测试。
- **备份** — 还原点共享未变更的文件。可比较还原点并设置保留数量。完整恢复前会创建安全备份。模型、input 和 output 请另行备份。
- **模型路径** — 无需复制即可连接其他整合包和文件夹中的模型：`extra_model_paths.yaml` 可视化编辑器（支持任意类型：checkpoints、loras、LLM、TTS、sam3 以及节点创建的文件夹），并可为只在 `ComfyUI\models` 中查找模型的节点创建文件夹链接。可查看 ComfyUI 对每种模型类型的查找位置；手动编写的部分会保留，并备份 `.bak`。
- **迁移** — 从另一个 ComfyUI 整合包迁移设置、工作流、模型、Input / Output、`extra_model_paths.yaml` 和自定义节点。缺少的节点会被自动识别。模型可复制、移动、瞬间建立硬链接，或不复制直接链接。
- **便捷** — 标题栏中的“专注模式”开关只保留在“设置”中选定的标签页（“设置”本身始终显示）；6 种主题（霓虹、雾夜、经典、樱花、霜华、Lime Noir）、3 种语言（中文、英文、俄文）、自选浏览器（含应用模式）、最小化到托盘、防止重复启动。

<p align="center">
  <img src="docs/screenshots/transfer.png" width="49%" alt="迁移">
  <img src="docs/screenshots/models.png" width="49%" alt="模型下载">
</p>

## 安装

1. 安装 [Windows 版 Python](https://www.python.org/downloads/windows/) 3.10 或更高版本（已用 3.12 x64 测试），勾选 **Add python.exe to PATH**。请使用单独安装的 Python 进行构建，勿使用 ComfyUI 内置的 Python。
2. 在[最新版本页面](https://github.com/neural-dreamer/ND-ComfyUI-Launcher/releases/latest)下载 **Source code (zip)**，将完整源码解压到可写目录。也可以克隆仓库并切换到该版本的标签。
3. 在源码目录中双击 `build_exe_ZH.bat`。构建时需要联网。脚本会将依赖安装到 `.build_venv`，并在 `dist` 中生成两个程序。
4. 将 `dist` 中的 `ND_Launcher.exe` 和 `ND_Launcher_MCP.exe` 复制到便携版根目录，与 `ComfyUI` 和 `python_embeded` 文件夹并列。运行 `ND_Launcher.exe`。

[安装、升级与回退](docs/SETUP.zh-CN.md) · [更新说明](docs/RELEASE.zh-CN.md)

### REST API · MCP 1.18.0

精简模式最多提供 20 个 MCP 工具，完整模式最多提供 69 个。实际数量取决于客户端权限。请先阅读[连接设置](docs/CONNECTIONS.zh-CN.md)和 [MCP 指南](docs/MCP.zh-CN.md)。

可搜索已安装的 ComfyUI 模板、下载 JSON 或在编辑器中打开副本。查看模型链接、Safetensors 元数据和节点定义，无需运行即可检查工作流连线。允许客户端读取或打开标签页后，启动器会自动安装或更新 `ND_Launcher_Editor`。如果 ComfyUI 正在运行，更改将在下次通过启动器启动时生效。

获得相应权限后，客户端可直接运行已保存工作流的临时副本，无需注册。若只有一个受支持的输出，可让启动器自动选择。若有多个输出，请指定所需的节点。支持的工作流可在后台运行。需要编辑器转换时，客户端可单独打开副本。

通过启动器管理的 ComfyUI 中安装的 LoRA Manager 搜索模型卡片并从 Civitai 下载。 [LoRA Manager](docs/MCP.zh-CN.md#lora-manager)

- [连接应用](docs/CONNECTIONS.zh-CN.md)
- [REST 与权限](docs/LOCAL_API.zh-CN.md)
- [MCP 与文件传输](docs/MCP.zh-CN.md)
- [进程和模型诊断](docs/OPERATIONS.zh-CN.md)
- [包恢复与备份](docs/SERVICE.zh-CN.md)
- [工作流与生成](docs/GENERATION.zh-CN.md)
- [会话示例](docs/GRAPH_PILOT.zh-CN.md)
- [隐私](docs/DATA.zh-CN.md)

## 须知

- **启动参数。** `--enable-manager` 和 `--max-upload-size 999` 默认开启，`--enable-manager-legacy-ui`（经典 Manager 窗口）默认关闭，均可在“启动”选项卡中更改。`--enable-manager` 需要较新的 ComfyUI 以及 pip 版 ComfyUI-Manager：如果缺少，选项旁会出现“安装”按钮；旧版整合包请关闭该选项。
- **设置**保存在启动器旁的 `nd_launcher.json` 中。
- 启用本地 API 之前请核对客户端权限。
- 检查更新、下载和获取仓库信息会访问网络。
- **示例图片。** 每次更新 ComfyUI 后，启动器会把 `ComfyUI/input/example.png` 替换为 Neural Dreamer 徽标。可在“设置”中选择自己的图片或关闭此功能。
- **工作流描述**存放在 `utils/*.ndesc`（纯 JSON）。即使没有描述，也可选择工作流查看图中的信息并管理 API 访问权限。可使用 [ndesc-writer 技能](skills/ndesc-writer/SKILL.md)让 AI 模型（Claude、ChatGPT 等）生成描述。另见[格式说明](docs/NDESC_FORMAT.md)（俄文）和[示例](utils/workflows.ndesc.example)。

## 开发者

- 请使用同一版本标签的源码，通过 `build_exe_ZH.bat` 构建两个程序。
- **分支自定义品牌：** 运行 `ND_Links_Editor.bat` 修改启动器中显示的链接，并可用自己的徽标替换 `brand\example.png`。然后使用 `build_exe.bat` 构建。

## 许可证

[GPL-3.0-or-later](LICENSE) © 2026 Neural Dreamer。你可以使用、研究、分享和修改本启动器；修改后的版本必须以相同许可证保持开源。

ND Launcher 是独立项目，与 ComfyUI 或 Comfy Org 无关。

## 链接

[YouTube](https://www.youtube.com/@neural_dreamer) · [VK Video](https://vkvideo.ru/@neural_dreamer) · [Boosty](https://boosty.to/neural_dreamer) · [Patreon](https://www.patreon.com/cw/neural_dreamer) · [Civitai](https://civitai.red/user/Neural_Dreamer) · [Hugging Face](https://huggingface.co/NeuralDreamer)
