"""Multi-user isolation for Wenjin roundtable sessions and SSE streams."""

from __future__ import annotations

import uuid

from fastapi import HTTPException
from psycopg import sql
import pytest

from deeptutor.learning import roundtable as rt
from deeptutor.learning.models import KnowledgePoint, LearningModule, LearningProgress
from deeptutor.learning.storage import LearningStore


def _progress(path_id: str) -> LearningProgress:
    return LearningProgress(
        book_id=path_id,
        name="隔离验收项目",
        modules=[
            LearningModule(
                id="m1",
                name="第一章",
                order=0,
                knowledge_points=[
                    KnowledgePoint(id="kp1", name="核心定义", type="concept", module_id="m1")
                ],
            )
        ],
    )


class _DummyRequest:
    async def is_disconnected(self) -> bool:
        return True


@pytest.fixture
def isolated_pg(monkeypatch):
    original = rt.connection
    schema = "roundtable_iso_" + uuid.uuid4().hex
    with original() as c:
        c.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))

    def connect():
        c = original()
        c.execute(sql.SQL("SET search_path TO {},public").format(sql.Identifier(schema)))
        c.commit()
        return c

    monkeypatch.setattr(rt, "connection", connect)
    monkeypatch.setattr(rt, "storage_configured", lambda: True)
    yield
    with original() as c:
        c.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


@pytest.mark.asyncio
async def test_roundtable_is_private_to_owner_even_with_identical_path_id(as_user, isolated_pg):
    from deeptutor.api.routers.mastery_path import (
        RoundtableControl,
        RoundtableCreate,
        RoundtableCue,
        RoundtableInterject,
        control_roundtable,
        create_roundtable,
        cue_roundtable,
        inquiry_artifact_catalog,
        interject_roundtable,
        list_roundtables,
        load_roundtable,
        recommend_roundtable,
        roundtable_events,
        roundtable_start_check,
        roundtable_tutor_handoff,
    )

    path_id = "shared-path-name"
    with as_user("alice"):
        LearningStore().save(_progress(path_id))
        created = await create_roundtable(
            path_id,
            RoundtableCreate(
                objective_id="kp1",
                seats=["example", "skeptic"],
                prompt="用户 A 的私有圆桌议题",
                request_id="iso-create-alice1",
            ),
        )
        rid = created["id"]
        assert len(await list_roundtables(path_id)) == 1

    # User B has an identically named project path_id in their own workspace
    with as_user("bob"):
        LearningStore().save(_progress(path_id))
        assert await list_roundtables(path_id) == []
        assert (await inquiry_artifact_catalog(path_id))["tasks"] == []
        assert (await recommend_roundtable(path_id, "kp1"))["objective_id"] == "kp1"

        denied_calls = [
            lambda: load_roundtable(path_id, rid),
            lambda: roundtable_events(path_id, rid, _DummyRequest()),
            lambda: roundtable_tutor_handoff(path_id, rid),
            lambda: roundtable_start_check(path_id, rid),
            lambda: interject_roundtable(
                path_id,
                rid,
                RoundtableInterject(text="越权插话", request_id="iso-bob-interj1"),
            ),
            lambda: cue_roundtable(
                path_id,
                rid,
                RoundtableCue(request_id="iso-bob-cue-0001"),
            ),
            lambda: control_roundtable(
                path_id,
                rid,
                RoundtableControl(action="pause", request_id="iso-bob-pause01"),
            ),
            lambda: control_roundtable(
                path_id,
                rid,
                RoundtableControl(action="resume", request_id="iso-bob-resume1"),
            ),
            lambda: control_roundtable(
                path_id,
                rid,
                RoundtableControl(action="retry", request_id="iso-bob-retry01"),
            ),
            lambda: control_roundtable(
                path_id,
                rid,
                RoundtableControl(action="finish", request_id="iso-bob-finish1"),
            ),
        ]
        for call in denied_calls:
            with pytest.raises(HTTPException) as exc_info:
                await call()
            assert exc_info.value.status_code == 404

    # User A's session remains intact and untouched
    with as_user("alice"):
        still_there = await load_roundtable(path_id, rid)
        assert still_there["id"] == rid
        assert still_there["state"] == "running"
        assert still_there["human_turn_count"] == 0
