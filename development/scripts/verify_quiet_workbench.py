"""Compare a saved workbench with the current one using Edge, a real gateway and scripted model output."""

import argparse
import asyncio
import hashlib
import json
import threading
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4

from playwright.async_api import async_playwright, expect
from verify_frontend import LocalServer, send, state, wait_finished

from clearact_lite.core.contracts import Message, ModelReply, ToolCall, Usage
from clearact_lite.gateway import server
from clearact_lite.settings import Settings

FILES = [f"清单{i:02}.txt" for i in range(1, 25)]
PROMPT = "请依次读取清单 01 到 24 的文件，核对每份清单的编号。"
DRAFT = "下一步请整理表格。"
ANSWER = "已读取 24 份清单，编号从 01 到 24，全部连续。"
STEPS = "#messages details.message-tools"


class ReadingProvider:
    """Pause twice so browser actions happen at known points regardless of machine speed."""

    def __init__(self):
        self.calls = 0
        self.gates = {n: threading.Event() for n in (16, 23)}

    async def complete(self, messages, tools, on_delta):
        index = self.calls
        self.calls += 1
        text = f"我正在核对第 {index + 1:02} 份清单的编号。" if index < len(FILES) else ANSWER
        on_delta(text[:9])
        if index in self.gates:
            async with asyncio.timeout(40):
                while not self.gates[index].is_set():
                    await asyncio.sleep(0.05)
        await asyncio.sleep(0.08)
        on_delta(text[9:])
        await asyncio.sleep(0.08)
        if index == len(FILES):
            return ModelReply(Message("assistant", text), "stop", Usage())
        call = ToolCall(uuid4().hex, "file_read", {"path": FILES[index]})
        return ModelReply(Message("assistant", text, tool_calls=(call,)), "tool_calls", Usage())


async def measure(page):
    return await page.evaluate("""() => {
        const area = document.querySelector('.content-area'), box = area.getBoundingClientRect();
        const messages = document.querySelector('#messages'), bounds = messages.getBoundingClientRect();
        const steps = messages.querySelector('details.message-tools');
        const list = steps?.open ? messages.querySelector('.tool-steps') : null;
        const overlap = Math.min(box.bottom, bounds.bottom) - Math.max(box.top, bounds.top);
        return {
            articles: messages.querySelectorAll('article').length,
            groups: messages.querySelectorAll('details.message-tools').length,
            expanded: steps?.open ?? null,
            message_height: Math.round(bounds.height),
            visible_height: Math.max(0, Math.round(overlap)),
            steps_overflow: list ? list.scrollHeight - list.clientHeight : null,
            steps_scroll_top: list?.scrollTop ?? null,
            viewport_height: area.clientHeight, scroll_height: area.scrollHeight,
            overflow: area.scrollHeight - area.clientHeight, scroll_top: area.scrollTop,
            horizontal_overflow: document.documentElement.scrollWidth - window.innerWidth,
            messages_top: Math.round(bounds.top - box.top)
        };
    }""")


async def inspect_running(page, provider, root, result, baseline):
    goal, steps = page.locator("#goal"), page.locator(STEPS)
    for count in provider.gates:
        async with asyncio.timeout(20):
            while provider.calls <= count:
                await asyncio.sleep(0.05)
        if baseline:
            await expect(page.locator("#messages")).to_contain_text(f"第 {count:02} 份")
        else:
            await expect(steps.locator(":scope > summary")).to_contain_text(f"{count} 次工具请求")
        if count == 16:
            result["running"] = await measure(page)
            result["draft_enabled"] = await goal.is_enabled()
            preview = page.locator("#live-output")
            await expect(preview).to_contain_text("第 17")
            result["live_default_hidden"] = await preview.is_hidden()
            await page.screenshot(path=root / "desktop-running.png")
            if not baseline:
                assert result["running"]["expanded"] is False
                assert result["live_default_hidden"]
                await page.locator("#toggle-live").click()
                await expect(preview).to_be_visible()
                result["live_open_text"] = await preview.inner_text()
                assert "第 17" in result["live_open_text"]
                await page.screenshot(path=root / "desktop-live.png")
                await page.locator("#toggle-live").click()
                await expect(preview).to_be_hidden()
                await goal.fill(DRAFT)
                await goal.press("Enter")
                await expect(goal).to_have_value(DRAFT)
                assert (await state(page))["active_branch"]
                await steps.locator(":scope > summary").click()
                await expect(steps.locator(".step-note")).to_have_count(count)
                for text in ("读取文件", FILES[0], "我正在核对第 01 份"):
                    assert text in await steps.inner_text(), text
                await steps.locator(".tool-steps").evaluate("list => list.scrollTop = 93")
            await page.set_viewport_size({"width": 1440, "height": 570})
            await page.locator(".content-area").evaluate("area => area.scrollTo({top: 35, behavior: 'instant'})")
        result[f"readback_{count}"] = await measure(page)
        await page.screenshot(path=root / f"desktop-running-{count}.png")
        provider.gates[count].set()
    if not baseline:
        before, after = result["readback_16"], result["readback_23"]
        assert after["expanded"] and before["overflow"] > 67
        assert before["steps_overflow"] > 93 and before["steps_scroll_top"] == after["steps_scroll_top"] == 93
        assert abs(before["messages_top"] - after["messages_top"]) <= 2


