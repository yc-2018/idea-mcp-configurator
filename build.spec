# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：IDEA MCP 配置中心。

把前端页面与图标平铺进根目录（前端用相对路径引用），并把 pywebview
依赖的 WebView2 原生 DLL 一起收集——这是单文件打包最容易漏的部分。
"""
import os
import sys
from pathlib import Path

ROOT = Path(os.environ.get("IDEA_MCP_ROOT", os.getcwd())).resolve()

datas = []
for name in ("configurator.html", "configurator.css", "configurator.js"):
    datas.append((str(ROOT / name), "."))
datas.append((str(ROOT / "icons"), "icons"))

# pywebview 的 WebView2 interop 与运行时加载器不会被子模块分析发现
def _webview_lib_datas():
    try:
        import webview
    except Exception:
        return []
    lib = Path(webview.__file__).parent / "lib"
    if not lib.is_dir():
        return []
    collected = [(str(lib), "webview/lib")]
    return collected


datas.extend(_webview_lib_datas())

hiddenimports = [
    "clr_loader",
    "pythonnet",
    "webview.platforms.winforms",
    "webview.platforms.edgechromium",
]

a = Analysis(
    [str(ROOT / "configurator.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "numpy", "pandas", "PIL.ImageQt"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="IDEA-MCP-Configurator",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    icon=str(ROOT / "assets" / "app.ico") if (ROOT / "assets" / "app.ico").is_file() else None,
)
