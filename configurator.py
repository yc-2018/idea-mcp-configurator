# -*- coding: utf-8 -*-
"""IDEA MCP 配置中心 —— pywebview 桌面壳。

前端只通过 window.pywebview.api.* 调后端，全部业务在 core.py。
"""
from __future__ import annotations

import os
import subprocess
import sys
import webbrowser
from pathlib import Path

import core

APP_TITLE = "IDEA MCP 配置中心"
IDEA_SETTINGS_MARK = "设置 → 工具 → MCP 服务器"


def _base_dir() -> Path:
    """兼容源码运行与 PyInstaller 打包。"""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent


def resource_path(name) -> Path:
    direct = _base_dir() / name
    if direct.exists():
        return direct
    return Path(__file__).resolve().parent / name


def _creationflags():
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


class ConfiguratorApi:
    # ------------------------------------------------------------ 状态查询

    def scan(self, manual_port=None):
        try:
            return core.scan(manual_port)
        except Exception as exc:  # noqa: BLE001 - 前端需要看到原因
            return {"ok": False, "msg": "扫描失败: %s" % exc}

    def get_version(self):
        return {"version": core.APP_VERSION, "title": APP_TITLE}

    def get_paths(self):
        return {
            "home": str(Path.home()),
            "dsh": str(core._dsh_home()),
            "appdata": str(core._appdata()),
        }

    # ------------------------------------------------------------ 开关操作

    def set_agent(self, agent_id, enabled, url=None):
        try:
            return core.set_agent(agent_id, bool(enabled), url or "")
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "msg": "操作失败: %s" % exc}

    def open_config_file(self, agent_id=None, path=None):
        target = Path(path) if path else None
        if target is None:
            spec = next((s for s in core.agent_specs() if s["id"] == agent_id), None)
            if spec is None:
                return {"ok": False, "msg": "找不到该 agent 的配置文件"}
            for candidate, _ in core._resolve_paths(spec):
                if candidate.exists():
                    target = candidate
                    break
            if target is None:
                target = core._resolve_paths(spec)[0][0]
        if not target.exists():
            return {"ok": False, "msg": "文件还不存在：%s" % target}
        try:
            os.startfile(str(target))  # noqa: S606 - Windows 打开配置文件的常规做法
        except OSError:
            subprocess.Popen(["notepad.exe", str(target)], creationflags=_creationflags())
        return {"ok": True, "msg": "已打开 %s" % target.name}

    # ------------------------------------------------------- IDEA 相关动作

    def open_idea(self):
        """尝试把已经运行的 IDEA 窗口切到前台。"""
        code, out = core._run([
            "powershell", "-NoProfile", "-Command",
            "$p = Get-Process idea64 -ErrorAction SilentlyContinue | "
            "Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1; "
            "if ($p) { "
            "  Add-Type -Namespace W -Name U -MemberDefinition "
            "'[DllImport(\"user32.dll\")] public static extern bool SetForegroundWindow(IntPtr h);'; "
            "  [W.U]::SetForegroundWindow($p.MainWindowHandle) | Out-Null; 'ok' "
            "} else { 'none' }",
        ], timeout=15)
        if "ok" in out:
            return {"ok": True, "msg": "已切换到 IDEA 窗口"}
        return {"ok": False, "msg": "没找到 IDEA 主窗口，请手动从任务栏打开"}

    def open_idea_settings(self):
        """尽力直接打开 IDEA 的 MCP 设置页；失败就退回说明书。"""
        target = "http://127.0.0.1:%s" % "64342"
        # IDEA 没有稳定的命令行入口能直接跳到设置页，这里只提供引导
        return {
            "ok": True,
            "msg": "在 IDEA 里按 Ctrl+Alt+S 打开设置，左侧找到 工具 → MCP 服务器",
            "url": target,
        }

    def open_faq(self):
        try:
            webbrowser.open("https://www.jetbrains.com/help/idea/mcp-server.html")
        except Exception:
            return {"ok": False, "msg": "打不开浏览器"}
        return {"ok": True, "msg": "已在浏览器打开 IDEA MCP 文档"}

    def copy_url(self, text):
        try:
            subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "Set-Clipboard -Value '%s'" % (text or "").replace("'", "''")],
                creationflags=_creationflags(), timeout=15, check=False)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "msg": "复制失败: %s" % exc}
        return {"ok": True, "msg": "已复制：%s" % text}

    def alert(self, message):
        print(message)
        return {"ok": True}

    def confirm(self, message):
        return {"ok": True}


def main():
    try:
        import webview
    except Exception:
        sys.stderr.write(
            "未安装 pywebview，无法打开图形界面。\n"
            "请执行：pip install pywebview\n"
            "或直接运行 python core.py 查看检测结果。\n")
        return
    api = ConfiguratorApi()
    page = resource_path("configurator.html")
    webview.create_window(
        APP_TITLE, str(page), js_api=api, width=1080, height=860,
        min_size=(880, 640), text_select=True, frameless=False,
        easy_drag=False, on_top=False, resizable=True, focus=True)
    webview.start(debug=bool(os.environ.get("IDEA_MCP_CFG_DEBUG")))


if __name__ == "__main__":
    main()
