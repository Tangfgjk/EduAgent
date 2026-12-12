from fastapi import HTTPException
import pytest

from deeptutor.learning.models import LearningProgress
from deeptutor.learning.storage import LearningStore


@pytest.mark.asyncio
async def test_catalogue_and_snapshot_access_is_owner_scoped(as_user):
    from deeptutor.api.routers.mastery_path import (
        diagnostic_catalogue,
        diagnostic_dataset_get,
        diagnostic_source,
    )

    with as_user("owner"):
        LearningStore().save(LearningProgress(book_id="private"))
        assert (await diagnostic_catalogue("private"))["project_id"] == "private"
    with as_user("other"):
        for call in (
            lambda: diagnostic_catalogue("private"),
            lambda: diagnostic_dataset_get("private", "x"),
            lambda: diagnostic_source("private", "x"),
        ):
            with pytest.raises(HTTPException) as denied:
                await call()
            assert denied.value.status_code == 404


@pytest.mark.asyncio
async def test_process_and_training_readiness_stay_owner_scoped(as_user):
    from deeptutor.api.routers.mastery_path import (
        ProcessReviewRequest,
        learning_process,
        personal_training_readiness,
        record_learning_process,
    )

    with as_user("owner"):
        st = LearningStore()
        st.save(LearningProgress(book_id="private-process"))
        body = ProcessReviewRequest(
            source_revision=st.load("private-process").version,
            request_id="private-note-123",
            kind="reflect",
            text="我的私人反思",
        )
        result = await record_learning_process("private-process", body)
        assert result["recent_notes"][0]["text"] == "我的私人反思"
        assert not (await personal_training_readiness("private-process"))["ready"]
    with as_user("other"):
        for call in (
            lambda: learning_process("private-process"),
            lambda: record_learning_process("private-process", body),
            lambda: personal_training_readiness("private-process"),
        ):
            with pytest.raises(HTTPException) as denied:
                await call()
            assert denied.value.status_code == 404
