"""Project uploads, generation and progress recovery preserve learning invariants."""

import json
from types import SimpleNamespace

import pytest

from wenjin.learning import projects
from wenjin.learning.models import (
    KnowledgePoint,
    LearningModule,
    LearningProgress,
    TopicMetadata,
)
from wenjin.learning.storage import LearningStore
from wenjin.learning.topic_materials import TopicMaterials, build_topic_materials


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(projects, "upload_root", lambda: tmp_path / "uploads")
    result = LearningStore(tmp_path / "store")
    result.save(
        LearningProgress(
            book_id="p",
            modules=[
                LearningModule(
                    id="m",
                    name="Equations",
                    order=0,
                    objective="Understand equations",
                    knowledge_points=[
                        KnowledgePoint(
                            id="k", name="Identify equations", type="concept", module_id="m"
                        )
                    ],
                )
            ],
        )
    )
    result.put_topic(TopicMetadata(path_id="p", goal="Learn equations"), [])
    return result


@pytest.mark.asyncio
async def test_upload_is_parsed_deduplicated_and_readable_to_tutor(store):
    source = await projects.import_file("lesson.txt", b"An equation expresses equality.")
    duplicate = await projects.import_file("duplicate.txt", b"An equation expresses equality.")
    assert source.source_id == duplicate.source_id
    projects.attach_upload(store, "p", source.source_id)
    projects.attach_upload(store, "p", source.source_id)
    assert len(store.get_topic("p").sources) == 1
    manifest = build_topic_materials(store.get_topic("p").sources)
    assert (
        manifest.source_index()["project_file:" + source.source_id]
        == "An equation expresses equality."
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "filename,data", [("empty.txt", b""), ("script.exe", b"bad"), ("bad.pdf", b"invalid")]
)
async def test_bad_upload_is_clear_error(store, filename, data):
    with pytest.raises(ValueError):
        await projects.import_file(filename, data)


@pytest.mark.asyncio
async def test_reuse_upload_when_creating_projects_preserves_objective_links(store, monkeypatch):
    from wenjin.api.routers import mastery_path as api

    monkeypatch.setattr(api, "LearningStore", lambda: store)
    upload = await projects.import_file("shared.txt", b"Shared equations")
    body = api.ConfirmTopicRequest(
        name="Equations",
        goal="Set up equations",
        sources=[upload.model_dump(mode="json")],
        modules=[
            {
                "name": "Basics",
                "objective": "Write an equation",
                "knowledge_points": [{"name": "Equality", "topic_source_ids": [upload.id]}],
            }
        ],
    )
    first = await api.create_topic(body)
    second = await api.create_topic(body)
    assert first["sources"][0]["id"] != second["sources"][0]["id"]
    for topic in (first, second):
        point = store.load(topic["path_id"]).modules[0].knowledge_points[0]
        assert point.topic_source_ids == [topic["sources"][0]["id"]]
        assert topic["sources"][0]["source_id"] == upload.source_id


@pytest.mark.asyncio
async def test_attach_shared_upload_is_idempotent_and_detaches_only_one_project(store):
    store.save(LearningProgress(book_id="second"))
    upload = await projects.import_file("shared.txt", b"Shared equations")
    one = projects.attach_upload(store, "p", upload.source_id)
    two = projects.attach_upload(store, "second", upload.source_id)
    assert one.id != two.id
    assert projects.attach_upload(store, "second", upload.source_id).id == two.id
    projects.change_upload(store, "p", one.id, store.load("p").material_revision)
    assert not store.get_topic("p").sources
    assert [s.id for s in store.get_topic("second").sources] == [two.id]


def test_traversal_and_missing_upload_are_rejected(store):
    for sid in ("../private", "a" * 32):
        with pytest.raises(ValueError):
            projects.read_upload(sid)


@pytest.mark.asyncio
async def test_client_cannot_forge_uploaded_text(store):
    from fastapi import HTTPException

    from wenjin.api.routers.mastery_path import TopicSourceRequest, _topic_sources

    source = await projects.import_file("lesson.md", b"Real text")
    canonical = _topic_sources(
        [
            TopicSourceRequest(
                kind="project_file",
                source_id=source.source_id,
                label="fake title",
                excerpt="forged facts",
            )
        ]
    )[0]
    assert canonical.excerpt == "Real text"
    assert canonical.label == "lesson.md"
    with pytest.raises(HTTPException):
        _topic_sources([TopicSourceRequest(kind="project_file", source_id="f" * 32, label="fake")])


