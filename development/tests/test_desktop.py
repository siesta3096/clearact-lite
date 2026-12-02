import asyncio

from clearact_lite.tools.desktop import KEY_UP, DesktopAction, shortcut_events
from clearact_lite.tools.registry import ToolRegistry


def test_shifted_printable_shortcut_preserves_native_modifier():
    mapping = {"!": 0x131, "shift": 0x10, "ctrl": 0x11}
    assert shortcut_events(["ctrl", "shift", "!"], mapping) == [
        (0x11, 0, 0), (0x10, 0, 0), (0x31, 0, 0),
        (0x31, 0, KEY_UP), (0x10, 0, KEY_UP), (0x11, 0, KEY_UP),
    ]
    assert shortcut_events(["!"], mapping) == [
        (0x10, 0, 0), (0x31, 0, 0), (0x31, 0, KEY_UP), (0x10, 0, KEY_UP),
    ]


def test_desktop_keyboard_requires_explicit_window_at_registry_boundary():
    registry = ToolRegistry([DesktopAction()])
    for arguments in ({"action": "press", "keys": ["backspace"]}, {"action": "type", "text": "中文"}):
        result = asyncio.run(registry.execute("desktop_action", arguments, None))
        assert result.is_error
        assert result.error_kind == "validation"
        assert "window_id" in result.content
