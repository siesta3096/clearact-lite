"""Measure branch lookup and continuation on synthetic histories, with no network access."""

import asyncio
import hashlib
import json
import sys
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from statistics import median
from time import perf_counter

from clearact_lite.bootstrap import build_application
from clearact_lite.core.contracts import Message, ModelReply, ToolCall, Usage
from clearact_lite.settings import Settings


class LocalSequence:
    """A deterministic test double. Compare actual projected messages, not generated token counts."""

    def __init__(self, workspace):
        self.workspace = workspace
        self.inputs = []

    async def complete(self, messages, tools, on_delta):
        data = json.dumps([m.to_dict() for m in messages], ensure_ascii=False, sort_keys=True)
        data = data.replace(json.dumps(str(self.workspace))[1:-1], "WORKSPACE")
        self.inputs.append(hashlib.sha256(data.encode()).hexdigest())
        n = len(self.inputs)
        if n > 12:
            return ModelReply(Message("assistant", "done"), "stop", Usage())
        call = ToolCall(f"step-{n}", "file_write", {"path": "counter.txt", "text": str(n)})
        return ModelReply(Message("assistant", tool_calls=(call,)), "tool_calls", Usage())


def fixture(app):
    # Several forks share their large input history. Keep a mixture of completed and interrupted runs.
    branch = app.fork()
    emit = app._emit(branch)
    emit("message", Message("system", "Work in the current branch.").to_dict())
    emit("message", Message("user", "原始任务" * 22).to_dict())
    emit("run.started", {})
    for i in range(180):
        emit("model.returned", {"raw_response": "x" * 16000, "call": i})
        emit("file.write_prepared", {"diff": "y" * 16000})
    emit("message", Message("assistant", "ready").to_dict())
    emit("run.ended", {"status": "finished"})
    for i in range(10):
        fork = app.fork(branch)
        child = app._emit(fork)
        if i % 2 == 0:
            child("run.started", {})
        if i % 3 == 0:
            child("run.ended", {"status": "stopped"})
    hidden = app.fork()
    app._emit(hidden)("agent.identity", {"task_id": "internal"})
    return branch


def main():
    root = Path(__file__).resolve().parents[1] / "records/evals/2026-12-27-long-work/history"
    folder = root / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    folder.mkdir(parents=True)
    provider = LocalSequence(folder)
    app = build_application(Settings(folder, context_tokens=65536), provider)
    try:
        branch = fixture(app)
        timings = []
        for i in range(6):
            start = perf_counter()
            topics = app.branches()
            if i:
                timings.append(round(1000 * (perf_counter() - start), 3))
        assert len(topics) == 11
        assert all(t.title == ("原始任务" * 22)[:64] for t in topics)
        assert sorted(t.status for t in topics) == sorted(["finished"] * 4 + ["interrupted"] * 3 + ["stopped"] * 4)
        start = perf_counter()
        run = asyncio.run(app.run("继续", branch))
        elapsed = round(1000 * (perf_counter() - start), 3)
        assert run.status == "finished" and run.model_calls == 13
        assert (folder / "counter.txt").read_text("utf8") == "12"
        assert len([e for e in app.events(branch) if e.kind == "model.returned"]) == 193
        result = {
            "mode": "synthetic_offline", "list_ms": timings, "median_ms": median(timings),
            "continuation_ms": elapsed, "run": asdict(run), "input_hashes": provider.inputs,
        }
        (folder / "result.json").write_text(json.dumps(result, indent=2), "utf8")
        print(folder, result["median_ms"], elapsed, file=sys.stdout)
    finally:
        app.close()


if __name__ == "__main__":
    main()
