# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate Windows metadata for the launcher and its separately versioned adapter."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def version_of(module, field):
    tree = ast.parse((ROOT / module).read_text(encoding="utf-8-sig"))
    return next(ast.literal_eval(stmt.value) for stmt in tree.body
                if isinstance(stmt, ast.Assign) and any(
                    isinstance(t, ast.Name) and t.id == field for t in stmt.targets))


def metadata(version, name, label):
    parts = [int(x) for x in version.split(".")]
    if len(parts) != 3 or any(not 0 <= x <= 65535 for x in parts):
        raise ValueError(version)
    vt = (*parts, 0)
    return f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={vt}, prodvers={vt}, mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([
      StringTable('040904B0', [
        StringStruct('CompanyName', 'Neural Dreamer'),
        StringStruct('FileDescription', '{label}'),
        StringStruct('FileVersion', '{version}'),
        StringStruct('InternalName', '{name}'),
        StringStruct('LegalCopyright', 'Copyright (C) 2026 Neural Dreamer. GPL-3.0-or-later'),
        StringStruct('OriginalFilename', '{name}.exe'),
        StringStruct('ProductName', '{label}'),
        StringStruct('ProductVersion', '{version}'),
        StringStruct('Comments', 'https://github.com/neural-dreamer/ND-ComfyUI-Launcher')])
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""

if __name__ == "__main__":
    for filename, module, field, name, label in (
        ("version_info.txt", "nd_launcher.py", "VERSION", "ND_Launcher", "ND ComfyUI Launcher"),
        ("mcp_version_info.txt", "nd_catalog_contract.py", "MCP_VERSION",
         "ND_Launcher_MCP", "ND ComfyUI Launcher MCP"),
    ):
        version = version_of(module, field)
        (ROOT / filename).write_text(metadata(version, name, label), encoding="utf-8")
        print(f"[ND] {filename}: {version}")