@pytest.mark.asyncio
async def test_topic_only_generation_cached_and_not_mastery(store, monkeypatch):
    calls = []

    async def complete(**kwargs):
        calls.append(json.loads(kwargs["messages"][1]["content"]))
        if "draft" in calls[-1]:
            return '{"approved":true,"issues":[],"search":""}'
        return "# Chapter\nAn equation expresses equality."

    monkeypatch.setattr("wenjin.services.llm.config.get_llm_config", lambda: SimpleNamespace())
    monkeypatch.setattr("wenjin.services.llm.factory.complete_with_config", complete)
    first = await projects.generate_chapter(store, "p", "m")
    projects.save_location(store, "p", "m", 0.7)
    second = await projects.generate_chapter(store, "p", "m")
    assert first == second
    assert len(calls) == 2
    assert calls[1]["draft"] == first["content"]
    assert calls[0]["materials"] == []
    state = store.load("p")
    assert not state.mastery_levels and not state.quiz_attempts
    assert state.learning_location["position"] == 0.7
    materials = TopicMaterials()
    projects.append_chapter_materials(materials, state)
    assert materials.source_index()["chapter:m"] == first["content"]
    from wenjin.learning.topic_materials import MAX_TOTAL_CHARS, TopicMaterial

    book = TopicMaterial(sid="book", kind="book", name="book", full_text="x" * MAX_TOTAL_CHARS)
    full = TopicMaterials(materials=[book])
    projects.append_chapter_materials(full, state)
    assert full.source_index()["chapter:m"] == first["content"]
    assert sum(map(len, full.source_index().values())) <= MAX_TOTAL_CHARS
    assert len(book.full_text) == MAX_TOTAL_CHARS


@pytest.mark.asyncio
async def test_generation_rejects_outline_edited_while_model_runs(store, monkeypatch):
    async def complete(**kwargs):
        def edit(tx):
            tx.progress.modules[0].objective = "New objective"
            tx.touch()

        store.mutate("p", edit)
        return "Obsolete chapter"

    monkeypatch.setattr("wenjin.services.llm.config.get_llm_config", lambda: SimpleNamespace())
    monkeypatch.setattr("wenjin.services.llm.factory.complete_with_config", complete)
    with pytest.raises(ValueError, match="大纲已变更"):
        await projects.generate_chapter(store, "p", "m")
    assert not store.load("p").chapter_materials


@pytest.mark.asyncio
async def test_generation_rejects_goal_changed_during_model_call(store, monkeypatch):
    async def complete(**kwargs):
        store.put_topic(TopicMetadata(path_id="p", goal="Different goal"), [])
        return "Obsolete chapter"

    monkeypatch.setattr("wenjin.services.llm.config.get_llm_config", lambda: SimpleNamespace())
    monkeypatch.setattr("wenjin.services.llm.factory.complete_with_config", complete)
    with pytest.raises(ValueError, match="学习目标已更新"):
        await projects.generate_chapter(store, "p", "m")
    assert not store.load("p").chapter_materials


def test_location_validated_and_independent_of_mastery(store):
    projects.save_location(store, "p", "m", 0.4, "tutoring")
    state = store.load("p")
    assert state.learning_location["surface"] == "tutoring"
    assert not state.mastery_levels
    with pytest.raises(ValueError):
        projects.save_location(store, "p", "gone", 0.5)
    assert store.load("p").learning_location["chapter_id"] == "m"


def stub_model(monkeypatch, responses):
    calls = []

    async def complete(**kwargs):
        calls.append(json.loads(kwargs["messages"][1]["content"]))
        return responses.pop(0)

    monkeypatch.setattr("wenjin.services.llm.config.get_llm_config", lambda: SimpleNamespace())
    monkeypatch.setattr("wenjin.services.llm.factory.complete_with_config", complete)
    return calls


APPROVED = '{"approved":true,"issues":[],"search":""}'


