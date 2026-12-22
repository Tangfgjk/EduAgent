from fastapi import HTTPException
import pytest

from wenjin.learning.models import LearningProgress
from wenjin.learning.storage import LearningStore


@pytest.mark.asyncio
async def test_diagnostic_facts_are_owner_scoped(as_user):
    from wenjin.api.routers.mastery_path import get_diagnostic_facts

    with as_user("owner"):
        LearningStore().save(LearningProgress(book_id="private"))
        assert (await get_diagnostic_facts("private"))["project_id"] == "private"
    with as_user("other"):
        with pytest.raises(HTTPException) as denied:
            await get_diagnostic_facts("private")
        assert denied.value.status_code == 404
