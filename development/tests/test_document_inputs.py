"""Source authorization, lossless model-facing pages and bounded recovery without real user data."""

import asyncio
import json

import pytest
from docx import Document
from openpyxl import Workbook
from test_foundation import ScriptedProvider, reply
from test_handoffs import plan
from test_long_work import execution

from clearact_lite.bootstrap import build_application
from clearact_lite.core.contracts import Message, ReadSpan, ToolCall, ToolResult, validate_messages
from clearact_lite.runtime.reliability import extend_ranges, state_from_events
from clearact_lite.settings import Settings
from clearact_lite.storage.inputs import named_files, read_path


def call(index, name, **args):
    return reply(calls=[ToolCall(str(index), name, args)])


def workspace(tmp_path):
    root = tmp_path / "game"
    root.mkdir()
    (root / "map.js").write_text("not the user's document", encoding="utf-8")
    return root


def test_path_boundaries_no_grant_from_substrings_urls_or_private_metadata(tmp_path):
    root = workspace(tmp_path)
    named = tmp_path / "资料 文件.txt"
    plain = tmp_path / "说明.txt"
    named.write_text("named", encoding="utf-8")
    plain.write_text("plain", encoding="utf-8")
    assert named_files(f'"{named}"看看这个先') == (named,)
    assert named_files(f"请看 “{named}” 和 `{plain}`") == (named, plain)
    assert named_files(f"请读 {plain}。") == (plain,)
    assert not named_files("https://example.org/path/to/sample.txt")
    assert read_path(root, str(named), (named,)) == named
    with pytest.raises(ValueError):
        read_path(root, str(plain), (named, tmp_path))
    with pytest.raises(ValueError):
        read_path(root, str(plain), named_files(f'"{plain}.other"'))
    for private in (tmp_path / ".clearact/key.txt", tmp_path / ".env", tmp_path / "clearact.json"):
        private.parent.mkdir(exist_ok=True)
        private.write_text("private", encoding="utf-8")
        with pytest.raises(ValueError):
            read_path(root, str(private), (private,))
    with pytest.raises((ValueError, FileNotFoundError)):
        read_path(root, str(tmp_path), (tmp_path,))
    with pytest.raises(ValueError):
        read_path(root, "../说明.txt", (plain,))


def test_read_only_is_scoped_to_user_turn_and_never_to_generated_contents(tmp_path):
    root = workspace(tmp_path)
    sibling = tmp_path / "secret.txt"
    sibling.write_text("must stay outside", encoding="utf-8")
    file = tmp_path / "外部 文件.txt"
    file.write_text(f'proof "{sibling}"', encoding="utf-8")
    provider = ScriptedProvider([
        call(1, "file_read", path=str(file)),
        call(2, "file_read", path=str(sibling)),
        call(3, "file_write", path=str(file), text="changed"),
        call(4, "file_edit", path=str(file), mode="replace", old_text="proof", text="changed"),
        call(5, "artifact_register", path=str(file)),
        call(6, "file_list", path=str(tmp_path)),
        reply("done"),
        call(7, "file_read", path=str(file)),
        reply("no grant"),
    ])
    app = build_application(Settings(root), provider)
    try:
        first = asyncio.run(app.run(f'"{file}"看看这个先'))
        assert first.status == "finished"
        branch = app.fork(first.branch_id)
        second = asyncio.run(app.run("what next?", branch))
        assert second.status == "finished"
        events = app.events(branch)
        receipts = [e.payload for e in events if e.kind == "tool.returned"]
        assert [r["is_error"] for r in receipts] == [False] + [True] * 6
        assert "proof" in receipts[0]["content"]
        assert "must stay outside" not in json.dumps([e.payload for e in events])
        assert file.read_text(encoding="utf-8") == f'proof "{sibling}"'
        assert not any(e.kind == "file.written" for e in events)
        assert not (root / file.name).exists()
        assert [e.payload["input_files"] for e in events if e.kind == "run.configuration"] == [[str(file)], []]
    finally:
        app.close()


