import json
from dataclasses import asdict

from clearact_lite.core.contracts import InterfaceContract, ToolResult, ToolSpec
from clearact_lite.core.ports import DelegationPort, ToolContext
from clearact_lite.tools.files import object_schema

INTERFACE_SCHEMA = object_schema(
    {
        "name": {"type": "string", "minLength": 1},
        "provider_task": {"type": "string", "minLength": 1},
        "signature": {"type": "string", "minLength": 1},
        "consumers": {"type": "array", "items": {"type": "string"}},
        "invariants": {"type": "string"},
    },
    ["name", "provider_task", "signature"],
)


class PlanTask:
    spec = ToolSpec(
        "task_plan",
        "Plan separate implementation deliverables for separable work. Split by responsibility where possible "
        "(e.g. rules, persistence/transfer and UI); a test-only task is not an implementation deliverable. "
        "Keep each assignment bounded with owned files, actual dependencies and a concrete output. "
        "Use contracts for shared interfaces and name who implements the entry point. "
        "Copy exact user-specified control names into the UI task as accessible labels, not placeholders. "
        "Optional task tools selects execution capabilities; null/omitted defaults to file/document tools, "
        "and an empty list selects none. history_read/task_checkpoint are always included. "
        "Add browser/MCP tools explicitly when needed. "
        "Optional contracts declares named provider/consumer interfaces without changing dependencies. "
        "Plan children for concrete implementation outputs. The parent assembles, checks, and delivers; "
        "leave check-only children out unless requested. Replacing a plan preserves older versions.",
        object_schema(
            {
                "interfaces": {"type": "string"},
                "contracts": {"type": "array", "items": INTERFACE_SCHEMA},
                "tasks": {
                    "type": "array",
                    "minItems": 1,
                    "items": object_schema(
                        {
                            "id": {"type": "string", "minLength": 1},
                            "instruction": {"type": "string", "minLength": 1},
                            "deliverable": {"type": "string"},
                            "files": {
                                "type": "array",
                                "minItems": 1,
                                "items": object_schema(
                                    {"path": {"type": "string"}, "purpose": {"type": "string"}}, ["path", "purpose"]
                                ),
                            },
                            "depends_on": {"type": "array", "items": {"type": "string"}},
                            "tools": {
                                "type": ["array", "null"],
                                "items": {"type": "string"},
                                "description": "Execution tools; history_read/task_checkpoint are always available.",
                            },
                        },
                        ["id", "instruction", "files"],
                    ),
                },
            },
            ["interfaces", "tasks"],
        ),
    )

    def __init__(self, manager: DelegationPort):
        self.manager = manager

    async def execute(self, arguments: dict, context: ToolContext) -> ToolResult:
        return ToolResult(json.dumps(self.manager.plan(arguments, context), ensure_ascii=False))


class DelegateTask:
    spec = ToolSpec(
        "agent_task",
        "Execute a planned task in an independent child context, serially on the local model. "
        "Parent receives interfaces, unresolved work, file changes and available check evidence even after a pause; "
        "full child messages stay in its branch. "
        "Integrate the project using applicable child evidence, and check only gaps or affected behavior. "
        "Child may continue from existing files after interruption.",
        object_schema({"task_id": {"type": "string"}}, ["task_id"]),
    )

    def __init__(self, manager: DelegationPort):
        self.manager = manager

    async def execute(self, arguments: dict, context: ToolContext) -> ToolResult:
        result = await self.manager.execute(arguments["task_id"], context)
        return ToolResult(json.dumps(result, ensure_ascii=False), result["result"]["status"] != "finished")


class SaveCheckpoint:
    spec = ToolSpec(
        "task_checkpoint",
        "Save a concise working checkpoint: current state, unresolved work and next steps. "
        "Optional interfaces records actual exported signatures using the plan contract shape; unresolved lists "
        "remaining work. Preserved through context compaction. Model-authored, not verified acceptance.",
        object_schema(
            {
                "state": {"type": "string"},
                "next_steps": {"type": "string"},
                "problem": {"type": "string"},
                "changed_method": {"type": "string"},
                "success_criterion": {"type": "string"},
                "resolved": {"type": "boolean"},
                "interfaces": {"type": "array", "items": INTERFACE_SCHEMA},
                "unresolved": {"type": "array", "items": {"type": "string"}},
                "evidence_event_ids": {"type": "array", "items": {"type": "integer", "minimum": 1}},
            },
            ["state", "next_steps"],
        ),
    )

    async def execute(self, arguments: dict, context: ToolContext) -> ToolResult:
        value = dict(arguments)
        if "interfaces" in value:
            interfaces = tuple(InterfaceContract.from_dict(item) for item in value["interfaces"])
            assignments = [e for e in context.store.events(context.branch_id) if e.kind == "task.assignment"]
            if assignments and any(item.provider_task != assignments[-1].payload["task"]["id"] for item in interfaces):
                raise ValueError("Checkpoint interface provider must be the assigned task")
            value["interfaces"] = [asdict(item) for item in interfaces]
        event = context.emit("task.checkpoint", {**value, "source": "model", "verified": False})
        return ToolResult(f"Working checkpoint recorded at event {event.id}")
