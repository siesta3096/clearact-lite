"""Offline regression coverage. The Tk + real model checks are in verify_desktop_vision.py."""

import asyncio
import base64
import json
from dataclasses import asdict
from threading import Event as StopFlag
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from test_foundation import ScriptedProvider, reply
from test_gateway import gateway, wait_idle

from clearact_lite import bootstrap
from clearact_lite.context.builder import ContextBuilder
from clearact_lite.core.contracts import Event, ImageReference, Message, ToolCall, ToolResult, validate_messages
from clearact_lite.core.errors import ProtocolError
from clearact_lite.providers.openai_compatible import OpenAICompatible, wire_messages
from clearact_lite.settings import Settings
from clearact_lite.storage.captures import read_capture, save_capture
from clearact_lite.tools import desktop, desktop_view
from clearact_lite.tools.desktop import DesktopAction
from clearact_lite.tools.desktop_view import DesktopFrame
from clearact_lite.tools.registry import ToolRegistry

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def as_events(messages):
    return [Event(i, "branch", "message", message.to_dict(), "") for i, message in enumerate(messages, 1)]


def ask_view(index):
    return ToolCall(str(index), "desktop_action", {"action": "view", "window_id": 45})


def test_image_only_on_latest_tool_batch_and_never_inside_tool_pairs(tmp_path):
    ref = save_capture(tmp_path, PNG, (1, 1))
    old = ImageReference("0" * 64, 1280, 800)
    messages = [
        Message("user", "use desktop"),
        Message("assistant", tool_calls=(ask_view(1),)),
        Message("tool", "old frame", tool_call_id="1", image=old),
        Message("assistant", tool_calls=(ask_view(2), ask_view(3), ToolCall("4", "file_list", {}))),
        Message("tool", "one", tool_call_id="2", image=old),
        Message("tool", "two", tool_call_id="3", image=ref),
        Message("tool", "three", tool_call_id="4"),
    ]
    builder = ContextBuilder(32000, 4096, 6000)
    events = as_events(messages)
    projected, info = builder.build(events, [])
    assert [m.image for m in projected if m.image] == [ref]
    assert info["estimated_image_tokens"] == 257
    assert Message.from_dict(events[2].payload).image == old
    assert "image" not in messages[-1].to_dict()
    assert "image" not in ToolResult("text").to_dict()
    wire = wire_messages(projected, tmp_path)
    assert [m["role"] for m in wire] == [m.role for m in messages] + ["user"]
    url = wire[-1]["content"][1]["image_url"]["url"]
    assert url == "data:image/png;base64," + base64.b64encode(PNG).decode()
    assert "base64" not in json.dumps([e.payload for e in events])
    later, info = builder.build(as_events([*messages, Message("assistant", "done"), Message("user", "next")]), [])
    assert "estimated_image_tokens" not in info and not any(m.image for m in later)
    assert "image_url" not in json.dumps(wire_messages(later, tmp_path))
    with pytest.raises(ProtocolError):
        validate_messages([Message("user", "oops", image=ref)])


def test_capture_integrity_dedup_and_rejected_model(tmp_path):
    ref = save_capture(tmp_path, PNG, (1, 1))
    assert save_capture(tmp_path, PNG, (1, 1)) == ref
    files = list((tmp_path / ".clearact/desktop").iterdir())
    assert len(files) == 1 and read_capture(tmp_path, ref) == PNG
    messages = [Message("assistant", tool_calls=(ask_view(1),)), Message("tool", "ok", tool_call_id="1", image=ref)]
    transport = httpx.MockTransport(lambda request: httpx.Response(400, text="opaque server output"))
    with pytest.raises(ProtocolError, match="image request"):
        asyncio.run(OpenAICompatible(Settings(tmp_path), transport).complete(messages, [], lambda text: None))
    files[0].write_bytes(b"changed")
    with pytest.raises(ProtocolError, match="unavailable or changed"):
        wire_messages(messages, tmp_path)
    with pytest.raises(ValueError, match="Invalid"):
        read_capture(tmp_path, ImageReference("../escape", 1, 1))


