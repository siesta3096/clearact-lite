"""Isolated PDF and missing-file checks. Replay only old offsets against synthetic text."""

import argparse
import asyncio
import json
import secrets
import sqlite3
from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from playwright.async_api import async_playwright, expect
from verify_browser_handoff import MeasuredProvider, save
from verify_capabilities import credentials
from verify_frontend import LocalServer, send, wait_finished

from clearact_lite.bootstrap import build_application
from clearact_lite.core.contracts import Message, ModelReply, ToolCall
from clearact_lite.gateway.server import create_app
from clearact_lite.settings import Settings


def workspace_for(folder):
    workspace = folder / "game"
    (workspace / "js").mkdir(parents=True, exist_ok=False)
    (workspace / "js/map.js").write_text("// unrelated game assets\n" * 900, encoding="utf-8")
    (workspace / "index.html").write_text("<title>Unrelated game</title>", encoding="utf-8")
    return workspace


async def live(root, case):
    folder = root / case
    workspace = workspace_for(folder)
    file = folder / "指定 文件" / "网络实验操作与验收指南.pdf"
    file.parent.mkdir()
    code = str(secrets.randbelow(900000) + 100000)
    missing = case == "missing"
    if not missing:
        detail = ""
        if case == "long":
            detail = "".join(
                f"<p>实验组 {i}。路由器网段 10.23.{i}.0/24，"
                "记录地址分配、默认网关和测试结果。核实相邻路由器状态。填写实验报告并附连通性截图。</p>"
                for i in range(1, 181)
            )
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(channel="msedge", headless=True)
            page = await browser.new_page()
            await page.set_content(
                f'<meta charset="utf-8"><h1>{file.stem}</h1>'
                "<p>实验内容为配置路由器与测试连通性。提交路由表截图和实验报告。</p>"
                f"{detail}<p>提交编号 {code}</p>"
            )
            await page.pdf(path=str(file))
            await browser.close()
    settings = replace(credentials(workspace), run_timeout_seconds=120, max_output_tokens=1536)
    if urlsplit(settings.base_url).hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("Only a local model may be used")
    provider = MeasuredProvider(settings)
    app = build_application(settings, provider)
    branch = app.fork()
    try:
        request = "看看这个先" if case != "long" else "请读完整份指南，告诉我实验内容和最后的提交编号。"
        result = await app.run(f'"{file}"{request}', branch, desktop=False)
        events = app.events(branch)
        executed = [e.payload for e in events if e.kind == "tool.started" and e.payload["executed"]]
        receipts = [e.payload for e in events if e.kind == "tool.returned" and e.payload["executed"]]
        only_target = bool(executed) and all(
            e["name"] == "document_read" and Path(e["arguments"]["path"]) == file for e in executed
        )
        spans = [r["read_span"] for r in receipts if "read_span" in r]
        if missing:
            correct = all(r["is_error"] for r in receipts) and any(
                word in result.answer for word in ("无法", "失败", "不存在", "找不到", "未找到", "上传")
            )
        else:
            correct = any(not r["is_error"] and code in r["content"] for r in receipts) and code in result.answer
            if case == "long":
                correct = (
                    correct and len(spans) >= 3 and spans[0]["start"] == 0
                    and all(a["end"] == b["start"] for a, b in zip(spans, spans[1:], strict=False))
                    and json.loads(receipts[-1]["content"])["eof"]
                )
        summary = {
            **asdict(result), "model": settings.model,
            "executed": [e["name"] for e in executed], "expected_code": None if missing else code,
            "blocked": [e.payload.get("reason") for e in events if e.kind == "reliability.blocked"],
            "ranges": [[span["start"], span["end"]] for span in spans],
            "passed": result.status == "finished" and only_target and correct,
        }
        save(folder / "result.json", summary)
        return summary
    finally:
        save(folder / "report.json", app.report(branch))
        save(folder / "usage.json", provider.calls)
        await app.aclose()


