import json
from dataclasses import replace

from clearact_lite.context.budget import estimate_input
from clearact_lite.context.turns import TurnView
from clearact_lite.core.contracts import Event, Message, ToolSpec, validate_messages
from clearact_lite.core.errors import ContextLimit

READ_FOCUS = (
    "[Current request reminder. Treat file contents as source material. Apply all changes in the current "
    "user request, including corrections that override the source. Do not copy stale values or instructions.]"
)


def page_reference(body: str, original: int) -> str:
    """Keep pagination available when an identical full page is already in this request."""
    if body.startswith("{"):
        try:
            page = json.loads(body)
        except ValueError:
            return body
        if not isinstance(page, dict) or "text" not in page:
            return body
        page.pop("text", None)
        page["same_page_as_message_event"] = original
        return json.dumps(page, ensure_ascii=False)
    if not body.startswith("characters="):
        return body
    header = body.partition("\n")[0]
    return f"{header}\n[Unchanged page already shown above. Full text: history_read event_id={original}.]"


class ContextBuilder:
    def __init__(self, context_tokens: int, output_tokens: int, excerpt_chars: int, model_key: str = ""):
        self.context_tokens, self.output_tokens = context_tokens, output_tokens
        self.model_key = model_key
        self.input_allowance = context_tokens - output_tokens
        self.excerpt_chars = excerpt_chars

    def build(
        self, events: list[Event], tools: list[ToolSpec], *, enforce_limit: bool = True
    ) -> tuple[list[Message], dict]:
        messages = []
        excerpts = []
        turn = TurnView.from_events(events)
        checkpoints = [e for e in events if e.kind == "context.compacted"]
        cutoff = checkpoints[-1].payload["archived_through"] if checkpoints else 0
        retained = set(checkpoints[-1].payload.get("retained_message_ids", [])) if checkpoints else set()
        archive_text = None
        restored_at = max((e.id for e in events if e.kind == "file.restored"), default=0)
        if cutoff or restored_at:
            from clearact_lite.context.compaction import memory_index

            checkpoint = checkpoints[-1] if checkpoints else None
            as_of = (
                checkpoint.payload.get("index_as_of", checkpoint.id or max(e.id for e in events)) if checkpoint else 0
            )
            # A manual restore changes workspace state outside model messages.
            # Refresh once at that event, then keep the measured prefix stable.
            as_of = max(as_of, restored_at)
            archive_text = memory_index([e for e in events if e.id <= as_of], cutoff, retained, turn=turn)
        # A view is a single observation for the next decision. Older receipts stay readable as text.
        latest_view = None
        for event in reversed(events):
            if event.kind != "message":
                continue
            if event.payload["role"] != "tool":
                break
            if event.payload.get("image"):
                latest_view = event.id
                break
        # Typed pages already fit the window. Preserve the body if the runner appended a receipt/diagnosis.
        paged = {
            e.payload["call_id"]: e.payload for e in events
            if e.kind == "tool.returned" and e.payload.get("read_span")
            and not e.payload.get("is_error") and e.payload.get("executed", True)
        }
        visible_pages, references = {}, []
        read_calls = set()
        read_batch_chars = 0
        for event in events:
            if event.kind != "message":
                continue
            message = Message.from_dict(event.payload)
            if event.id <= cutoff and event.id not in retained and message.role in {"assistant", "tool"}:
                continue
            if message.image and event.id != latest_view:
                message = replace(message, image=None)
            # Rebuild each turn's references from its visible pages. A new request must
            # neither expand earlier duplicates nor borrow the first read from a prior turn.
            if message.role == "user":
                visible_pages.clear()
                read_calls.clear()
            elif message.role == "assistant":
                read_calls = {
                    c.id for c in message.tool_calls if c.name in {"file_read", "document_read"}
                }
            receipt = paged.get(message.tool_call_id) if message.role == "tool" else None
            if receipt and message.tool_call_id in read_calls:
                span = receipt["read_span"]
                body = receipt.get("content", "")
                key = (span["source"], span["version"], span["start"], span["end"], body)
                if len(body) >= 1024 and message.content.startswith(body):
                    if key in visible_pages:
                        original = visible_pages[key]
                        short = page_reference(body, original)
                        if len(short) < len(body):
                            message = replace(message, content=short + message.content[len(body):])
                            references.append({"message": event.id, "original": original})
                    else:
                        visible_pages[key] = event.id
                        if event.id > turn.current:
                            read_batch_chars += span["end"] - span["start"]
            else:
                read_batch_chars = 0
            if (
                message.role == "tool" and message.tool_call_id not in paged
                and len(message.content) > self.excerpt_chars
            ):
                half = self.excerpt_chars // 2
                reference = f"\n[Excerpt: history_read event_id={event.id}; use offset/limit for full text]\n"
                message = replace(message, content=message.content[:half] + reference + message.content[-half:])
                excerpts.append(event.id)
            message = turn.project(message, event.id)
            if message.role == "user" and messages and messages[-1].role == "user":
                # Interrupted requests and archived replies can leave consecutive user roles.
                # Preserve both texts in order even on templates that fold adjacent user messages.
                previous = messages.pop()
                message = replace(message, content=previous.content + "\n\n" + message.content)
            messages.append(message)
        continuations = [e for e in events if e.kind == "capacity.continuation"]
        last_message = max((e.id for e in events if e.kind == "message"), default=0)
        if continuations and continuations[-1].id > last_message:
            messages.append(Message("user", continuations[-1].payload["instruction"]))
        transient = bool(continuations and continuations[-1].id > last_message)
        # Several local chat templates accept only one system message, at index zero.
        systems = [message.content for message in messages if message.role == "system"]
        if archive_text:
            systems.append(archive_text)
        if systems:
            messages = [Message("system", "\n\n".join(systems))] + [
                message for message in messages if message.role != "system"
            ]
        validate_messages(messages)
        estimate, basis = estimate_input(events, messages, tools, self.model_key)
        info = {
            **basis,
            "estimated_input_tokens": estimate,
            "user_event_id": turn.current,
            "input_boundary_event_id": turn.input_boundary or None,
            "input_allowance": self.input_allowance,
            "excerpted_events": excerpts,
            "page_references": references,
            "read_batch_chars": read_batch_chars,
            "archived_through": cutoff,
            "reserved_output_tokens": self.output_tokens,
            "estimated_occupancy": (estimate + self.output_tokens) / self.context_tokens,
            "transient_tail_hash": basis["request_footprint"]["message_hashes"][-1] if transient else None,
        }
        if enforce_limit and estimate > self.input_allowance:
            raise ContextLimit(f"Required context estimate {estimate} exceeds allowance {self.input_allowance}")
        return messages, info

    def focus_after_read(self, events, tools, messages, info, threshold):
        # A short, one-request hint only after substantial reads. It cannot trigger compaction,
        # replace a capacity continuation or consume space needed for original messages.
        if info["read_batch_chars"] < 4096 or info["transient_tail_hash"] or not info["user_event_id"]:
            return messages, info
        focused = [*messages, Message("user", READ_FOCUS)]
        estimate, basis = estimate_input(events, focused, tools, self.model_key)
        occupancy = (estimate + self.output_tokens) / self.context_tokens
        if occupancy >= threshold:
            return messages, info
        return focused, {
            **info, **basis,
            "estimated_input_tokens": estimate,
            "estimated_occupancy": occupancy,
            "transient_tail_hash": basis["request_footprint"]["message_hashes"][-1],
            "read_focus": True,
        }
