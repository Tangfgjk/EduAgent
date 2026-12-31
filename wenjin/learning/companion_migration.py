"""Explicit personal memory export and local-to-cloud project migration.

Never merges local SQLite records into a cloud Wenjin account automatically, and never
forges independent mastery evidence, quiz attempts, or BKT training rows from local
files. Publish personal memory and its replay receipt together in one transaction.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import time
from typing import Any

import httpx
from pydantic import Field

from wenjin.learning import check_cycles, goal_contract
from wenjin.learning.companion import (
    SESSION_FIELDS,
    Confirmation,
    CreateProject,
    LearningDashboard,
    Operation,
    SaveLearningSession,
    UpdateLearningProfile,
    _valid_companion_sessions,
)
from wenjin.learning.models import GoalContract, KnowledgeType, LearnerProfile
from wenjin.learning.self_regulation import ProcessNote
from wenjin.learning.storage import LearningStore

BUNDLE_SCHEMA = "wenjin.companion-bundle/v1"


def _req_id(migration_id: str, step: str) -> str:
    digest = hashlib.sha256(f"{migration_id}:{step}".encode("utf-8")).hexdigest()[:24]
    return f"mig_{digest}"


def export_memory_bundle(store: LearningStore, project_id: str) -> dict[str, Any]:
    """Export a single learning project's portable personal memory without mastery forgery."""
    from wenjin.learning.workspace_server import library_label

    p = store.load(project_id)
    if p is None:
        raise LookupError(f"找不到学习项目：{project_id}")
    topic = store.get_topic(project_id, progress=p)
    goal_text = (topic.metadata.goal if topic else "") or p.name or project_id
    active_goal = goal_contract.active(p)
    dash = LearningDashboard(project_id=project_id).snapshot(store, p)
    sessions = _valid_companion_sessions(p)
    objectives = [
        {"objective_id": k.id, "name": k.name, "type": k.type.value}
        for m in sorted(p.modules, key=lambda item: item.order)
        for k in m.knowledge_points
    ]
    objective_names = {o["objective_id"]: o["name"] for o in objectives}
    notes = [
        {
            "kind": n.kind,
            "text": n.text,
            "next_step": n.next_step,
            "at": n.at,
            "objective_name": objective_names.get(n.objective_id, ""),
        }
        for n in (p.process_notes or [])[-20:]
    ]
    portable_sessions = [
        {
            "objective_name": cp["objective_name"],
            "activity": cp["activity"],
            "stage": cp["stage"],
            "topic_focus": cp["topic_focus"],
            "last_prompt": cp["last_prompt"],
            "learner_response_summary": cp["learner_response_summary"],
            "hints_given": cp["hints_given"],
            "unresolved_question": cp["unresolved_question"],
            "next_step": cp["next_step"],
            "source_client": cp["source_client"],
            "updated_at": cp["updated_at"],
        }
        for cp in sorted(sessions.values(), key=lambda row: row["updated_at"], reverse=True)
    ]
    local_reference = [
        {
            "objective_name": row["objective_name"],
            "independent_correct": row["independent_correct"],
            "assisted_correct": row["assisted_correct"],
            "mistakes": row["mistakes"],
            "goal_achieved": row["goal_achieved"],
            "phase": row["phase"],
        }
        for row in dash["objectives"]
    ]
    return {
        "schema": BUNDLE_SCHEMA,
        "exported_at": time.time(),
        "source_space_label": library_label(),
        "project": {
            "source_project_id": p.book_id,
            "name": dash["name"],
            "goal": goal_text,
            "source_revision": p.version,
            "objectives": objectives,
        },
        "goal_contract": (
            {"level": active_goal.level, "summary": active_goal.summary} if active_goal else None
        ),
        "learner_profile": {
            key: value
            for key in ("preferences", "prior_knowledge", "time_budget")
            if (value := getattr(p.learner_profile, key, ""))
        },
        "process_notes": notes,
        "companion_sessions": portable_sessions,
        "local_evidence_reference": {
            "not_transferred_as_mastery_evidence": True,
            "objectives": local_reference,
        },
    }


