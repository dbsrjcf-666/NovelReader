# -*- mode: python ; coding: utf-8 -*-
# 单文件便携版：dist\NovelReader-Portable.exe。
# 每次启动都要把内容解压到临时目录（带启动闪屏遮住等待），启动比 onedir 慢。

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
    splash.binaries,
    a.binaries,
    a.datas,
    [],
    name='NovelReader-Portable',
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