async def replay(root, database):
    folder = root / "ranges"
    workspace = workspace_for(folder)
    with sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True) as original:
        original.execute("PRAGMA query_only = ON")
        rows = original.execute(
            "SELECT id, payload FROM events WHERE branch = (SELECT branch FROM events WHERE id = :last) "
            "AND kind='tool.started' AND id BETWEEN :first AND :last ORDER BY id",
            {"first": 1559, "last": 2179},
        )
        calls = []
        for index, payload in rows:
            data = json.loads(payload)
            if data["name"] == "file_read" and Path(data["arguments"]["path"]).name == "map.js":
                args = data["arguments"]
                calls.append((index, {k: args[k] for k in ("offset", "limit") if k in args}))
    if len(calls) != 61:
        raise ValueError("Original map.js trace unavailable")
    save(folder / "ranges.json", calls)

    class Replay:
        def __init__(self):
            self.remaining = iter(calls)

        async def complete(self, messages, tools, on_delta):
            event_id, offsets = next(self.remaining)
            call = ToolCall(f"source-{event_id}", "file_read", {"path": "js/map.js", **offsets})
            return ModelReply(Message("assistant", tool_calls=(call,)), "tool_calls")

    app = build_application(Settings(workspace, context_tokens=100096), Replay())
    try:
        result = await app.run("Replay previous read ranges against synthetic content", desktop=False)
        save(folder / "report.json", app.report(result.branch_id))
        summary = {
            "mode": "offline offsets, no model", "previous_reads": len(calls), "current_reads": result.model_calls,
            "passed": result.status == "stopped" and result.model_calls < len(calls)
            and any(e.kind == "reliability.paused" for e in app.events(result.branch_id)),
        }
        save(folder / "result.json", summary)
        return summary
    finally:
        await app.aclose()


async def pause_ui(root):
    folder = root / "pause-ui"
    workspace = workspace_for(folder)
    missing = folder / "不存在的指南.pdf"

    class RedirectingProvider:
        async def complete(self, messages, tools, on_delta):
            index = sum(m.role == "tool" for m in messages)
            call = (
                ToolCall("read", "document_read", {"path": str(missing)})
                if not index else ToolCall(f"list-{index}", "file_list", {})
            )
            return ModelReply(Message("assistant", tool_calls=(call,)), "tool_calls")

    service = create_app(Settings(workspace), folder / "config.json", lambda _: RedirectingProvider())
    async with LocalServer(service) as server, async_playwright() as pw:
        browser = await pw.chromium.launch(channel="msedge", headless=True)
        page = await browser.new_page()
        await page.goto(server.url)
        await expect(page.locator("#send")).to_be_enabled()
        await send(page, f'"{missing}"看看这个先')
        await wait_finished(page)
        pause = page.locator("#messages .input-paused")
        await expect(pause).to_contain_text(missing.name)
        await expect(pause).to_contain_text("上传文件")
        await page.reload()
        await expect(pause).to_have_count(1)
        await expect(pause).to_be_in_viewport(ratio=0.95)
        activity = page.locator("#messages .message-tools")
        await expect(activity).to_have_count(1)
        await expect(activity.locator("> summary")).to_contain_text("2 次未执行")
        await activity.locator("> summary").click()
        await expect(activity.locator("summary").filter(has_text="浏览文件夹（未执行）")).to_have_count(2)
        await page.screenshot(path=str(folder / "pause.png"))
        await browser.close()
    return {"passed": True, "mode": "Edge with scripted redirects, no model"}


async def main(history):
    folder = Path(__file__).resolve().parents[1] / "records/evals/2026-12-22-document-inputs"
    folder /= datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    folder.mkdir(parents=True, exist_ok=False)
    print(folder, flush=True)
    checks = [(case, live(folder, case)) for case in ("pdf", "missing", "long")]
    if history:
        checks.append(("ranges", replay(folder, history)))
    checks.append(("pause-ui", pause_ui(folder)))
    results = {}
    for name, run in checks:
        try:
            results[name] = await run
        except Exception as exc:
            results[name] = {"passed": False, "error": f"{type(exc).__name__}: {exc}"}
        save(folder / "summary.json", results)
        print(name, json.dumps(results[name], ensure_ascii=False), flush=True)
    return all(s["passed"] for s in results.values())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--history", type=Path)
    raise SystemExit(0 if asyncio.run(main(parser.parse_args().history)) else 1)
