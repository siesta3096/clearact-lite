"""Lossless archive, bounded factual working index; no summarizer model calls."""

import json
from dataclasses import asdict

from clearact_lite.context.turns import TurnView
from clearact_lite.core.contracts import (
    BrowserDiagnostic,
    Event,
    Message,
    RecoveryState,
    TaskHandoff,
    ToolFact,
)
from clearact_lite.core.errors import ContextLimit


def tool_facts(events: list[Event]) -> list[dict]:
    """Bounded, verbatim successful receipts, balanced by tool/action; no inferred API facts."""
    calls, results, buckets = {}, {}, {}
    for event in events:
        if event.kind == "tool.returned":
            results[event.payload["call_id"]] = event
    for event in events:
        if event.kind != "message":
            continue
        message = Message.from_dict(event.payload)
        for call in message.tool_calls:
            calls[call.id] = (event, call)
        if message.role != "tool" or message.tool_call_id not in calls:
            continue
        receipt = results.get(message.tool_call_id)
        if receipt and (receipt.payload.get("is_error") or not receipt.payload.get("executed", True)):
            continue
        if not receipt and message.content.startswith(("[Tool error]", "Execution interrupted")):
            continue
        source, call = calls[message.tool_call_id]
        args, truncated = {}, len(message.content) > 240
        for key, value in call.arguments.items():
            if key in {"text", "old_text", "new_text"} and call.name in {"file_write", "file_edit"}:
                truncated = True
                continue
            encoded = json.dumps(value, ensure_ascii=False)
            if len(encoded) > 768:
                args[key] = {"prefix": encoded[:512], "suffix": encoded[-256:], "truncated": True}
                truncated = True
            else:
                args[key] = value
        fact = ToolFact(
            call.name,
            args,
            message.content[:240],
            source.id,
            receipt.id if receipt else event.id,
            event.branch_id,
            truncated,
        )
        key = (call.name, str(call.arguments.get("action", "")))
        buckets[key] = [*buckets.get(key, []), asdict(fact)][-2:]
    return sorted([fact for bucket in buckets.values() for fact in bucket], key=lambda fact: fact["result_event_id"])[
        -16:
    ]


def child_index(event: Event, current_turn: int) -> dict:
    """Keep active evidence inline. Older child journals stay addressable by event and branch."""
    data = event.payload
    if event.id >= current_turn:
        return {"event_id": event.id, **data}
    result = data.get("result", {})
    handoff = data.get("handoff", {})
    return {
        "event_id": event.id,
        "task_id": data.get("task_id"),
        "branch_id": data.get("branch_id"),
        "plan_event_id": data.get("plan_event_id"),
        "report_event_id": handoff.get("report_event_id"),
        "handoff_event_id": handoff.get("event_id"),
        "result": {k: result[k] for k in ("status", "answer", "error") if k in result},
        "files": data.get("files", []),
        "acceptance": data.get("acceptance"),
    }


