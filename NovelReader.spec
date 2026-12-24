# -*- mode: python ; coding: utf-8 -*-
# 推荐构建：onedir（dist\NovelReader\NovelReader.exe）。
# 不用每次启动都把 40+MB 解压到临时目录，冷启动约 1 秒（onefile 约 4 秒）。
# 单文件便携版见 NovelReader-Portable.spec。

a = Analysis(
    ['online_reader.pyw'],
    # pathex 让 PyInstaller 能找到 novelreader 包
    pathex=['.'],
    binaries=[],
    datas=[('app_icon.ico', '.'), ('splash.png', '.')],
    hiddenimports=['keyboard._winkeyboard', 'brotli', 'h2'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

splash = Splash(
    'splash.png',
    binaries=a.binaries,
    datas=a.datas,
    text_pos=None,
    minify_script=True,
    always_on_top=True,
    center='active',
)

exe = EXE(
    pyz,
    a.scripts,
    splash,
    [],
    exclude_binaries=True,
    name='NovelReader',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['app_icon.ico'],
    manifest='NovelReader.manifest',
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    splash.binaries,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='NovelReader',
)
