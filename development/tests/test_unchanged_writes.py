"""Isolated file receipts and bounded recovery with a scripted provider."""

import asyncio

import pytest
from test_foundation import ScriptedProvider, reply

from clearact_lite.bootstrap import build_application
from clearact_lite.core.contracts import Message, ToolCall, validate_messages
from clearact_lite.settings import Settings
from clearact_lite.storage.snapshots import digest


@pytest.fixture
def app(tmp_path):
    instance = build_application(Settings(tmp_path), ScriptedProvider([]))
    try:
        yield instance
    finally:
        instance.close()


def run_script(app, *calls):
    provider = ScriptedProvider([reply(calls=[call]) for call in calls] + [reply("done")])
    app.runner.provider = provider
    result = asyncio.run(app.run("revise a file"))
    events = app.events(result.branch_id)
    validate_messages([Message.from_dict(e.payload) for e in events if e.kind == "message"])
    receipts = [e.payload for e in events if e.kind == "tool.returned"]
    return result, events, receipts


def test_existing_bytes_are_not_written_or_snapshotted(app, tmp_path, monkeypatch):
    path = tmp_path / "note.txt"
    data = "原文\r\n".encode()
    path.write_bytes(data)
    monkeypatch.setattr("clearact_lite.storage.snapshots.atomic_write", lambda *_: pytest.fail("unexpected disk write"))
    result, events, receipts = run_script(
        app, ToolCall("same", "file_write", {"path": str(path), "text": data.decode()})
    )
    assert result.status == "finished"
    assert receipts[0]["executed"] and not receipts[0]["is_error"]
    assert receipts[0]["write"] == {"path": "note.txt", "sha256": digest(data), "changed": False}
    assert "Unchanged" in app.runner.provider.requests[1][-1].content
    assert not any(e.kind in {"file.write_prepared", "file.written"} for e in events)
    assert not (tmp_path / ".clearact" / "snapshots" / digest(data)).exists()
    assert path.read_bytes() == data


def test_creating_empty_file_is_a_change_and_empty_append_is_not(app, tmp_path):
    result, events, receipts = run_script(
        app,
        ToolCall("new", "file_write", {"path": "empty", "text": ""}),
        ToolCall("empty", "file_edit", {"path": "empty", "mode": "append", "expected_bytes": 0, "text": ""}),
    )
    assert result.status == "finished" and (tmp_path / "empty").read_bytes() == b""
    assert [r["write"]["changed"] for r in receipts] == [True, False]
    written, = [e for e in events if e.kind == "file.written"]
    app.restore(result.branch_id, written.id)
    assert not (tmp_path / "empty").exists()


def test_same_version_across_read_and_different_write_tools_pauses_before_next_request(app, tmp_path):
    path = tmp_path / "draft"
    path.write_bytes(b"body")
    result, events, receipts = run_script(
        app,
        ToolCall("first", "file_write", {"path": "./draft", "text": "body"}),
        ToolCall("read", "file_read", {"path": "draft"}),
        ToolCall("again", "file_edit", {"path": str(path), "mode": "replace", "old_text": "body", "text": "body"}),
    )
    assert result.status == "stopped" and result.model_calls == 3
    assert any(e.kind == "reliability.paused" for e in events)
    assert "write" not in receipts[1]
    assert receipts[0]["write"] == receipts[2]["write"]
    assert not receipts[2]["write"]["changed"] and receipts[2]["executed"]
    assert not any(e.kind == "file.written" for e in events)


def test_same_bytes_in_distinct_files_do_not_share_a_pause_counter(app, tmp_path):
    for name in ("first", "second"):
        (tmp_path / name).write_bytes(b"same")
    result, _, receipts = run_script(
        app,
        ToolCall("a", "file_write", {"path": "first", "text": "same"}),
        ToolCall("b", "file_write", {"path": "second", "text": "same"}),
        ToolCall("c", "file_edit", {"path": "second", "mode": "append", "expected_bytes": 4, "text": "!"}),
    )
    assert result.status == "finished"
    assert [r["write"]["changed"] for r in receipts] == [False, False, True]
    assert (tmp_path / "second").read_bytes() == b"same!"


def test_actual_changes_allow_return_to_prior_content_and_restore(app, tmp_path):
    path = tmp_path / "draft"
    path.write_bytes(b"A")
    result, events, receipts = run_script(
        app,
        ToolCall("first", "file_write", {"path": "draft", "text": "A"}),
        ToolCall("edit", "file_edit", {"path": "draft", "mode": "replace", "old_text": "A", "text": "B"}),
        ToolCall("return", "file_write", {"path": "draft", "text": "A"}),
        ToolCall("again", "file_write", {"path": "draft", "text": "A"}),
        ToolCall("other", "file_write", {"path": "other", "text": "A"}),
    )
    assert result.status == "finished"
    assert [r["write"]["changed"] for r in receipts] == [False, True, True, False, True]
    assert path.read_bytes() == (tmp_path / "other").read_bytes() == b"A"
    edits = [e for e in events if e.kind == "file.written" and e.payload["path"] == "draft"]
    assert len(edits) == 2
    app.restore(result.branch_id, edits[-1].id)
    assert path.read_bytes() == b"B"


def test_unchanged_save_cannot_clear_recovery_as_new_evidence(app, tmp_path):
    (tmp_path / "draft").write_bytes(b"same")

    class Provider:
        async def complete(self, messages, tools, on_delta):
            receipts = [e for e in app.events(branch) if e.kind == "tool.returned"]
            if len(receipts) < 2:
                return reply(calls=[ToolCall(f"failure{len(receipts)}", "missing_tool", {})])
            if len(receipts) == 2:
                return reply(calls=[ToolCall("same", "file_write", {"path": "draft", "text": "same"})])
            if len(receipts) == 3:
                return reply(calls=[ToolCall("claim", "task_checkpoint", {
                    "state": "claimed fixed", "changed_method": "rewrite", "next_steps": "finish",
                    "resolved": True, "evidence_event_ids": [receipts[-1].id],
                })])
            return reply("done")

    branch = app.fork()
    app.runner.provider = Provider()
    result = asyncio.run(app.run("revise", branch))
    events = app.events(branch)
    assert result.status == "finished"
    assert any(e.kind == "reliability.diagnosing" for e in events)
    assert any(e.kind == "task.checkpoint" and e.payload.get("resolved") for e in events)
    assert not any(e.kind == "reliability.resolved" for e in events)


def test_stale_append_offset_remains_a_deterministic_failure(app, tmp_path):
    (tmp_path / "draft").write_bytes("字".encode())
    result, events, receipts = run_script(
        app, ToolCall("stale", "file_edit", {"path": "draft", "mode": "append", "expected_bytes": 1, "text": ""})
    )
    assert result.status == "finished"
    assert receipts[0]["is_error"] and receipts[0]["error_kind"] == "deterministic"
    assert "write" not in receipts[0]
    assert not any(e.kind == "file.written" for e in events)
