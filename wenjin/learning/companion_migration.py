"""Explicit personal memory export and local-to-cloud project migration.

Never merges local SQLite records into a cloud Wenjin account automatically, and never
forges independent mastery evidence, quiz attempts, or BKT training rows from local
files. Migration replays only learner-owned project structure, goal contract, profile,
self-regulation notes, and valid teaching session checkpoints through the standard
companion operations with deterministic request IDs.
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

from wenjin.learning import goal_contract
from wenjin.learning.companion import (
    OPERATIONS,
    LearningDashboard,
    _valid_companion_sessions,
)
from wenjin.learning.storage import LearningStore
from wenjin.learning.workspace_server import library_label
from wenjin.mcp_server import validate_origin

BUNDLE_SCHEMA = "wenjin.companion-bundle/v1"


def _req_id(migration_id: str, step: str) -> str:
    digest = hashlib.sha256(f"{migration_id}:{step}".encode("utf-8")).hexdigest()[:24]
    return f"mig_{digest}"


def export_memory_bundle(store: LearningStore, project_id: str) -> dict[str, Any]:
    """Export a single learning project's portable personal memory without mastery forgery."""
    p = store.load(project_id)
    if p is None:
        raise LookupError(f"找不到学习项目：{project_id}")
    topic = store.get_topic(project_id, progress=p)
    goal_text = (topic.metadata.goal if topic else "") or p.name or project_id
    active_goal = goal_contract.active(p)
    dash = LearningDashboard(project_id=project_id).run(store)
    sessions = _valid_companion_sessions(p)
    objectives = [
        {"objective_id": k.id, "name": k.name, "type": k.type.value}
        for m in sorted(p.modules, key=lambda item: item.order)
        for k in m.knowledge_points
    ]
    notes = [
        {
            "kind": n.kind,
            "text": n.text,
            "next_step": n.next_step,
            "at": n.at,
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
            "goal": goal_text[:500],
            "source_revision": p.version,
            "objectives": objectives,
        },
        "goal_contract": (
            {"level": active_goal.level, "summary": active_goal.summary} if active_goal else None
        ),
        "learner_profile": dash["profile"],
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
        raise ValueError(f"不支持的迁移包格式：{bundle.get('schema')!r}")
    objectives = bundle.get("project", {}).get("objectives") or []
    if not 1 <= len(objectives) <= 7:
        raise ValueError("迁移仅支持包含 1 至 7 个知识点的学习项目")


def _migrate_with_executor(
    bundle: dict[str, Any],
    execute,
    *,
    migration_id: str,
    confirmed: bool,
) -> dict[str, Any]:
    if confirmed is not True:
        raise ValueError("迁移必须经过学习者明确确认（confirmed=True）")
    validate_bundle(bundle)
    proj = bundle["project"]
    objective_names = [item["name"] for item in proj["objectives"]]
    created = execute(
        "create_project",
        {
            "name": proj["name"][:100],
            "goal": proj["goal"][:500],
            "objectives": objective_names,
            "request_id": _req_id(migration_id, "create"),
            "confirmed": True,
        },
    )
    target_id = created["project_id"]
    revision = created["revision"]

    # Map objective names -> target objective IDs
    dash = execute("get_learning_dashboard", {"project_id": target_id})
    revision = dash["revision"]
    id_by_name = {row["objective_name"]: row["objective_id"] for row in dash["objectives"]}

    gc = bundle.get("goal_contract")
    goal_migrated = False
    if gc and not dash["goal"]["confirmed"]:
        res = execute(
            "confirm_goal",
            {
                "project_id": target_id,
                "revision": revision,
                "level": gc["level"],
                "summary": gc["summary"][:1500],
                "request_id": _req_id(migration_id, "goal"),
                "confirmed": True,
            },
        )
        revision = res["revision"]
        goal_migrated = True

    profile = bundle.get("learner_profile") or {}
    profile_fields = {
        k: str(profile[k])[:2000]
        for k in ("prior_knowledge", "preferences", "time_budget")
        if profile.get(k)
    }
    profile_migrated = False
    if profile_fields:
        res = execute(
            "update_learning_profile",
            {
                "project_id": target_id,
                "revision": revision,
                **profile_fields,
                "confirmed": True,
            },
        )
        revision = res["revision"]
        profile_migrated = True

    notes_migrated = 0
    for idx, note in enumerate(bundle.get("process_notes") or []):
        res = execute(
            "save_learning_note",
            {
                "project_id": target_id,
                "revision": revision,
                "request_id": _req_id(migration_id, f"note-{idx}"),
                "kind": note["kind"],
                "text": str(note["text"])[:1500],
                "next_step": str(note.get("next_step") or "")[:600],
                "confirmed": True,
            },
        )
        revision = res["revision"]
        notes_migrated += 1

    # Record a clear provenance summary note if the local project had prior practice/checks
    refs = bundle.get("local_evidence_reference", {}).get("objectives", [])
    total_local_ind = sum(int(r.get("independent_correct") or 0) for r in refs)
    total_local_mistakes = sum(int(r.get("mistakes") or 0) for r in refs)
    if total_local_ind or total_local_mistakes:
        summary_text = (
            f"迁移自{bundle.get('source_space_label', '本地学习库')}（原项目 {proj['source_project_id']}）："
            f"本地参考记录含独立答对 {total_local_ind} 次、待巩固错题 {total_local_mistakes} 道；"
            "按证据边界要求，这些记录仅作参考，未直接计入云端掌握度。"
        )
        res = execute(
            "save_learning_note",
            {
                "project_id": target_id,
                "revision": revision,
                "request_id": _req_id(migration_id, "local-ref-note"),
                "kind": "monitor",
                "text": summary_text[:1500],
                "next_step": "在目标空间用新题独立核查薄弱知识点",
                "confirmed": True,
            },
        )
        revision = res["revision"]

    sessions_migrated = 0
    for idx, cp in enumerate(bundle.get("companion_sessions") or []):
        target_oid = id_by_name.get(cp["objective_name"])
        if not target_oid:
            continue
        res = execute(
            "save_learning_session",
            {
                "project_id": target_id,
                "revision": revision,
                "objective_id": target_oid,
                "request_id": _req_id(migration_id, f"session-{idx}"),
                "activity": cp.get("activity") or "tutoring",
                "stage": cp.get("stage") or "practice",
                "topic_focus": str(cp.get("topic_focus") or cp["objective_name"])[:240],
                "last_prompt": str(cp.get("last_prompt") or "")[:800],
                "learner_response_summary": str(cp.get("learner_response_summary") or "")[:600],
                "hints_given": int(cp.get("hints_given") or 0),
                "unresolved_question": str(cp.get("unresolved_question") or "")[:400],
                "next_step": str(cp.get("next_step") or "")[:400],
                "source_client": str(cp.get("source_client") or "migrated")[:60],
                "confirmed": True,
            },
        )
        revision = res["revision"]
        sessions_migrated += 1

    return {
        "target_project_id": target_id,
        "revision": revision,
        "goal_migrated": goal_migrated,
        "profile_migrated": profile_migrated,
        "notes_migrated": notes_migrated,
        "sessions_migrated": sessions_migrated,
        "mastery_evidence_forged": False,
    }


def migrate_bundle_to_store(
    bundle: dict[str, Any],
    target_store: LearningStore,
    *,
    migration_id: str,
    confirmed: bool = False,
) -> dict[str, Any]:
    """Replay an exported bundle into a target LearningStore."""

    def execute(op_name: str, payload: dict[str, Any]) -> dict[str, Any]:
        return OPERATIONS[op_name].model_validate(payload).run(target_store)

    return _migrate_with_executor(bundle, execute, migration_id=migration_id, confirmed=confirmed)


def migrate_bundle_via_api(
    bundle: dict[str, Any],
    client: httpx.Client,
    *,
    migration_id: str,
    confirmed: bool = False,
) -> dict[str, Any]:
    """Replay an exported bundle into an authenticated Wenjin Web/cloud account."""

    def execute(op_name: str, payload: dict[str, Any]) -> dict[str, Any]:
        resp = client.post(f"/api/mastery-paths/companion/{op_name}", json=payload)
        resp.raise_for_status()
        return resp.json()

    return _migrate_with_executor(bundle, execute, migration_id=migration_id, confirmed=confirmed)


def _default_home(kind: str) -> Path:
    return Path.home() / ".wenjin" / ("study" if kind == "study" else "companion")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_exp = sub.add_parser("export", help="Export a local project's personal memory to JSON/Markdown")
    p_exp.add_argument("--source", choices=("companion", "study"), default="companion")
    p_exp.add_argument("--home", type=Path)
    p_exp.add_argument("--project-id", required=True)
    p_exp.add_argument("--format", choices=("json", "markdown"), default="json")
    p_exp.add_argument("--output", type=Path)

    p_mig = sub.add_parser("migrate", help="Explicitly migrate a local project to cloud or another local space")
    p_mig.add_argument("--source", choices=("companion", "study"), default="companion")
    p_mig.add_argument("--home", type=Path)
    p_mig.add_argument("--project-id", required=True)
    target = p_mig.add_mutually_exclusive_group(required=True)
    target.add_argument("--target-api", help="Authenticated Wenjin API origin (reads WENJIN_MCP_TOKEN)")
    target.add_argument("--target-home", type=Path, help="Target local learning home")
    p_mig.add_argument("--migration-id", help="Deterministic idempotency ID (defaults to project ID)")
    p_mig.add_argument("--confirm", action="store_true", help="Explicitly confirm executing the migration")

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
