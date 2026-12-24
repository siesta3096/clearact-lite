"""Bounded failure recovery. No model calls, task classification or automatic action replay."""

import hashlib
import json
import os
import time
from dataclasses import asdict, replace

from clearact_lite.core.contracts import FileWrite, ReadSpan, RecoveryState, ToolCall, ToolResult
from clearact_lite.core.errors import RecoveryExhausted


def state_from_events(events):
    states = [e for e in events if e.kind == "reliability.updated"]
    return RecoveryState.from_dict(states[-1].payload) if states else RecoveryState()


def extend_ranges(ranges, span: ReadSpan):
    """Merge visible character ranges. A gap always remains unread, even between two known ranges."""
    if span.start >= span.end or any(a <= span.start and span.end <= b for a, b in ranges):
        return ranges, False
    merged = []
    for start, end in sorted([*ranges, [span.start, span.end]]):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    # Bound scattered reads without ever filling an unobserved gap.
    if len(merged) > 64:
        merged.pop(0 if merged[0][0] != span.start else -1)
    return merged, True


def observation_hash(name, content, image_hash=None):
    """Compare evidence independently of per-observation IDs and journal coordinates."""
    if name == "desktop_action" and image_hash:
        return image_hash
    if name in {"browser_read", "browser_action"}:
        try:
            receipt = json.loads(content)
        except ValueError:
            receipt = None
        if isinstance(receipt, dict) and (name == "browser_read" or "evaluation" in receipt):
            diagnostics = receipt.get("diagnostics")
            if isinstance(diagnostics, dict):
                diagnostics.pop("document_id", None)
                errors = diagnostics.get("errors")
                if isinstance(errors, list):
                    for error in errors:
                        if isinstance(error, dict):
                            for key in ("document_id", "sequence", "event_id"):
                                error.pop(key, None)
                content = json.dumps(receipt, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(content.encode()).hexdigest()


class Recovery:
    def __init__(self, context, settings):
        self.context, self.settings = context, settings
        events = context.store.events(context.branch_id)
        self.state = state_from_events(events)
        self.previous_run_ended = any(e.kind == "run.ended" for e in events)
        self.input_failures = {}
        self.redirects = 0
        self.paused_input = None

    def named_input(self, call):
        path = call.arguments.get("path")
        if not isinstance(path, str) or call.name not in {"file_read", "document_read"}:
            return None
        candidate = self.context.workspace / path
        return candidate if candidate in self.context.input_files else None

    def save(self, **values):
        self.state = replace(self.state, **values)
        self.context.emit("reliability.updated", asdict(self.state))

    def resume_by_user(self):
        if self.state.paused or (self.state.started_at and (self.previous_run_ended or self.context.input_files)):
            # Waiting for the next user is not diagnosis time. Identical failed actions still
            # hit their original signatures and start the clock again if attempted.
            source = "user_inputs" if self.context.input_files else "user_turn"
            self.context.emit("reliability.resumed", {"previous_state": asdict(self.state), "source": source})
            self.state = RecoveryState(failures=self.state.failures)
            self.save()
        elif not self.state.started_at and self.state.observations:
            self.save(observations={})

    def budget(self):
        s = self.state
        if s.paused:
            raise RecoveryExhausted(s.reason)
        if self.input_failures and max(self.redirects, s.blocked_rounds) >= self.settings.recovery_blocked_rounds:
            self.paused_input = next(reversed(self.input_failures)).name
            reason = f"未能读取「{self.paused_input}」。请核对文件的完整路径，或在工作台用加号上传文件。"
            self.save(paused=True, reason=reason, blocked_rounds=max(self.redirects, s.blocked_rounds))
            raise RecoveryExhausted(reason)
        if not s.started_at:
            return
        reason = ""
        if s.blocked_rounds >= self.settings.recovery_blocked_rounds:
            reason = "No new evidence after the bounded diagnosis opportunities"
        if time.time() - s.started_at >= self.settings.recovery_timeout_seconds:
            reason = "Recovery time budget exhausted"
        if s.output_tokens >= self.settings.recovery_output_tokens:
            reason = "Recovery output budget exhausted"
        if reason:
            self.save(paused=True, reason=reason)
            raise RecoveryExhausted(reason)

    def model_returned(self, reply):
        if self.state.started_at:
            reported = reply.usage.output_tokens
            bound = len(json.dumps(reply.message.to_dict(), ensure_ascii=False).encode("utf-8"))
            self.save(
                output_tokens=self.state.output_tokens + (reported if reported is not None else bound),
                output_estimated=self.state.output_estimated or reported is None,
            )

    def signature(self, call):
        args = call.arguments
        if call.name in {"file_read", "document_read"} and (
            type(args.get("offset", 0)) is int and args.get("offset", 0) >= 0
            and type(args.get("limit", 1)) is int and 1 <= args.get("limit", 1) <= 12000
        ):
            # Pagination cannot repair an inaccessible file. Keep page/sheet and invalid arguments distinct.
            args = {k: v for k, v in args.items() if k not in {"offset", "limit"}}
        return hashlib.sha256(
            json.dumps([call.name, args], ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()

    def observation_key(self, call, span=None):
        if span:
            return f"{call.name}:" + hashlib.sha256(span.source.encode()).hexdigest()
        if call.name == "desktop_action" and call.arguments.get("action") == "view":
            return f"desktop_view:{call.arguments.get('window_id')}"
        if call.name == "browser_action" and call.arguments.get("action") == "evaluate":
            return "browser_evaluate"
        return self.signature(call)

    def evidence(self, call, payload):
        if payload.get("read_span"):
            span = ReadSpan(**payload["read_span"])
            return self.observation_key(call, span), span.version
        return self.observation_key(call), observation_hash(
            call.name, payload["content"], payload.get("image", {}).get("sha256")
        )

    def version(self, call, *, include_browser=True):
        # Content hashes, never mtimes. External state is deliberately not claimed to be fully known.
        versions = {}
        events = self.context.store.events(self.context.branch_id)
        paths = {e.payload["path"] for e in events if e.kind in {"file.written", "file.restored"}}
        supplied = call.arguments.get("path")
        if isinstance(supplied, str):
            candidate = self.context.workspace / supplied
            if candidate.is_relative_to(self.context.workspace):
                paths.add(supplied)
            elif call.name in {"file_read", "document_read"}:
                # Never probe an ungranted external path. A new user turn can supply a corrected input.
                versions["input_turn"] = max((e.id for e in events if e.kind == "run.started"), default=0)
        for relative in sorted(paths):
            path = (self.context.workspace / relative).resolve()
            if not path.is_relative_to(self.context.workspace.resolve()) or ".clearact" in path.parts:
                continue
            try:
                versions[relative] = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
            except OSError:
                versions[relative] = "unreadable"
        successful = {
            e.payload["call_id"]
            for e in events
            if e.kind == "tool.returned" and not e.payload.get("is_error") and e.payload.get("executed", True)
        }
        browser_changes = [
            e.id
            for e in events
            if e.kind == "tool.started"
            and e.payload["call_id"] in successful
            and (
                e.payload["name"] == "browser_open"
                or (
                    e.payload["name"] == "browser_action"
                    and e.payload["arguments"].get("action") not in {"tabs", "screenshot", "assert_text"}
                )
            )
        ]
        # Local file changes and explicit browser actions reopen a failed action, not its episode budget.
        if include_browser and call.name.startswith("browser_"):
            versions["browser_change_event"] = max(browser_changes, default=0)
        return hashlib.sha256(json.dumps(versions, sort_keys=True).encode()).hexdigest()

    def before(self, call):
        self.budget()
        if (
            self.input_failures and call.name in {"file_list", "file_read", "document_read"}
            and self.named_input(call) is None
        ):
            # A redirect is scoped to this turn. One blocked directory lookup must not start a
            # diagnosis timer that expires while the user is locating the missing file.
            self.redirects += 1
            failed_input = next(reversed(self.input_failures))
            self.context.emit("reliability.blocked", {
                "call_id": call.id, "reason": "unresolved_input", "input": str(failed_input),
                "blocked_rounds": self.redirects, "executed": False,
            })
            return ToolResult(
                f"Not executed. The requested input {failed_input} is still unread. "
                "Directory listing and substitute files are unavailable. Explain the blocker to the user "
                "and request a corrected path or upload.",
                True, "blocked",
            )
        failure = self.state.failures.get(self.signature(call))
        if not failure or failure["count"] < self.settings.repeated_failure_limit:
            return None
        if failure["kind"] not in {"validation", "deterministic"} or failure["version"] != self.version(call):
            return None
        self.save(
            blocked_rounds=self.state.blocked_rounds + 1,
            started_at=self.state.started_at or time.time(),
            started_event_id=self.state.started_event_id or failure["result_event_id"],
        )
        self.context.emit("reliability.blocked", {"call_id": call.id, "failure": failure, "executed": False})
        return ToolResult(
            "Not executed: this unchanged action failed repeatedly. Inspect the error and recorded successful "
            "interfaces, then change the method or relevant state. Another identical blocked choice consumes "
            "the remaining diagnosis budget. Last error: " + failure["error"],
            True,
            "blocked",
        )

    def observe_write(self, write: FileWrite, event_id: int):
        # A file_edit and a file_write may leave exactly the same file unchanged.
        key = "text_write:" + os.path.normcase(write.path)
        previous = self.state.observations.get(key)
        if write.changed:
            if previous:
                self.save(observations={k: v for k, v in self.state.observations.items() if k != key})
            return
        count = previous["count"] + 1 if previous and previous["version"] == write.sha256 else 1
        observations = dict(self.state.observations)
        observations.pop(key, None)
        observations[key] = {
            "name": "unchanged_write",
            "result_hash": write.sha256,
            "version": write.sha256,
            "count": count,
            "event_id": event_id,
        }
        # A single idempotent save need not put the whole task on a diagnosis deadline.
        values = {"observations": dict(list(observations.items())[-32:])}
        if count >= self.settings.recovery_blocked_rounds:
            values.update(
                paused=True,
                reason=f"Repeated writes left {write.path} unchanged. Apply a different edit or finish.",
                blocked_rounds=count,
                started_at=self.state.started_at or time.time(),
                started_event_id=self.state.started_event_id or event_id,
            )
        self.save(**values)

    def after(self, call, result, result_event_id):
        if result.write and not result.is_error:
            self.observe_write(result.write, result_event_id)
            if not result.write.changed:
                return None
        signature = self.signature(call)
        source_path = self.named_input(call)
        if source_path and result.is_error:
            self.input_failures.setdefault(source_path, set()).add(signature)
        elif source_path in self.input_failures:
            previous_errors = self.input_failures.pop(source_path)
            if not self.input_failures:
                self.redirects = 0
            remaining = {key: item for key, item in self.state.failures.items() if key not in previous_errors}
            if not remaining and not any(
                item["count"] >= self.settings.unchanged_result_limit for item in self.state.observations.values()
            ):
                self.resolve("The named input was read successfully", [result_event_id])
            else:
                self.save(failures=remaining)
        if result.is_error:
            version = self.version(call)
            failures = dict(self.state.failures)
            old = failures.get(signature, {})
            error = result.content[:1200]
            count = old.get("count", 0) + 1 if old.get("error") == error and old.get("version") == version else 1
            failures[signature] = {
                "name": call.name,
                "result_event_id": result_event_id,
                "error": error,
                "arguments_event_id": next(
                    e.id
                    for e in reversed(self.context.store.events(self.context.branch_id))
                    if e.kind == "message" and any(c.get("id") == call.id for c in e.payload.get("tool_calls", []))
                ),
                "kind": result.error_kind,
                "version": version,
                "count": count,
            }
            # Preserve original action through its journal reference; do not copy large file bodies here.
            # A single ordinary failure does not put the rest of a long task on a repair deadline.
            started_at = self.state.started_at
            if count >= self.settings.repeated_failure_limit or call.name == "agent_task":
                started_at = started_at or time.time()
            self.save(
                started_at=started_at,
                started_event_id=self.state.started_event_id or (result_event_id if started_at else 0),
                failures=failures,
                blocked_rounds=0 if old and old.get("version") != version else self.state.blocked_rounds,
            )
            if count == self.settings.repeated_failure_limit:
                self.context.emit("reliability.diagnosing", {"failure": failures[signature]})
            if source_path:
                return (
                    f"[The user requested {source_path}. No content was read. Correct the read of this input "
                    "if possible. Otherwise explain the problem and request a corrected path or upload. "
                    "Do not call file_list or substitute other files.]"
                )
        elif signature in self.state.failures:
            failures = dict(self.state.failures)
            del failures[signature]
            self.save(failures=failures)
            if not failures:
                self.resolve("Previously failed action now succeeded", [result_event_id])
        if call.name == "task_checkpoint" and not result.is_error and call.arguments.get("resolved"):
            evidence = call.arguments.get("evidence_event_ids", [])
            events = self.context.store.events(self.context.branch_id)
            first_failure = min(
                (f["result_event_id"] for f in self.state.failures.values()),
                default=self.state.started_event_id or result_event_id,
            )
            stale_hashes = {
                (key, item["result_hash"])
                for key, item in self.state.observations.items()
                if item["count"] >= self.settings.unchanged_result_limit
            }
            calls = {
                e.payload["call_id"]: ToolCall(e.payload["call_id"], e.payload["name"], e.payload["arguments"])
                for e in events
                if e.kind == "tool.started"
            }
            valid = [
                e.id
                for e in events
                if first_failure < e.id < result_event_id
                and e.id in evidence
                and e.kind == "tool.returned"
                and not e.payload.get("is_error")
                and e.payload.get("executed", True)
                and e.payload.get("write", {}).get("changed", True)
                and (
                    (source := calls.get(e.payload["call_id"])) is None
                    or self.evidence(source, e.payload) not in stale_hashes
                )
            ]
            if valid and call.arguments.get("changed_method"):
                self.resolve("Model reported recovery with tool evidence; not independent acceptance", valid)
        if not result.is_error:
            return self.observe(call, result, result_event_id)
        return None

    def observe(self, call, result, event_id):
        # Only known observations. Never infer a failed desktop action from its input receipt.
        browser_eval = call.name == "browser_action" and call.arguments.get("action") == "evaluate"
        desktop_view = call.name == "desktop_action" and result.image is not None
        if call.name == "browser_action" and call.arguments.get("action") == "wait":
            self.save(observations={k: v for k, v in self.state.observations.items() if k != "browser_evaluate"})
            return None
        if not desktop_view and not browser_eval and call.name not in {
            "file_read",
            "history_read",
            "file_list",
            "document_read",
            "browser_read",
        }:
            return None
        span = result.read_span
        key = self.observation_key(call, span)
        previous = self.state.observations.get(key, {})
        if span:
            version = result_hash = span.version
            unchanged = previous.get("version") == version
            ranges, gained = extend_ranges(previous.get("ranges", []) if unchanged else [], span)
            same = unchanged and not gained
        else:
            result_hash = observation_hash(call.name, result.content, result.image.sha256 if result.image else None)
            version = key if desktop_view else self.version(call, include_browser=False)
            same = previous.get("result_hash") == result_hash and previous.get("version") == version
        count = previous.get("count", 0) + 1 if same else 1
        observations = dict(self.state.observations)
        observations[key] = {
            "name": call.name,
            "result_hash": result_hash,
            "version": version,
            "count": count,
            "event_id": event_id,
            **({"ranges": ranges} if span else {}),
        }
        # Bounded index; history remains complete. An active diagnosis budget is never reset by eviction.
        observations = dict(list(observations.items())[-32:])
        values = {"observations": observations}
        limit = self.settings.unchanged_result_limit
        if count >= limit:
            values.update(
                started_at=self.state.started_at or time.time(),
                started_event_id=self.state.started_event_id or event_id,
            )
            if count > limit:
                values["blocked_rounds"] = self.state.blocked_rounds + 1
        elif previous and not same:
            values["blocked_rounds"] = 0
        self.save(**values)
        if count == limit:
            self.context.emit(
                "reliability.diagnosing",
                {
                    "reason": "already_read_range" if span else "unchanged_successful_observation",
                    "result_event_id": event_id,
                    "count": count,
                    "not_a_failure_verdict": True,
                },
            )
        if count >= limit:
            if span:
                return (
                    "[Diagnosis: these character ranges were already returned for this version. "
                    "Use the evidence already available. Read an uncovered range only if needed for the user goal. "
                    "Further redundant reads share the current pause budget.]"
                )
            return (
                "[Diagnosis: successful execution has returned the same evidence repeatedly, despite any argument "
                "variations. This is not proof that side effects failed. Change the hypothesis or inspect relevant "
                "state instead of repeating this check. Use task_checkpoint to record the problem, changed method "
                "and success criterion; cite NEW successful evidence to report resolution. Expected asynchronous "
                "waiting can use the explicit browser wait action. Unchanged checks share the same bounded "
                "diagnosis budget; two further unchanged observations will pause this run.]"
            )
        return None

    def resolve(self, reason, evidence):
        self.context.emit("reliability.resolved", {"reason": reason, "evidence_event_ids": evidence})
        self.state = RecoveryState()
        self.context.emit("reliability.updated", asdict(self.state))