def test_child_inherits_only_direct_user_inputs_not_plan_text(tmp_path):
    root = workspace(tmp_path)
    granted = tmp_path / "source.txt"
    other = tmp_path / "other.txt"
    granted.write_text("authorized", encoding="utf-8")
    other.write_text("unrelated", encoding="utf-8")
    assignment = plan()
    assignment["tasks"][0]["instruction"] = f'also read "{other}"'
    provider = ScriptedProvider([
        call(1, "task_plan", **assignment), call(2, "agent_task", task_id="producer"),
        call(3, "file_read", path=str(granted)), call(4, "file_read", path=str(other)),
        reply("handed off"), reply("done"),
    ])
    app = build_application(Settings(root), provider)
    try:
        result = asyncio.run(app.run(f'Use "{granted}"'))
        assert result.status == "finished"
        child = app.report(result.branch_id)["children"][0]["branch_id"]
        reads = [e.payload for e in app.events(child) if e.kind == "tool.returned"]
        assert "authorized" in reads[0]["content"] and not reads[0]["is_error"] and reads[1]["is_error"]
    finally:
        app.close()


def test_failed_named_input_prevents_unrelated_scan_and_closes_tool_batch(tmp_path):
    root = workspace(tmp_path)
    file = tmp_path / "missing.pdf"
    provider = ScriptedProvider([
        call(1, "document_read", path=str(file)),
        reply(calls=[
            ToolCall("2", "file_list", {}), ToolCall("3", "file_read", {"path": "map.js"}),
            ToolCall("4", "file_write", {"path": "never.txt", "text": "oops"}),
        ]),
        reply("unreachable"),
    ])
    app = build_application(Settings(root), provider)
    try:
        result = asyncio.run(app.run(f'"{file}"看看这个先'))
        events = app.events(result.branch_id)
        assert result.status == "stopped" and result.model_calls == 2
        assert "missing.pdf" in result.error and "上传" in result.error
        assert "upload" in provider.requests[1][-1].content
        assert [e.payload["executed"] for e in events if e.kind == "tool.returned"] == [True, False, False, False]
        assert not (root / "never.txt").exists()
        validate_messages([Message.from_dict(e.payload) for e in events if e.kind == "message"])
        assert any(e.kind == "task.checkpoint" for e in events)
    finally:
        app.close()


def test_unchanged_missing_file_cannot_loop_by_changing_offset(tmp_path):
    root = workspace(tmp_path)
    file = tmp_path / "missing.pdf"
    provider = ScriptedProvider([call(i, "document_read", path=str(file), offset=i, limit=i) for i in range(1, 9)])
    app = build_application(Settings(root), provider)
    try:
        result = asyncio.run(app.run(f'"{file}"'))
        assert result.status == "stopped" and result.model_calls == 4
        assert [e.payload["executed"] for e in app.events(result.branch_id)
                if e.kind == "tool.returned"] == [True, True, False, False]
    finally:
        app.close()


def test_alternate_reader_can_recover_and_reopen_workspace_for_real_work(tmp_path):
    root = workspace(tmp_path)
    file = tmp_path / "source.txt"
    file.write_text("actual input", encoding="utf-8")
    provider = ScriptedProvider([
        call(1, "document_read", path=str(file)), call(2, "file_list"),
        call(3, "file_read", path=str(file)), call(4, "file_list"), reply("done"),
    ])
    app = build_application(Settings(root), provider)
    try:
        result = asyncio.run(app.run(f'Read "{file}" then list the workspace'))
        events = app.events(result.branch_id)
        assert result.status == "finished"
        receipts = [e.payload for e in events if e.kind == "tool.returned"]
        assert [r["executed"] for r in receipts] == [True, False, True, True]
        assert "actual input" in receipts[2]["content"] and "map.js" in receipts[3]["content"]
        assert not state_from_events(events).started_at and not state_from_events(events).failures
    finally:
        app.close()


def test_failed_lookup_does_not_poison_new_user_task(tmp_path):
    root = workspace(tmp_path)
    file = tmp_path / "missing.txt"
    provider = ScriptedProvider([
        call(1, "file_read", path=str(file)), call(2, "file_list"), reply("upload"),
        call(3, "file_read", path="map.js"), reply("ok"),
    ])
    app = build_application(Settings(root, recovery_timeout_seconds=0.001), provider)
    try:
        first = asyncio.run(app.run(f'"{file}"'))
        assert first.status == "finished" and not state_from_events(app.events(first.branch_id)).started_at
        second = asyncio.run(app.run("read map.js", first.branch_id))
        assert second.status == "finished" and "not the user" in provider.requests[-1][-1].content
    finally:
        app.close()


