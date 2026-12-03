# IDEA MCP 配置中心

把 IntelliJ IDEA 自带的 MCP 服务（`com.intellij.mcpServer`）一键接入到本机各个 AI 编码助手，并随时开关。

## 下载即用

到 [Releases](../../releases) 下载 `IDEA-MCP-Configurator.exe`，双击运行，无需安装 Python。

首次运行如遇 SmartScreen 提示，选「更多信息 → 仍要运行」（未做代码签名）。

## 从源码运行

```bash
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python configurator.py
```

或直接双击 **`配置中心.bat`**，启动器会自动找一个可用的 Python 解释器。

启动后程序会自动做三件事：

1. 找出本机正在运行的 JetBrains IDE 进程；
2. 定位 IDEA 的 MCP 端口，并真正发一次 `initialize` 握手确认它确实是 MCP 服务；
3. 列出各个 AI 助手的 MCP 配置文件，显示当前是否已接入。

## 界面说明

| 区域 | 作用 |
| --- | --- |
| 服务状态 | 绿色表示已打开；黄色/红色表示没打开，会显示具体原因 |
| 服务地址 | `http://127.0.0.1:<port>/stream`（另有兼容用的 `/sse`），可一键复制 |
| 可用工具 | 展开可看到当前 IDEA 暴露的全部 MCP 工具 |
| 接入到 AI 助手 | 每个助手的开关：打开即写入配置，关闭即移除该条目 |

开关**只增删 IDEA 自己那一条**，同一文件里的其它 MCP 服务器配置不会被改动。改任何文件前都会在同目录留一份 `.bak` 备份。

## 如果提示「IDEA 的 MCP 服务没有打开」

按提示在 IDEA 里打开开关：

```
设置 → 工具 → MCP 服务器 → 勾选「启用 MCP 服务器」
```

确认后回到本程序点「重新检测」。界面上的「切换到 IDEA」按钮可以直接把 IDEA 窗口调到前台。

## 端口不是 64342 怎么办

IDEA 的 MCP 端口每次启动**有可能变化**。程序的查找顺序是：

手动填写 → 环境变量 → IDE 日志里记录过的端口 → IDE 进程实际监听的端口

- 一般情况下不用管，程序会自己找到。
- 想固定端口，给 IDEA 加上 JVM 参数：

  ```
  -Didea.mcp.server.force.enable=true
  -Didea.mcp.server.force.port=64342
  ```

  加在 `Help → Edit Custom VM Options` 里，重启 IDEA 生效。
- 已经写好配置的助手如果端口变了，卡片上会标出「地址已过期」，重新开关一次即可刷新。

## 支持的 AI 助手

Claude Code、Cursor、Qoder、Qoder CN、CodeBuddy、Pi、Gemini CLI、VS Code、Codex、DSH。

写入格式按各家的规范自动区分：多数用 `mcpServers` + `url`，Gemini 用 `serverUrl`，VS Code 用顶层 `servers`，Codex 用 TOML 的 `[mcp_servers.idea]`，DSH 用 `cordis.patch.yml` 的 insert 块。

没装的助手也会列出来，开关可用——写了配置就等于为将来准备好。

## 注意事项

- IDEA 必须保持运行，MCP 服务才在。关掉 IDEA，所有助手都连不上。
- 所有助手共用同一个 IDEA 实例，操作的都是**当前在 IDEA 里打开的那个项目**。
- 服务只监听 `127.0.0.1`，不需要鉴权，也不做任何联网上传。
- 需要 WebView2 运行时（Win10/11 一般自带）。

## 开发

```
core.py            GUI 无关的核心逻辑：探测、握手、各格式读写
configurator.py    pywebview 外壳与 JS 桥接
configurator.html  界面结构
configurator.css   样式
configurator.js    前端交互
launch.ps1         启动器（自动挑 Python 解释器）
配置中心.bat        双击入口
build.spec         PyInstaller 打包配置
tools/make_icon.py 生成 assets/app.ico
```

单独调试前端：设置环境变量 `IDEA_MCP_CFG_DEBUG=1` 再启动，会打开 WebView2 的开发者工具。

本地打包：

```bash
pip install -r requirements.txt pyinstaller
python tools/make_icon.py
python -m PyInstaller build.spec --noconfirm --clean
```

产物在 `dist\IDEA-MCP-Configurator.exe`。

## 发布

推一个版本标签即会自动打包并发布到 Releases：

```bash
git tag v1.0.0
git push origin v1.0.0
```

工作流见 [.github/workflows/release.yml](.github/workflows/release.yml)：装依赖 → 生成图标 → 打包 → 冒烟测试（确认 exe 能起窗口）→ 算 SHA256 → 上传发行版。

也可以在 Actions 页面手动触发 `打包并发布`，填一个标签名同样会建标签并发布；留空则只打包、不发布，产物在 workflow 的 Artifacts 里。

