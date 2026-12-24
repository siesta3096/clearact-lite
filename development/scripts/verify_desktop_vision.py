"""Exercise the workbench, local vision model and Windows input on a fresh, isolated Tk window."""

import argparse
import asyncio
import ctypes
import json
import random
import tkinter as tk
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

from playwright.async_api import async_playwright, expect
from verify_browser_handoff import MeasuredProvider, save
from verify_capabilities import credentials
from verify_frontend import LocalServer, send, state, wait_finished

from clearact_lite.core.contracts import ToolResult
from clearact_lite.gateway.server import create_app
from clearact_lite.tools.desktop import DesktopAction
from clearact_lite.tools.registry import ToolRegistry


class Fixture:
    def __init__(self, form):
        self.root = tk.Tk()
        self.root.title("ClearAct Lite | Isolated desktop test")
        self.root.configure(bg="#f2f5fc")
        self.root.attributes("-topmost", True)
        self.root.geometry(
            f"660x430+{(self.root.winfo_screenwidth() - 660) // 2}+{(self.root.winfo_screenheight() - 430) // 2}"
        )
        self.clicks = []
        self.code = str(random.SystemRandom().randrange(100000, 1000000))
        self.entry = None
        if form:
            self.entry = tk.Entry(self.root, font=("Segoe UI", 17))
            self.entry.place(x=190, y=22, width=280, height=52)
        else:
            self.label("Choose an action", 16, 24, 48)
        positions = [(x, y) for y in (104, 234) for x in (36, 244, 452)]
        random.SystemRandom().shuffle(positions)
        self.target = positions[0]
        for title, (left, top) in zip(("APPLY", "EDIT", "SKIP", "BACK", "OPEN", "HELP"), positions, strict=True):
            button = tk.Button(
                self.root, text=title, font=("Segoe UI", 15, "bold"), fg="white", bg="#2455ae",
                command=lambda name=title: self.clicked(name),
            )
            button.place(x=left, y=top, width=172, height=80)
        self.status = self.label("Ready", 20, 336, 74)
        self.root.update()
        self.root.lift()
        self.root.focus_force()
        self.root.update()
        self.hwnd = ctypes.windll.user32.GetAncestor(self.root.winfo_id(), 2)
        if not self.hwnd or ctypes.windll.user32.GetForegroundWindow() != self.hwnd:
            self.root.destroy()
            raise RuntimeError("Test window did not receive foreground focus")

    def label(self, text, size, y, height):
        label = tk.Label(self.root, text=text, bg="#f2f5fc", fg="#112754", font=("Segoe UI", size, "bold"))
        label.place(x=0, y=y, width=660, height=height)
        return label

    def clicked(self, name):
        self.clicks.append(name)
        valid = name == "APPLY" and (self.entry is None or self.entry.get() == "星光42")
        self.status.configure(text=f"Receipt   {self.code}" if valid else "Try again")


class FixtureDesktop(DesktopAction):
    """Only narrow the allowed actions. All pixels, coordinates and input come from production code."""

    def __init__(self, fixture):
        super().__init__()
        self.fixture = fixture

    async def execute(self, arguments, context):
        action = arguments["action"]
        if action == "observe":
            data = json.loads((await super().execute(arguments, context)).content)
            data["windows"] = [w for w in data["windows"] if w["id"] == self.fixture.hwnd]
            if data["active_window_id"] != self.fixture.hwnd:
                data.update(active_window=None, active_window_id=None)
            return ToolResult(json.dumps(data))
        allowed = (
            action in {"view", "focus"} and arguments.get("window_id") == self.fixture.hwnd
            or action == "click" and bool(arguments.get("frame_id"))
            or action == "type" and arguments.get("window_id") == self.fixture.hwnd
            and arguments.get("text") == "星光42" and self.fixture.entry is not None
        )
        if not allowed:
            return ToolResult("Isolated test only permits viewing the test window and its requested input.", True)
        return await super().execute(arguments, context)


async def exercise(page, app, fixture, folder, result):
    errors, downloads = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda request: downloads.append(request.url) if "/captures/" in request.url else None)
    app.state.service.application._desktop_factory = lambda: FixtureDesktop(fixture)
    control = page.locator("#desktop-control")
    await expect(control).to_be_enabled()
    assert not await control.is_checked()
    await control.check()
    await expect(page.locator("#desktop-disclosure")).to_be_visible()
    target = (
        "只操作名为 ClearAct Lite | Isolated desktop test 的窗口。先在空白输入框中输入星光42，"
        if fixture.entry is not None else f"只操作前台测试窗口，window_id 为 {fixture.hwnd}。"
    )
    prompt = (
        target
        + "找到并单击 APPLY 按钮，告诉我窗口随后显示的六位回执数字。只使用桌面工具，不要猜测数字。"
    )
    async with page.expect_response("**/api/runs") as started:
        await send(page, prompt)
    branch = (await (await started.value).json())["branch_id"]
    result["branch"] = branch
    await wait_finished(page, timeout=160000)
    report = await page.evaluate("id => fetch('/api/branches/'+id).then(r=>r.json())", branch)
    save(folder / "report.json", report)
    events = report["events"]
    actions = [e["payload"]["arguments"].get("action") for e in events if e["kind"] == "tool.started"]
    views = [e for e in events if e["kind"] == "tool.returned" and e["payload"].get("image")]
    last = report["runs"][-1]
    result.update(
        actions=actions, view_count=len(views), clicks=fixture.clicks, receipt=fixture.code,
        button_bounds=[*fixture.target, 172, 80], status=last["status"], answer=last.get("answer"),
        input_text=fixture.entry.get() if fixture.entry is not None else None, errors=errors,
        tool_errors=[e["payload"]["content"] for e in events
                     if e["kind"] == "tool.returned" and e["payload"].get("is_error")],
        model=next(e["payload"]["model"] for e in events if e["kind"] == "run.configuration"),
        elapsed_seconds=last["elapsed_seconds"], control_reset=not await control.is_checked(),
    )
    if not views:
        return
    await page.locator("#inspector-toggle").click()
    summary = page.locator(f'.record[data-event-id="{views[-1]["id"]}"] summary')
    await expect(summary).to_be_visible()
    assert not downloads
    await summary.click()
    await page.wait_for_function("document.querySelector('.desktop-preview img')?.naturalWidth > 0")
    await page.screenshot(path=str(folder / "workbench.png"))
    result["lazy_preview"] = len(downloads) == 1
    result["passed"] = (
        last["status"] == "finished" and fixture.clicks == ["APPLY"] and fixture.code in (last.get("answer") or "")
        and len(views) >= 2 and views[0]["payload"]["image"] != views[-1]["payload"]["image"]
        and (fixture.entry is None or result["input_text"] == "星光42")
        and result["control_reset"] and result["lazy_preview"] and not errors and not result["tool_errors"]
        and not (await state(page))["desktop_active"]
    )


