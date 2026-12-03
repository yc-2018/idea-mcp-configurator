/* IDEA MCP 配置中心 —— 前端逻辑 */
(function () {
  "use strict";

  var api = null;
  var state = { idea: null, agents: [], version: "—" };
  var HINT_STEPS = [
    "在 IDEA 里按 <b>Ctrl+Alt+S</b> 打开设置。",
    "左侧展开 <b>工具 → MCP 服务器</b>（Tools → MCP Server）。",
    "勾选 <b>启用 MCP 服务器</b>（Enable MCP Server），点“确定”。",
    "回到本窗口点右上角 <b>重新检测</b>。"
  ];

  /* ------------------------------------------------------------ 工具函数 */
  function $(id) { return document.getElementById(id); }
  function esc(text) {
    return String(text == null ? "" : text)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }
  function notice(text, kind) {
    var el = $("notice");
    if (!el) return;
    el.textContent = text || "";
    el.className = "notice" + (kind ? " " + kind : "");
  }
  function call(name) {
    var args = Array.prototype.slice.call(arguments, 1);
    if (!api || typeof api[name] !== "function") {
      return Promise.reject(new Error("接口未就绪：" + name));
    }
    return api[name].apply(api, args).then(function (res) {
      if (res && res.ok === false && res.msg) throw new Error(res.msg);
      return res;
    });
  }

  /* --------------------------------------------------------- IDEA 状态区 */
  function renderStatus(idea) {
    var panel = $("statusPanel");
    var title = $("statusTitle");
    var desc = $("statusDesc");
    var meta = $("statusMeta");
    panel.className = "status-panel";
    meta.innerHTML = "";

    if (!idea) {
      title.textContent = "正在检测 IDEA MCP 服务…";
      desc.textContent = "正在确认 IDEA 进程、端口与 MCP 协议握手。";
      $("guidePanel").hidden = true;
      $("endpointPanel").hidden = true;
      return;
    }

    if (idea.status === "ok") {
      panel.className = "status-panel ok";
      title.textContent = "IDEA MCP 服务已打开";
      desc.textContent = (idea.server_name || "IntelliJ IDEA MCP Server") +
        (idea.server_version ? " " + idea.server_version : "") +
        " · 端口 " + idea.port + " · 共 " + idea.tool_count + " 个工具，可以直接接入下面的助手。";
      meta.innerHTML = [
        chip("端口 " + idea.port, "good"),
        chip(idea.tool_count + " 个工具", "good"),
        idea.port_source ? chip(idea.port_source) : ""
      ].join("");
      $("guidePanel").hidden = true;
      renderEndpoint(idea);
      return;
    }

    panel.className = "status-panel warn";
    title.textContent = "IDEA MCP 服务未打开";
    desc.textContent = idea.reason || "没能连上 IDEA 的 MCP 服务。";
    var running = (idea.running || []).length;
    meta.innerHTML = [
      running ? chip("IDE 进程 " + running + " 个") : chip("未发现 IDE 进程", "bad"),
      idea.status === "idea_off" ? chip("IDEA 未运行", "bad") : chip("MCP 未启用", "bad")
    ].join("");
    $("endpointPanel").hidden = true;
    renderGuide(idea);
  }

  function chip(text, kind) {
    if (!text) return "";
    return '<span class="chip' + (kind ? " " + kind : "") + '">' + esc(text) + "</span>";
  }

  function renderGuide(idea) {
    var panel = $("guidePanel");
    panel.hidden = false;
    $("guideReason").textContent = idea.reason || "";
    var steps = HINT_STEPS;
    if (idea.status === "idea_off") {
      steps = [
        "先把 IDEA 打开，并载入你要协作的项目。",
        "在 IDEA 里按 <b>Ctrl+Alt+S</b> 打开设置。",
        "左侧展开 <b>工具 → MCP 服务器</b>，勾选 <b>启用 MCP 服务器</b>。",
        "回到本窗口点右上角 <b>重新检测</b>。"
      ];
    }
    $("guideSteps").innerHTML = steps.map(function (s) {
      return "<li>" + s + "</li>";
    }).join("");
    var port = idea.port || (idea.candidates && idea.candidates.length ? idea.candidates[0].port : "");
    $("guideCopy").dataset.url = port ? "http://127.0.0.1:" + port + "/stream" : "";
  }

  function renderEndpoint(idea) {
    $("endpointPanel").hidden = false;
    $("endpointUrl").value = idea.url_stream || "";
    $("endpointSse").value = idea.url_sse || "";
    $("endpointFacts").innerHTML = [
      chip(idea.server_name || "MCP Server", "good"),
      chip("协议 2024-11-05"),
      chip("仅本机 127.0.0.1"),
      chip("无需鉴权")
    ].join("");
    var tools = idea.tools || [];
    $("toolSummary").textContent = "可用工具（" + tools.length + "）";
    $("toolList").innerHTML = tools.length
      ? tools.map(function (t) { return '<span class="tool-tag">' + esc(t) + "</span>"; }).join("")
      : '<span class="tool-tag">未取到工具列表</span>';
  }

  /* ----------------------------------------------------------- agent 列表 */
  function renderAgents(agents, idea) {
    var grid = $("agents");
    if (!agents || !agents.length) {
      grid.innerHTML = '<div class="empty-state">没有检测到任何 AI 助手的配置文件。</div>';
      return;
    }
    var liveUrl = (idea && idea.url_stream) || "";
    grid.innerHTML = agents.map(function (a) {
      var on = !!a.installed;
      var disabled = !liveUrl;
      var stale = on && liveUrl && !a.match;
      var path = (a.paths && a.paths[0]) || a.note || "";
      var parts = [];
      parts.push('<article class="agent-card' + (on ? " on" : "") + '" data-id="' + esc(a.id) + '">');
      parts.push('  <div class="agent-head">');
      parts.push('    <div class="agent-identity">');
      parts.push('      <div class="agent-icon"><img src="icons/' + esc(a.icon || "idea.svg") +
                 '" alt="" onerror="this.style.visibility=\'hidden\'"></div>');
      parts.push('      <div>');
      parts.push('        <div class="agent-name">' + esc(a.name) + "</div>");
      parts.push('        <div class="agent-state">' + (on ? "已接入" : "未接入") + "</div>");
      parts.push("      </div>");
      parts.push("    </div>");
      parts.push('    <label class="switch" title="' + (disabled ? "需要先打开 IDEA MCP 服务" : "开启 / 关闭") + '">');
      parts.push('      <input type="checkbox" data-toggle="' + esc(a.id) + '"' +
                 (on ? " checked" : "") + (disabled ? " disabled" : "") + ">");
      parts.push('      <span class="slider"></span>');
      parts.push("    </label>");
      parts.push("  </div>");
      parts.push('  <p class="agent-path" title="' + esc(path) + '">' + esc(path) + "</p>");
      if (on && a.url) {
        parts.push('  <p class="agent-url' + (stale ? " stale" : "") + '" title="' +
                   esc(a.url) + '">' + esc(a.url) + (stale ? "（端口与当前不一致）" : "") + "</p>");
      }
      parts.push('  <div class="agent-actions">');
      parts.push('    <button class="button button-ghost" data-open="' + esc(a.id) + '">打开配置</button>');
      parts.push("  </div>");
      if (a.error) parts.push('  <p class="agent-err">' + esc(a.error) + "</p>");
      else if (stale) parts.push('  <p class="agent-warn">IDEA 端口已变化，关掉再打开开关即可刷新。</p>');
      parts.push("</article>");
      return parts.join("\n");
    }).join("\n");
  }

  function applyResult(agents, idea) {
    state.agents = agents || [];
    state.idea = idea || state.idea;
    renderAgents(state.agents, state.idea);
    var live = state.idea && state.idea.status === "ok";
    $("scanState").textContent = state.agents.length
      ? "已识别 " + state.agents.length + " 个助手"
      : "未发现助手";
    if (!live) notice("IDEA MCP 服务未就绪，开关已锁定。按上方步骤打开后再重新检测。", "error");
  }

  /* -------------------------------------------------------------- 扫描 */
  function scan(manualPort) {
    $("scanState").textContent = "正在检测…";
    notice("");
    renderStatus(null);
    return call("scan", manualPort || null).then(function (res) {
      state.version = res.version || state.version;
      $("appVersion").textContent = res.version ? "v" + res.version : "—";
      renderStatus(res.idea);
      applyResult(res.agents, res.idea);
      if (res.idea && res.idea.status === "ok") {
        notice("检测完成：地址 " + res.idea.url_stream, "ok");
      }
      return res;
    }).catch(function (err) {
      $("statusPanel").className = "status-panel err";
      $("statusTitle").textContent = "检测失败";
      $("statusDesc").textContent = err.message || String(err);
      $("scanState").textContent = "检测失败";
      notice(err.message || String(err), "error");
      throw err;
    });
  }

  /* -------------------------------------------------------------- 开关 */
  function toggleAgent(id, enabled, input) {
    var card = document.querySelector('.agent-card[data-id="' + id + '"]');
    if (card) card.classList.add("busy");
    if (input) input.disabled = true;
    var url = state.idea && state.idea.url_stream;
    if (enabled && !url) {
      notice("还没取到 IDEA MCP 地址，请先让检测通过。", "error");
      if (card) card.classList.remove("busy");
      if (input) { input.checked = false; input.disabled = false; }
      return Promise.resolve();
    }
    notice((enabled ? "正在接入 " : "正在移除 ") + id + " …");
    return call("set_agent", id, !!enabled, url).then(function (res) {
      notice(res.msg || "完成", "ok");
      return scan();
    }).catch(function (err) {
      notice(err.message || String(err), "error");
      if (input) input.checked = !enabled;
      if (card) card.classList.remove("busy");
      if (input) input.disabled = false;
    });
  }

  /* ------------------------------------------------------------ 事件绑定 */
  function bind() {
    $("refresh").addEventListener("click", function () { scan($("manualPort").value.trim()); });
    $("linkFaq").addEventListener("click", function () {
      call("open_faq").catch(function () { notice("打不开浏览器", "error"); });
    });

    $("guideOpenIdea").addEventListener("click", function () {
      call("open_idea").then(function (res) { notice(res.msg, "ok"); })
        .catch(function (err) { notice(err.message, "error"); });
    });
    $("guideCopy").addEventListener("click", function () {
      var url = this.dataset.url || (state.idea && state.idea.url_stream) || "";
      if (!url) return notice("还没有可复制的地址", "error");
      call("copy_url", url).then(function (res) { notice(res.msg, "ok"); })
        .catch(function (err) { notice(err.message, "error"); });
    });
    $("guideDoc").addEventListener("click", function () {
      call("open_faq").catch(function () { notice("打不开浏览器", "error"); });
    });
    $("manualProbe").addEventListener("click", function () {
      var port = $("manualPort").value.trim();
      if (!port) return notice("请先填写端口号", "error");
      if (!/^\d+$/.test(port)) return notice("端口必须是数字", "error");
      scan(port);
    });
    $("manualPort").addEventListener("keydown", function (ev) {
      if (ev.key === "Enter") $("manualProbe").click();
    });

    $("copyEndpoint").addEventListener("click", function () {
      copyText($("endpointUrl").value);
    });
    $("copySse").addEventListener("click", function () {
      copyText($("endpointSse").value);
    });

    $("agents").addEventListener("change", function (ev) {
      var input = ev.target;
      if (!input || !input.dataset || !input.dataset.toggle) return;
      toggleAgent(input.dataset.toggle, input.checked, input);
    });
    $("agents").addEventListener("click", function (ev) {
      var btn = ev.target.closest("[data-open]");
      if (!btn) return;
      call("open_config_file", btn.dataset.open).then(function (res) { notice(res.msg, "ok"); })
        .catch(function (err) { notice(err.message, "error"); });
    });
  }

  function copyText(text) {
    if (!text) return notice("没有可复制的内容", "error");
    call("copy_url", text).then(function (res) { notice(res.msg, "ok"); })
      .catch(function (err) { notice(err.message, "error"); });
  }

  /* --------------------------------------------------------------- 启动 */
  function boot() {
    api = window.pywebview.api;
    bind();
    call("get_version").then(function (res) {
      state.version = res.version || "—";
      $("appVersion").textContent = "v" + state.version;
    }).catch(function () {}).then(function () {
      scan();
    });
  }

  if (window.pywebview && window.pywebview.api) boot();
  else window.addEventListener("pywebviewready", boot);
})();
