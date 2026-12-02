"""Opt-in Windows desktop actions for the current interactive session."""

import asyncio
import ctypes
import importlib
import json
import sys
from ctypes import wintypes
from uuid import uuid4

from clearact_lite.core.contracts import ToolResult, ToolSpec
from clearact_lite.storage.snapshots import workspace_path
from clearact_lite.tools.files import object_schema

KEY_EXTENDED = 0x01
KEY_UP = 0x02
KEY_UNICODE = 0x04
EXTENDED_KEYS = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D, 0x6F, 0xA3, 0xA5}
MODIFIERS = (
    (0x01, 0x10, {0x10, 0xA0, 0xA1}),
    (0x02, 0x11, {0x11, 0xA2, 0xA3}),
    (0x04, 0x12, {0x12, 0xA4, 0xA5}),
)


class KeyboardInput(ctypes.Structure):
    _fields_ = [
        ("vk", wintypes.WORD), ("scan", wintypes.WORD), ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD), ("extra", ctypes.c_size_t),
    ]


class MouseInput(ctypes.Structure):
    _fields_ = [
        ("x", wintypes.LONG), ("y", wintypes.LONG), ("data", wintypes.DWORD),
        ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ctypes.c_size_t),
    ]


class InputPayload(ctypes.Union):
    _fields_ = [("keyboard", KeyboardInput), ("mouse", MouseInput)]


class NativeInput(ctypes.Structure):
    _fields_ = [("kind", wintypes.DWORD), ("payload", InputPayload)]


def shortcut_events(names, mapping):
    if not names:
        raise ValueError("Provide supported key names")
    keys = []
    modifier_mask = 0
    for name in names:
        value = mapping.get(name.lower())
        if value is None or not 0 < value <= 0x7FF or value & 0xFF == 0:
            raise ValueError(f"Unsupported key: {name}")
        modifiers, key = divmod(value, 256)
        modifier_mask |= modifiers
        keys.append(key)
    implicit_keys = [
        key for bit, key, variants in MODIFIERS if modifier_mask & bit and variants.isdisjoint(keys)
    ]
    down = [
        (key, 0, KEY_EXTENDED if key in EXTENDED_KEYS else 0)
        for key in dict.fromkeys(implicit_keys + keys)
    ]
    return down + [(vk, scan, flags | KEY_UP) for vk, scan, flags in reversed(down)]


def send_keyboard(events, window_id):
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    send = user32.SendInput
    send.argtypes = (wintypes.UINT, ctypes.POINTER(NativeInput), ctypes.c_int)
    send.restype = wintypes.UINT
    batch = (NativeInput * len(events))(
        *(NativeInput(1, InputPayload(keyboard=KeyboardInput(*event))) for event in events)
    )
    foreground = user32.GetForegroundWindow
    foreground.argtypes = ()
    foreground.restype = wintypes.HWND
    if foreground() != window_id:
        raise RuntimeError("The target window is no longer in the foreground")
    sent = send(len(batch), batch, ctypes.sizeof(NativeInput))
    if sent != len(batch):
        error = ctypes.get_last_error()
        held = {}
        for vk, scan, flags in events[:sent]:
            key = (vk, scan, flags & ~KEY_UP)
            if flags & KEY_UP:
                held.pop(key, None)
            else:
                held[key] = None
        if held:
            release = (NativeInput * len(held))(
                *(NativeInput(1, InputPayload(keyboard=KeyboardInput(vk, scan, flags | KEY_UP)))
                  for vk, scan, flags in reversed(held))
            )
            send(len(release), release, ctypes.sizeof(NativeInput))
        raise RuntimeError(f"Windows accepted {sent}/{len(batch)} keyboard events (error {error})")