def render_memory_markdown(bundle: dict[str, Any]) -> str:
    """Render an exported companion memory bundle into human-readable Markdown."""
    proj = bundle["project"]
    exported = datetime.fromtimestamp(bundle["exported_at"], tz=timezone.utc).strftime(
        "%Y-%m-%d %H:%M UTC"
    )
    lines = [
        f"# 桂子问津学习档案导出 · {proj['name']}",
        "",
        f"- 来源空间：{bundle.get('source_space_label', '本地学习库')}",
        f"- 导出时间：{exported}",
        f"- 学习目标：{proj['goal']}",
    ]
    gc = bundle.get("goal_contract")
    if gc:
        lines.append(f"- 已确认目标等级：`{gc['level']}` — {gc['summary']}")
    lines.append("")
    lines.append("## 知识点清单与本地参考计数（不作为云端独立掌握证明）")
    for ref in bundle.get("local_evidence_reference", {}).get("objectives", []):
        lines.append(
            f"- **{ref['objective_name']}**：独立答对 {ref['independent_correct']} 次，"
            f"受助答对 {ref['assisted_correct']} 次，待巩固错题 {ref['mistakes']} 道，阶段 `{ref['phase']}`"
        )
    profile = bundle.get("learner_profile") or {}
    if profile:
        lines.extend(["", "## 学习画像（自述）"])
        for label, key in (
            ("已有基础", "prior_knowledge"),
            ("讲解偏好", "preferences"),
            ("可用时间", "time_budget"),
        ):
            if profile.get(key):
                lines.append(f"- {label}：{profile[key]}")
    sessions = bundle.get("companion_sessions") or []
    if sessions:
        lines.extend(["", "## 已保存的跨端教学接续断点"])
        for cp in sessions:
            lines.append(
                f"- **{cp['objective_name']}**（`{cp['activity']}` / `{cp['stage']}`）：{cp['topic_focus']}"
            )
            if cp.get("unresolved_question"):
                lines.append(f"  - 未解疑问：{cp['unresolved_question']}")
            if cp.get("next_step"):
                lines.append(f"  - 建议下一步：{cp['next_step']}")
    notes = bundle.get("process_notes") or []
    if notes:
        lines.extend(["", "## 近期学习自述与反思"])
        for note in notes:
            extra = f"（下一步：{note['next_step']}）" if note.get("next_step") else ""
            lines.append(f"- `[{note['kind']}]` {note['text']}{extra}")
    lines.append("")
    return "\n".join(lines)


def validate_bundle(bundle: dict[str, Any]) -> None:
    if bundle.get("schema") != BUNDLE_SCHEMA:
        raise ValueError("不支持的迁移包格式")
    project = bundle.get("project")
    if not isinstance(project, dict):
        raise ValueError("缺少项目")
    for rows, lower, upper in (
        (project.get("objectives"), 1, 7),
        (bundle.get("process_notes", []), 0, 20),
        (bundle.get("companion_sessions", []), 0, 7),
    ):
        if not isinstance(rows, list) or not lower <= len(rows) <= upper:
            raise ValueError("迁移记录数量不符合要求")


def _timestamp(value, now):
    if type(value) not in (int, float) or not 0 < value <= now + 300:
        raise ValueError("无效的学习记录时间")
    return float(value)


