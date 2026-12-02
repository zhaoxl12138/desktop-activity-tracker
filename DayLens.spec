# -*- mode: python ; coding: utf-8 -*-

import json
import os
from pathlib import Path


a = Analysis(
    ['src\\daylens\\main.py'],
    pathex=[],
    binaries=[],
    datas=[
        ('config/config.example.yaml', 'config'),
        ('docs/iphone-screen-time-deployment.md', 'docs'),
        ('assets/icon.ico', 'assets'),
    ],
    hiddenimports=['yaml', 'PySide6', 'psutil', 'pycaw', 'comtypes', 'win32timezone'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
if origin_file := os.environ.get("DAYLENS_BUILD_ORIGINS"):
    origins = {source for entries in (a.pure, a.binaries, a.datas, a.scripts)
               for _, source, _ in entries if source}
    Path(origin_file).write_text(json.dumps(sorted(origins)), encoding="utf-8")

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='DayLens',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['assets\\icon.ico'],
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='DayLens',
)
