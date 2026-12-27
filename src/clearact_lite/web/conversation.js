"use strict";

// One disclosure per user turn. Only expanded rows need formatted tool arguments.
function expandableText(label, text, className = "") {
  const detail = el("details", className);
  detail.append(el("summary", "", label));
  detail.addEventListener("toggle", () => {
    if (detail.open && !detail.querySelector(".detail-text")) detail.append(el("pre", "detail-text", text()));
  });
  return detail;
}

function startActivity() {
  const panel = el("details", "message-tools");
  const heading = el("summary");
  const counts = el("span");
  heading.append("执行过程", counts);
  const list = el("div", "tool-steps");
  panel.append(heading, list);
  $("#messages").append(panel);
  const activity = { panel, counts, list, steps: [], pending: new Map(), failed: 0, skipped: 0 };
  panel.addEventListener("toggle", () => {
    if (panel.open) for (const step of activity.steps) displayStep(list, step);
  });
  return activity;
}

function displayStep(list, step) {
  const {call, note, status} = step;
  if (!step.node) {
    if (note) list.append(el("div", "step-note", note));
    step.node = expandableText("", () => JSON.stringify(call, null, 2));
    list.append(step.node);
  }
  if (step.error && !step.node.querySelector(".step-error")) {
    step.node.firstChild.after(el("pre", "step-error", step.error));
  }
  const args = call.arguments || {};
  const target = args.path || args.task_id || args.action;
  const name = toolNames[call.name] || call.name;
  step.node.firstChild.textContent = name + (status ? `（${status}）` : "") + (target ? ` · ${target}` : "");
}

function updateActivity(activity, event) {
  const data = event.payload;
  if (event.kind === "message") {
    data.tool_calls.forEach((call, i) => {
      const step = { call, note: i ? "" : data.content, status: "等待结果" };
      activity.steps.push(step);
      activity.pending.set(call.id, step);
      if (activity.panel.open) displayStep(activity.list, step);
    });
  } else if (event.kind === "tool.returned") {
    const step = activity.pending.get(data.call_id);
    if (!step) return;
    activity.pending.delete(data.call_id);
    step.status = data.executed === false ? "未执行" : data.is_error ? "失败" : "";
    if (step.status) step.error = data.content;
    if (data.executed === false) activity.skipped++;
    else if (data.is_error) activity.failed++;
    if (step.node) displayStep(activity.list, step);
  } else {
    for (const step of activity.pending.values()) {
      step.status = "结果未知";
      if (step.node) displayStep(activity.list, step);
    }
  }
  const labels = [`${activity.steps.length} 次工具请求`];
  if (activity.failed) labels.push(`${activity.failed} 次失败`);
  if (activity.skipped) labels.push(`${activity.skipped} 次未执行`);
  if (activity.pending.size && event.kind === "run.ended") labels.push(`${activity.pending.size} 次结果未知`);
  activity.counts.textContent = labels.join(" · ");
}

function appendMessage(event, attached) {
  const user = event.payload.role === "user";
  const article = el("article", "message " + event.payload.role);
  const body = el("div", "message-body");
  body.append(el("div", "message-label", user ? "你" : "ClearAct"));
  const text = el("div", "message-text");
  renderText(text, attached ? attached.prompt : event.payload.content);
  body.append(text);
  if (attached) {
    const files = el("div", "message-attachments");
    for (const file of attached.files) files.append(el("span", "attachment-pill", `▤ ${file.name}`));
    body.append(files);
  }
  const branch = el("button", "text-button branch-button", "从这里创建分支");
  branch.type = "button";
  branch.addEventListener("click", () => forkAt(event.id).catch(showError));
  body.querySelector(".message-label").append(branch);
  article.append(el("div", "avatar", user ? "你" : "✦"), body);
  $("#messages").append(article);
}

// History is already cursor-based. Appending only new events keeps selections and disclosures intact.
function appendConversation(history, events) {
  for (const event of events) {
    const data = event.payload;
    if (event.kind === "attachment.linked") history.attachment = data;
    else if (event.kind === "message" && data.role === "user") {
      appendMessage(event, history.attachment);
      history.attachment = history.activity = history.pause = null;
      renderSummary(null);
    } else if (event.kind === "message" && data.role === "assistant") {
      if (data.tool_calls?.length) updateActivity(history.activity ??= startActivity(), event);
      else appendMessage(event);
    } else if (event.kind === "tool.returned" && history.activity) {
      updateActivity(history.activity, event);
    } else if (event.kind === "reliability.paused" && data.input_name) {
      const pause = el("article", "message assistant input-paused");
      const body = el("div", "message-body");
      body.append(el("div", "message-label", "文件读取已暂停"), el("div", "message-text", data.reason));
      pause.append(el("div", "avatar", "！"), body);
      $("#messages").append(pause);
      history.pause = pause;
    } else if (event.kind === "model.partial" && data.content) {
      $("#messages").append(expandableText("查看中断前的输出", () => data.content, "partial-output"));
    } else if (event.kind === "run.ended") {
      if (history.activity) updateActivity(history.activity, event);
      renderSummary(data, history.pause);
    }
  }
}

function runHint(run) {
  if (run.status === "context_limit") return "本轮内容超出容量。可以缩小本次范围，或检查模型的上下文设置。";
  if (run.status === "output_limit") return "单次输出达到上限。可以让模型分段继续。";
  if (run.error?.startsWith("Recovery paused:")) return "进展停滞，已保存断点。请补充信息或换个方法继续。";
  if (run.error?.startsWith("ConnectError:")) return "无法连接模型。请检查本地服务是否已启动，以及模型设置中的地址。";
  if (/^(ConnectTimeout|ReadTimeout|TimeoutError):/.test(run.error)) return "等待超时。请检查服务状态和已完成的操作。";
  if (run.status === "failed") return "请展开查看原因，已完成的步骤可在执行记录中核对。";
  return "";
}

function renderSummary(run, pause) {
  const summary = $("#run-summary");
  summary.replaceChildren();
  summary.classList.toggle("hidden", !run);
  if (!run) return;
  summary.append(el("span", "", statuses[run.status] || run.status), el("span", "", `${run.elapsed_seconds} 秒`));
  const usage = el("details", "run-usage");
  usage.append(el("summary", "", "用量"), el("span", "", `${run.model_calls} 次模型调用 · 输入 ${run.usage.input_tokens ?? "未知"} / 输出 ${run.usage.output_tokens ?? "未知"} token`));
  summary.append(usage);
  const hint = !pause && runHint(run);
  if (hint) summary.append(run.error ? expandableText(hint, () => run.error, "run-error") : el("span", "run-error", hint));
}
