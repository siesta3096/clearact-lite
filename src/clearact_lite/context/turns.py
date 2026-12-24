"""Derive user-turn boundaries from the journal, without interpreting prompt text."""

import json
import os
from dataclasses import dataclass, replace

from clearact_lite.core.contracts import Event, Message


@dataclass(frozen=True)
class TurnView:
    current: int
    input_boundary: int
    workspace: str
    first: int
    input_paths: tuple[str, ...]

    @classmethod
    def from_events(cls, events: list[Event]):
        current = boundary = first = 0
        inputs = paths = ()
        workspace = ""
        for event in events:
            if event.kind == "run.configuration":
                inputs = tuple(os.path.normcase(p) for p in event.payload.get("input_files", ()))
                workspace = event.payload.get("workspace", "")
            elif event.kind == "attachment.linked" and not inputs:
                inputs = tuple(os.path.normcase(os.path.join(workspace, f["path"])) for f in event.payload["files"])
            elif event.kind == "message" and event.payload["role"] == "user":
                current = event.id
                first = first or current
                if inputs:
                    boundary, paths = current, inputs
                inputs = ()
        return cls(current, boundary, workspace, first, paths)

    def input_pages(self, events: list[Event]) -> dict[int, dict]:
        """Identify actual delivered pages by source and version, never by filename alone."""
        if not self.input_paths:
            return {}
        receipts, versions, pages = {}, {}, {}
        for event in events:
            if event.id <= self.input_boundary:
                continue
            p = event.payload
            if (
                event.kind == "tool.returned" and p.get("read_span") and not p.get("is_error")
                and p.get("executed", True)
            ):
                receipts[p["call_id"]] = p["read_span"]
            if event.kind != "message" or p["role"] != "tool":
                continue
            span = receipts.get(p["tool_call_id"])
            if not span:
                continue
            source = span["source"]
            # document_read keys include page and sheet, file_read uses the normalized path directly.
            path = source
            if source.startswith("["):
                try:
                    document = json.loads(source)
                except ValueError:
                    continue
                if not isinstance(document, list) or len(document) != 3 or not isinstance(document[0], str):
                    continue
                path = document[0]
            if os.path.normcase(path) not in self.input_paths:
                continue
            versions[source] = span["version"]
            pages[source, span["start"], span["end"]] = (event.id, span)
        return {i: s for i, s in pages.values() if versions[s["source"]] == s["version"]}

    def project(self, message: Message, event_id: int) -> Message:
        if message.role == "system" and self.workspace:
            # Old branches can be opened from an isolated or relocated workspace.
            start, root, tail = message.content.partition(" Workspace root: ")
            _, end, rest = tail.partition(". Use workspace-relative paths")
            if root and end:
                return replace(message, content=start + root + self.workspace + end + rest)
        if message.role != "user" or self.first == self.current:
            return message
        if event_id < self.input_boundary:
            label = f"[Earlier user turn {event_id} — historical context]"
        elif event_id == self.input_boundary and event_id != self.current:
            label = f"[User turn {event_id} with supplied inputs — use as reference for later requests]"
        elif event_id == self.current:
            label = (
                "[User request. Follow the latest turn where it changes earlier instructions. "
                "Keep compatible requirements and valid work. Earlier actions, plans and pending steps are history. "
                "When comparing revisions, match each requested item to its current value. Identify main "
                "differences and any additional references or exceptions in notes separately.]"
            )
            if event_id == self.input_boundary:
                label += (
                    "\n[Use the inputs specified below for this request. Earlier reads of other versions "
                    "do not cover them. When a full read is requested, follow next_offset through eof.]"
                )
        else:
            return message
        return replace(message, content=label + "\n" + message.content)
