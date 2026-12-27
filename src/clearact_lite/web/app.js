"use strict";

const $ = (selector) => document.querySelector(selector);
const token = $('meta[name="clearact-token"]').content;
const ui = { state: null, stateRequested: 0, stateApplied: 0, branch: null, history: null, stream: null,
  refresh: null, busy: false, attachments: [], uploading: false, drafts: new Map(), live: null };
const statuses = { ready: "待开始", finished: "本轮已结束", stopped: "已停止", failed: "运行失败", interrupted: "记录中断", context_limit: "上下文已达上限", output_limit: "输出已达上限" };
const toolNames = { file_read: "读取文件", file_write: "写入文件", file_list: "浏览文件夹", document_read: "读取文档", history_read: "读取历史", artifact_register: "登记交付", browser_open: "打开浏览器", browser_read: "读取网页", browser_action: "操作浏览器", mcp_list_tools: "发现 MCP 工具", mcp_call_tool: "调用 MCP 工具" };
Object.assign(toolNames, { file_edit: "分段编辑文件", task_plan: "保存文件计划", agent_task: "运行子代理", task_checkpoint: "保存工作断点" });
const recordLabels = {
  "run.started": "开始运行", "run.ended": "本轮结果", "model.started": "请求模型", "model.returned": "模型响应与用量",
  "context.projected": "本次请求用量估算", "file.written": "文件已写入", "file.restored": "文件已恢复",
  "tool.started": "工具开始", "tool.returned": "工具返回", "tool.exception": "工具异常",
  "attachment.linked": "本轮附件", "browser.manual": "用户操作浏览器", "browser.action": "模型操作浏览器",
  "context.compacted": "上下文已压缩", "capacity.continuation": "容量断点续跑", "task.plan": "文件与任务计划",
  "task.checkpoint": "工作断点", "task.handoff": "接口与未完成事项交接", "browser.diagnostic": "浏览器原始错误",
  "agent.started": "子代理开始", "agent.finished": "子代理结果", "reliability.updated": "执行状态",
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
function syncLiveOutput(close = false) {
  // Keep just the active call in memory. Its text node can be detached while viewing another topic.
  const preview = $("#live-output");
  if (ui.live && ui.live.branch === ui.branch) preview.replaceChildren(ui.live.text);
  else preview.replaceChildren();
  if (close || !selectedRunning()) $("#toggle-live").setAttribute("aria-expanded", "false");
  $("#live-message").classList.toggle("hidden", $("#toggle-live").getAttribute("aria-expanded") !== "true");
}
function clearLiveOutput() {
  ui.live = null;
  syncLiveOutput();
}
function showStage(event) {
  if (event.id <= ui.history.stageId) return;
  const data = event.payload;
  const labels = {
    "run.started": "准备中", "model.started": "正在处理", "tool.started": toolNames[data.name] || data.name,
    "agent.started": "子任务进行中", "agent.progress": "子任务进行中", "agent.finished": "正在整合结果",
    "context.compacted": "已整理上下文", "capacity.continuation": "正在从断点继续",
    "reliability.diagnosing": "正在排查问题", "reliability.blocked": "已拦截重复操作",
    "reliability.paused": "已保存断点", "run.ended": statuses[data.status],
  };
  let label = labels[event.kind];
  if (!label) return;
  if (event.kind === "tool.started" && data.executed === false) label = "操作未执行";
  if (event.kind === "agent.progress" && data.task_id) label += " · " + data.task_id;
  ui.history.stageId = event.id;
  clearTimeout(ui.history.stageTimer);
  // Skip fleeting transitions during fast batches. The stop button remains available throughout.
  ui.history.stageTimer = setTimeout(() => {
    if (selectedRunning() && $("#stage-label").textContent !== label) $("#stage-label").textContent = label;
  }, 220);
}
function atBottom(area) {
  return area.scrollHeight - area.scrollTop - area.clientHeight < 32;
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
  $("#goal").readOnly = ui.busy;
  $("#goal").placeholder = active ? "可以先写下一条消息，待本轮结束后发送…" : "告诉 ClearAct，你希望完成什么…";
  $(".keyboard-hint").textContent = active ? "可先起草" : "Enter 发送";
  for (const id of ["settings-trigger", "workspace-trigger", "choose-workspace", "fork-topic"]) {
    $("#" + id).disabled = active || ui.uploading || !ui.state || (id === "fork-topic" && !ui.branch);
  }
  $("#export-history").disabled = !ui.branch;
  $("#stage").classList.toggle("hidden", !active);
  if (active && !selectedRunning()) $("#stage-label").textContent = "另一个话题正在运行";
  $("#toggle-live").textContent = active && !selectedRunning() ? "查看任务" : "实时输出";
  if (!active) clearLiveOutput();
  for (const button of document.querySelectorAll(".branch-button,.restore-button")) button.disabled = active;
  $("#attach-files").disabled = active || ui.busy || ui.uploading || !ui.state;
  $("#new-topic").disabled = !ui.state;
  $("#browser-toggle").disabled = !ui.state;
  $("#mcp-trigger").disabled = !ui.state;
  for (const button of document.querySelectorAll(".config-action,.attachment-remove")) button.disabled = active || ui.busy || ui.uploading;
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
    ui.drafts.clear();
    $("#goal").value = "";
    $("#goal").style.height = "auto";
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
  const history = ui.history;
  const data = await api(`/api/branches/${ui.branch}/fork`, { at_event: eventId });
  await refreshState();
  if (history !== ui.history) return;
  await selectBranch(data.branch_id);
  if (ui.branch === data.branch_id) notice("已创建对话分支，原话题保留。工作区文件保持当前内容。");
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

function trackDeliveries(artifacts, events) {
  let changed = false;
  for (const {kind, id, payload} of events) {
    if (!["artifact.registered", "file.written", "file.restored"].includes(kind)) continue;
    const path = payload.path;
    let item = artifacts.get(path);
    if (kind === "artifact.registered") {
      if (!item) {
        item = {versions: new Map()};
        artifacts.set(path, item);
      }
      item.current = payload.sha256;
      item.latest = {id, payload};
      item.versions.set(item.current, item.latest);
    } else if (item) {
      item.current = kind === "file.written" ? payload.after_hash : payload.restored_hash;
    } else continue;
    changed = true;
  }
  if (changed) renderDeliveries(artifacts);
}

function renderDeliveries(artifacts) {
  const list = $("#deliveries");
  list.replaceChildren();
  if (!artifacts.size) return;
  list.append(el("p", "delivery-caption", "交付文件 · 按话题记录显示，下载时核对工作区文件"));
  for (const item of artifacts.values()) {
    const event = item.versions.get(item.current);
    const data = (event || item.latest).payload;
    const card = el("div", "delivery");
    card.append(el("div", "delivery-icon", "▤"));
    const copy = el("div");
    copy.append(el("b", "", data.path), el("small", "", `${data.bytes} 字节 · SHA256 ${data.sha256.slice(0, 10)}…`));
    const download = el("button", "text-button", event ? "下载 ↓" : "不可下载");
    download.type = "button";
    if (event) {
      download.addEventListener("click", () => saveDownload(`/api/branches/${ui.branch}/files/${event.id}`, data.path.split(/[\\/]/).pop()).catch(showError));
    } else {
      download.disabled = true;
      const reason = item.current === null ? "已撤销文件创建" : "文件已变化，当前版本未登记";
      copy.querySelector("small").prepend(reason + " · 登记时 ");
    }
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
    detail.addEventListener("toggle", () => {
      if (!detail.open || detail.querySelector("pre")) return;
      const text = event.kind === "file.written" ? data.diff || "内容未发生变化" : JSON.stringify(data, null, 2);
      detail.insertBefore(el("pre", "", text), detail.querySelector("button"));
    });
    if (event.kind === "file.written") {
      const restore = el("button", "text-button restore-button", "恢复到这次修改之前");
      restore.type = "button";
      restore.dataset.changeEvent = String(event.id);
      restore.addEventListener("click", async () => {
        const history = ui.history;
        try {
          await api(`/api/branches/${event.restoreBranch || event.branch_id}/restore`, { event_id: event.id });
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
  const follow = atBottom(area);
  $("#welcome").classList.add("hidden");
  $("#conversation").classList.remove("hidden");
  appendConversation(history, updates.events);
  const events = [...updates.events, ...updates.child_changes].sort((a, b) => a.id - b.id);
  trackDeliveries(history.artifacts, events);
  // Inherited writes belong to the selected timeline. Delegated writes live in a separate child journal.
  const children = new Set(updates.child_changes);
  for (const event of events) {
    if (!Object.hasOwn(recordLabels, event.kind)) continue;
    if (event.kind === "file.written" && !children.has(event)) {
      history.records.push({...event, restoreBranch: updates.branch_id});
    } else history.records.push(event);
  }
  if (history.records.length && inspectorOpen()) renderRecords();
  if (selectedRunning()) {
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
  if (ui.branch !== branch) {
    const goal = $("#goal");
    // Unsent drafts stay in this tab, including uploads that belong to that draft.
    if (goal.value || ui.attachments.length || ui.uploading) {
      ui.drafts.set(ui.branch, { text: goal.value, attachments: ui.attachments });
    } else ui.drafts.delete(ui.branch);
    const draft = ui.drafts.get(branch);
    ui.drafts.delete(branch);
    goal.value = draft?.text || "";
    goal.style.height = "auto";
    if (goal.value) goal.dispatchEvent(new Event("input"));
    ui.attachments = draft?.attachments || [];
    if (typeof renderAttachments === "function") renderAttachments();
  }
  if (!running()) {
    $("#desktop-control").checked = false;
    desktopStatus();
  }
  clearTimeout(ui.history?.stageTimer);
  $("#stage-label").textContent = "正在处理";
  ui.branch = branch;
  ui.history = { cursor: 0, artifacts: new Map(), records: [], stageId: 0, request: null, dirty: false };
  clearTimeout(ui.refresh);
  ui.refresh = null;
  for (const id of ["messages", "deliveries", "action-records", "change-records"]) $("#" + id).replaceChildren();
  renderSummary(null);
  $("#conversation").classList.add("hidden");
  $("#welcome").classList.toggle("hidden", Boolean(branch));
  if (inspectorOpen()) renderRecords();
  syncLiveOutput(true);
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
    else if (frame.kind === "delta") {
      if (frame.payload.branch_id !== ui.branch && frame.payload.branch_id !== ui.state.active_branch) return;
      if (ui.live?.branch !== frame.payload.branch_id) {
        ui.live = {branch: frame.payload.branch_id, text: document.createTextNode("")};
        syncLiveOutput();
      }
      const preview = $("#live-output");
      const follow = ui.live.branch === ui.branch && !$("#live-message").classList.contains("hidden") && atBottom(preview);
      ui.live.text.appendData(frame.payload.text);
      if (follow) preview.scrollTop = preview.scrollHeight;
    } else if (frame.kind === "event") {
      const event = frame.payload;
      if (ui.live?.branch === event.branch_id && (event.kind === "model.started" || event.kind === "run.ended" ||
          (event.kind === "message" && event.payload.role === "assistant"))) {
        clearLiveOutput();
      }
      if (event.branch_id !== ui.branch) return;
      showStage(event);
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

function showError(error) {
  const message = error.message || String(error);
  const hints = {
    "Current file differs from recorded output; restore refused": "文件已被改动。为保留当前内容，本次没有恢复。请先查看文件修改记录。",
    "File changed after registration; inspect or register its current version": "文件和交付时的版本不同。请核对当前文件后重新登记交付。",
    "Snapshot checksum mismatch": "快照校验失败，未恢复文件。",
    "Failed to fetch": "工作台暂时无法连接。请检查本地网关，重新连接后再核对任务进度。",
  };
  notice(hints[message] || message);
}

$("#run-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const prompt = $("#goal").value.trim();
  if (!prompt || running() || ui.busy || ui.uploading) return;
  const {branch, history, attachments} = ui;
  ui.busy = true;
  notice();
  setButtons();
  try {
    const data = await api("/api/runs", { prompt, branch_id: branch,
      desktop: $("#desktop-control").checked, attachment_ids: attachments.map((f) => f.id) });
    if (ui.attachments === attachments) {
      $("#desktop-control").checked = false;
      desktopStatus();
      ui.attachments = [];
      if (typeof renderAttachments === "function") renderAttachments();
      $("#goal").value = "";
      $("#goal").style.height = "auto";
    } else if (ui.drafts.get(branch)?.attachments === attachments) ui.drafts.delete(branch);
    await refreshState();
    if (history !== ui.history) return;
    if (ui.branch === data.branch_id) {
      $(".content-area").scrollTop = $(".content-area").scrollHeight;
      await loadReport();
    } else await selectBranch(data.branch_id);
  } catch (error) { showError(error); }
  finally { ui.busy = false; setButtons(); }
});

$("#goal").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) { event.preventDefault(); $("#run-form").requestSubmit(); }
});
$("#goal").addEventListener("input", () => { $("#goal").style.height = "auto"; $("#goal").style.height = Math.min($("#goal").scrollHeight, 160) + "px"; });
$("#new-topic").addEventListener("click", newTopic);
$("#toggle-live").addEventListener("click", () => {
  if (running() && !selectedRunning()) return selectBranch(ui.state.active_branch).catch(showError);
  const open = $("#toggle-live").getAttribute("aria-expanded") !== "true";
  $("#toggle-live").setAttribute("aria-expanded", String(open));
  $("#live-message").classList.toggle("hidden", !open);
  $("#live-output").scrollTop = $("#live-output").scrollHeight;
});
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