async def inspect_finished(page, root, result, baseline):
    await wait_finished(page)
    await expect(page.locator("#messages")).to_contain_text(ANSWER)
    result["draft_preserved"] = await page.locator("#goal").input_value() == DRAFT
    result["stream_changes"] = await page.evaluate("window.streamChanges")
    branch = await page.locator(".topic.active").get_attribute("data-branch-id")
    data = await page.evaluate("id => fetch('/api/branches/'+id+'/updates').then(r=>r.json())", branch)
    events = data["events"]
    reads = [e["payload"] for e in events if e["kind"] == "tool.started"]
    good = {
        e["payload"]["call_id"]
        for e in events
        if e["kind"] == "tool.returned" and not e["payload"]["is_error"] and e["payload"].get("executed", True)
    }
    result["successful_reads"] = len([e for e in reads if e["name"] == "file_read" and e["call_id"] in good])
    assert result["successful_reads"] == len(FILES) == len(reads)
    assert [e["arguments"]["path"] for e in reads] == FILES
    assert sum(e["kind"] == "run.started" for e in events) == 1
    assert result["stream_changes"] > 0
    if not baseline:
        assert result["draft_preserved"]
    for label, size in (("desktop", (1440, 960)), ("mobile", (390, 844))):
        await page.set_viewport_size({"width": size[0], "height": size[1]})
        await page.reload()
        await expect(page.locator("#connection span")).to_have_text("本地网关已连接")
        if not await page.locator(".topic.active").count():
            await page.locator(".topic").first.click()
        await expect(page.locator("#messages")).to_contain_text(ANSWER)
        await page.locator(".content-area").evaluate(
            "area => area.scrollTo({top: area.scrollHeight, behavior:'instant'})"
        )
        metrics = result[label] = await measure(page)
        await page.screenshot(path=root / f"{label}-default.png")
        if not baseline:
            assert (metrics["articles"], metrics["groups"], metrics["expanded"]) == (2, 1, False)
            assert metrics["visible_height"] == metrics["message_height"] and not metrics["horizontal_overflow"]
            await expect(page.locator("#messages article.user")).to_contain_text(PROMPT)
            await expect(page.locator("#messages article.assistant")).to_contain_text(ANSWER)
            steps = page.locator(STEPS)
            await steps.locator(":scope > summary").click()
            await expect(steps.locator(".step-note")).to_have_count(len(FILES))
            text = await steps.inner_text()
            assert all(name in text for name in FILES)
            assert text.count("读取文件") >= len(FILES)
            await page.screenshot(path=root / f"{label}-expanded.png")


async def check(root: Path, assets: Path, baseline: bool, result: dict):
    workspace = root / "workspace"
    workspace.mkdir()
    for index, name in enumerate(FILES, 1):
        (workspace / name).write_text(f"编号 {index:02}", encoding="utf-8")
    provider = ReadingProvider()
    app = server.create_app(Settings(workspace), root / "config.json", lambda _: provider)
    async with LocalServer(app) as gateway, async_playwright() as pw:
        browser = await pw.chromium.launch(channel="msedge", headless=True)
        page = await browser.new_page(viewport={"width": 1440, "height": 960})
        result.update(
            browser=browser.version,
            js_errors=[],
            requests=[],
            app=hashlib.sha256((assets / "app.js").read_bytes()).hexdigest(),
        )
        page.on("pageerror", lambda error: result["js_errors"].append(str(error)))
        page.on("console", lambda event: result["js_errors"].append(event.text) if event.type == "error" else None)
        page.on("request", lambda r: result["requests"].append(urlsplit(r.url).path) if r.method == "POST" else None)
        try:
            await page.goto(gateway.url)
            await expect(page.locator("#connection span")).to_have_text("本地网关已连接")
            await page.evaluate("""() => {
                window.streamChanges = 0;
                new MutationObserver(() => {
                    if (document.querySelector('#live-output').textContent) window.streamChanges++;
                }).observe(document.querySelector('#live-output'), {childList:true, subtree:true, characterData:true});
            }""")
            await send(page, PROMPT)
            await inspect_running(page, provider, root, result, baseline)
            await inspect_finished(page, root, result, baseline)
            assert len(result["requests"]) == 1 and not result["js_errors"]
        except Exception:
            await page.screenshot(path=root / "failure.png")
            raise
        finally:
            for gate in provider.gates.values():
                gate.set()
            result["scripted_calls"] = provider.calls
            await browser.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, help="Folder containing a saved copy of the original web assets")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    label = "before" if args.baseline else "after"
    root = args.output / (label + datetime.now().strftime("-%Y%m%d-%H%M%S-%f"))
    root.mkdir(parents=True)
    print(root)
    assets = args.baseline or server.ASSETS
    result = {"provider": "scripted", "real_model": False, "usage": None, "passed": False}
    try:
        with patch.object(server, "ASSETS", assets):
            asyncio.run(check(root, assets, bool(args.baseline), result))
        result["passed"] = True
    except Exception as exc:
        result["failure"] = str(exc)[:500]
        raise
    finally:
        report = json.dumps(result, indent=2, ensure_ascii=False)
        (root / "result.json").write_text(report + "\n", encoding="utf-8")
        print(report)


if __name__ == "__main__":
    main()
