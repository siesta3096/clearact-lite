"""Bind a normalized model point to one visible foreground client area on Windows."""

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from io import BytesIO
from uuid import uuid4

from clearact_lite.storage.captures import save_capture


def foreground_area(gui, window_id):
    active = gui.getActiveWindow()
    if active is None or active._hWnd != window_id or active.isMinimized:
        raise RuntimeError("Target window is not in the foreground. Use observe or focus.")
    hwnd = wintypes.HWND(window_id)
    rect, origin = wintypes.RECT(), wintypes.POINT()
    api = ctypes.windll.user32
    if not api.GetClientRect(hwnd, ctypes.byref(rect)) or not api.ClientToScreen(hwnd, ctypes.byref(origin)):
        raise RuntimeError("Cannot read the target window's client area")
    screen_width, screen_height = gui.size()
    left, top = max(0, origin.x), max(0, origin.y)
    right = min(screen_width, origin.x + rect.right)
    bottom = min(screen_height, origin.y + rect.bottom)
    if right <= left or bottom <= top:
        raise RuntimeError("No part of the window is visible on the primary monitor")
    return left, top, right - left, bottom - top


def check_target(window_id, x, y):
    api = ctypes.WinDLL("user32")
    api.WindowFromPoint.argtypes = [wintypes.POINT]
    api.WindowFromPoint.restype = wintypes.HWND
    api.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    api.GetAncestor.restype = wintypes.HWND
    target = api.WindowFromPoint(wintypes.POINT(x, y))
    if not target or api.GetAncestor(target, 2) != window_id:  # GA_ROOT
        raise RuntimeError("The point is covered by another window. Request a fresh view.")


@dataclass(frozen=True)
class DesktopFrame:
    id: str
    window_id: int
    area: tuple[int, int, int, int]

    def verify(self, gui):
        if foreground_area(gui, self.window_id) != self.area:
            raise RuntimeError("Window moved or resized. Request a fresh view.")

    def point(self, x, y):
        if not (0 <= x <= 1000 and 0 <= y <= 1000):
            raise ValueError("Image coordinates must be in 0..1000 on both axes")
        left, top, width, height = self.area
        return left + round(x * (width - 1) / 1000), top + round(y * (height - 1) / 1000)


def capture_window(gui, window_id, workspace):
    frame = DesktopFrame(uuid4().hex[:12], window_id, foreground_area(gui, window_id))
    image = gui.screenshot(region=frame.area).convert("RGB")
    frame.verify(gui)
    if image.size != frame.area[2:]:
        raise RuntimeError("Screen capture and window coordinates disagree")
    image.thumbnail((1280, 1280))
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return frame, save_capture(workspace, buffer.getvalue(), image.size)
