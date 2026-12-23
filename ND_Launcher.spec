# -*- mode: python ; coding: utf-8 -*-


a = Analysis(
    ['nd_launcher.py'],
    pathex=[],
    binaries=[],
    datas=[('editor_bridge', 'editor_bridge'), ('examples/automation', 'examples/automation'), ('brand', 'brand'), ('chrome_extension', 'chrome_extension')],
    hiddenimports=['nd_i18n'],
    hookspath=['tools/hooks'],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='ND_Launcher',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    version='version_info.txt',
    icon=['nd_icon.ico'],
)