def memory_index(events: list[Event], cutoff: int, retained_ids=(), *, turn: TurnView | None = None) -> str:
    turn = turn or TurnView.from_events(events)
    input_boundary = turn.input_boundary
    # Later turns can reuse supplied evidence without reviving the previous operating steps.
    decision_start = turn.current if input_boundary else 0
    changes = {}
    browser_errors = {}
    latest_tail = None
    prior = {}
    active = []
    for event in events:
        if event.id < decision_start and event.kind in {
            "task.plan", "task.checkpoint", "task.handoff", "agent.finished", "reliability.paused"
        }:
            prior[event.kind] = event.id
        if event.id >= input_boundary:
            active.append(event)
        if event.id >= input_boundary and event.kind == "browser.diagnostic":
            data = {**event.payload, "event_id": event.id}
            diagnostic = BrowserDiagnostic(**data)
            key = (diagnostic.session_id, diagnostic.document_id, diagnostic.kind, diagnostic.message, diagnostic.url)
            browser_errors[key] = diagnostic.context_view()
        if event.kind in {"file.written", "file.restored"}:
            changes[event.payload["path"]] = {
                "path": event.payload["path"],
                "sha256": event.payload.get("after_hash", event.payload.get("restored_hash")),
                "bytes": event.payload.get("bytes"),
                "event_id": event.id,
                "operation": event.kind,
            }
            if event.id >= input_boundary:
                latest_tail = {
                    "path": event.payload["path"], "event_id": event.id, "text": event.payload.get("text_tail")
                }
    archived = [
        e
        for e in events
        if e.kind == "message"
        and e.id <= cutoff
        and e.id not in retained_ids
        and e.payload["role"] in {"assistant", "tool"}
    ]
    facts, earlier_results = [], {}
    for fact in tool_facts(active):
        if fact["call_event_id"] in retained_ids or fact["call_event_id"] > cutoff:
            continue
        if fact["call_event_id"] < decision_start:
            earlier_results.setdefault(fact["name"], []).append(fact["result_event_id"])
        else:
            facts.append(fact)
    # Do not quote a successful receipt twice. A batch may contain both failures and
    # successes, so associate the exact result event with its call, not the batch ID.
    fact_ids = {f["result_event_id"] for f in facts}
    covered = {e.payload["call_id"] for e in active if e.kind == "tool.returned" and e.id in fact_ids}
    receipts = []
    for event in archived[-12:]:
        if event.id < decision_start:
            continue
        message = Message.from_dict(event.payload)
        if message.role == "tool" and message.tool_call_id in covered:
            continue
        if message.tool_calls:
            if not message.content and all(c.id in covered for c in message.tool_calls):
                continue
            receipts.append(
                {
                    "event_id": event.id,
                    "note": message.content[:400],
                    "tools": [
                        {
                            "name": c.name,
                            **{
                                k: c.arguments[k]
                                for k in ("path", "task_id", "mode", "offset", "limit")
                                if k in c.arguments
                            },
                        }
                        for c in message.tool_calls
                    ],
                }
            )
        elif message.content:
            receipts.append({"event_id": event.id, "role": message.role, "excerpt": message.content[:240]})
    plans = [e for e in active if e.kind == "task.plan"]
    children = [e for e in active if e.kind == "agent.finished"]
    checkpoints = [e for e in active if e.kind == "task.checkpoint" and e.id >= decision_start]
    assignments = [e for e in active if e.kind == "task.assignment"]
    checkpoint = checkpoints[-1] if checkpoints else None
    recoveries = [e for e in active if e.kind == "reliability.updated" and e.id >= decision_start]
    recovery = RecoveryState.from_dict(recoveries[-1].payload) if recoveries else RecoveryState()
    recovery_view = recovery.context_view()
    if input_boundary:
        recovery_view["failures"] = {
            k: v for k, v in recovery_view["failures"].items() if v.get("result_event_id", 0) >= decision_start
        }
    handoffs = [e for e in active if e.kind == "task.handoff"]
    index = {
        "type": "archived_history_index_not_original_dialogue",
        "archived_through": cutoff,
        "archived_message_count": len(archived),
        "recent_archived_receipts": receipts,
        "recent_browser_errors_observed_not_current_health": list(browser_errors.values())[-4:],
        "successful_tool_facts": facts,
        "recovery_state": recovery_view,
        "recent_file_versions": list(changes.values())[-24:],
        "latest_file_tail": latest_tail,
        "assigned_increment": assignments[-1].payload if assignments else None,
        "plan": plans[-1].payload if plans else None,
        "child_results": [child_index(e, turn.current) for e in children[-12:]],
        "recent_task_handoffs": [
            {"event_id": e.id, **TaskHandoff.from_dict(e.payload).context_view()} for e in handoffs[-3:]
        ],
        "working_checkpoint": {
            "event_id": checkpoint.id,
            "model_authored": checkpoint.payload,
            "newer_file_event_ids": [v["event_id"] for v in changes.values() if v["event_id"] > checkpoint.id],
        }
        if checkpoint
        else None,
    }
    if input_boundary:
        index["input_boundary_user_event_id"] = input_boundary
        index["earlier_history_event_ids"] = prior
        index["earlier_tool_result_event_ids"] = earlier_results
        omitted = [
            {"message_event_id": i, **span} for i, span in turn.input_pages(active).items()
            if i <= cutoff and i not in retained_ids
        ]
        if omitted:
            index["archived_inputs_retrieve_via_history_read"] = omitted[-12:]
        # Use the delivered ranges, never a requested limit or an inferred contiguous prefix.
        index["recent_read_spans"] = [
            {"event_id": e.id, "start": e.payload["read_span"]["start"], "end": e.payload["read_span"]["end"]}
            for e in active
            if e.kind == "tool.returned" and e.payload.get("read_span") and not e.payload.get("is_error")
        ][-6:]
    heading = (
        "[Context archive index. Older assistant/tool transactions are archived, not deleted. "
        if cutoff
        else "[Working state index after explicit workspace restore. "
    )
    return (
        heading + "All original user requirements remain verbatim below. This factual index is not a semantic "
        "summary. Full text is available through history_read when needed. File versions and write positions "
        "are recorded facts; a model-authored checkpoint may predate the listed file events. "
        "This index does not add a task or request another review.]\n" + json.dumps(index, ensure_ascii=False)
    )