class DesktopAction:
    spec = ToolSpec(
        "desktop_action",
        "Operate the real Windows desktop on its primary monitor. Observe returns windows and bounds; "
        "screenshot saves the primary screen to a workspace PNG (the model receives its path, not pixels). "
        "focus takes a window ID from observe. Move/click take both x and y. "
        "press takes keys such as ['ctrl','a']; type sends Unicode text. "
        "Keyboard actions require window_id for the current foreground window.",
        object_schema(
            {
                "action": {"enum": ["observe", "screenshot", "focus", "move", "click", "press", "type"]},
                "window_id": {"type": "integer", "minimum": 1},
                "x": {"type": "integer", "minimum": 0},
                "y": {"type": "integer", "minimum": 0},
                "keys": {
                    "type": "array", "items": {"type": "string", "minLength": 1}, "minItems": 1, "maxItems": 4
                },
                "text": {"type": "string", "minLength": 1, "maxLength": 500, "pattern": "^[^\\x00-\\x1f\\x7f]+$"},
            },
            ["action"],
        ),
    )

    async def execute(self, arguments, context):
        required = {"focus": ("window_id",), "move": ("x", "y"), "click": ("x", "y"),
                    "press": ("window_id", "keys"), "type": ("window_id", "text")}
        missing = [key for key in required.get(arguments["action"], ()) if key not in arguments]
        if missing:
            return ToolResult(f"Missing required arguments: {', '.join(missing)}", True, "validation")
        if sys.platform != "win32":
            return ToolResult("Desktop control requires Windows", True)
        if importlib.util.find_spec("pyautogui") is None:
            return ToolResult("Install the desktop extra: python -m pip install -e .[desktop]", True)
        result = await asyncio.to_thread(self.act, arguments, context.workspace)
        return ToolResult(json.dumps(result, ensure_ascii=False))

    @staticmethod
    def act(arguments, workspace):
        gui = importlib.import_module("pyautogui")
        action = arguments["action"]
        gui.failSafeCheck()
        if action == "observe":
            windows = gui.getAllWindows()
            active = gui.getActiveWindow()
            return {
                "screen_size": list(gui.size()),
                "cursor": list(gui.position()),
                "active_window": active.title if active else None,
                "active_window_id": active._hWnd if active else None,
                "windows": [
                    {
                        "id": window._hWnd,
                        "title": window.title,
                        "bounds": [window.left, window.top, window.width, window.height],
                    }
                    for window in windows
                    if window.title
                ][:60],
            }
        if action == "screenshot":
            path = workspace / "desktop-captures" / f"{uuid4().hex}.png"
            path = workspace_path(workspace, str(path))
            path.parent.mkdir(exist_ok=True)
            gui.screenshot().save(path)
            return {"path": path.relative_to(workspace).as_posix(), "screen_size": list(gui.size())}
        if action == "focus":
            window = next(
                (item for item in gui.getAllWindows() if item._hWnd == arguments.get("window_id")), None
            )
            if window is None:
                raise ValueError("Window not found; use observe")
            if window.isMinimized:
                window.restore()
            if not window.isActive:
                ctypes.windll.user32.SetForegroundWindow(ctypes.c_void_p(window._hWnd))
            if not window.isActive:
                raise RuntimeError("Windows did not grant focus to the selected window")
        elif action in {"move", "click"}:
            x, y = arguments.get("x"), arguments.get("y")
            if x is None or y is None or not gui.onScreen(x, y):
                raise ValueError("Provide x and y inside the primary screen")
            gui.moveTo(x, y)
            if action == "click":
                gui.click()
        elif action in {"press", "type"}:
            window_id = arguments["window_id"]
            if action == "press":
                events = shortcut_events(arguments["keys"], gui.platformModule.keyboardMapping)
            else:
                raw = arguments["text"].encode("utf-16-le")
                events = [
                    (0, raw[i] | raw[i + 1] << 8, flags)
                    for i in range(0, len(raw), 2)
                    for flags in (KEY_UNICODE, KEY_UNICODE | KEY_UP)
                ]
            send_keyboard(events, window_id)
            return {"action": action, "accepted_events": len(events), "window_id": window_id}
        return {"action": action, "completed": True}