@pytest.mark.asyncio
async def test_all_sixteen_files_tail_and_source_revalidation(store, monkeypatch):
    from wenjin.learning.chapter_sources import citation, current_materials

    for i in range(1, 17):
        tail = f"Identify equations. Example {i}." if i in (5, 16) else "unrelated"
        content = f"PRIVATE_PREFIX_{i}\n" + ("Z" * 80000) + tail
        source = await projects.import_file(f"doc{i}.txt", content.encode())
        projects.attach_upload(store, "p", source.source_id)
    calls = stub_model(monkeypatch, ["An equation 【S1】 and its example 【S2】", APPROVED])
    chapter = await projects.generate_chapter(store, "p", "m")
    assert chapter["review"]["documents"] == 16
    assert {c["title"] for c in chapter["citations"]} == {"doc5.txt", "doc16.txt"}
    assert "PRIVATE_PREFIX" not in json.dumps(calls)
    assert all(c["start"] > 16000 for c in chapter["citations"])
    signature = chapter["signature"]
    assert "Identify equations" in citation(store, "p", "m", signature, "S1")["quote"]
    with pytest.raises(ValueError):
        citation(store, "p", "m", signature, "S99")
    with pytest.raises(ValueError):
        citation(store, "other", "m", signature, "S1")
    changed = projects.upload_root() / source.source_id / "parsed.json"
    before = changed.read_text(encoding="utf8")
    changed.write_text(before.replace("Identify equations", "Other concept"), encoding="utf8")
    with pytest.raises(ValueError):
        citation(store, "p", "m", signature, "S1")
    assert not current_materials(store.load("p"), store.get_topic("p").sources)
    changed.write_text(before, encoding="utf8")
    replacement = await projects.import_file("new.md", b"replacement equations")
    projects.change_upload(store, "p", source.id, chapter["revision"], replacement.source_id)
    assert not store.load("p").chapter_materials
    assert store.load("p").chapter_history[-1]["signature"] == signature
    assert "content" not in store.load("p").chapter_history[-1]
    with pytest.raises(ValueError):
        projects.change_upload(store, "p", source.id, chapter["revision"])
    projects.change_upload(store, "p", source.id, chapter["revision"] + 1)
    assert len(store.get_topic("p").sources) == 15
    with pytest.raises(ValueError):
        citation(store, "p", "m", signature, "S1")


@pytest.mark.asyncio
async def test_critic_requests_new_evidence_and_second_review(store, monkeypatch):
    source = await projects.import_file("lesson.txt", b"Equations " + b"." * 4000 + b"rareproof")
    projects.attach_upload(store, "p", source.source_id)
    calls = stub_model(
        monkeypatch,
        [
            "Example 【S1】",
            '{"approved":false,"issues":["Explain the proof"],"search":"rareproof"}',
            "Proof 【S2】",
            APPROVED,
        ],
    )
    chapter = await projects.generate_chapter(store, "p", "m")
    assert "rareproof" not in json.dumps(calls[0])
    assert "rareproof" in calls[2]["materials"][-1]["text"]
    assert calls[2]["corrections"] == ["Explain the proof"]
    assert chapter["review"]["revisions"] == 1
    assert chapter["citations"][0]["id"] == "S2"
    assert store.load("p").chapter_runs["m"]["state"] == "published"
    assert not store.load("p").mastery_levels


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "replies",
    [
        ["bad 【S999】"] * 3,
        ["draft", "not JSON"],
        ["draft", '{"approved":false,"issues":["math error"]}'] * 3,
    ],
)
async def test_invalid_review_and_hallucinated_citations_never_publish(store, monkeypatch, replies):
    calls = stub_model(monkeypatch, replies.copy())
    with pytest.raises(ValueError):
        await projects.generate_chapter(store, "p", "m")
    assert len(calls) == len(replies)
    assert not store.load("p").chapter_materials
    assert store.load("p").chapter_runs["m"]["state"] == "failed"


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["cancel", "detach"])
async def test_duplicate_reuses_job_and_late_model_result_is_discarded(store, monkeypatch, action):
    import asyncio

    source = await projects.import_file("lesson.txt", b"Identify equations.")
    projects.attach_upload(store, "p", source.source_id)
    started, resume = asyncio.Event(), asyncio.Event()
    calls = []

    async def wait(**kwargs):
        calls.append(kwargs)
        started.set()
        await resume.wait()
        return "Proof 【S1】"

    monkeypatch.setattr("wenjin.services.llm.config.get_llm_config", lambda: SimpleNamespace())
    monkeypatch.setattr("wenjin.services.llm.factory.complete_with_config", wait)
    first = asyncio.create_task(projects.generate_chapter(store, "p", "m"))
    await asyncio.wait_for(started.wait(), 6)
    duplicate = await projects.generate_chapter(store, "p", "m")
    assert duplicate["pending"]
    if action == "cancel":
        projects.cancel_chapter(store, "p", "m", duplicate["run_id"])
    else:
        projects.change_upload(store, "p", source.id, store.load("p").material_revision)
    resume.set()
    with pytest.raises(ValueError):
        await first
    assert len(calls) == 1
    assert not store.load("p").chapter_materials