def transaction_groups(events: list[Event]) -> list[list[Event]]:
    groups, current, pending = [], [], set()
    for event in events:
        if event.kind != "message":
            continue
        message = Message.from_dict(event.payload)
        if message.role == "assistant":
            current = [event]
            pending.update(c.id for c in message.tool_calls)
            if not pending:
                groups.append(current)
        elif message.role == "tool":
            current.append(event)
            pending.discard(message.tool_call_id)
            if not pending:
                groups.append(current)
    return groups


def transaction_boundaries(events: list[Event]) -> list[int]:
    return [group[-1].id for group in transaction_groups(events)]


def prepare_context(builder, events, tools, emit, settings):
    messages, info = builder.build(events, tools, enforce_limit=False)
    if settings and settings.auto_compact and info["estimated_occupancy"] >= settings.compact_threshold:
        cutoff = info["archived_through"]
        groups = transaction_groups(events)
        turn = TurnView.from_events(events)
        protected = {e.id for e in groups[-1] if e.id >= turn.input_boundary} if groups else set()
        writes = [
            e for e in events if e.id >= turn.input_boundary and e.kind in {"file.written", "file.restored"}
        ]
        if writes and writes[-1].kind == "file.written":
            written = writes[-1]
            for group in groups:
                if group[0].id < written.id < group[-1].id:
                    protected.update(e.id for e in group)
                    break
        pages = turn.input_pages(events)
        input_groups = [g for g in groups if any(item.id in pages for item in g)]
        candidates = [group[-1].id for group in groups if group[-1].id > cutoff]
        if cutoff and turn.input_boundary > cutoff:
            # A new request may arrive directly after a checkpoint with a large retained
            # older transaction. It can be released even if no further action was taken.
            candidates.insert(0, cutoff)
        as_of = max((e.id for e in events), default=0)

        def project(point, keep):
            draft = Event(
                0,
                "",
                "context.compacted",
                {"archived_through": point, "index_as_of": as_of, "retained_message_ids": sorted(keep)},
                "",
            )
            projected, after = builder.build([*events, draft], tools, enforce_limit=False)
            return point, projected, after

        def improves(after):
            # A shorter archive can lose the measured prefix and cost more under the
            # byte bound. Never persist a projection that worsens or still cannot fit.
            return (
                after["unmeasured_byte_bound"] < info["unmeasured_byte_bound"]
                and after["estimated_input_tokens"] < info["estimated_input_tokens"]
                and after["estimated_input_tokens"] <= after["input_allowance"]
            )

        chosen = None
        # Keep whole input transactions, newest first. Try all once, then halve the range
        # to bound projection work even with hundreds of pages. Older text stays addressable.
        count = len(input_groups)
        while candidates and count:
            keep = protected.union(e.id for g in input_groups[-count:] for e in g)
            if keep == protected:
                break
            trial = project(candidates[-1], keep)
            after = trial[2]
            if after["estimated_occupancy"] < settings.compact_threshold and improves(after):
                protected, chosen = keep, trial
                if after["estimated_occupancy"] > settings.compact_target:
                    candidates = []
                break
            count //= 2
        for point in candidates:
            _, projected, after = project(point, protected)
            if improves(after) and (
                chosen is None or after["estimated_input_tokens"] < chosen[2]["estimated_input_tokens"]
                or after["estimated_occupancy"] <= settings.compact_target
            ):
                chosen = (point, projected, after)
            if chosen and after["estimated_occupancy"] <= settings.compact_target:
                break
        if chosen:
            point, projected, after = chosen
            checkpoint = emit(
                "context.compacted",
                {
                    "archived_through": point,
                    "index_as_of": as_of,
                    "retained_message_ids": sorted(protected),
                    "retained_input_page_ids": sorted(pages.keys() & protected),
                    "before_estimated_tokens": info["estimated_input_tokens"],
                    "after_estimated_tokens": after["estimated_input_tokens"],
                    "threshold": settings.compact_threshold,
                    "target": settings.compact_target,
                    "estimator": info["estimator"],
                    "after_estimator": after["estimator"],
                    "target_reached": after["estimated_occupancy"] <= settings.compact_target,
                    "working_set_preserved": True,
                    "method": "complete_transaction_archive_with_factual_index",
                    "pinned_user_event_ids": [
                        e.id for e in events if e.kind == "message" and e.payload["role"] == "user"
                    ],
                },
            )
            messages, info = projected, {**after, "checkpoint_event_id": checkpoint.id}
    if info["estimated_input_tokens"] > info["input_allowance"]:
        raise ContextLimit(
            "User requirements and working context do not fit after available compaction; history preserved"
        )
    threshold = settings.compact_threshold if settings and settings.auto_compact else 1.0
    return builder.focus_after_read(events, tools, messages, info, threshold)
