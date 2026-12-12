from fastapi import HTTPException
import pytest

from deeptutor.learning.storage import LearningStore
from tests.capabilities.test_learning_support import progress
from tests.capabilities.test_longitudinal_learning import hc, saved, sc


@pytest.mark.asyncio
async def test_history_skill_library_and_cross_project_references_are_owner_private(as_user):
    from deeptutor.api.routers.mastery_path import learning_history, strategy_library

    with as_user("owner"):
        st = LearningStore()
        st.save(progress())
        saved(st)
        hc(st, "snapshot")
        old = progress()
        old.book_id = "private-source"
        st.save(old)
        assert (await strategy_library("p"))["skills"]
    with as_user("other"):
        for read in (learning_history, strategy_library):
            with pytest.raises(HTTPException) as e:
                await read("p")
            assert e.value.status_code == 404
        st = LearningStore()
        st.save(progress())
        assert not (await strategy_library("p"))["skills"]
        with pytest.raises(LookupError):
            hc(
                st,
                "link",
                source_project="private-source",
                source_objective="k",
                target_objective="k",
                reason="不能读取另一个学生的经历",
            )
        with pytest.raises(LookupError):
            sc(
                st,
                "try",
                source_project="private-source",
                skill_id="unknown",
                skill_version=1,
                observation_ids=["forged"],
            )
