from fastapi import HTTPException
import pytest

from deeptutor.learning.inquiry_models import InquiryCommand
from deeptutor.learning.models import LearningProgress
from deeptutor.learning.storage import LearningStore
from tests.capabilities.test_inquiry_workspace import spec


@pytest.mark.asyncio
async def test_tasks_artifacts_and_activity_are_private_to_owner(as_user):
    from deeptutor.api.routers.mastery_path import (
        InquiryActivityRequest,
        inquiry_activity,
        inquiry_command,
        inquiry_workspace,
    )

    with as_user("owner"):
        st = LearningStore()
        st.save(LearningProgress(book_id="private"))
        value = spec()
        value["milestones"][0]["objective_ids"] = []
        value["milestones"][1]["objective_ids"] = []
        body = InquiryCommand(
            action="confirm",
            source_revision=st.load("private").version,
            request_id="private-contract-123",
            spec=value,
        )
        data = await inquiry_command("private", body)
        tid = data["task"]["id"]
        assert data["task"]["contract"]
    with as_user("other"):
        calls = [
            lambda: inquiry_workspace("private", tid),
            lambda: inquiry_command("private", body),
            lambda: inquiry_activity(
                "private",
                InquiryActivityRequest(
                    source_revision=0,
                    request_id="foreign-activity-1",
                    task_id=tid,
                    artifact_version=1,
                    kind="hint",
                ),
            ),
        ]
        for call in calls:
            with pytest.raises(HTTPException) as denied:
                await call()
            assert denied.value.status_code == 404
