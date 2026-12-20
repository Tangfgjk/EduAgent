"""Durable, leased personal-training jobs and autonomous curriculum planning."""

import asyncio
from pathlib import Path
import time
from typing import Literal
import uuid

from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from deeptutor.learning.diagnostic_datasets import create_snapshot
from deeptutor.learning.personal_training import connection, scope, train


def initialize(c):
    c.execute(
        "CREATE TABLE IF NOT EXISTS personal_training_jobs (id text PRIMARY KEY,scope text NOT NULL,project text NOT NULL,revision bigint NOT NULL,status text NOT NULL,lease_until double precision NOT NULL DEFAULT 0,attempts int NOT NULL DEFAULT 0,body jsonb NOT NULL, UNIQUE(scope,project,revision))"
    )


def submit(store, path_id, revision):
    from deeptutor.multi_user.context import get_current_user
    from deeptutor.services.workspace.context import current_workspace_id

    user = get_current_user()
    with connection() as c:
        initialize(c)
        key = scope(store)
        c.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (key + path_id,))
        old = c.execute(
            "SELECT id,status,body FROM personal_training_jobs WHERE scope=%s AND project=%s AND revision=%s",
            (key, path_id, revision),
        ).fetchone()
        if old:
            return public_job(old)
        snapshot = create_snapshot(store, path_id, revision, (), False, True)
        job = {
            "id": uuid.uuid4().hex,
            "created_at": time.time(),
            "source_revision": revision,
            "snapshot_id": snapshot["id"],
            "db_path": str(store.db_path),
            "user": {
                "id": user.id,
                "username": user.username,
                "role": user.role,
                "kind": user.scope.kind,
                "root": str(user.scope.root),
            },
            "workspace": current_workspace_id(),
        }
        c.execute(
            "INSERT INTO personal_training_jobs(id,scope,project,revision,status,body) VALUES (%s,%s,%s,%s,'queued',%s)",
            (job["id"], key, path_id, revision, Jsonb(job)),
        )
        return public_job((job["id"], "queued", job))


def public_job(row):
    return {
        "id": row[0],
        "status": row[1],
        **{
            k: v
            for k, v in row[2].items()
            if k in {"created_at", "source_revision", "snapshot_id", "run_id", "planning", "error"}
        },
    }


def list_jobs(store, path_id):
    if store.load(path_id) is None:
        raise LookupError("Learning project not found")
    with connection() as c:
        initialize(c)
        return [
            public_job(r)
            for r in c.execute(
                "SELECT id,status,body FROM personal_training_jobs WHERE scope=%s AND project=%s ORDER BY body->>'created_at' DESC LIMIT 20",
                (scope(store), path_id),
            )
        ]


class PlanDecision(BaseModel):
    action: Literal["keep", "reorder"]
    reason: str = Field(min_length=1, max_length=2000)
    module_order: list[str] = Field(default_factory=list)
    point_order: dict[str, list[str]] = Field(default_factory=dict)