class ImportLearningMemory(Operation):
    """Create only. A later replay must never update the student's current project."""

    read_only = False
    confirmed: Confirmation
    migration_id: str = Field(min_length=1, max_length=256)
    bundle: dict[str, Any]

    def run(self, store):
        validate_bundle(self.bundle)
        try:
            return self._import(store)
        except (KeyError, TypeError, AttributeError, OverflowError) as exc:
            raise ValueError("迁移包字段不完整或类型错误") from exc

    def _import(self, store):
        b = self.bundle
        project = b["project"]
        create = CreateProject(
            name=project["name"],
            goal=project["goal"],
            objectives=[item["name"] for item in project["objectives"]],
            request_id=_req_id(self.migration_id, "create"),
            confirmed=True,
        )
        target = create.project_id()
        stable = {k: v for k, v in b.items() if k not in {"exported_at", "source_space_label"}}
        fingerprint = hashlib.sha256(
            json.dumps(stable, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()
        ).hexdigest()
        def replay(existing):
            receipt = existing.companion_import_receipt
            if receipt.get("fingerprint") != fingerprint:
                raise RuntimeError("迁移编号已占用或内容已变化，请核对目标项目后使用新的迁移编号")
            return receipt["result"]

        existing = store.load(target)
        if existing is not None:
            return replay(existing)

        types = {
            item["name"]: KnowledgeType(item.get("type", "concept")).value
            for item in project["objectives"]
        }

        def initialize(tx):
            p = tx.progress
            now = time.time()
            profile = b.get("learner_profile") or {}
            fields = UpdateLearningProfile(
                project_id=target, revision=0, confirmed=True, **profile
            ).model_dump(
                include={"preferences", "time_budget", "prior_knowledge"}, exclude_none=True
            )
            goal = b.get("goal_contract")
            if fields or goal:
                p.learner_profile = LearnerProfile(**fields, updated_at=now)
            if goal:
                contract = GoalContract(
                    version=1,
                    assessment_version=1,
                    level=goal["level"],
                    summary=goal["summary"].strip(),
                    time_budget=p.learner_profile.time_budget,
                    confirmed_at=now,
                    evidence_since=now,
                    request_id=_req_id(self.migration_id, "goal"),
                )
                p.goal_contract = contract
                p.goal_history.append(contract.model_copy(deep=True))
                p.learner_profile.target_level = contract.summary
                p.support_goal_updated_at = now
            self._notes(p, now)
            self._sessions(p, now)
            result = dict(
                target_project_id=target,
                revision=tx.base_revision + 1,
                goal_migrated=bool(goal),
                profile_migrated=bool(fields),
                notes_migrated=len(b.get("process_notes", [])),
                sessions_migrated=len(p.companion_sessions),
                mastery_evidence_forged=False,
            )
            p.companion_import_receipt = {"fingerprint": fingerprint, "result": result}
            tx.emit("companion.memory_imported", result)

        try:
            create.create(store, initialize=initialize, types=types)
        except (ValueError, RuntimeError):
            # A concurrent import may have won the create-only transaction.
            winner = store.load(target)
            if winner is None:
                raise
            return replay(winner)
        return replay(store.load(target))

    def _notes(self, p, now):
        version = goal_contract.assessment_version(p)
        points = {k.name: k.id for m in p.modules for k in m.knowledge_points}
        for idx, note in enumerate(self.bundle.get("process_notes", [])):
            name = note.get("objective_name")
            p.process_notes.append(
                ProcessNote(
                    id=_req_id(self.migration_id, f"note-{idx}"),
                    goal_version=version,
                    objective_id=points[name] if name else "",
                    kind=note["kind"],
                    text=note["text"].strip(),
                    next_step=note.get("next_step", ""),
                    at=_timestamp(note["at"], now),
                )
            )
        refs = self.bundle.get("local_evidence_reference", {}).get("objectives", [])
        independent = sum(int(r.get("independent_correct", 0)) for r in refs)
        mistakes = sum(int(r.get("mistakes", 0)) for r in refs)
        if independent or mistakes:
            p.process_notes.append(
                ProcessNote(
                    id=_req_id(self.migration_id, "local-ref-note"),
                    goal_version=version,
                    kind="monitor",
                    text=f"本地参考记录含独立答对 {independent} 次、待巩固错题 {mistakes} 道，仅作自述，未直接计入云端掌握度。",
                    next_step="在目标空间用新题独立核查薄弱知识点",
                    at=now,
                )
            )

    def _sessions(self, p, now):
        points = {k.name: k for m in p.modules for k in m.knowledge_points}
        for idx, cp in enumerate(self.bundle.get("companion_sessions", [])):
            kp = points.get(cp["objective_name"])
            if kp is None or kp.id in p.companion_sessions:
                raise ValueError("教学断点与知识点无法一一对应")
            record = SaveLearningSession(
                project_id=p.book_id,
                revision=0,
                confirmed=True,
                objective_id=kp.id,
                request_id=_req_id(self.migration_id, f"session-{idx}"),
                **{k: cp[k] for k in SESSION_FIELDS if k != "objective_id" and k in cp},
            )
            p.companion_sessions[kp.id] = {
                **record.model_dump(include=set(SESSION_FIELDS) | {"request_id"}),
                "objective_scope": check_cycles.objective_scope(kp, p),
                "material_revision": p.material_revision,
                "updated_at": _timestamp(cp["updated_at"], now),
            }


def migrate_bundle_to_store(bundle, target_store, *, migration_id: str, confirmed: bool = False):
    return ImportLearningMemory(bundle=bundle, migration_id=migration_id, confirmed=confirmed).run(
        target_store
    )


def migrate_bundle_via_api(
    bundle, client: httpx.Client, *, migration_id: str, confirmed: bool = False
):
    command = ImportLearningMemory(bundle=bundle, migration_id=migration_id, confirmed=confirmed)
    validate_bundle(bundle)
    response = client.post(
        "/api/mastery-paths/companion/import_learning_memory", json=command.model_dump()
    )
    response.raise_for_status()
    return response.json()


def _default_home(kind: str) -> Path:
    return Path.home() / ".wenjin" / ("study" if kind == "study" else "companion")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_exp = sub.add_parser(
        "export", help="Export a local project's personal memory to JSON/Markdown"
    )
    p_exp.add_argument("--source", choices=("companion", "study"), default="companion")
    p_exp.add_argument("--home", type=Path)
    p_exp.add_argument("--project-id", required=True)
    p_exp.add_argument("--format", choices=("json", "markdown"), default="json")
    p_exp.add_argument("--output", type=Path)

    p_mig = sub.add_parser(
        "migrate", help="Explicitly migrate a local project to cloud or another local space"
    )
    p_mig.add_argument("--source", choices=("companion", "study"), default="companion")
    p_mig.add_argument("--home", type=Path)
    p_mig.add_argument("--project-id", required=True)
    target = p_mig.add_mutually_exclusive_group(required=True)
    target.add_argument(
        "--target-api", help="Authenticated Wenjin API origin (reads WENJIN_MCP_TOKEN)"
    )
    target.add_argument("--target-home", type=Path, help="Target local learning home")
    p_mig.add_argument(
        "--migration-id", help="Deterministic idempotency ID (defaults to project ID)"
    )
    p_mig.add_argument(
        "--confirm", action="store_true", help="Explicitly confirm executing the migration"
    )

    args = parser.parse_args()
    src_home = args.home or _default_home(args.source)
    store = LearningStore(src_home / "learning")
    bundle = export_memory_bundle(store, args.project_id)

    if args.cmd == "export":
        rendered = (
            render_memory_markdown(bundle)
            if args.format == "markdown"
            else json.dumps(bundle, ensure_ascii=False, indent=2) + "\n"
        )
        if args.output:
            args.output.write_text(rendered, encoding="utf-8")
            print(f"Exported -> {args.output}")
        else:
            print(rendered)
        return

    preview = {
        "project": bundle["project"]["name"],
        "objectives": [o["name"] for o in bundle["project"]["objectives"]],
        "has_goal_contract": bool(bundle["goal_contract"]),
        "profile_fields": list((bundle["learner_profile"] or {}).keys()),
        "notes_count": len(bundle["process_notes"]),
        "sessions_count": len(bundle["companion_sessions"]),
        "note": "本地独立核查成绩不会伪造为云端掌握度，仅作为参考自述保留。",
    }
    if not args.confirm:
        print("DRY RUN (pass --confirm to execute):")
        print(json.dumps(preview, ensure_ascii=False, indent=2))
        return

    mig_id = args.migration_id or f"{args.source}-{args.project_id}"
    if args.target_home:
        result = migrate_bundle_to_store(
            bundle,
            LearningStore(args.target_home / "learning"),
            migration_id=mig_id,
            confirmed=True,
        )
    else:
        from wenjin.mcp_server import validate_origin

        api_origin = validate_origin(args.target_api)
        token = os.environ.get("WENJIN_MCP_TOKEN", "").strip()
        if not token:
            raise SystemExit("请先在环境变量 WENJIN_MCP_TOKEN 中提供目标账号的问津登录凭据。")
        with httpx.Client(
            base_url=api_origin,
            headers={"Authorization": "Bearer " + token},
            follow_redirects=False,
            trust_env=False,
            timeout=20,
        ) as client:
            result = migrate_bundle_via_api(bundle, client, migration_id=mig_id, confirmed=True)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
