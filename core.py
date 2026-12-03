# -*- coding: utf-8 -*-
"""IDEA MCP 配置中心 —— 核心逻辑（不依赖 GUI）。

职责：
1. 探测 IntelliJ IDEA 的 MCP 服务是否已开启：进程 / 端口 / MCP 协议握手；
2. 读写各 AI agent 的 MCP 配置，把 IDEA 作为一项可开关的 MCP 服务接进去。

设计约定：
- 不做任何联网；只与本机 127.0.0.1 的 IDEA 端口通信（且绕过系统代理）。
- 每次改写别人的配置文件前，先写一份 .bak 备份。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

APP_VERSION = "1.0.0"
MCP_KEY = "idea"
DSH_ITEM_ID = "mcp-idea"

# 绕过系统代理：本机回环地址不该走代理。并发探测时按线程各持一个（见 _opener）。


# ------------------------------------------------------------------ 路径


def _home() -> Path:
    return Path.home()


def _appdata() -> Path:
    return Path(os.environ.get("APPDATA") or (_home() / "AppData" / "Roaming"))


def _localappdata() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or (_home() / "AppData" / "Local"))


def _dsh_home() -> Path:
    return Path(os.environ.get("DSH_HOME") or (_home() / ".dsh")).expanduser()


# ------------------------------------------------------------ JetBrains 探测

# 可能内置 MCP Server 插件的 JetBrains IDE 进程名
_JB_EXES = {
    "idea64.exe", "idea.exe",
    "pycharm64.exe", "pycharm.exe",
    "webstorm64.exe", "webstorm.exe",
    "goland64.exe", "goland.exe",
    "clion64.exe", "clion.exe",
    "rider64.exe",
    "phpstorm64.exe",
    "rubymine64.exe",
    "datagrip64.exe",
    "aqua64.exe",
    "rustrover64.exe",
    "studio64.exe",
    "fleet.exe",
}

# IDEA 日志里 MCP 端口启动的那一行
_LOG_PORT_RE = re.compile(r"Responding at http://127\.0\.0\.1:(\d+)")


def _run(cmd, timeout=10):
    try:
        p = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout,
            encoding="utf-8", errors="replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return p.returncode, (p.stdout or "")
    except Exception:
        return 1, ""


def jetbrains_products():
    """列出本机 JetBrains 产品目录（按日志目录 / options 目录存在判断）。"""
    keys = set()
    for base in (_localappdata() / "JetBrains", _appdata() / "JetBrains"):
        if base.is_dir():
            try:
                keys.update(p.name for p in base.iterdir() if p.is_dir())
            except OSError:
                pass
    products = []
    for key in sorted(keys):
        log_dir = _localappdata() / "JetBrains" / key / "log"
        opt_dir = _appdata() / "JetBrains" / key / "options"
        if log_dir.is_dir() or opt_dir.is_dir():
            products.append({"key": key, "log_dir": log_dir, "options_dir": opt_dir})
    return products


def mcp_option_state(options_dir: Path):
    """读 mcpServer.xml 里的 enableMcpServer。返回 True / False / None(未知)。"""
    xml = options_dir / "mcpServer.xml"
    if not xml.is_file():
        return None
    try:
        text = xml.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return None
    m = re.search(r'name="enableMcpServer"\s+value="(true|false)"', text, re.I)
    if not m:
        return None
    return m.group(1).lower() == "true"


def brave_mode_state(options_dir: Path):
    xml = options_dir / "mcpServer.xml"
    if not xml.is_file():
        return None
    try:
        text = xml.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return None
    m = re.search(r'name="enableBraveMode"\s+value="(true|false)"', text, re.I)
    return None if not m else m.group(1).lower() == "true"


def running_jb_processes():
    """返回 {pid: 进程名}，只包含 JetBrains IDE。

    tasklist 在这类机器上要花 2 秒以上，改用 PowerShell 的 Get-Process
    （只取名字和 Id，速度快一个数量级）。
    """
    script = (
        "Get-Process -ErrorAction SilentlyContinue | "
        "Where-Object { $_.ProcessName -match '%s' } | "
        "ForEach-Object { \"$($_.Id)|$($_.ProcessName)\" }"
    ) % "|".join(name[:-4] for name in sorted(_JB_EXES) if name.endswith(".exe"))
    code, out = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout=20)
    found = {}
    if code != 0:
        return found
    for line in out.splitlines():
        line = line.strip()
        if "|" not in line:
            continue
        raw_pid, _, raw_name = line.partition("|")
        try:
            pid = int(raw_pid.strip())
        except ValueError:
            continue
        name = raw_name.strip().lower()
        if not name.endswith(".exe"):
            name += ".exe"
        if name in _JB_EXES:
            found[pid] = name
    return found


def _listening_ports_netstat(pids):
    """netstat 兜底实现：Get-NetTCPConnection 在某些机器上会挂住。"""
    code, out = _run(["netstat", "-ano", "-p", "TCP"], timeout=20)
    result = {}
    if code != 0:
        return result
    for line in out.splitlines():
        fields = line.split()
        if len(fields) < 5 or fields[0].upper() != "TCP":
            continue
        if fields[3].upper() != "LISTENING":
            continue
        try:
            pid = int(fields[4])
            port = int(fields[1].rsplit(":", 1)[1])
        except (ValueError, IndexError):
            continue
        if pid not in pids:
            continue
        host = fields[1].rsplit(":", 1)[0].strip("[]")
        if host not in ("127.0.0.1", "0.0.0.0", "::1", "::", "localhost"):
            continue
        result.setdefault(pid, []).append(port)
    return result


def listening_ports(pids):
    """给定进程 pid 集合，返回 {pid: [本机监听端口...]}。

    用 netstat 解析：实测比 Get-NetTCPConnection 快（后者起 PowerShell 要 4 秒以上），
    也不受 -State 参数误用导致挂起的影响。
    """
    return _listening_ports_netstat(pids)


def log_ports(log_dir: Path, max_files=2, max_lines=6000):
    """从 IDEA 日志里找历史上出现过的 MCP 端口（端口可能被 IDE 固定复用）。"""
    hits = []
    if not log_dir.is_dir():
        return hits
    try:
        files = sorted(log_dir.glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return hits
    for path in files[:max_files]:
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                for index, line in enumerate(handle):
                    if index > max_lines:
                        break
                    match = _LOG_PORT_RE.search(line)
                    if match:
                        hits.append({"port": int(match.group(1)),
                                     "file": path.name,
                                     "time": line[:19]})
        except OSError:
            continue
    return hits


# --------------------------------------------------------------- MCP 握手


def _opener():
    """每个线程一个 opener：OpenerDirector 不保证线程安全，而探测是并发的。

    同时显式清空 ProxyHandler，避免系统代理把 127.0.0.1 的请求也转走。
    """
    local = getattr(_opener, "_local", None)
    if local is None:
        local = threading.local()
        _opener._local = local
    opener = getattr(local, "value", None)
    if opener is None:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        local.value = opener
    return opener


def _post_json(url, payload, session_id=None, timeout=4.0):
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST")
    request.add_header("Content-Type", "application/json")
    request.add_header("Accept", "application/json, text/event-stream")
    if session_id:
        request.add_header("Mcp-Session-Id", session_id)
    with _opener().open(request, timeout=timeout) as response:
        return response.read().decode("utf-8", "replace"), response.headers.get("Mcp-Session-Id")


def _payload_of(raw):
    """MCP 可能回 JSON，也可能回 SSE（data: {...}）。两种都认。"""
    raw = (raw or "").strip()
    if not raw:
        return None
    if raw.startswith("{"):
        try:
            return json.loads(raw)
        except ValueError:
            return None
    for line in raw.splitlines():
        line = line.strip()
        if line.startswith("data:"):
            chunk = line[5:].strip()
            if not chunk:
                continue
            try:
                return json.loads(chunk)
            except ValueError:
                continue
    return None


def _explain(exc):
    if isinstance(exc, urllib.error.HTTPError):
        return "HTTP %s" % exc.code
    if isinstance(exc, urllib.error.URLError):
        return str(getattr(exc, "reason", exc))
    if isinstance(exc, TimeoutError) or "timed out" in str(exc).lower():
        return "连接超时"
    return str(exc)


def probe_port(port, timeout=4.0):
    """对某个端口做完整 MCP 握手，确认它真是 IDEA 的 MCP 服务。"""
    info = {
        "port": port,
        "url_stream": "http://127.0.0.1:%d/stream" % port,
        "url_sse": "http://127.0.0.1:%d/sse" % port,
        "reachable": False,
        "protocol_ok": False,
        "server_name": "",
        "server_version": "",
        "tools": [],
        "tool_count": 0,
        "error": "",
    }
    if not port:
        info["error"] = "未提供端口"
        return info

    try:
        raw, session_id = _post_json(info["url_stream"], {
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "idea-mcp-configurator", "version": APP_VERSION},
            },
        }, timeout=timeout)
    except Exception as exc:  # noqa: BLE001 - 探测失败原因要原样展示
        info["error"] = _explain(exc)
        return info

    info["reachable"] = True
    payload = _payload_of(raw)
    if not isinstance(payload, dict) or "result" not in payload:
        info["error"] = "端口可访问，但返回的不是 MCP 握手结果"
        return info

    result = payload.get("result") or {}
    server = result.get("serverInfo") or {}
    info["server_name"] = server.get("name") or ""
    info["server_version"] = str(server.get("version") or "")
    info["protocol_ok"] = True

    try:
        _post_json(info["url_stream"], {"jsonrpc": "2.0", "method": "notifications/initialized"},
                   session_id=session_id, timeout=timeout)
    except Exception:
        pass

    try:
        raw, _ = _post_json(info["url_stream"],
                            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                            session_id=session_id, timeout=timeout)
        payload = _payload_of(raw) or {}
        tools = ((payload.get("result") or {}).get("tools")) or []
        info["tools"] = [t.get("name") for t in tools if isinstance(t, dict) and t.get("name")]
        info["tool_count"] = len(info["tools"])
    except Exception:
        pass

    return info


HINT_ENABLE = (
    "在 IDEA 中打开 设置 → 工具 → MCP 服务器"
    "（Settings → Tools → MCP Server），勾选“启用 MCP 服务器 / Enable MCP Server”，"
    "然后回到这里点“重新检测”。"
)


def detect(manual_port=None):
    """探测 IDEA MCP 服务状态，返回结构化结果。"""
    report = {
        "status": "unknown",       # ok / idea_off / mcp_off / unreachable
        "reason": "",
        "hint": "",
        "port": None,
        "url_stream": None,
        "url_sse": None,
        "reachable": False,
        "protocol_ok": False,
        "server_name": "",
        "server_version": "",
        "tool_count": 0,
        "tools": [],
        "running": [],
        "products": [],
        "enabled_option": None,
        "brave_mode": None,
        "port_source": "",
        "candidates": [],
    }

    products = jetbrains_products()
    for product in products:
        enabled = mcp_option_state(product["options_dir"])
        brave = brave_mode_state(product["options_dir"])
        report["products"].append({
            "key": product["key"],
            "mcp_enabled": enabled,
            "brave_mode": brave,
            "log_dir": str(product["log_dir"]) if product["log_dir"].is_dir() else "",
        })
        if enabled is not None and report["enabled_option"] is None:
            report["enabled_option"] = enabled
        if brave is not None and report["brave_mode"] is None:
            report["brave_mode"] = brave

    processes = running_jb_processes()
    report["running"] = [{"pid": pid, "name": name} for pid, name in sorted(processes.items())]

    # --- 候选端口：手动指定（独占）> 环境变量 > 日志历史（最可靠）> 进程监听端口 ---
    manual_value = None
    if manual_port not in (None, ""):
        try:
            manual_value = int(str(manual_port).strip())
        except (TypeError, ValueError):
            manual_value = None

    candidates = []
    trusted = set()          # 高可信候选：手动 / 环境变量 / 日志记录
    if manual_value is not None:
        candidates.append({"port": manual_value, "source": "手动指定"})
        trusted.add(manual_value)
    else:
        env_port = os.environ.get("IJ_MCP_SERVER_PORT") or os.environ.get("MCP_SERVER_PORT")
        if env_port and str(env_port).isdigit():
            candidates.append({"port": int(env_port), "source": "环境变量 IJ_MCP_SERVER_PORT"})
            trusted.add(int(env_port))

        # 日志里记录过的端口命中率最高（IDEA 稳定复用），优先探测
        for product in products:
            for hit in log_ports(product["log_dir"])[:3]:
                candidates.append({"port": hit["port"], "source": "%s 日志 %s" % (product["key"], hit["time"])})
                trusted.add(hit["port"])

    # 去重保序
    seen = set()
    unique = []
    for item in candidates:
        if item["port"] in seen:
            continue
        seen.add(item["port"])
        unique.append(item)

    best = None
    best_rank = None
    errors = []
    rank_of = {item["port"]: index for index, item in enumerate(unique)}

    def _probe_round(items):
        """并发探测一批端口，返回 (最佳结果, 其排名, 错误列表)。

        一旦命中的是可信端口就立刻收工，不再等那些会超时的无关端口
        ——否则个别端口能把总耗时拖到十几秒。
        """
        if not items:
            return None, None, []
        found = None
        found_rank = None
        error_list = []
        workers = min(8, len(items))
        pool = ThreadPoolExecutor(max_workers=workers)
        stop_early = False
        try:
            futures = {pool.submit(probe_port, item["port"]): item for item in items}
            pending = set(futures)
            while pending and not stop_early:
                done, pending = wait(pending, return_when=FIRST_COMPLETED)
                for future in done:
                    item = futures[future]
                    try:
                        info = future.result()
                    except Exception as exc:  # noqa: BLE001 - 单个端口异常不影响整体
                        error_list.append((item["port"], "探测异常（%s）" % exc))
                        continue
                    if not info["protocol_ok"]:
                        if info["reachable"]:
                            error_list.append((item["port"], "握手失败（%s）" % info["error"]))
                        elif processes:
                            error_list.append((item["port"], "不可用（%s）" % info["error"]))
                        continue
                    rank = rank_of[item["port"]]
                    if found is None or rank < found_rank:
                        found = info
                        found_rank = rank
                        stop_early = item["port"] in trusted
        finally:
            pool.shutdown(wait=not stop_early, cancel_futures=stop_early)
        return found, found_rank, error_list

    first = [item for item in unique if item["port"] in trusted]
    first = [item for item in unique if item["port"] in trusted]

    best, best_rank, errors = _probe_round(first)
    if best is not None:
        report["port_source"] = unique[best_rank]["source"]
        report["candidates"] = unique
    else:
        # 可信端口都没命中，这时才值得花时间枚举 IDE 进程的监听端口
        if processes and manual_value is None:
            for pid, ports in listening_ports(set(processes)).items():
                for port in sorted(ports):
                    if port in seen:
                        continue
                    seen.add(port)
                    unique.append({"port": port,
                                   "source": "%s (PID %d) 监听" % (processes[pid], pid)})
                    rank_of[port] = len(unique) - 1
        report["candidates"] = unique
        rest = [item for item in unique if item["port"] not in trusted]
        found, found_rank, more = _probe_round(rest)
        errors.extend(more)
        if found is not None:
            best, best_rank = found, found_rank
            report["port_source"] = unique[found_rank]["source"]

    errors.sort(key=lambda pair: rank_of.get(pair[0], 0))

    if best:
        report.update({
            "status": "ok",
            "port": best["port"],
            "url_stream": best["url_stream"],
            "url_sse": best["url_sse"],
            "reachable": True,
            "protocol_ok": True,
            "server_name": best["server_name"],
            "server_version": best["server_version"],
            "tool_count": best["tool_count"],
            "tools": best["tools"],
        })
        return report

    # 手动指定端口只测这一个：失败就如实说明，不要用别的分支的措辞误导用户
    if manual_value is not None:
        detail = errors[0][1] if errors else "端口没有响应"
        report["status"] = "mcp_off"
        report["reason"] = "端口 %d 上没有可用的 MCP 服务，%s。" % (manual_value, detail)
        report["hint"] = (
            "确认端口号没填错：在 IDEA 设置 → 工具 → MCP 服务器 里能看到真实端口；"
            "也可以清空输入框后点“重新检测”，让程序自动查找。")
        return report

    if not processes:
        report["status"] = "idea_off"
        report["reason"] = "没有检测到正在运行的 JetBrains IDE 进程。"
        report["hint"] = "先在 IDEA 里打开你的项目，再点“重新检测”。"
        return report

    running_names = "、".join(sorted({p["name"] for p in report["running"]}))
    if report["enabled_option"] is False:
        report["status"] = "mcp_off"
        report["reason"] = "%s 正在运行，但配置里 MCP 服务器处于关闭状态。" % running_names
        report["hint"] = HINT_ENABLE
        return report

    report["status"] = "mcp_off"
    if errors:
        report["reason"] = "%s 正在运行，但没有可用的 MCP 端口：%s" % (
            running_names,
            "；".join("端口 %d %s" % (port, why) for port, why in errors[:3]))
    else:
        report["reason"] = "%s 正在运行，但没有发现 MCP 服务端口。" % running_names
    report["hint"] = HINT_ENABLE
    return report


# ------------------------------------------------------- 配置文件读写工具


def _backup(path: Path):
    """改动别人的配置前留一份备份（单份、可覆盖）。"""
    try:
        if path.is_file():
            shutil.copy2(path, path.with_name(path.name + ".bak"))
    except OSError:
        pass


def _json_read(path: Path):
    if not path.is_file():
        return {}
    text = path.read_text(encoding="utf-8-sig")
    if not text.strip():
        return {}
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("配置根节点不是对象")
    return data


def _json_write(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    _backup(path)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- agent 清单


def _dsh_patch_files():
    profiles = sorted((_dsh_home() / "profiles").glob("*/cordis.patch.yml"))
    if profiles:
        return ["dsh:" + str(p) for p in profiles]
    root = _dsh_home() / "cordis.patch.yml"
    return ["dsh:" + str(root)] if root.is_file() else []


def agent_specs():
    """每个 agent 的配置位置与写入方式。动态函数保证路径随用户目录变化。"""
    app = _appdata()
    specs = [
        {
            "id": "claude", "name": "Claude Code", "icon": "claude.svg",
            "kind": "json", "section": "mcpServers",
            "paths": lambda: [_home() / ".claude.json"],
            "present": lambda: (_home() / ".claude.json").exists() or (_home() / ".claude").is_dir(),
            "note": "~/.claude.json",
        },
        {
            "id": "cursor", "name": "Cursor", "icon": "cursor.svg",
            "kind": "json", "section": "mcpServers",
            "paths": lambda: [_home() / ".cursor" / "mcp.json"],
            "present": lambda: (_home() / ".cursor").is_dir(),
            "note": "~/.cursor/mcp.json",
        },
        {
            "id": "qoder", "name": "Qoder", "icon": "qoder.svg",
            "kind": "json", "section": "mcpServers",
            "paths": lambda: [_home() / ".qoder" / "settings.json"],
            "present": lambda: (_home() / ".qoder").is_dir(),
            "note": "~/.qoder/settings.json",
        },
        {
            "id": "qodercn", "name": "Qoder CN", "icon": "qodercn.svg",
            "kind": "json", "section": "mcpServers",
            "paths": lambda: [_home() / ".qoder-cn" / "settings.json"],
            "present": lambda: (_home() / ".qoder-cn").is_dir(),
            "note": "~/.qoder-cn/settings.json",
        },
        {
            "id": "codebuddy", "name": "WorkBuddy / CodeBuddy", "icon": "codebuddy.svg",
            "kind": "json", "section": "mcpServers",
            "paths": lambda: [_home() / ".codebuddy" / ".mcp.json"],
            "present": lambda: (_home() / ".codebuddy").is_dir(),
            "note": "~/.codebuddy/.mcp.json",
        },
        {
            "id": "pi", "name": "Pi", "icon": "pi.svg",
            "kind": "json", "section": "mcpServers",
            "paths": lambda: [_home() / ".pi" / "agent" / "mcp.json"],
            "present": lambda: (_home() / ".pi").is_dir(),
            "note": "~/.pi/agent/mcp.json",
        },
        {
            "id": "gemini", "name": "Antigravity / Gemini CLI", "icon": "gemini.svg",
            "kind": "json", "section": "mcpServers", "url_key": "serverUrl",
            "paths": lambda: [_home() / ".gemini" / "config" / "mcp_config.json"],
            "present": lambda: (_home() / ".gemini" / "config").is_dir(),
            "note": "~/.gemini/config/mcp_config.json",
        },
        {
            "id": "vscode", "name": "VS Code / Copilot", "icon": "vscode.svg",
            "kind": "json", "section": "servers",
            "paths": lambda: [app / "Code" / "User" / "mcp.json"],
            "present": lambda: (app / "Code" / "User").is_dir(),
            "note": "%APPDATA%\\Code\\User\\mcp.json",
        },
        {
            "id": "codex", "name": "Codex", "icon": "codex.svg",
            "kind": "toml",
            "paths": lambda: [_home() / ".codex" / "config.toml"],
            "present": lambda: (_home() / ".codex").is_dir(),
            "note": "~/.codex/config.toml",
        },
        {
            "id": "dsh", "name": "DeepSeek Harness (dsh)", "icon": "dsh.svg",
            "kind": "dsh",
            "paths": _dsh_patch_files,
            "present": lambda: (_dsh_home() / "profiles").is_dir(),
            "note": "~/.dsh/profiles/*/cordis.patch.yml",
        },
    ]
    return specs


def _resolve_paths(spec):
    """返回 [(真实 Path, 是否 dsh 标记)]。"""
    out = []
    for raw in spec["paths"]():
        text = str(raw)
        is_dsh = text.startswith("dsh:")
        out.append((Path(text[4:] if is_dsh else text), is_dsh))
    return out


# ---- JSON 类 ----


def _json_installed(path: Path, section: str, url_key="url"):
    try:
        data = _json_read(path)
    except (OSError, ValueError):
        return {"installed": False, "url": None}
    servers = data.get(section)
    if not isinstance(servers, dict):
        return {"installed": False, "url": None}
    entry = servers.get(MCP_KEY)
    if not isinstance(entry, dict):
        return {"installed": False, "url": None}
    return {"installed": True, "url": entry.get(url_key) or entry.get("url")}


def _json_install(path: Path, section: str, url: str, url_key="url"):
    data = _json_read(path)
    servers = data.get(section)
    if not isinstance(servers, dict):
        servers = {}
        data[section] = servers
    entry = servers.get(MCP_KEY)
    if isinstance(entry, dict):
        entry[url_key] = url          # 保留用户其它字段
        entry.pop("command" if url_key == "url" else "url", None)
    else:
        servers[MCP_KEY] = {url_key: url}
    _json_write(path, data)


def _json_uninstall(path: Path, section: str):
    if not path.is_file():
        return False
    data = _json_read(path)
    servers = data.get(section)
    if not isinstance(servers, dict) or MCP_KEY not in servers:
        return False
    del servers[MCP_KEY]
    _json_write(path, data)
    return True


# ---- TOML 类（Codex） ----


def _toml_block(lines, header):
    """返回 [header 行, 下一个表头) 的行区间 [start, end)，找不到返回 None。"""
    for index, line in enumerate(lines):
        if line.strip() == header:
            end = index + 1
            while end < len(lines):
                stripped = lines[end].strip()
                if stripped.startswith("[") and not stripped.startswith("[["):
                    break
                if stripped.startswith("[["):
                    break
                end += 1
            return index, end
    return None


def _toml_installed(path: Path):
    if not path.is_file():
        return {"installed": False, "url": None}
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        return {"installed": False, "url": None}
    span = _toml_block(lines, "[mcp_servers.%s]" % MCP_KEY)
    if not span:
        return {"installed": False, "url": None}
    url = None
    for line in lines[span[0] + 1:span[1]]:
        match = re.match(r'\s*url\s*=\s*"([^"]*)"', line)
        if match:
            url = match.group(1)
            break
    return {"installed": True, "url": url}


def _toml_install(path: Path, url: str):
    header = "[mcp_servers.%s]" % MCP_KEY
    text = path.read_text(encoding="utf-8-sig") if path.is_file() else ""
    lines = text.splitlines()
    span = _toml_block(lines, header)
    _backup(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    if span:
        start, end = span
        replaced = False
        for index in range(start + 1, end):
            if re.match(r"\s*url\s*=", lines[index]):
                lines[index] = 'url = "%s"' % url
                replaced = True
                break
        if not replaced:
            lines.insert(start + 1, 'url = "%s"' % url)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return

    block = [header, 'url = "%s"' % url]
    body = text.rstrip()
    out = (body + "\n\n" if body else "") + "\n".join(block) + "\n"
    path.write_text(out, encoding="utf-8")


def _toml_uninstall(path: Path):
    if not path.is_file():
        return False
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    span = _toml_block(lines, "[mcp_servers.%s]" % MCP_KEY)
    if not span:
        return False
    start, end = span
    while end > start and not lines[end - 1].strip():
        end -= 1
    del lines[start:end]
    while lines and not lines[-1].strip():
        lines.pop()
    _backup(path)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return True


# ---- YAML 类（DSH cordis.patch.yml） ----


def _dsh_installed(path: Path):
    if not path.is_file():
        return {"installed": False, "url": None, "id": None}
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError:
        return {"installed": False, "url": None, "id": None}
    name_re = re.compile(r"(?m)^\s*serverName:\s*[\"']?%s[\"']?\s*$" % re.escape(MCP_KEY))
    if not name_re.search(text):
        return {"installed": False, "url": None, "id": None}
    lines = text.splitlines()
    item_id, url = None, None
    for index, line in enumerate(lines):
        if name_re.match(line):
            for cursor in range(index, max(-1, index - 12), -1):
                match = re.match(r"^\s*-\s*id:\s*[\"']?([\w.-]+)[\"']?\s*$", lines[cursor])
                if match:
                    item_id = match.group(1)
                    break
            for cursor in range(index, min(len(lines), index + 12)):
                match = re.match(r"^\s*url:\s*[\"']?([^\"'\s]+)", lines[cursor])
                if match:
                    url = match.group(1)
                    break
            break
    return {"installed": True, "url": url, "id": item_id}


def _dsh_item_span(lines, start):
    """给定列表项 `- id: xxx` 所在行，返回该条目覆盖的行区间 [start, end)。"""
    indent = len(lines[start]) - len(lines[start].lstrip())
    end = start + 1
    while end < len(lines):
        line = lines[end]
        stripped = line.lstrip()
        if not stripped:
            end += 1
            continue
        cur_indent = len(line) - len(stripped)
        if cur_indent < indent:
            break
        if cur_indent == indent and stripped.startswith("- "):
            break
        if stripped.startswith("#"):
            end += 1
            continue
        end += 1
    return start, end


_DSH_NAME_RE = re.compile(r"(?m)^\s*serverName:\s*[\"']?%s[\"']?\s*$" % re.escape(MCP_KEY))


def _dsh_entry_lines(url, item_indent, quote_name=True):
    """按已有条目的缩进风格生成条目。item_indent 是 `- id:` 前面那段空白。"""
    name = ('serverName: "%s"' % MCP_KEY) if quote_name else ("serverName: %s" % MCP_KEY)
    return [
        item_indent + "- id: %s" % DSH_ITEM_ID,
        item_indent + '  name: "@deepseek-ai/dsh-mcp-client"',
        item_indent + "  config:",
        item_indent + "    " + name,
        item_indent + '    transport: "streamable-http"',
        item_indent + '    url: "%s"' % url,
    ]


def _dsh_insert_blocks(lines):
    """找出所有 `- insert:` 块：返回 [(插入行号, 块结束行号, 子条目缩进, 是否带引号)]。"""
    blocks = []
    for index, line in enumerate(lines):
        if not re.match(r"^-\s*insert:\s*(#.*)?$", line):
            continue
        end = len(lines)
        for cursor in range(index + 1, len(lines)):
            if re.match(r"^-(?:\s|$)", lines[cursor]):
                end = cursor
                break
        indent = None
        quote = True
        for cursor in range(index + 1, end):
            match = re.match(r"^(\s+)-\s", lines[cursor])
            if match:
                indent = match.group(1)
                break
        for cursor in range(index + 1, end):
            name_match = re.match(r'^\s*serverName:\s*("[^"]*"|\'[^\']*\'|[^\s#]+)', lines[cursor])
            if name_match:
                quote = name_match.group(1)[:1] in "\"'"
                break
        blocks.append((index, end, indent, quote))
    return blocks


def _dsh_install(path: Path, url: str):
    text = path.read_text(encoding="utf-8-sig") if path.is_file() else ""
    lines = text.splitlines()
    tail = "\n" if text.endswith("\n") or not text else ""

    def _flush():
        _backup(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + tail, encoding="utf-8")

    # 1) 已收录：只更新 url（可能是 magpie-mcp-idea 这类历史条目），顺手补全缺失字段
    for index, line in enumerate(lines):
        if not _DSH_NAME_RE.match(line):
            continue
        url_at = None
        cursor = index + 1
        while cursor < len(lines) and not re.match(r"^\s*-\s*id:", lines[cursor]):
            if re.match(r"\s*url:\s*", lines[cursor]):
                url_at = cursor
                break
            cursor += 1
        if url_at is None:
            break
        lines[url_at] = re.sub(r"^(url:\s*).*$", r'\g<1>"%s"' % url, lines[url_at])
        has_transport = any(
            re.match(r"^\s*transport:", lines[cursor])
            for cursor in range(index + 1, url_at)
        )
        if not has_transport:
            indent = re.match(r"^(\s*)", lines[index]).group(1) or "    "
            lines.insert(url_at, indent + 'transport: "streamable-http"')
        _flush()
        return

    # 2) 新建一个独立的 insert 块追加到末尾：不挤进别人的块，删除时也能整块回收
    anchor = lines[-1].rstrip() if lines else ""
    item_indent = "    "
    quote = True
    blocks = _dsh_insert_blocks(lines)
    if blocks:
        _index, _end, indent, blk_quote = blocks[-1]
        item_indent = indent or "    "
        quote = blk_quote
    if anchor and not anchor.startswith("-"):
        # 文件末尾是某个对象的续行，先补一个空行省得粘连
        lines.append("")
    lines.extend(["- insert:"] + _dsh_entry_lines(url, item_indent, quote))
    _flush()


def _dsh_uninstall(path: Path):
    if not path.is_file():
        return False
    text = path.read_text(encoding="utf-8-sig")
    lines = text.splitlines()
    tail = "\n" if text.endswith("\n") or not text else ""

    for index, line in enumerate(lines):
        if not _DSH_NAME_RE.match(line):
            continue
        start = None
        for cursor in range(index, max(-1, index - 12), -1):
            if re.match(r"^\s*-\s*id:\s*", lines[cursor]):
                start = cursor
                break
        if start is None:
            return False
        first, last = _dsh_item_span(lines, start)
        del lines[first:last]

        # 若这个 insert 块被清空了，连 `- insert:` 一起删掉，避免留下 null
        for block_start, block_end, _indent, _q in reversed(_dsh_insert_blocks(lines)):
            has_item = any(
                re.match(r"^\s*-\s*\w", lines[cursor])
                for cursor in range(block_start + 1, block_end)
            )
            if has_item:
                continue
            del lines[block_start:block_end]

        _backup(path)
        path.write_text("\n".join(lines) + tail, encoding="utf-8")
        return True
    return False


# ------------------------------------------------------------ 对外：扫描 / 开关


def scan(manual_port=None):
    """扫描 IDEA 状态 + 所有 agent 的安装状态。"""
    idea = detect(manual_port)
    url = idea.get("url_stream") or ""

    agents = []
    for spec in agent_specs():
        try:
            present = bool(spec["present"]())
        except Exception:
            present = False
        if not present:
            continue
        resolved = _resolve_paths(spec)
        agent = {
            "id": spec["id"],
            "name": spec["name"],
            "icon": spec["icon"],
            "kind": spec["kind"],
            "note": spec["note"],
            "paths": [str(p) for p, _ in resolved],
            "installed": False,
            "url": None,
            "match": False,
            "error": "",
        }
        for path, is_dsh in resolved:
            try:
                if spec["kind"] == "json":
                    state = _json_installed(path, spec.get("section", "mcpServers"),
                                            spec.get("url_key", "url"))
                elif spec["kind"] == "toml":
                    state = _toml_installed(path)
                else:
                    state = _dsh_installed(path)
            except (OSError, ValueError) as exc:
                agent["error"] = "%s: %s" % (path.name, exc)
                continue
            if state["installed"]:
                agent["installed"] = True
                agent["url"] = state["url"]
                break
        if agent["installed"] and url:
            agent["match"] = (agent["url"] or "").rstrip("/") == url.rstrip("/")
        agents.append(agent)

    return {"ok": True, "idea": idea, "agents": agents, "version": APP_VERSION}


def set_agent(agent_id, enabled, url):
    """打开/关闭某个 agent 的 IDEA MCP 条目。url 为空时用探测到的地址。"""
    spec = next((s for s in agent_specs() if s["id"] == agent_id), None)
    if spec is None:
        return {"ok": False, "msg": "未知的 agent: %s" % agent_id}

    resolved = _resolve_paths(spec)
    existing = [path for path, _ in resolved if path.exists()]
    targets = resolved
    if enabled:
        if not url:
            return {"ok": False, "msg": "还没有取到 IDEA MCP 地址，请先让检测通过"}
        # 已存在的优先写；否则写第一个（会自动创建目录）
        ordered = [(p, d) for p, d in resolved if p.exists()] or resolved
        targets = ordered[:1]
    else:
        # 关闭时所有可能写过的位置都清一遍
        targets = [(p, d) for p, d in resolved if p.exists()]

    changed = []
    for path, is_dsh in targets:
        try:
            if spec["kind"] == "json":
                if enabled:
                    _json_install(path, spec.get("section", "mcpServers"),
                                  url, spec.get("url_key", "url"))
                    changed.append(path)
                elif _json_uninstall(path, spec.get("section", "mcpServers")):
                    changed.append(path)
            elif spec["kind"] == "toml":
                if enabled:
                    _toml_install(path, url)
                    changed.append(path)
                elif _toml_uninstall(path):
                    changed.append(path)
            else:
                if enabled:
                    _dsh_install(path, url)
                    changed.append(path)
                elif _dsh_uninstall(path):
                    changed.append(path)
        except (OSError, ValueError) as exc:
            return {"ok": False, "msg": "写入 %s 失败: %s" % (path, exc)}

    if not changed:
        return {"ok": True, "msg": "%s 未改动（本来就是这个状态）" % spec["name"], "changed": []}
    action = "已开启" if enabled else "已关闭"
    return {
        "ok": True,
        "msg": "%s %s IDEA MCP" % (spec["name"], action),
        "changed": [str(p) for p in changed],
    }


# ---------------------------------------------------------------- 自检入口


def _selftest():
    import sys
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    report = scan()
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    _selftest()