def apply_decision(
    store, path_id, decision, revision, job_id, *, authority="tutor_agent", audit=None
):
    def apply(tx):
        if tx.base_revision != revision:
            raise RuntimeError("Learning state changed during planning; retry with fresh evidence")
        if decision.action == "reorder":
            focus = (
                tx.progress.pending_question.knowledge_point_id
                if tx.progress.pending_question
                else None
            )
            if focus is None:
                active = next(
                    (m for m in tx.progress.modules if m.id == tx.progress.current_module_id), None
                )
                if active and 0 <= tx.progress.current_kp_index < len(active.knowledge_points):
                    focus = active.knowledge_points[tx.progress.current_kp_index].id
            modules = {m.id: m for m in tx.progress.modules}
            if set(decision.module_order) != set(modules) or len(decision.module_order) != len(
                modules
            ):
                raise ValueError("Invalid module set")
            if set(decision.point_order) - set(modules):
                raise ValueError("Unknown module")
            original = [k.id for m in tx.progress.modules for k in m.knowledge_points]
            planned = []
            for order, key in enumerate(decision.module_order):
                module = modules[key]
                points = {k.id: k for k in module.knowledge_points}
                ids = decision.point_order.get(key, list(points))
                if set(ids) != set(points) or len(ids) != len(points):
                    raise ValueError("Invalid objective set")
                module.knowledge_points = [points[i] for i in ids]
                module.order = order
                planned.append(module)
            flattened = [k for m in planned for k in m.knowledge_points]
            positions = {k.id: i for i, k in enumerate(flattened)}
            if any(
                dep in positions and positions[dep] >= positions[k.id]
                for k in flattened
                for dep in k.prerequisite_ids
            ):
                raise ValueError("Plan violates prerequisites")
            if audit and audit.get("trigger") == "training":
                if list(positions) == original:
                    raise ValueError("No effective adjustment")
                if (
                    focus in original
                    and list(positions)[: original.index(focus) + 1]
                    != original[: original.index(focus) + 1]
                ):
                    raise ValueError("Cannot move current or previous tasks")
            tx.progress.modules = planned
            if focus:
                for module in planned:
                    for index, point in enumerate(module.knowledge_points):
                        if point.id == focus:
                            tx.progress.current_module_id = module.id
                            tx.progress.current_kp_index = index
        tx.emit(
            "planner.decision",
            {
                "job_id": job_id,
                "action": decision.action,
                "reason": decision.reason,
                "source_revision": revision,
                "authority": authority,
                **({"audit": audit} if audit else {}),
            },
        )

    progress, _ = store.mutate(path_id, apply)
    return {
        "action": decision.action,
        "reason": decision.reason,
        "revision": progress.version,
        **({"status": audit["status"], "provider": audit.get("provider")} if audit else {}),
    }


async def plan(store, path_id, run, job_id):
    from deeptutor.learning.diagnostic_agent import decide

    if run.get("status") == "stale_snapshot":
        return dict(action="keep", reason=run["reason"], status="unapplied")

    existing = next(
        (
            e.payload
            for e in store.list_events(path_id)
            if e.event_type == "planner.decision" and e.payload.get("job_id") == job_id
        ),
        None,
    )
    if existing:
        return existing
    progress = store.load(path_id)
    points = [k for m in progress.modules for k in m.knowledge_points]
    current = next((m for m in progress.modules if m.id == progress.current_module_id), None)
    focus = (
        current.knowledge_points[progress.current_kp_index]
        if current and 0 <= progress.current_kp_index < len(current.knowledge_points)
        else next(iter(points), None)
    )
    decision, audit = await decide(store, progress, focus, run=run)
    if store.load(path_id).version != progress.version or store.get_active_interaction(path_id):
        return dict(
            action="keep",
            reason="学习进度已变化或有进行中的任务，本次建议未应用。",
            status="unapplied",
        )
    if decision:
        try:
            return apply_decision(
                store,
                path_id,
                decision,
                progress.version,
                job_id,
                authority="personal_agent_v1",
                audit=audit,
            )
        except ValueError:
            audit["status"] = "rejected"
    return apply_decision(
        store,
        path_id,
        PlanDecision(action="keep", reason="已保留个人训练结果，未采用模型调序建议。"),
        progress.version,
        job_id,
        authority="local_training_policy",
        audit=audit,
    )


def execute_job(job, path_id):
    from deeptutor.learning.storage import LearningStore
    from deeptutor.multi_user.identity import get_user_by_id
    from deeptutor.multi_user.models import CurrentUser, UserScope
    from deeptutor.multi_user.paths import user_context
    from deeptutor.services.workspace.context import workspace_context

    u = job["user"]
    record = get_user_by_id(u["id"])
    if record and record[1].get("disabled"):
        raise RuntimeError("Account disabled")
    if record is None and (u["role"] != "admin" or u["id"] not in {"env-admin", "local-admin"}):
        raise RuntimeError("Account no longer exists")
    if record and record[1].get("role") != u["role"]:
        raise RuntimeError("Account role changed")
    user = CurrentUser(
        u["id"], u["username"], u["role"], UserScope(u["kind"], u["id"], Path(u["root"]))
    )
    with user_context(user), workspace_context(job["workspace"]):
        store = LearningStore()
        if store.db_path.resolve() != Path(job["db_path"]).resolve():
            raise RuntimeError("Training scope changed")
        run = train(store, path_id, job["source_revision"], job["snapshot_id"])
        planning = asyncio.run(plan(store, path_id, run, job["id"]))
        return {"run_id": run["id"], "planning": planning}


