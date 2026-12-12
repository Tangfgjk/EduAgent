"""Native task tools: proposals and AI drafts cannot confirm learner contracts."""

import asyncio
import hashlib
import json
from typing import Literal

from pydantic import Field, StrictInt

from deeptutor.core.tool_protocol import BaseTool, ToolDefinition, ToolResult
from deeptutor.learning.inquiry_models import InquirySpec, StrictModel


class InquiryToolInput(StrictModel):
    action: Literal["read", "propose", "save_draft", "next_step", "request_review"]
    task_id: str = Field(default="", max_length=100)
    source_revision: StrictInt = Field(default=0, ge=0)
    spec: InquirySpec | None = None
    milestone_id: str = Field(default="", max_length=60)
    parent_version: StrictInt = Field(default=0, ge=0)
    artifact_version: StrictInt = Field(default=0, ge=0)
    content: str = Field(default="", max_length=24000)
    values: dict[str, str] = Field(default_factory=dict, max_length=30)
    source_ids: list[str] = Field(default_factory=list, max_length=12)
    reason: str = Field(default="", max_length=600)


class MasteryInquiryTool(BaseTool):
    def get_definition(self):
        return ToolDefinition(
            name="mastery_inquiry",
            description="Read or advance a project inquiry task. Read live source_revision first. Propose editable task contracts/milestones with existing objective IDs (or none); only learner UI may confirm them. Save AI-generated artifact drafts with exact current parent_version; never claim learner authorship. next_step stores a reason, not completion. request_review schedules an independent version-bound artifact review, not mastery assessment. Use existing rag/research, classroom, teaching and new independent checks as needed; preserve pending tasks and learner help choices.",
            raw_parameters=InquiryToolInput.model_json_schema(),
        )

    async def execute(self, **kwargs):
        from deeptutor.capabilities.mastery.tools import (
            _new_service,
            _resolve_path_id,
            _resolve_session_id,
            _resolve_turn_id,
        )
        from deeptutor.learning import inquiry

        try:
            args = InquiryToolInput.model_validate(
                {k: v for k, v in kwargs.items() if not k.startswith("_")}
            )
            store = _new_service().store
            project = _resolve_path_id(kwargs)
            if not project:
                raise ValueError("请先进入一个学习项目")
            if args.action == "read":
                value = await asyncio.to_thread(
                    inquiry.load, store, project, args.task_id, args.artifact_version
                )
                if value["task"]:
                    value["task"].pop("contract_history", None)
                    value["task"].pop("artifact_history", None)
                return ToolResult(content=json.dumps(value, ensure_ascii=False))
            session, turn = _resolve_session_id(kwargs), _resolve_turn_id(kwargs)
            if not session or not turn:
                raise ValueError("保存智能体任务建议需有效会话和轮次")
            request = (
                "agent-" + hashlib.sha256((turn + args.model_dump_json()).encode()).hexdigest()[:64]
            )
            if args.action == "request_review":
                from deeptutor.learning.inquiry_jobs import submit

                result = await asyncio.to_thread(
                    submit,
                    store,
                    project,
                    args.source_revision,
                    request,
                    "review",
                    args.task_id,
                    args.artifact_version,
                )
            else:
                payload = args.model_dump(mode="json")
                payload["action"] = {"save_draft": "save", "next_step": "next"}.get(
                    args.action, args.action
                )
                payload["request_id"] = request
                result = await asyncio.to_thread(
                    inquiry.command,
                    store,
                    project,
                    payload,
                    actor="tutor_model",
                    session_id=session,
                    turn_id=turn,
                )
                result = {
                    "source_revision": result["source_revision"],
                    "task": result["task"],
                    "saved": True,
                    "ability_credit": False,
                }
                result["task"].pop("contract_history", None)
                result["task"].pop("artifact_history", None)
            return ToolResult(content=json.dumps(result, ensure_ascii=False))
        except (ValueError, LookupError, RuntimeError) as exc:
            return ToolResult(content=str(exc), success=False)