@pytest.mark.asyncio
async def test_diagnosis_question_and_rsi_keep_original_material_version(store):
    from wenjin.learning.diagnosis import assessment_context, project_facts
    from wenjin.learning.goal_contract import bind_task
    from wenjin.learning.models import PendingQuestion
    from wenjin.learning.strategy_library import context_valid

    source = await projects.import_file("test.txt", b"Equations.")
    projects.attach_upload(store, "p", source.source_id)
    original = store.load("p")
    question = PendingQuestion(
        question_id="q1", knowledge_point_id="k", prompt="2+2?", expected_answer="4"
    )
    bind_task(original, question)
    projects.change_upload(store, "p", source.id, original.material_revision)
    changed = store.load("p")
    assert assessment_context(changed, question, "4", "numeric").material_revision == 1
    assert project_facts(changed).material_revision == 2
    assert not context_valid(
        changed, {"version": "trial", "evaluation_contract": {"material_revision": 1}}
    )


def test_reviewed_project_http_flow(store, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from wenjin.api.routers import mastery_path

    monkeypatch.setattr(mastery_path, "LearningStore", lambda: store)
    stub_model(monkeypatch, ["A worked example 【S1】", APPROVED])
    app = FastAPI()
    app.include_router(mastery_path.router)
    base = "/topics/p"
    with TestClient(app) as client:
        source = client.post(
            "/project-materials", files={"file": ("equations.txt", b"Identify equations")}
        )
        assert source.status_code == 200, source.text
        result = client.post(
            base + "/project-materials", json={"source_id": source.json()["source_id"]}
        )
        assert result.status_code == 200, result.text
        url = base + "/chapters/m"
        result = client.post(url)
        assert result.status_code == 200, result.text
        assert client.get(url + "/status").json()["state"] == "published"
        reference = url + "/references/S1?signature=" + result.json()["signature"]
        assert client.get(reference).json()["quote"] == "Identify equations"
        version = client.get(base + "/project").json()["material_revision"]
        change = {"id": source.json()["id"], "revision": version}
        response = client.post(base + "/project-materials/change", json=change)
        assert response.status_code == 200, response.text
        assert client.get(reference).status_code == 409
        assert client.get(base + "/project").json()["chapters"] == {}
        assert client.post(base + "/project-materials/change", json=change).status_code == 409


def test_stale_classroom_stops_without_retries():
    from wenjin.learning.classroom import ClassroomMaterialsChanged, generation_failure

    job = {"state": "queued_pages", "attempts": 0}
    generation_failure(job, ClassroomMaterialsChanged())
    assert job["state"] == "failed"
    assert not job["generation_issue"]["retrying"]


@pytest.mark.asyncio
async def test_material_change_rejects_old_rsi_candidate_without_erasing_evidence(store):
    from wenjin.learning.strategy_effects import episodes

    def start(tx):
        tx.progress.evolution = {
            "consent": True,
            "candidate": {
                "status": "trial",
                "version": "before",
                "evaluation_contract": {
                    "goal_version": 0,
                    "material_revision": 0,
                    "objective_scopes": {},
                },
            },
            "exposures": [{"id": "old", "at": 1, "material_revision": 0, "objective_id": "k"}],
        }
        tx.touch()

    store.mutate("p", start)
    source = await projects.import_file("new.txt", b"Identify equations")
    projects.attach_upload(store, "p", source.source_id)
    p = store.load("p")
    assert p.evolution["candidate"]["status"] == "rejected"
    assert p.evolution["exposures"][0]["id"] == "old"
    assert not episodes(p)
    assert p.evolution["audits"][-1]["material_revision"] == 1