async def worker(stop):
    while not stop.is_set():
        claimed = None
        try:
            with connection() as c:
                initialize(c)
                c.execute(
                    "UPDATE personal_training_jobs SET status='failed',body=body || %s WHERE status='running' AND lease_until<%s AND attempts>=3",
                    (Jsonb({"error": "Worker lease expired after maximum attempts"}), time.time()),
                )
                row = c.execute(
                    "SELECT id,project,body FROM personal_training_jobs WHERE (status='queued' OR (status='running' AND lease_until<%s)) AND attempts<3 ORDER BY body->>'created_at' FOR UPDATE SKIP LOCKED LIMIT 1",
                    (time.time(),),
                ).fetchone()
                if row:
                    token = uuid.uuid4().hex
                    body = dict(row[2], lease_token=token)
                    c.execute(
                        "UPDATE personal_training_jobs SET status='running',lease_until=%s,attempts=attempts+1,body=%s WHERE id=%s",
                        (time.time() + 180, Jsonb(body), row[0]),
                    )
                    claimed = (row[0], row[1], body, token)
            if claimed:
                jid, path, body, token = claimed
                task = asyncio.create_task(asyncio.to_thread(execute_job, body, path))
                while not task.done():
                    await asyncio.wait({task}, timeout=15)
                    with connection() as c:
                        c.execute(
                            "UPDATE personal_training_jobs SET lease_until=%s WHERE id=%s AND body->>'lease_token'=%s",
                            (time.time() + 180, jid, token),
                        )
                result = await task
                with connection() as c:
                    c.execute(
                        "UPDATE personal_training_jobs SET status='completed',body=body || %s,lease_until=0 WHERE id=%s AND body->>'lease_token'=%s",
                        (Jsonb(result), jid, token),
                    )
            else:
                try:
                    await asyncio.wait_for(stop.wait(), timeout=2)
                except TimeoutError:
                    pass
        except asyncio.CancelledError:
            raise
        except Exception as error:
            import logging

            logging.getLogger(__name__).exception("Personal training worker failed")
            if claimed:
                with connection() as c:
                    c.execute(
                        "UPDATE personal_training_jobs SET status=CASE WHEN attempts>=3 THEN 'failed' ELSE 'queued' END,body=body || %s,lease_until=0 WHERE id=%s AND body->>'lease_token'=%s",
                        (
                            Jsonb(
                                {
                                    "error": "规划或训练暂未完成，原计划已保留；请检查模型服务或刷新后重试。",
                                    "error_code": type(error).__name__,
                                }
                            ),
                            claimed[0],
                            claimed[3],
                        ),
                    )
            await asyncio.sleep(2)


def retry_job(store, path_id, job_id):
    if store.load(path_id) is None:
        raise LookupError("Learning project not found")
    with connection() as c:
        initialize(c)
        row = c.execute(
            "SELECT id,status,body FROM personal_training_jobs WHERE id=%s AND scope=%s AND project=%s FOR UPDATE",
            (job_id, scope(store), path_id),
        ).fetchone()
        if row is None:
            raise LookupError("Training job not found")
        if row[1] != "failed":
            raise RuntimeError("只有失败任务可重试")
        body = dict(row[2])
        body.pop("error", None)
        c.execute(
            "UPDATE personal_training_jobs SET status='queued',attempts=0,lease_until=0,body=%s WHERE id=%s",
            (Jsonb(body), job_id),
        )
        return public_job((job_id, "queued", body))
