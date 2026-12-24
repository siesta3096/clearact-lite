"use strict";

const $ = (selector) => document.querySelector(selector);
const token = $('meta[name="clearact-token"]').content;
const ui = { state: null, stateRequested: 0, stateApplied: 0, branch: null, history: null, stream: null,
  refresh: null, busy: false, attachments: [], uploading: false };
const statuses = { ready: "待开始", finished: "本轮已结束", stopped: "已停止", failed: "运行失败", interrupted: "记录中断", context_limit: "上下文已达上限", output_limit: "输出已达上限" };
const toolNames = { file_read: "读取文件", file_write: "写入文件", file_list: "浏览文件夹", document_read: "读取文档", history_read: "读取历史", artifact_register: "登记交付", browser_open: "打开浏览器", browser_read: "读取网页", browser_action: "操作浏览器", mcp_list_tools: "发现 MCP 工具", mcp_call_tool: "调用 MCP 工具" };
Object.assign(toolNames, { file_edit: "分段编辑文件", task_plan: "保存文件计划", agent_task: "运行子代理", task_checkpoint: "保存工作断点" });
const recordLabels = {
  "run.started": "开始运行", "run.ended": "本轮结果", "model.started": "请求模型", "model.returned": "模型响应与用量",
  "context.projected": "上下文整理", "file.written": "文件已写入", "file.restored": "文件已恢复",
  "tool.started": "工具开始", "tool.returned": "工具返回", "tool.exception": "工具异常",
  "attachment.linked": "本轮附件", "browser.manual": "用户操作浏览器", "browser.action": "模型操作浏览器",
  "context.compacted": "上下文已压缩", "capacity.continuation": "容量断点续跑", "task.plan": "文件与任务计划",
  "task.checkpoint": "工作断点", "task.handoff": "接口与未完成事项交接", "browser.diagnostic": "浏览器原始错误",
  "agent.started": "子代理开始", "agent.finished": "子代理结果", "reliability.updated": "问题与补救预算",
  "reliability.diagnosing": "诊断问题", "reliability.blocked": "无变化失败已拦截", "reliability.paused": "保存断点并暂停",
  "reliability.resolved": "修复证据", "reliability.resumed": "用户要求续跑",
};
toolNames.desktop_action = "操作 Windows 桌面";

function el(tag, className = "", text = "") {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = text;
  return node;
}

async function api(path, body) {
  const options = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json", "X-ClearAct-Token": token }, body: JSON.stringify(body) };
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || data.detail || `请求失败：${response.status}`);
  return data;
}

function notice(message = "") {
  $("#notice").textContent = message;
  $("#notice").classList.toggle("hidden", !message);
}