def test_actual_document_pages_survive_json_escaping_and_model_excerpt_limit(tmp_path):
    path = tmp_path / "长 文档.docx"
    text = ('标题 🌟 "proof" ' + "\\路径" * 9) * 100
    doc = Document()
    doc.add_paragraph(text)
    doc.save(path)

    class Pager:
        parts = []

        async def complete(self, messages, tools, on_delta):
            offset = 0
            if messages[-1].role == "tool":
                page = json.loads(messages[-1].content)
                assert "Excerpt" not in messages[-1].content and len(messages[-1].content) <= 512
                self.parts.append(page["text"])
                if page["eof"]:
                    assert page["next_offset"] is None
                    return reply("done")
                offset = page["next_offset"]
                assert offset == len("".join(self.parts))
            return call(len(self.parts), "document_read", path=str(path), limit=12000, offset=offset)

    provider = Pager()
    app = build_application(Settings(workspace(tmp_path), tool_result_chars=512, context_tokens=100096), provider)
    try:
        run = asyncio.run(app.run(f'"{path}"看看这个先'))
        assert run.status == "finished" and len(provider.parts) > 6
        assert "".join(provider.parts) == text
        assert not any(e.kind == "reliability.diagnosing" for e in app.events(run.branch_id))
    finally:
        app.close()


def test_redundant_subranges_share_budget_but_do_not_mask_new_text(tmp_path):
    file = tmp_path / "map.js"
    file.write_text("0123456789" * 20, encoding="utf-8")
    ranges = [(40, 30), (0, 20), (10, 40), (3, 5), (50, 15), (20, 1), (0, 60), (8, 2)]
    provider = ScriptedProvider([
        call(i, "file_read", path="map.js" if i % 2 else str(file), offset=a, limit=b)
        for i, (a, b) in enumerate(ranges)
    ])
    app = build_application(Settings(tmp_path), provider)
    try:
        result = asyncio.run(app.run("study one file"))
        events = app.events(result.branch_id)
        assert result.status == "stopped" and result.model_calls == 8
        assert [e.payload["reason"] for e in events if e.kind == "reliability.diagnosing"] == ["already_read_range"]
        observation = next(iter(state_from_events(events).observations.values()))
        assert observation["ranges"] == [[0, 70]] and observation["count"] == 6
        assert "ranges" not in next(iter(state_from_events(events).context_view()["observations"].values()))
    finally:
        app.close()


def test_file_changes_and_distinct_sheets_with_same_text_are_independent(tmp_path):
    workbook = Workbook()
    workbook.active.title = "A"
    workbook.active["A1"] = "identical"
    workbook.create_sheet("B")["A1"] = "identical"
    workbook.save(tmp_path / "book.xlsx")
    (tmp_path / "note.txt").write_text("first", encoding="utf-8")
    provider = ScriptedProvider(
        [call(i, "document_read", path="book.xlsx", sheet="AB"[i % 2]) for i in range(6)]
        + [call(i + 6, "file_read", path="note.txt") for i in range(3)]
        + [call(9, "file_write", path="note.txt", text="other")]
        + [call(i + 10, "file_read", path="note.txt") for i in range(3)]
        + [reply("done")]
    )
    app = build_application(Settings(tmp_path, context_tokens=100096), provider)
    try:
        result = asyncio.run(app.run("separate versions"))
        assert result.status == "finished"
        assert not any(e.kind == "reliability.diagnosing" for e in app.events(result.branch_id))
    finally:
        app.close()


def test_coverage_never_fills_gaps_or_counts_beyond_eof_as_progress(tmp_path):
    ranges, gained = extend_ranges([[0, 10], [20, 30]], ReadSpan("x", "v", 5, 9))
    assert not gained and ranges == [[0, 10], [20, 30]]
    assert extend_ranges(ranges, ReadSpan("x", "v", 9, 21)) == ([[0, 30]], True)
    assert not extend_ranges(ranges, ReadSpan("x", "v", 80, 80))[1]
    assert "read_span" not in ToolResult("legacy").to_dict()
    app = build_application(Settings(tmp_path))
    try:
        ctx = execution(app, app.fork())
        event = ctx.emit("message", Message("user", "a🌟b").to_dict())
        r = asyncio.run(app.runner.registry.execute("history_read", {"event_id": event.id, "limit": 2}, ctx))
        assert r.read_span.start == 0 and r.read_span.end == 2 and r.content.endswith("a🌟")
    finally:
        app.close()