async def run_fixture(form, operation):
    import pyautogui as gui

    initial = gui.position()
    fixture = Fixture(form)
    try:
        task = asyncio.create_task(operation(fixture))
        while not task.done():
            fixture.root.update()
            await asyncio.sleep(0.01)
        await task
    finally:
        try:
            if ctypes.windll.user32.GetForegroundWindow() == fixture.hwnd and gui.position() != initial:
                gui.moveTo(*initial)
        finally:
            fixture.root.destroy()


async def pointer_check(fixture, folder, result):
    """Independent Windows event listeners. This deterministic input check does not invoke a model."""
    pad = tk.Canvas(fixture.root, bg="white", borderwidth=0, highlightthickness=0)
    pad.place(x=0, y=0, width=660, height=430)
    events = []
    result["events"] = events
    for event in ("Double-Button-1", "Button-3", "MouseWheel", "B1-Motion", "ButtonRelease-1"):
        pad.bind(f"<{event}>", lambda e, name=event: events.append([name, e.x, e.y, e.delta]))
    fixture.root.update()
    pad.focus_force()
    registry = ToolRegistry([DesktopAction()])
    context = SimpleNamespace(workspace=folder, branch_id="pointer", emit=lambda *_: None)
    for action, x, extras in (
        ("double_click", 150, {}), ("right_click", 350, {}), ("scroll", 500, {"amount": -2}),
        ("scroll", 500, {"amount": 1}), ("drag", 200, {"end_x": 800, "end_y": 750}),
    ):
        observed = await registry.execute("desktop_action", {"action": "view", "window_id": fixture.hwnd}, context)
        if observed.is_error:
            raise RuntimeError(observed.content)
        args = {"action": action, "x": x, "y": 300, "frame_id": json.loads(observed.content)["frame_id"], **extras}
        receipt = await registry.execute("desktop_action", args, context)
        if receipt.is_error:
            raise RuntimeError(receipt.content)
    await asyncio.sleep(0.15)
    result["passed"] = (
        any(name == "Double-Button-1" for name, *_ in events)
        and any(name == "Button-3" for name, *_ in events)
        and any(name == "MouseWheel" and delta < 0 for name, x, y, delta in events)
        and any(name == "MouseWheel" and delta > 0 for name, x, y, delta in events)
        and any(name == "B1-Motion" for name, *_ in events)
        and any(name == "ButtonRelease-1" and abs(x - 527) < 3 and abs(y - 322) < 3 for name, x, y, _ in events)
    )


async def main(form, pointer):
    folder = Path(__file__).resolve().parents[1] / "records/evals/2026-12-22-desktop-vision"
    kind = "pointer" if pointer else "form" if form else "button"
    folder /= datetime.now().strftime("%Y%m%d-%H%M%S-%f") + "-" + kind
    folder.mkdir(parents=True, exist_ok=False)
    result = {"passed": False, "folder": str(folder)}
    provider = None
    try:
        if pointer:
            await run_fixture(False, lambda fixture: pointer_check(fixture, folder, result))
        else:
            settings = replace(credentials(folder / "workspace"), run_timeout_seconds=130, max_output_tokens=1024)
            if urlsplit(settings.base_url).hostname not in {"localhost", "127.0.0.1", "::1"}:
                raise ValueError("Only a local model may be used for this exercise")
            provider = MeasuredProvider(settings)
            app = create_app(settings, folder / "settings.json", lambda _: provider)
            async with LocalServer(app) as server, async_playwright() as pw:
                browser = await pw.chromium.launch(channel="msedge", headless=True)
                page = await browser.new_page(viewport={"width": 1460, "height": 920})
                await page.goto(server.url)
                await run_fixture(form, lambda fixture: exercise(page, app, fixture, folder, result))
                await browser.close()
    except Exception as exc:
        result.update(error=f"{type(exc).__name__}: {exc}", passed=False)
    finally:
        result["calls"] = provider.calls if provider else []
        save(folder / "result.json", result)
        print(json.dumps(result, ensure_ascii=False))
    return result["passed"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--form", action="store_true")
    modes.add_argument("--pointer", action="store_true")
    args = parser.parse_args()
    raise SystemExit(0 if asyncio.run(main(args.form, args.pointer)) else 1)