@pytest.fixture
def screen(monkeypatch):
    gui = Mock()
    gui.onScreen.return_value = True
    gui.position.return_value = (210, 70)
    monkeypatch.setattr(desktop, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(desktop, "desktop_available", lambda: True)
    monkeypatch.setattr(desktop, "importlib", SimpleNamespace(import_module=lambda name: gui))
    monkeypatch.setattr(desktop, "check_target", Mock())
    monkeypatch.setattr(desktop_view, "foreground_area", Mock(return_value=(10, 20, 401, 201)))
    return gui


def test_window_capture_client_only_resize_and_guard_against_movement(tmp_path, screen, monkeypatch):
    def thumbnail(size):
        assert size == (1280, 1280)
        pixels.size = (1280, 640)

    pixels = screen.screenshot.return_value.convert.return_value
    pixels.size = (2560, 1280)
    pixels.thumbnail.side_effect = thumbnail
    pixels.save.side_effect = lambda output, format: output.write(PNG)
    area = (70, 30, 2560, 1280)
    monkeypatch.setattr(desktop_view, "foreground_area", Mock(return_value=area))
    frame, ref = desktop_view.capture_window(screen, 45, tmp_path)
    screen.screenshot.assert_called_once_with(region=area)
    assert frame.area == area and (ref.width, ref.height) == (1280, 640)
    desktop_view.foreground_area.side_effect = [area, (10, 30, 2560, 1280)]
    with pytest.raises(RuntimeError, match="moved"):
        desktop_view.capture_window(screen, 45, tmp_path)


def test_foreground_guard_before_capture(tmp_path):
    screen = Mock()
    screen.getActiveWindow.return_value = SimpleNamespace(_hWnd=7, isMinimized=False)
    with pytest.raises(RuntimeError, match="foreground"):
        # Call the real geometry guard before any OS capture is attempted.
        desktop_view.capture_window(screen, 45, tmp_path)
    screen.screenshot.assert_not_called()


def test_legacy_coordinates_and_stopped_keyboard(screen, tmp_path, monkeypatch):
    screen.position.return_value = (32, 11)
    DesktopAction.act({"action": "click", "x": 32, "y": 11}, tmp_path)
    screen.moveTo.assert_called_once_with(32, 11)
    screen.click.assert_called_once()
    keyboard = Mock()
    monkeypatch.setattr(desktop, "send_keyboard", keyboard)
    stopped = StopFlag()
    stopped.set()
    with pytest.raises(RuntimeError, match="cancelled"):
        DesktopAction.act({"action": "type", "window_id": 45, "text": "abc"}, tmp_path, stopped=stopped)
    keyboard.assert_not_called()


def test_frame_id_is_scoped_and_cannot_fall_back_to_absolute_pixels(tmp_path, screen, monkeypatch):
    frame = DesktopFrame("new", 45, (10, 20, 401, 201))
    monkeypatch.setattr(desktop, "capture_window", lambda *_: (frame, save_capture(tmp_path, PNG, (1, 1))))
    registry = ToolRegistry([DesktopAction()])

    def action(args, branch="test"):
        ctx = SimpleNamespace(branch_id=branch, workspace=tmp_path, emit=Mock())
        return asyncio.run(registry.execute("desktop_action", args, ctx))

    assert action({"action": "view"}).is_error
    view = action({"action": "view", "window_id": 45})
    assert view.image and json.loads(view.content)["frame_id"] == "new"
    point = {"action": "click", "x": 500, "y": 250}
    click = {**point, "frame_id": "new"}
    assert action(point).is_error
    assert action(click, "other").is_error
    assert action({**point, "frame_id": "old"}).is_error
    assert action({**click, "window_id": 13}).is_error
    screen.moveTo.assert_not_called()
    assert not action(click).is_error
    assert action(click).is_error
    assert action(point).is_error
    screen.moveTo.assert_called_once_with(210, 70)
    screen.click.assert_called_once_with(clicks=1, button="left")
    assert frame.point(1000, 1000) == (410, 220)
    assert frame.point(0, 0) == (10, 20)
    with pytest.raises(ValueError, match="0..1000"):
        frame.point(1001, 0)


@pytest.mark.parametrize("change", ["window", "obstruction", "stop", "pointer"])
def test_no_click_when_target_changes_while_moving(screen, tmp_path, change):
    area = (10, 20, 401, 201)
    flag = StopFlag()
    if change == "window":
        desktop_view.foreground_area.side_effect = [area, (12, 20, 401, 201)]
    elif change == "obstruction":
        desktop.check_target.side_effect = [None, RuntimeError("covered")]
    elif change == "stop":
        screen.moveTo.side_effect = lambda *args: flag.set()
    else:
        screen.position.return_value = (0, 0)
    with pytest.raises(RuntimeError):
        DesktopAction.act({"action": "click", "x": 500, "y": 250}, tmp_path, DesktopFrame("1", 45, area), flag)
    screen.click.assert_not_called()


def test_pointer_action_variants(screen, tmp_path):
    point = {"x": 500, "y": 250}
    frame = DesktopFrame("1", 45, (10, 20, 401, 201))
    DesktopAction.act(dict(point, action="right_click"), tmp_path, frame)
    screen.click.assert_called_once_with(clicks=1, button="right")
    DesktopAction.act(dict(point, action="double_click"), tmp_path, frame)
    screen.click.assert_called_with(clicks=2, button="left")
    DesktopAction.act(dict(point, action="scroll", amount=-2), tmp_path, frame)
    screen.scroll.assert_called_once_with(-240)
    DesktopAction.act(dict(point, action="drag", end_x=800, end_y=500), tmp_path, frame)
    screen.moveTo.assert_called_with(330, 120, duration=0.25)
    screen.mouseUp.assert_called_once()


class TestWindowTool:
    spec = DesktopAction.spec

    async def execute(self, arguments, context):
        return ToolResult(f"Frame {id(arguments)}", image=save_capture(context.workspace, PNG, (1, 1)))


def test_desktop_toggle_gateway_preview_branch_isolation_and_history(tmp_path, monkeypatch):
    monkeypatch.delenv("CLEARACT_DESKTOP", raising=False)
    monkeypatch.setattr(bootstrap, "desktop_available", lambda: True)
    monkeypatch.setattr(bootstrap, "DesktopAction", TestWindowTool)
    provider = ScriptedProvider([reply(calls=[ask_view(1)]), reply("received"), reply("plain")])

    async def scenario():
        async with gateway(tmp_path, provider) as (client, app):
            application = app.state.service.application
            assert (await client.get("/api/state")).json()["desktop_available"]
            assert (await client.post("/api/runs", json={"prompt": "view", "desktop": "false"})).status_code == 422
            started = await client.post("/api/runs", json={"prompt": "view", "desktop": True})
            branch = started.raise_for_status().json()["branch_id"]
            await wait_idle(client)
            assert "desktop_action" not in application.runner.registry.tools
            receipt = next(e for e in application.events(branch) if e.kind == "tool.returned")
            assert receipt.payload["image"] == asdict(provider.requests[1][-1].image)
            path = f"/api/branches/{branch}/captures/{receipt.id}"
            capture = await client.get(path)
            assert capture.content == PNG and capture.headers["cache-control"] == "no-store"
            assert capture.headers["content-type"] == "image/png"
            sibling = application.fork()
            assert (await client.get(path.replace(branch, sibling))).status_code == 400
            with pytest.raises(ProtocolError, match="Unresolved"):
                application.fork(branch, receipt.id)
            closed = next(e for e in application.events(branch) if e.kind == "message" and e.payload["role"] == "tool")
            fork = application.fork(branch, closed.id)
            assert (await client.get(path.replace(branch, fork))).content == PNG
            await client.post("/api/runs", json={"branch_id": branch, "prompt": "continue"})
            await wait_idle(client)
            assert not any(m.image for m in provider.requests[2])
            configs = [e.payload["desktop"] for e in application.events(branch) if e.kind == "run.configuration"]
            assert configs == [True, False]
            assert "base64" not in (await client.get(f"/api/branches/{branch}")).text

    asyncio.run(scenario())


def test_unavailable_desktop_cannot_start_or_create_empty_branch(tmp_path, monkeypatch):
    monkeypatch.setattr(bootstrap, "desktop_available", lambda: False)

    async def scenario():
        async with gateway(tmp_path) as (client, _):
            assert (await client.post("/api/runs", json={"prompt": "test", "desktop": True})).status_code == 400
            assert not (await client.get("/api/state")).json()["branches"]

    asyncio.run(scenario())


def test_stopping_drops_temporary_desktop_and_explicit_off_overrides_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("CLEARACT_DESKTOP", "1")
    monkeypatch.setattr(bootstrap, "desktop_available", lambda: True)

    class Provider:
        async def complete(self, messages, tools, on_delta):
            if "desktop_action" in {tool.name for tool in tools}:
                started.set()
                await asyncio.Event().wait()
            return reply("plain")

    async def scenario():
        app = bootstrap.build_application(Settings(tmp_path), Provider())
        try:
            task = asyncio.create_task(app.run("with desktop"))
            await asyncio.wait_for(started.wait(), timeout=2)
            assert app.stop()
            assert (await task).status == "stopped"
            assert "desktop_action" not in app.runner.registry.tools
            assert (await asyncio.wait_for(app.run("without desktop", desktop=False), timeout=2)).answer == "plain"
        finally:
            await app.aclose()

    started = asyncio.Event()
    asyncio.run(scenario())


def test_changing_frame_ids_do_not_defeat_unchanged_observation_budget(tmp_path, monkeypatch):
    monkeypatch.setenv("CLEARACT_DESKTOP", "1")
    monkeypatch.setattr(bootstrap, "desktop_available", lambda: True)
    monkeypatch.setattr(bootstrap, "DesktopAction", TestWindowTool)
    provider = ScriptedProvider([reply(calls=[ask_view(i)]) for i in range(8)])
    app = bootstrap.build_application(Settings(tmp_path), provider)
    try:
        run = asyncio.run(app.run("look"))
        assert run.status == "stopped" and run.model_calls == 6
        assert all(sum(m.image is not None for m in request) == 1 for request in provider.requests[1:])
        assert len(list((tmp_path / ".clearact/desktop").iterdir())) == 1
        assert "desktop_action" not in app.runner.registry.tools
    finally:
        app.close()
