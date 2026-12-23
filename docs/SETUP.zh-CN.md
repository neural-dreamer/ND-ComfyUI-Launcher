# 安装、升级与回退

[ND Launcher 1.4.0](../README.zh-CN.md) · [English](SETUP.md) · [Русский](SETUP.ru.md) · [中文](SETUP.zh-CN.md)

## 在 Windows 上安装

适用于 64 位 Windows 10 或 11。GitHub 根据版本标签自动生成源码下载文件。发布页不提供编译好的 EXE。

1. 安装 [Windows 版 Python](https://www.python.org/downloads/windows/) 3.10 或更高版本（已用 3.12 x64 测试），勾选 **Add python.exe to PATH**。请使用单独安装的 Python 进行构建，勿使用 ComfyUI 内置的 Python。
2. 在[最新版本页面](https://github.com/neural-dreamer/ND-ComfyUI-Launcher/releases/latest)下载 **Source code (zip)**，将完整源码解压到可写目录。也可以克隆仓库并切换到该版本的标签。
3. 在源码目录中双击 **build_exe_ZH.bat**。构建时需要联网。脚本会将依赖安装到 `.build_venv`，并在 `dist` 中生成两个程序。
4. 将 `dist` 中的 `ND_Launcher.exe` 和 `ND_Launcher_MCP.exe` 复制到便携版根目录，与 `ComfyUI` 和 `python_embeded` 文件夹并列。运行 `ND_Launcher.exe`。

- **桌面界面和 REST** 使用 `ND_Launcher.exe`。API 默认关闭。手动操作无需 AI 客户端。浏览器扩展可按需安装。
- **MCP** 还需要同一目录中的 `ND_Launcher_MCP.exe`。客户端会自行启动适配器，通过标准输入和输出通信。无需手动打开它。[连接应用](CONNECTIONS.zh-CN.md)。

## 选择构建脚本

一次构建即可生成两个程序。根据提示语言选择下列**一个**脚本即可。保留完整源码以便再次构建。如果启动器未找到 ComfyUI，请在设置中选择包含这两个文件夹的根目录。

English · `build_exe_EN.bat`　 Русский · `build_exe.bat`　 中文 · `build_exe_ZH.bat`

## 从 1.3.3 升级

1. 停止 ComfyUI，关闭客户端并从托盘退出启动器。将原 EXE、`nd_launcher.json` 和自定义外观一起备份到私人目录。修改包之前创建还原点，另行备份模型、input 和 output。
2. 按上述步骤运行 BAT 脚本，从新版源码构建两个 EXE。在原目录中替换程序并保留设置。切换目录会使用独立的 API 存储。确认版本为 1.4.0，检查根目录、启动配置、模型路径和备份位置。启用集成前先测试启动和停止。
3. 如果路径和配置未变，请保留现有客户端条目。替换两个 EXE 后，重启 MCP 进程或启动它的应用程序。若启动器 EXE 已更改，请重新检查托盘启动权限。该权限与文件哈希值绑定。

## 回退到旧版本

关闭 API，按需通过向导移除应用配置。停止 ComfyUI 并退出启动器。从私人备份恢复原 EXE 和配套设置，将新适配器移出目录并核对路径。回退启动器后，Python、节点和模型的更改仍会保留。可在支持的范围内使用[还原点或包回收站](SERVICE.zh-CN.md)。不要用他人的数据库替换本机客户端数据库。
