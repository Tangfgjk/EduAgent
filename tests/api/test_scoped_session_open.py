"""History routes validate membership before loading any conversation content."""

import asyncio
from unittest.mock import AsyncMock, Mock

from fastapi import HTTPException
import pytest

from deeptutor.api.routers import sessions
from deeptutor.learning import storage


def test_open_only_bound_session(monkeypatch):
    learning = Mock()
    learning.path_id_for_session.return_value = "project-a"
    monkeypatch.setattr(storage, "LearningStore", lambda: learning)
    store = AsyncMock()
    store.get_session_with_messages.return_value = {"messages": [], "session_id": "saved"}
    store.list_orphaned_failed_turns.return_value = []
    monkeypatch.setattr(sessions, "get_session_store", lambda: store)
    for wrong in ("project-b", ""):
        with pytest.raises(HTTPException) as error:
            asyncio.run(sessions.get_session("saved", wrong))
        assert error.value.status_code == 404
    store.get_session_with_messages.assert_not_called()
    assert asyncio.run(sessions.get_session("saved", "project-a"))["session_id"] == "saved"
    learning.path_id_for_session.assert_called_with("saved")
    learning.path_id_for_session.reset_mock()
    assert asyncio.run(sessions.get_session("saved"))["session_id"] == "saved"
    learning.path_id_for_session.assert_not_called()


def test_leaving_project_during_replay_releases_subscription(monkeypatch):
    from fastapi import WebSocketDisconnect

    from deeptutor.api.routers import auth, mastery_path
    from deeptutor.learning.event_hub import mastery_topic_event_hub
    from deeptutor.multi_user import context

    ws = AsyncMock()
    ws.receive_json.return_value = {"type": "subscribe", "path_id": "p"}
    ws.send_json.side_effect = WebSocketDisconnect(code=1006)
    store = Mock(event_scope="local")
    store.exists.return_value = True
    store.load.return_value = Mock(version=2)
    store.list_events.return_value = []
    subscription = Mock()
    reset = Mock()
    monkeypatch.setattr(auth, "ws_require_auth", AsyncMock(return_value="token"))
    monkeypatch.setattr(mastery_path, "LearningStore", lambda: store)
    monkeypatch.setattr(mastery_topic_event_hub, "subscribe", Mock(return_value=subscription))
    monkeypatch.setattr(context, "reset_current_user", reset)
    asyncio.run(mastery_path.mastery_topic_websocket(ws))
    subscription.close.assert_called_once()
    reset.assert_called_once_with("token")
