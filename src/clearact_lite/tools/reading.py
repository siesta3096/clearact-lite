"""Produce a complete page, including its cursor, within the model's tool result window."""

import json

from clearact_lite.core.contracts import ReadSpan, TextRange, ToolResult
from clearact_lite.storage.snapshots import digest


def read_page(text: str, arguments: dict, source: str, max_chars: int, *, document=False) -> ToolResult:
    offset = arguments.get("offset", 0)
    limit = min(arguments.get("limit", 6000), max_chars)

    def render(size):
        page = TextRange.read(text, offset, size)
        if not document:
            return page, page.to_tool_text()
        return page, json.dumps({
            "path": arguments["path"], "characters": page.total_characters, "offset": page.offset,
            "next_offset": page.next_offset, "eof": page.eof, "text": page.text,
        }, ensure_ascii=False)

    page, content = render(limit)
    # JSON escapes, paths and cursor headers also occupy space. Never silently drop the middle.
    if len(content) > max_chars:
        low, high = 0, len(page.text)
        while low < high:
            mid = (low + high + 1) // 2
            if len(render(mid)[1]) <= max_chars:
                low = mid
            else:
                high = mid - 1
        if low == 0:
            raise ValueError("Tool result window is too small for the input path and cursor")
        page, content = render(low)
    span = ReadSpan(source, digest(text.encode("utf-8")), offset, offset + len(page.text))
    return ToolResult(content, read_span=span)