function running() { return Boolean(ui.state?.active_branch); }
function selectedRunning() { return running() && ui.state.active_branch === ui.branch; }
function inspectorOpen() { return !$("#inspector").classList.contains("hidden"); }
function clearLiveOutput() {
  $("#live-output").textContent = "";
  $("#live-message").classList.add("hidden");
}
function showStage(event) {
  const labels = { "run.started": "正在准备任务", "model.started": "模型正在处理", "tool.started": "正在执行：" + (toolNames[event.payload.name] || event.payload.name), "file.written": "文件已写入，快照已保存", "run.ended": statuses[event.payload.status] || "本轮结束" };
  Object.assign(labels, { "context.compacted": "上下文已压缩，完整历史保留", "capacity.continuation": "已保存容量断点，继续请求模型", "agent.started": `子代理正在执行：${event.payload.task_id || ""}`, "agent.finished": "子代理已返回，主代理继续整合" });
  Object.assign(labels, { "reliability.diagnosing": "失败重复，正在诊断", "reliability.blocked": "已阻止原样失败的操作", "reliability.paused": "补救预算已用完，断点已保存", "reliability.resolved": "已记录修复证据", "reliability.resumed": "按用户要求继续诊断" });
  if (event.kind === "tool.started" && event.payload.executed === false) labels[event.kind] = "操作未执行：需要改变方法";
  if (event.kind === "reliability.diagnosing" && event.payload.reason === "unchanged_successful_observation") labels[event.kind] = "检查结果反复不变，需要改变方法";
  if (event.kind === "reliability.diagnosing" && event.payload.reason === "already_read_range") labels[event.kind] = "正在重复读取已有内容";
  if (event.kind === "reliability.blocked" && event.payload.reason === "unresolved_input") labels[event.kind] = "指定文件尚未读到，已拦下其他查找";
  if (event.kind === "run.ended" && event.payload.error?.startsWith("Recovery paused:")) labels[event.kind] = "无法继续推进，断点已保存";
  if (event.kind === "agent.progress") labels[event.kind] = `子代理 ${event.payload.task_id}：${toolNames[event.payload.name] || event.payload.kind}`;
  if (labels[event.kind] && event.id > ui.history.stageId) {
    $("#stage-label").textContent = labels[event.kind];
    ui.history.stageId = event.id;
  }
}
function timeLabel(value) {
  return value ? new Date(value).toLocaleString("zh-CN", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "新话题";
}

function desktopStatus() {
  const enabled = $("#desktop-control").checked;
  $("#desktop-disclosure").classList.toggle("hidden", !enabled);
  if (enabled) {
    const host = new URL(ui.state.settings.base_url).host;
    $("#desktop-disclosure").textContent = `可操作真实键鼠。窗口画面保存在本地，并按需发送至模型服务 ${host}。`;
  } else $("#desktop-disclosure").textContent = "";
}
$("#desktop-control").addEventListener("change", desktopStatus);

function setButtons() {
  const active = running();
  $("#desktop-control").disabled = active || ui.busy || !ui.state?.desktop_available;
  $("#send").disabled = active || ui.busy || ui.uploading || !ui.state;
  $("#goal").disabled = active;
  for (const id of ["settings-trigger", "workspace-trigger", "choose-workspace", "fork-topic"]) {
    $("#" + id).disabled = active || ui.uploading || !ui.state || (id === "fork-topic" && !ui.branch);
  }
  $("#export-history").disabled = !ui.branch;
  $("#stage").classList.toggle("hidden", !active);
  if (active && !selectedRunning()) $("#stage-label").textContent = "另一个话题正在运行";
  for (const button of document.querySelectorAll(".branch-button,.restore-button")) button.disabled = active;
  $("#attach-files").disabled = active || ui.uploading || !ui.state;
  $("#new-topic").disabled = !ui.state;
  $("#browser-toggle").disabled = !ui.state;
  $("#mcp-trigger").disabled = !ui.state;
  for (const button of document.querySelectorAll(".config-action,.attachment-remove")) button.disabled = active || ui.uploading;
}

function renderTopics() {
  const list = $("#topics");
  list.replaceChildren();
  const branches = ui.state.branches;
  $("#topic-count").textContent = branches.length;
  if (!branches.length) list.append(el("p", "empty-list", "你的工作，从这里开始。"));
  for (const branch of branches) {
    const button = el("button", "topic" + (branch.id === ui.branch ? " active" : ""));
    button.type = "button";
    button.dataset.branchId = branch.id;
    button.append(el("b", "", (branch.parent_id ? "↳ " : "") + branch.title));
    const status = branch.id === ui.state.active_branch ? "运行中" : (statuses[branch.status] || branch.status);
    button.append(el("small", "", `${status} · ${timeLabel(branch.updated_at)}`));
    button.addEventListener("click", () => selectBranch(branch.id).catch(showError));
    list.append(button);
  }
}

async function refreshState() {
  const request = ++ui.stateRequested;
  const state = await api("/api/state");
  if (request < ui.stateApplied) return;
  ui.stateApplied = request;
  const previousWorkspace = ui.state?.settings.workspace;
  const previousDesktop = ui.state?.desktop_active;
  ui.state = state;
  const workspaceChanged = previousWorkspace && previousWorkspace !== ui.state.settings.workspace;
  const desktop = $("#desktop-control");
  if (state.active_branch) desktop.checked = state.desktop_active;
  else if (!previousWorkspace || workspaceChanged || previousDesktop) desktop.checked = false;
  $("#desktop-option").title = state.desktop_available
    ? "仅允许本轮任务查看前台窗口并操作 Windows 桌面"
    : '需要 Windows。请在项目目录运行 python -m pip install -e ".[desktop]"，然后重启工作台';
  desktopStatus();
  if (workspaceChanged) {
    ui.attachments = [];
    if (typeof renderAttachments === "function") renderAttachments();
  }
  if (workspaceChanged || (ui.branch && !ui.state.branches.some((b) => b.id === ui.branch))) newTopic();
  const settings = ui.state.settings;
  $("#workspace-short").textContent = settings.workspace.split(/[\\/]/).filter(Boolean).pop() || settings.workspace;
  $("#workspace-trigger").title = settings.workspace;
  $("#model-caption").textContent = settings.model;
  renderTopics();
  setButtons();
  if (ui.state.last_error) notice(ui.state.last_error);
  if (typeof renderMCPServers === "function") renderMCPServers();
}

function renderText(container, text) {
  const blocks = text.split("```");
  blocks.forEach((block, index) => {
    if (index % 2) {
      const code = block.includes("\n") ? block.slice(block.indexOf("\n") + 1) : block;
      container.append(el("pre", "", code));
    } else container.append(document.createTextNode(block));
  });
}

async function forkAt(eventId = null) {
  if (!ui.branch) return;
  const data = await api(`/api/branches/${ui.branch}/fork`, { at_event: eventId });
  await refreshState();
  await selectBranch(data.branch_id);
  notice("已创建对话分支，原话题保留。工作区文件保持当前内容。");
}

function renderMessages(events, latest) {
  const target = $("#messages");
  target.replaceChildren();
  const skipped = new Set(events.filter((event) => event.kind === "tool.returned" && event.payload.executed === false)
    .map((event) => event.payload.call_id));
  let attached = null;
  for (const event of events) {
    if (event.kind === "attachment.linked") { attached = event.payload; continue; }
    if (event.kind === "reliability.paused" && event.payload.input_name) {
      const pause = el("article", "message assistant input-paused");
      pause.setAttribute("role", "status");
      const body = el("div", "message-body");
      body.append(el("div", "message-label", "文件读取已暂停"), el("div", "message-text", event.payload.reason));
      pause.append(el("div", "avatar", "！"), body);
      target.append(pause);
      continue;
    }
    const message = event.payload;
    if (event.kind !== "message" || !["user", "assistant"].includes(message.role)) continue;
    const article = el("article", "message " + message.role);
    article.append(el("div", "avatar", message.role === "user" ? "你" : "✦"));
    const body = el("div", "message-body");
    body.append(el("div", "message-label", message.role === "user" ? "你" : "ClearAct"));
    const displayed = message.role === "user" && attached ? attached.prompt : message.content;
    if (displayed) {
      const text = el("div", "message-text");
      renderText(text, displayed);
      body.append(text);
    }
    if (message.role === "user" && attached) {
      const files = el("div", "message-attachments");
      for (const file of attached.files) files.append(el("span", "attachment-pill", `▤ ${file.name}`));
      body.append(files);
      attached = null;
    }
    if (message.tool_calls?.length) {
      const details = el("details", "message-tools");
      const names = message.tool_calls.map((call) =>
        (toolNames[call.name] || call.name) + (skipped.has(call.id) ? "（未执行）" : ""));
      details.append(el("summary", "", "工具请求 · " + names.join("、")));
      details.append(el("pre", "", JSON.stringify(message.tool_calls, null, 2)));
      body.append(details);
    } else {
      const actions = el("div", "message-actions");
      const branch = el("button", "text-button branch-button", "从这里创建分支");
      branch.type = "button";
      branch.addEventListener("click", () => forkAt(event.id).catch(showError));
      actions.append(branch);
      body.append(actions);
    }
    article.append(body);
    target.append(article);
  }
  if (latest && latest.status !== "finished") {
    const start = events.findLast((e) => e.kind === "run.started")?.id || 0;
    const partial = events.findLast((e) => e.kind === "model.partial" && e.id > start);
    if (partial) {
      const article = el("article", "message assistant");
      article.append(el("div", "avatar", "✦"));
      const body = el("div", "message-body");
      body.append(el("div", "message-label", "未完成的输出"), el("div", "message-text", partial.payload.content));
      article.append(body);
      target.append(article);
    }
  }
}

function renderSummary(run) {
  const summary = $("#run-summary");
  summary.replaceChildren();
  summary.classList.toggle("hidden", !run);
  if (!run) return;
  const items = [statuses[run.status] || run.status, `${run.model_calls} 次模型调用`, `${run.elapsed_seconds} 秒`, `输入 ${run.usage.input_tokens ?? "未知"} / 输出 ${run.usage.output_tokens ?? "未知"} token`];
  items.forEach((item) => summary.append(el("span", "", item)));
  if (run.error) summary.append(el("span", "", run.error));
}

async function saveDownload(path, filename) {
  const response = await fetch(path);
  if (!response.ok) {
    const data = await response.json();
    throw new Error(data.error || "下载失败");
  }
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const link = el("a");
  link.href = url;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function renderDeliveries(artifacts) {
  const list = $("#deliveries");
  list.replaceChildren();
  if (!artifacts.size) return;
  list.append(el("p", "delivery-caption", "交付文件 · 登记表示文件存在，内容仍以实际核验为准"));
  for (const event of artifacts.values()) {
    const data = event.payload;
    const card = el("div", "delivery");
    card.append(el("div", "delivery-icon", "▤"));
    const copy = el("div");
    copy.append(el("b", "", data.path), el("small", "", `${data.bytes} 字节 · SHA256 ${data.sha256.slice(0, 10)}…`));
    const download = el("button", "text-button", "下载 ↓");
    download.type = "button";
    download.addEventListener("click", () => saveDownload(`/api/branches/${ui.branch}/files/${event.id}`, data.path.split(/[\\/]/).pop()).catch(showError));
    card.append(copy, download);
    list.append(card);
  }
}

function renderRecords() {
  const actions = $("#action-records");
  const changes = $("#change-records");
  const pending = ui.history?.records.splice(0) || [];
  for (const event of pending) {
    const detail = el("details", "record");
    detail.dataset.eventId = String(event.id);
    const title = event.kind === "reliability.blocked" && event.payload.reason === "unresolved_input"
      ? "指定文件未读到，已拦下其他查找" : recordLabels[event.kind];
    const summary = el("summary", "", `${title}${event.payload.name ? " · " + (toolNames[event.payload.name] || event.payload.name) : ""}`);
    summary.append(el("small", "", `#${event.id} · ${timeLabel(event.created_at)}`));
    detail.append(summary);
    const data = { ...event.payload };
    if (event.kind === "tool.returned" && data.image) {
      summary.prepend("桌面画面 · ");
      detail.addEventListener("toggle", () => {
        if (!detail.open || detail.querySelector("img")) return;
        const link = el("a", "desktop-preview");
        link.href = `/api/branches/${encodeURIComponent(event.branch_id)}/captures/${event.id}`;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        const image = el("img");
        image.alt = `前台窗口 · ${data.image.width} × ${data.image.height}`;
        image.addEventListener("error", () => link.replaceWith(el("p", "", "本地画面缺失或已变化。")));
        image.src = link.href;
        link.append(image);
        summary.after(link);
      });
    }
    // Raw responses remain downloadable; keep the inspector readable.
    if (data.raw_response) data.raw_response = "完整原始响应保存在下载记录中";
    detail.append(el("pre", "", event.kind === "file.written" ? event.payload.diff || "内容未发生变化" : JSON.stringify(data, null, 2)));
    if (event.kind === "file.written") {
      const restore = el("button", "text-button restore-button", "恢复到这次修改之前");
      restore.type = "button";
      restore.dataset.changeEvent = String(event.id);
      restore.addEventListener("click", async () => {
        const history = ui.history;
        try {
          await api(`/api/branches/${event.branch_id}/restore`, { event_id: event.id });
          if (history !== ui.history) return;
          await loadReport();
          if (history === ui.history) notice("已恢复文件，修改前后的历史记录均已保留。");
        } catch (error) { if (history === ui.history) showError(error); }
      });
      detail.append(restore);
      changes.append(detail);
    } else if (event.kind === "file.restored") changes.append(detail);
    else actions.append(detail);
    if (["agent.started", "agent.finished"].includes(event.kind)) {
      const download = el("button", "text-button", "下载子代理完整记录");
      download.type = "button";
      download.addEventListener("click", () => saveDownload(`/api/branches/${event.payload.branch_id}`, `child-${event.payload.task_id}.json`).catch(showError));
      detail.append(download);
    }
  }
  for (const [list, emptyText] of [[actions, "运行后，这里会显示真实执行记录。"], [changes, "文件写入后的修改预览会显示在这里。"]]) {
    if (!list.children.length) list.append(el("p", "empty-list", emptyText));
    else if (list.children.length > 1) list.querySelector(".empty-list")?.remove();
  }
}

function applyReportUpdates(history, updates) {
  const area = $(".content-area");
  const follow = area.scrollHeight - area.scrollTop - area.clientHeight < 140;
  $("#welcome").classList.add("hidden");
  $("#conversation").classList.remove("hidden");
  const messages = updates.events.filter((event) =>
    ["attachment.linked", "run.started", "model.partial"].includes(event.kind) ||
    event.kind === "reliability.paused" && event.payload.input_name ||
    event.kind === "tool.returned" && event.payload.executed === false ||
    event.kind === "message" && ["user", "assistant"].includes(event.payload.role)
  );
  const run = updates.events.findLast((event) => event.kind === "run.ended");
  const artifacts = updates.events.filter((event) => event.kind === "artifact.registered");
  for (const message of messages) history.messages.push(message);
  for (const artifact of artifacts) history.artifacts.set(artifact.payload.path, artifact);
  if (run) history.run = run.payload;
  if (messages.length || run) renderMessages(history.messages, history.run);
  if (run) renderSummary(history.run);
  if (artifacts.length) renderDeliveries(history.artifacts);
  const records = [...updates.events, ...updates.child_changes]
    .filter((event) => Object.hasOwn(recordLabels, event.kind))
    .sort((a, b) => a.id - b.id);
  for (const record of records) history.records.push(record);
  if (records.length && inspectorOpen()) renderRecords();
  if (!selectedRunning()) $("#live-message").classList.add("hidden");
  else {
    const latestStage = updates.events.findLast((e) => ["run.started", "model.started", "tool.started", "file.written", "agent.started", "agent.progress", "agent.finished", "reliability.diagnosing", "reliability.blocked", "reliability.paused"].includes(e.kind));
    if (latestStage) showStage(latestStage);
  }
  history.cursor = updates.cursor;
  setButtons();
  if (follow) area.scrollTop = area.scrollHeight;
}

async function loadReport() {
  const { branch, history } = ui;
  if (!branch) return;
  clearTimeout(ui.refresh);
  ui.refresh = null;
  history.dirty = true;
  if (!history.request) {
    history.request = (async () => {
      try {
        do {
          history.dirty = false;
          const updates = await api(`/api/branches/${branch}/updates?after_event=${history.cursor}`);
          if (history !== ui.history) return;
          applyReportUpdates(history, updates);
        } while (history.dirty);
      } catch (error) {
        if (history === ui.history) throw error;
      } finally {
        history.request = null;
      }
    })();
  }
  await history.request;
}

function switchTopicView(branch) {
  if (!running()) {
    $("#desktop-control").checked = false;
    desktopStatus();
  }
  ui.branch = branch;
  ui.history = { cursor: 0, messages: [], run: null, artifacts: new Map(), records: [], stageId: 0, request: null, dirty: false };
  clearTimeout(ui.refresh);
  ui.refresh = null;
  for (const id of ["messages", "deliveries", "action-records", "change-records"]) $("#" + id).replaceChildren();
  renderSummary(null);
  $("#conversation").classList.add("hidden");
  $("#welcome").classList.toggle("hidden", Boolean(branch));
  if (inspectorOpen()) renderRecords();
  clearLiveOutput();
  $("#sidebar").classList.remove("open");
  notice();
  renderTopics();
  setButtons();
}

async function selectBranch(branch) {
  switchTopicView(branch);
  const info = ui.state.branches.find((b) => b.id === branch);
  $("#topic-title").textContent = info?.title || "新话题";
  $("#topic-subtitle").textContent = info?.parent_id ? "历史分支 · 工作文件使用当前内容" : "所有消息与工具动作保存在本机";
  await loadReport();
  $(".content-area").scrollTop = $(".content-area").scrollHeight;
}

function newTopic() {
  switchTopicView(null);
  $("#topic-title").textContent = "新建话题";
  $("#topic-subtitle").textContent = "把想法变成看得见的成果";
  $("#goal").focus();
}

function openInspector(open) {
  if (open && typeof showBrowserPanel === "function") showBrowserPanel(false);
  $("#inspector").classList.toggle("hidden", !open);
  $("#inspector-toggle").setAttribute("aria-expanded", String(open));
  if (open) {
    renderRecords();
    setButtons();
  }
}

function scheduleReport() {
  if (!ui.refresh) ui.refresh = setTimeout(() => { ui.refresh = null; loadReport().catch(showError); }, 180);
}

function connectStream() {
  ui.stream?.close();
  let sequence = ui.state.sequence;
  let disconnected = false;
  ui.stream = new EventSource(`/api/stream?after=${ui.state.sequence}`);
  ui.stream.onopen = () => {
    $("#connection").classList.remove("offline");
    $("#connection span").textContent = "本地网关已连接";
    if (disconnected) {
      disconnected = false;
      refreshState().then(() => {
        if (ui.state.sequence < sequence) connectStream();
        return loadReport();
      }).catch(showError);
    }
  };
  ui.stream.onerror = () => {
    disconnected = true;
    clearLiveOutput();
    $("#connection").classList.add("offline");
    $("#connection span").textContent = "连接中断，正在重连";
  };
  ui.stream.onmessage = (message) => {
    const frame = JSON.parse(message.data);
    const missedFrames = frame.sequence > sequence + 1;
    sequence = frame.sequence;
    if (missedFrames) clearLiveOutput();
    if (missedFrames || frame.kind === "state") refreshState().then(loadReport).catch(showError);
    if (frame.kind === "error") notice(frame.payload.message);
    else if (frame.kind === "browser") {
      if (typeof refreshBrowser === "function") refreshBrowser().catch(showError);
      if (ui.branch) scheduleReport();
    }
    else if (frame.kind === "delta" && frame.payload.branch_id === ui.branch) {
      $("#live-message").classList.remove("hidden");
      $("#live-output").append(document.createTextNode(frame.payload.text));
      const area = $(".content-area");
      if (area.scrollHeight - area.scrollTop - area.clientHeight < 180) area.scrollTop = area.scrollHeight;
    } else if (frame.kind === "event") {
      const event = frame.payload;
      if (event.branch_id !== ui.branch) return;
      showStage(event);
      if (event.kind === "model.started" || (event.kind === "message" && event.payload.role === "assistant")) {
        clearLiveOutput();
      }
      scheduleReport();
    }
  };
}

function openSettings() {
  $("#sidebar").classList.remove("open");
  const form = $("#settings-form");
  for (const [key, value] of Object.entries(ui.state.settings)) {
    if (form.elements.namedItem(key)) form.elements.namedItem(key).value = typeof value === "boolean" ? String(value) : value ?? "";
  }
  form.elements.namedItem("api_key").value = "";
  $("#key-state").textContent = ui.state.settings.api_key_set ? "已保存密钥。留空可保留；密钥不会回显。" : "尚未保存密钥；服务不需要鉴权时可留空。";
  $("#probe-status").textContent = "";
  $("#settings-feedback").textContent = "";
  $("#settings-dialog").showModal();
}

function settingsPayload() {
  const { api_key_set, ...settings } = ui.state.settings;
  return { ...settings, api_key: null };
}

function openWorkspace() {
  $("#workspace-input").value = ui.state.settings.workspace;
  $("#workspace-feedback").textContent = "";
  $("#workspace-dialog").showModal();
}

function showError(error) { notice(error.message || String(error)); }

$("#run-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const prompt = $("#goal").value.trim();
  if (!prompt || running() || ui.busy || ui.uploading) return;
  ui.busy = true;
  notice();
  setButtons();
  try {
    const data = await api("/api/runs", { prompt, branch_id: ui.branch,
      desktop: $("#desktop-control").checked, attachment_ids: ui.attachments.map((f) => f.id) });
    $("#desktop-control").checked = false;
    desktopStatus();
    ui.attachments = [];
    if (typeof renderAttachments === "function") renderAttachments();
    $("#goal").value = "";
    $("#goal").style.height = "auto";
    await refreshState();
    await selectBranch(data.branch_id);
  } catch (error) { showError(error); }
  finally { ui.busy = false; setButtons(); }
});

$("#goal").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); $("#run-form").requestSubmit(); }
});
$("#goal").addEventListener("input", () => { $("#goal").style.height = "auto"; $("#goal").style.height = Math.min($("#goal").scrollHeight, 160) + "px"; });
$("#new-topic").addEventListener("click", newTopic);
$("#stop-run").addEventListener("click", () => api("/api/stop", {}).then(refreshState).then(loadReport).catch(showError));
$("#settings-trigger").addEventListener("click", openSettings);
$("#workspace-trigger").addEventListener("click", openWorkspace);
$("#choose-workspace").addEventListener("click", openWorkspace);
$("#example-task").addEventListener("click", () => { $("#goal").value = "创建 hello.txt，内容为 Hello ClearAct。读取核对后登记交付这个文件。"; $("#goal").focus(); });
$("#menu-toggle").addEventListener("click", () => $("#sidebar").classList.toggle("open"));
$("#inspector-toggle").addEventListener("click", () => openInspector($("#inspector").classList.contains("hidden")));
$("#inspector-close").addEventListener("click", () => openInspector(false));
$("#fork-topic").addEventListener("click", () => forkAt().catch(showError));
$("#export-history").addEventListener("click", () => saveDownload(`/api/branches/${ui.branch}`, `clearact-${ui.branch}.json`).catch(showError));
for (const kind of ["actions", "changes"]) $("#tab-" + kind).addEventListener("click", () => {
  for (const name of ["actions", "changes"]) {
    const active = name === kind;
    $("#tab-" + name).classList.toggle("active", active);
    $("#tab-" + name).setAttribute("aria-selected", String(active));
    $("#" + (name === "actions" ? "action" : "change") + "-records").classList.toggle("hidden", !active);
  }
});
for (const button of document.querySelectorAll("[data-close]")) button.addEventListener("click", () => $("#" + button.dataset.close).close());
$("#settings-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const payload = settingsPayload();
  for (const [key, value] of new FormData(event.currentTarget)) payload[key] = value;
  for (const key of ["context_tokens", "max_output_tokens", "temperature", "request_timeout_seconds", "run_timeout_seconds", "compact_threshold", "compact_target"]) payload[key] = Number(payload[key]);
  for (const key of ["auto_compact", "auto_continue"]) payload[key] = payload[key] === "true";
  payload.reasoning_effort = payload.reasoning_effort || null;
  try {
    await api("/api/settings", payload);
    await refreshState();
    $("#settings-dialog").close();
    notice("模型设置已保存在本机，下次任务会使用新配置。");
  } catch (error) { $("#settings-feedback").textContent = error.message; }
});
$("#workspace-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await api("/api/settings", { ...settingsPayload(), workspace: $("#workspace-input").value.trim() });
    await refreshState();
    newTopic();
    $("#workspace-dialog").close();
  } catch (error) { $("#workspace-feedback").textContent = error.message; }
});
$("#probe-model").addEventListener("click", async () => {
  $("#probe-model").disabled = true;
  $("#probe-status").textContent = "正在检测已保存的接口…";
  try {
    const data = await api("/api/model/probe", {});
    $("#probe-status").textContent = data.message;
    $("#model-options").replaceChildren(...data.models.map((model) => { const option = el("option"); option.value = model; return option; }));
  } catch (error) { $("#probe-status").textContent = error.message; }
  finally { $("#probe-model").disabled = false; }
});
$("#clear-key").addEventListener("click", async () => {
  try {
    await api("/api/settings", { ...settingsPayload(), clear_api_key: true });
    await refreshState();
    $("#key-state").textContent = "已清除本机保存的密钥。";
    $("#settings-form").elements.namedItem("api_key").value = "";
  } catch (error) { $("#settings-feedback").textContent = error.message; }
});

function setTheme(dark) {
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  $("#theme-toggle span:last-child").textContent = dark ? "切换浅色外观" : "切换深色外观";
  try { localStorage.setItem("clearact-theme", dark ? "dark" : "light"); } catch { /* Private contexts may disable storage. */ }
}
$("#theme-toggle").addEventListener("click", () => setTheme(document.documentElement.dataset.theme !== "dark"));
document.addEventListener("keydown", (event) => { if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") { event.preventDefault(); if (ui.state) newTopic(); } });
try { setTheme(localStorage.getItem("clearact-theme") === "dark"); } catch { setTheme(false); }
setButtons();
refreshState().then(async () => {
  const initial = ui.state.active_branch || ui.state.branches[0]?.id;
  if (initial) await selectBranch(initial);
  connectStream();
}).catch((error) => { showError(error); $("#connection").classList.add("offline"); $("#connection span").textContent = "网关未连接"; });
