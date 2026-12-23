# Install, upgrade or roll back

[ND Launcher 1.4.0](../README.md) · [English](SETUP.md) · [Русский](SETUP.ru.md) · [中文](SETUP.zh-CN.md)

## Installation on Windows

Build on Windows 10 or 11 x64. GitHub generates the source download from the release tag. No prebuilt binaries are attached to the release.

1. Install [Python for Windows](https://www.python.org/downloads/windows/) (3.10 or later, tested with 3.12 x64). Enable **Add python.exe to PATH**. Use a regular Python installation for the build, separate from ComfyUI’s embedded Python.
2. Open the [latest release](https://github.com/neural-dreamer/ND-ComfyUI-Launcher/releases/latest), download **Source code (zip)** and extract the entire source tree to a writable folder. You can also clone the repository and check out the release tag.
3. In the source folder, double-click **build_exe_EN.bat**. An internet connection is required. The script installs dependencies in `.build_venv` and builds both programs in `dist`.
4. Copy `ND_Launcher.exe` and `ND_Launcher_MCP.exe` from `dist` to the root of your portable build, next to `ComfyUI` and `python_embeded`. Run `ND_Launcher.exe`.

- **Desktop and REST** use `ND_Launcher.exe`. The API starts disabled. Local desktop features work without an AI client. The browser extension is optional.
- **MCP** also needs `ND_Launcher_MCP.exe` in the same directory. The client starts this adapter over standard input and output. Opening it manually is unnecessary. [Connect an application](CONNECTIONS.md).

## Build scripts

Both programs come from one build. Choose **one** script by language. Keep the complete source tree for future builds. If the launcher cannot find ComfyUI, select the folder containing both directories in Settings.

English · `build_exe_EN.bat`　 Русский · `build_exe.bat`　 中文 · `build_exe_ZH.bat`

## Upgrade from 1.3.3

1. Stop ComfyUI, close connected clients and exit the launcher from the tray. Keep the old EXE, `nd_launcher.json` and custom branding together in a private backup. Make a restore point before changing packages. Save models, input and output separately.
2. Build both programs from the new version’s sources using the BAT script above. Replace the executables in the original directory, keeping your settings. Changing the directory selects a separate API store. Verify 1.4.0, the build root, profiles, model paths and backup location. Test a start and stop before enabling integrations.
3. If the path and profile are unchanged, keep the existing client entry. After replacing both EXEs, restart the MCP process or its host. If the launcher executable changed, check the permission to start it in the tray again. This permission is tied to the executable hash.

## Return to the previous version

Disable the API and remove client entries created by the wizard if no longer needed. Stop ComfyUI and exit the launcher. Restore the original EXE and matching settings from the private copy, move the new adapter out of that directory and recheck the build path. Rolling back the launcher leaves changes to Python, nodes and models in place. Use [restore points or package trash](SERVICE.md) for those supported areas. Never replace the client database with a shared copy.
