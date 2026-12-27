import asyncio

import pytest
from test_foundation import ScriptedProvider, reply

from clearact_lite.bootstrap import build_application
from clearact_lite.core.contracts import Message, ToolCall, Usage
from clearact_lite.settings import Settings


def test_large_event_bounds_keep_branch_cutoffs_and_exact_lookup_errors(tmp_path):
    app = build_application(Settings(tmp_path), ScriptedProvider([]))
    try:
        root = app.fork()
        first = app._emit(root)("run.started", {})
        child = app.fork(root)
        app._emit(root)("run.ended", {"status": "stopped"})
        last = app._emit(child)("run.ended", {"status": "finished"})
        huge = 2**100
        assert app.store.events(child, after_event=-huge, through_event=huge) == [first, last]
        assert app.store.events(child, after_event=first.id, through_event=huge) == [last]
        assert app.store.events(child, after_event=huge) == []
        assert app.store.events(child, through_event=-huge) == []
        with pytest.raises(ValueError, match="Unknown branch"):
            app.store.events("missing", after_event=huge)
        for invalid in (-huge, 0, 2**63, huge):
            with pytest.raises(ValueError, match="not registered"):
                app.artifact(child, invalid)
            with pytest.raises(ValueError, match="Restore requires"):
                app.restore(child, invalid)
        assert app.events(child) == [first, last]
    finally:
        app.close()


def test_topics_use_only_visible_prefixes_and_reflect_later_appends(tmp_path, monkeypatch):
    app = build_application(Settings(tmp_path), ScriptedProvider([]))
    try:
        root = app.fork()
        emit = app._emit(root)
        system = emit("message", Message("system", "instructions").to_dict())
        title = "中文🌎\0" * 30
        emit("message", Message("user", title).to_dict())
        started = emit("run.started", {})
        emit("run.ended", {"status": "finished"})
        child = app.fork(root)
        app._emit(child)("message", Message("user", "newer").to_dict())
        app._emit(child)("run.ended", {"status": "stopped"})
        before_end = app.fork(child, started.id)
        before_user = app.fork(child, system.id)
        app._emit(before_user)("message", Message("user", "").to_dict())
        emit("agent.identity", {"task_id": "internal"})
        hidden = app.fork(root)
        fresh = app.fork(hidden, 0)
        change = app._emit(child)("file.written", {"diff": "x" * 16000})
        read = app.store.events

        def filtered(branch, **kwargs):
            assert kwargs.get("kinds"), "Listing topics must not decode complete histories"
            return read(branch, **kwargs)

        monkeypatch.setattr(app.store, "events", filtered)
        topics = {b.id: b for b in app.branches()}
        assert set(topics) == {child, before_user, before_end, fresh}
        times = [topic.updated_at or "" for topic in topics.values()]
        assert times == sorted(times, reverse=True)
        assert topics[child].title == topics[before_end].title == title[:64]
        assert (topics[child].status, topics[child].updated_at) == ("stopped", change.created_at)
        assert (topics[before_end].status, topics[before_end].updated_at) == ("interrupted", started.created_at)
        assert (topics[before_user].title, topics[before_user].status) == ("", "ready")
        assert (topics[fresh].title, topics[fresh].updated_at) == ("新话题", None)
        app._emit(before_end)("run.ended", {"status": "failed"})
        assert {b.id: b.status for b in app.branches()}[before_end] == "failed"
    finally:
        app.close()


def test_incremental_reads_preserve_tool_arguments_and_delivery_boundaries(tmp_path, monkeypatch):
    class Adapter(ScriptedProvider):
        async def complete(self, messages, tools, on_delta):
            if len(self.requests) == 1:
                previous = next(m for m in messages if m.tool_calls)
                previous.tool_calls[0].arguments["text"] = "changed by adapter"
            return await super().complete(messages, tools, on_delta)

    provider = Adapter([
        reply("", [ToolCall("a", "file_write", {"path": "out.txt", "text": "original"})]),
        reply("", [ToolCall("b", "artifact_register", {"path": "out.txt"})]),
        reply(),
    ])
    app = build_application(Settings(tmp_path), provider)
    try:
        root = app.fork()
        app._emit(root)("model.returned", {"raw_response": "x" * 16000})
        early = app.fork(root)
        read = app.store.events
        reads = []

        def recorded(branch, **kwargs):
            reads.append(kwargs)
            return read(branch, **kwargs)

        monkeypatch.setattr(app.store, "events", recorded)
        result = asyncio.run(app.run("create a file", root))
        assert result.status == "finished" and result.usage == Usage(30, 6)
        assert sum(not r.get("after_event") and not r.get("kinds") for r in reads) <= 2
        previous = next(m for m in provider.requests[-1] if m.tool_calls)
        assert previous.tool_calls[0].arguments["text"] == "original"
        events = app.events(root)
        registered = next(e.id for e in events if e.kind == "artifact.registered")
        written = next(e.id for e in events if e.kind == "file.written")
        later = app.fork(root)
        reads.clear()
        with pytest.raises(ValueError, match="not registered"):
            app.artifact(early, registered)
        with pytest.raises(ValueError, match="Restore requires"):
            app.restore(early, written)
        assert app.artifact(later, registered) == ("out.txt", b"original")
        app.restore(later, written)
        assert not (tmp_path / "out.txt").exists()
        assert all(r["through_event"] == r["after_event"] + 1 for r in reads)
    finally:
        app.close()
