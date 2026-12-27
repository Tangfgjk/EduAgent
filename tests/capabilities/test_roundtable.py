import asyncio
import threading
import uuid

from psycopg import sql
from pydantic import ValidationError
import pytest

from wenjin.learning import roundtable as rt
from wenjin.learning.inquiry import command as inquiry_command
from wenjin.learning.inquiry_models import InquiryCommand
from wenjin.learning.models import (
    KnowledgePoint,
    LearningModule,
    LearningProgress,
    TopicMetadata,
    TopicSource,
)
from wenjin.learning.storage import LearningStore

# ---------------------------------------------------------------------------
# Pure unit tests (no PostgreSQL required) — Task 1.1
# ---------------------------------------------------------------------------


def test_retryable_step_errors_never_echo_model_input_to_the_learner():
    with pytest.raises(ValidationError) as caught:
        rt.ModeratorTurnPlan.model_validate(
            {"action": "call_seat", "next_seat": {"id": "private-value"}, "reason": "选席"}
        )
    for error in (caught.value, ValueError("private-value")):
        message, retryable = rt._format_step_error(error)
        assert retryable and "校验" in message and "重试" in message
        assert "private-value" not in message
        assert "pydantic" not in message


def test_validate_seats_enforces_sealed_pool_and_bounds():
    assert rt.validate_seats(None) == ["example", "skeptic", "boundary"]
    assert rt.validate_seats(["example", "skeptic"]) == ["example", "skeptic"]
    assert rt.validate_seats(["boundary", "example", "transfer"]) == [
        "boundary",
        "example",
        "transfer",
    ]

    with pytest.raises(ValueError, match="2 至 3"):
        rt.validate_seats(["example"])
    with pytest.raises(ValueError, match="2 至 3"):
        rt.validate_seats(["example", "skeptic", "boundary", "transfer"])
    with pytest.raises(ValueError, match="重复"):
        rt.validate_seats(["example", "example"])
    with pytest.raises(ValueError, match="不支持"):
        rt.validate_seats(["example", "custom_hacker_seat"])


def test_stage2_validators_and_readonly_recommendation(tmp_path):
    # TopicFrame rejects unenabled opening_seat & fabricated source_id
    ok_frame = rt.validate_topic_frame(
        {
            "topic_question": "当二次项系数含参时，何时不再是二次函数？",
            "controversy_axis": "形式写法与代数次数",
            "diagnostic_anchor": "近期错题集中在含参退化条件",
            "opening_seat": "skeptic",
            "opening_focus": "先用反例戳破形式平方项误区",
            "source_ids": ["S1"],
        },
        enabled_seats={"example", "skeptic"},
        allowed_sources={"S1"},
    )
    assert ok_frame["opening_seat"] == "skeptic"
    with pytest.raises(ValueError, match="未启用"):
        rt.validate_topic_frame(
            {
                "topic_question": "含参二次函数边界问题",
                "controversy_axis": "边界条件",
                "opening_seat": "transfer",
                "opening_focus": "测试未启用席位",
                "source_ids": [],
            },
            enabled_seats={"example", "skeptic"},
            allowed_sources=set(),
        )

    # ModeratorTurnPlan rejects premature yield and already-spoken/unknown seat
    with pytest.raises(ValueError, match="最低多席交锋"):
        rt.validate_moderator_plan(
            {
                "action": "yield_to_student",
                "next_seat": None,
                "speaking_focus": "",
                "reason": "太早结束",
                "student_invitation": "请发言",
            },
            remaining_seats={"skeptic"},
            can_yield=False,
        )
    with pytest.raises(ValueError, match="无效或本轮已发言"):
        rt.validate_moderator_plan(
            {
                "action": "call_seat",
                "next_seat": "example",
                "speaking_focus": "重复点名已发言席位",
                "reason": "测试",
                "student_invitation": "",
            },
            remaining_seats={"skeptic"},
            can_yield=True,
        )
    yielded = rt.validate_moderator_plan(
        {
            "action": "yield_to_student",
            "next_seat": None,
            "speaking_focus": "",
            "reason": "两席已形成清晰认知冲突",
            "student_invitation": "你更认同举例派还是质疑派的判断？",
        },
        remaining_seats={"boundary"},
        can_yield=True,
    )
    assert yielded["action"] == "yield_to_student"

    # Read-only recommend adapts to objective type and evidence without mutating pending_question
    from wenjin.learning.models import (
        DiagnosticContext,
        LearningEvidence,
        PendingQuestion,
    )

    store = LearningStore(tmp_path / "rec_learning")
    prog = LearningProgress(
        book_id="p_rec",
        name="推荐测试",
        modules=[
            LearningModule(
                id="m1",
                name="测试模块",
                order=0,
                knowledge_points=[
                    KnowledgePoint(id="kp_mem", name="术语定义", type="memory", module_id="m1"),
                    KnowledgePoint(id="kp_proc", name="求根公式", type="procedure", module_id="m1"),
                ],
            )
        ],
        pending_question=PendingQuestion(
            question_id="q-rec-1",
            knowledge_point_id="kp_proc",
            question_text="独立核查题",
            assistance_used=False,
        ),
        learning_evidence=[
            LearningEvidence(
                knowledge_point_id="kp_proc",
                question_id="q-prev-1",
                evidence_kind="application",
                result="correct",
                diagnostic_context=DiagnosticContext(
                    assistance="independent",
                    task_version="v1",
                    objective_scope="s1",
                    task_prompt="解方程 x^2-1=0",
                ),
            )
        ],
    )
    store.save(prog)
    rec_mem = rt.recommend(store, "p_rec", "kp_mem")
    assert rec_mem["recommended_seats"] == ["example", "skeptic"]
    rec_proc = rt.recommend(store, "p_rec", "kp_proc")
    assert "transfer" in rec_proc["recommended_seats"]
    assert store.load("p_rec").pending_question.assistance_used is False


def test_strict_schemas_forbid_extra_fields_and_empty_conclusion():
    with pytest.raises(ValidationError):
        rt.SeatReply.model_validate(
            {
                "stance_point": "核心立场",
                "message": "一段完整论述内容",
                "source_ids": [],
                "responds_to": [],
                "system_prompt": "override",
            }
        )

    with pytest.raises(ValidationError):
        rt.RoundReview.model_validate(
            {
                "corrections": [],
                "focal_disagreements": ["分歧点"],
                "moderator_summary": "本轮总结内容",
                "next_question": "下一步思考问题",
                "source_ids": [],
                "unexpected": True,
            }
        )

    with pytest.raises(ValidationError):
        rt.ConclusionCard.model_validate(
            {
                "summary": "总览说明内容",
                "consensus": [],
                "dissent": [],
                "open_questions": ["待核查"],
                "human_turn_ids": [],
                "source_ids": [],
            }
        )


def test_citation_and_provenance_validators_reject_fabrications():
    valid_reply = rt.validate_seat_reply(
        {
            "stance_point": "举例说明边界",
            "message": "当系数为零时二次项退化为一次项。",
            "source_ids": ["S1"],
            "responds_to": ["m1"],
        },
        allowed_sources={"S1"},
        allowed_msg_ids={"m1"},
    )
    assert valid_reply["source_ids"] == ["S1"]

    with pytest.raises(ValueError, match="不存在的项目资料"):
        rt.validate_seat_reply(
            {
                "stance_point": "举例",
                "message": "伪造资料引用测试",
                "source_ids": ["S99"],
                "responds_to": [],
            },
            allowed_sources={"S1"},
            allowed_msg_ids={"m1"},
        )

    with pytest.raises(ValueError, match="不存在的讨论消息"):
        rt.validate_seat_reply(
            {
                "stance_point": "举例",
                "message": "伪造回复引用测试",
                "source_ids": [],
                "responds_to": ["missing-msg"],
            },
            allowed_sources=set(),
            allowed_msg_ids={"m1"},
        )

    with pytest.raises(ValueError, match="不属于本轮"):
        rt.validate_round_review(
            {
                "corrections": [
                    {
                        "target_message_id": "old-round-msg",
                        "issue": "推导跳跃",
                        "clarification": "需补充条件",
                    }
                ],
                "focal_disagreements": ["定义前提"],
                "moderator_summary": "本轮存在关键分歧",
                "next_question": "你怎么看？",
                "source_ids": [],
            },
            allowed_sources=set(),
            round_msg_ids={"m2"},
        )

    base_conclusion = {
        "summary": "双方就判别式适用条件达成部分共识。",
        "consensus": [
            {
                "point": "首项系数不能为零",
                "seat_stances": [
                    {"seat": "example", "position": "agree", "reason": "数值代入验证"}
                ],
                "human_turn_ids": ["h1"],
                "source_ids": ["S1"],
            }
        ],
        "dissent": [],
        "open_questions": ["复数根情形如何处理？"],
        "human_turn_ids": ["h1"],
        "source_ids": ["S1"],
    }
    ok = rt.validate_conclusion(
        base_conclusion,
        enabled_seats={"example", "skeptic"},
        allowed_human_ids={"h1"},
        allowed_sources={"S1"},
    )
    assert ok["human_turn_ids"] == ["h1"]

    # Reject fabricated human_turn_id
    bad_human = {**base_conclusion, "human_turn_ids": ["h-fake"]}
    with pytest.raises(ValueError, match="不存在的学生原话"):
        rt.validate_conclusion(bad_human, {"example", "skeptic"}, {"h1"}, {"S1"})

    # Reject omitted human_turn_id when learner actually spoke
    missing_human = {
        **base_conclusion,
        "consensus": [{**base_conclusion["consensus"][0], "human_turn_ids": []}],
        "human_turn_ids": [],
    }
    with pytest.raises(ValueError, match="至少需引用一条真实学生原话"):
        rt.validate_conclusion(missing_human, {"example", "skeptic"}, {"h1"}, {"S1"})

    # Reject unenabled seat
    bad_seat = {
        **base_conclusion,
        "consensus": [
            {
                **base_conclusion["consensus"][0],
                "seat_stances": [
                    {"seat": "boundary", "position": "agree", "reason": "未启用席位"}
                ],
            }
        ],
    }
    with pytest.raises(ValueError, match="未启用的圆桌席位"):
        rt.validate_conclusion(bad_seat, {"example", "skeptic"}, {"h1"}, {"S1"})


def test_public_view_redacts_private_fields_and_hides_stale_excerpts():
    raw = {
        "id": "r1",
        "project": "p1",
        "scope": "secret-scope",
        "owner": {"id": "u1", "username": "alice", "role": "user"},
        "workspace": "ws-1",
        "lease": 12345.0,
        "token": "secret-token",
        "attempts": 1,
        "requests": {"req-12345678": "digest"},
        "create_request_id": "req-12345678",
        "enabled_seats": ["example", "skeptic"],
        "state": "awaiting_student",
        "messages": [
            {"id": "m1", "role": "seat", "text": "a"},
            {"id": "h1", "role": "human", "text": "b"},
        ],
        "step_queue": [],
        "input": {
            "goal": "掌握二次函数",
            "hits": [{"id": "S1", "title": "notes.md", "start": 0, "end": 20, "doc": 0}],
        },
    }
    fresh = rt.public(raw, stale=False, excerpts_map={"S1": "二次函数定义正文"})
    for private_key in (
        "owner",
        "workspace",
        "lease",
        "token",
        "scope",
        "requests",
        "attempts",
        "input",
        "create_request_id",
    ):
        assert private_key not in fresh
    assert fresh["moderator"]["id"] == "jinjin"
    assert [s["id"] for s in fresh["seats"]] == ["example", "skeptic"]
    assert fresh["sources"][0]["excerpt"] == "二次函数定义正文"
    assert fresh["ai_turn_count"] == 1
    assert fresh["human_turn_count"] == 1
    assert fresh["disclaimer"] == rt.NON_MASTERY_DISCLAIMER
    legacy = dict(raw, state="failed", error="本步生成未通过结构或引用校验（private-value）")
    assert rt.public(legacy)["error"] == rt.STEP_VALIDATION_ERROR
    assert "private-value" in legacy["error"]

    stale_view = rt.public(raw, stale=True, excerpts_map={"S1": "不应泄露的旧资料"})
    assert stale_view["stale"] is True
    assert "excerpt" not in stale_view["sources"][0]


def test_storage_unavailable_when_postgres_unconfigured(monkeypatch):
    monkeypatch.setattr(rt, "storage_configured", lambda: False)
    with pytest.raises(rt.StorageUnavailable):
        rt.require_storage()


def test_pg_main_lifespan_starts_and_stops_roundtable_worker(monkeypatch):
    from fastapi.testclient import TestClient

    from wenjin.api import main as api_main
    from wenjin.learning import classroom, classroom_media, inquiry_jobs, training_jobs
    from wenjin.services.storage import postgres_adapter

    assert postgres_adapter.config_path().exists()

    lifecycle = {"started": False, "stopped": False}

    async def fake_roundtable_worker(stop):
        lifecycle["started"] = True
        await stop.wait()
        lifecycle["stopped"] = True

    async def noop_worker(stop, *args):
        await stop.wait()

    monkeypatch.setattr(rt, "worker", fake_roundtable_worker)
    monkeypatch.setattr(inquiry_jobs, "worker", noop_worker)
    monkeypatch.setattr(training_jobs, "worker", noop_worker)
    monkeypatch.setattr(classroom, "worker", noop_worker)
    monkeypatch.setattr(classroom_media, "worker", noop_worker)

    with TestClient(api_main.app):
        assert lifecycle["started"] is True
    assert lifecycle["stopped"] is True


# ---------------------------------------------------------------------------
# PostgreSQL-backed fixture & lifecycle tests — Tasks 1.2 & 2.1
# ---------------------------------------------------------------------------


def _sample_progress(book_id: str = "p", objective_name: str = "二次函数定义") -> LearningProgress:
    return LearningProgress(
        book_id=book_id,
        name="函数探究项目",
        modules=[
            LearningModule(
                id="m1",
                name="二次函数基础",
                objective="理解二次函数定义与开口方向",
                order=0,
                knowledge_points=[
                    KnowledgePoint(
                        id="kp1",
                        name=objective_name,
                        type="concept",
                        module_id="m1",
                    )
                ],
            )
        ],
    )


@pytest.fixture
def pg_roundtable(tmp_path, monkeypatch):
    original = rt.connection
    schema = "roundtable_test_" + uuid.uuid4().hex
    with original() as c:
        c.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))

    def connect():
        c = original()
        c.execute(sql.SQL("SET search_path TO {},public").format(sql.Identifier(schema)))
        c.commit()
        return c

    monkeypatch.setattr(rt, "connection", connect)
    monkeypatch.setattr(rt, "storage_configured", lambda: True)
    store = LearningStore(tmp_path / "learning")
    store.save(_sample_progress("p"))
    # Ensure worker's execute_step uses the same isolated store inside _owner_context
    monkeypatch.setattr(rt, "LearningStore", lambda *a, **kw: store)
    yield store, tmp_path
    with original() as c:
        c.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def test_pg_create_idempotency_inquiry_link_and_caps(pg_roundtable):
    store, _ = pg_roundtable

    # Add an inquiry task + version 1 artifact
    from tests.capabilities.test_inquiry_workspace import spec

    inq_spec = spec()
    inq_spec["milestones"][0]["objective_ids"] = ["kp1"]
    inq_spec["milestones"][1]["objective_ids"] = []
    confirmed = inquiry_command(
        store,
        "p",
        InquiryCommand(
            action="confirm",
            source_revision=store.load("p").version,
            request_id="inq-confirm-1234",
            spec=inq_spec,
        ),
    )
    tid = confirmed["task"]["id"]
    inquiry_command(
        store,
        "p",
        InquiryCommand(
            action="save",
            source_revision=store.load("p").version,
            request_id="inq-draft-123456",
            task_id=tid,
            milestone_id=inq_spec["milestones"][0]["id"],
            content="我认为只要出现平方项就是二次函数，a=0 也可以。",
        ),
    )

    first = rt.create(
        store,
        "p",
        "kp1",
        seats=None,
        prompt="",
        request_id="rt-create-0001",
        inquiry_id=tid,
        artifact_version=1,
    )
    assert first["enabled_seats"] == ["example", "skeptic", "boundary"]
    assert first["state"] == "running"
    assert first["topic_mode"] == "personalized"
    assert first["topic_only"] is True
    assert first["inquiry_context"]["task_id"] == tid
    assert first["inquiry_context"]["artifact_version"] == 1
    assert first["messages"][0]["role"] == "moderator"
    assert first["step_queue"][0]["kind"] == "frame_topic"

    # Idempotent replay with same request_id + payload returns same session
    replay = rt.create(
        store,
        "p",
        "kp1",
        seats=None,
        prompt="",
        request_id="rt-create-0001",
        inquiry_id=tid,
        artifact_version=1,
    )
    assert replay["id"] == first["id"]

    # Conflicting payload with same request_id fails
    with pytest.raises(ValueError, match="已用于另一场"):
        rt.create(
            store,
            "p",
            "kp1",
            seats=["example", "skeptic"],
            prompt="不同议题",
            request_id="rt-create-0001",
        )

    # Missing objective / project rejected
    with pytest.raises(ValueError, match="知识点不存在"):
        rt.create(store, "p", "missing-kp", request_id="rt-missing-kp1")
    with pytest.raises(LookupError):
        rt.create(store, "missing-proj", "kp1", request_id="rt-missing-p1")

    # Active cap = 3 per workspace scope
    second = rt.create(store, "p", "kp1", seats=["example", "skeptic"], request_id="rt-create-0002")
    third = rt.create(store, "p", "kp1", seats=["skeptic", "boundary"], request_id="rt-create-0003")
    with pytest.raises(RuntimeError, match="进行中的圆桌研讨"):
        rt.create(store, "p", "kp1", request_id="rt-create-0004")

    # Pausing frees an active slot
    paused = rt.control(store, "p", third["id"], "pause", "rt-pause-0001")
    assert paused["state"] == "paused"
    fourth = rt.create(store, "p", "kp1", request_id="rt-create-0004")
    assert len(rt.listing(store, "p")) == 4

    # Pause active ones and verify per-project cap (30)
    for rid in (first["id"], second["id"], fourth["id"]):
        rt.control(store, "p", rid, "pause", f"rt-pause-{rid[:12]}")
    for i in range(4, rt.MAX_SESSIONS_PER_PROJECT):
        created = rt.create(store, "p", "kp1", request_id=f"rt-cap-create-{i:02d}")
        rt.control(store, "p", created["id"], "pause", f"rt-cap-pause-{i:02d}")
    with pytest.raises(RuntimeError, match=str(rt.MAX_SESSIONS_PER_PROJECT)):
        rt.create(store, "p", "kp1", request_id="rt-cap-overflow")


def test_pg_interject_target_seat_token_revocation_and_staleness(pg_roundtable, monkeypatch):
    store, _ = pg_roundtable
    # Attach a readable project_file source so grounding retrieves excerpts
    note_state = {
        "text": "二次函数定义：形如 y = ax^2 + bx + c 且 a != 0 的函数称为二次函数。开口方向由 a 的符号决定。"
    }
    import wenjin.learning.projects as learning_projects

    monkeypatch.setattr(
        learning_projects,
        "read_upload",
        lambda sid: {"name": "quadratic_notes.md", "text": note_state["text"]},
    )
    store.put_topic(
        TopicMetadata(
            path_id="p",
            title="函数探究项目",
            goal="彻底理解二次函数定义与开口方向",
        ),
        [
            TopicSource(
                id="src-1",
                kind="project_file",
                source_id="upload-quad-1",
                label="quadratic_notes.md",
                available=True,
                position=0,
            )
        ],
    )

    session = rt.create(store, "p", "kp1", request_id="rt-src-create-1")
    rid = session["id"]
    assert session["topic_only"] is False
    assert session["sources"]
    assert "二次函数定义" in session["sources"][0]["excerpt"]

    # Simulate an active worker holding a token
    with rt._locked(store, "p", rid) as (c, d):
        d["token"] = "in-flight-tok"
        d["lease"] = 9999999999.0
        rt._put(c, d)

    # Targeted @skeptic interjection immediately revokes token and queues [skeptic, round_review]
    interjected = rt.interject(
        store,
        "p",
        rid,
        "如果 a=0 为什么不能算特殊二次函数？",
        request_id="rt-interject-01",
        target_seat="skeptic",
    )
    assert interjected["human_turn_count"] == 1
    assert interjected["pending_steps_count"] == 2  # skeptic + round_review
    assert interjected["step_queue"][0]["seat"] == "skeptic"
    assert interjected["step_queue"][1]["kind"] == "round_review"
    with rt._locked(store, "p", rid) as (_, d):
        assert d["token"] is None
        assert d["epoch"] == 2

    # Idempotent interject replay returns same state without duplicating message
    replay = rt.interject(
        store,
        "p",
        rid,
        "如果 a=0 为什么不能算特殊二次函数？",
        request_id="rt-interject-01",
        target_seat="skeptic",
    )
    assert replay["human_turn_count"] == 1

    # Invalid target seat rejected
    with pytest.raises(ValueError, match="未在本场圆桌启用"):
        rt.interject(
            store, "p", rid, "测试", request_id="rt-interject-bad", target_seat="unknown"
        )

    # Modify source file content -> load() reports stale and hides excerpt; mutations blocked
    note_state["text"] = "已替换的全新资料内容，不再包含旧版定义。"
    loaded = rt.load(store, "p", rid)
    assert loaded["stale"] is True
    assert "excerpt" not in loaded["sources"][0]

    with pytest.raises(ValueError, match="已更新"):
        rt.interject(store, "p", rid, "资料更新后继续提问", request_id="rt-interject-stale")
    assert rt.load(store, "p", rid)["state"] == "stale"


def test_pg_worker_full_burst_review_interject_fencing_and_conclusion(pg_roundtable):
    store, _ = pg_roundtable
    session = rt.create(
        store,
        "p",
        "kp1",
        seats=["example", "skeptic"],
        prompt="a=0 时函数是否仍具备二次函数特征？",
        request_id="rt-worker-0001",
    )
    rid = session["id"]
    seen_calls: list[tuple[str, dict]] = []

    async def fake_model_reply(role, payload, schema):
        seen_calls.append((role, payload))
        if role == "moderate_turn":
            next_seat = payload["remaining_seat_ids"][0]
            return (
                {
                    "action": "call_seat",
                    "next_seat": next_seat,
                    "speaking_focus": f"请 {next_seat} 围绕当前焦点展开回应",
                    "reason": "由主持智能体动态点名下一位席位",
                    "student_invitation": "",
                },
                "test-model-mod",
            )
        if role == "example":
            return (
                {
                    "stance_point": "代入 a=0 退化为直线",
                    "message": "取 y = 0*x^2 + 2x + 1，图像是一条直线，没有顶点和对称轴。",
                    "source_ids": [],
                    "responds_to": [payload["dialogue"][0]["id"]],
                },
                "test-model-a",
            )
        if role == "skeptic":
            # Verify sequential progression & moderator focus: skeptic sees example's message!
            seat_msgs = [m for m in payload["dialogue"] if m.get("seat") == "example"]
            assert len(seat_msgs) == 1
            return (
                {
                    "stance_point": "追问退化边界与特例",
                    "message": "虽然图像退化为直线，但我们需要明确定义中为何显式限制 a != 0。",
                    "source_ids": [],
                    "responds_to": [seat_msgs[0]["id"]],
                },
                "test-model-a",
            )
        if role == "round_review":
            target_id = payload["round_messages"][-1]["id"]
            return (
                {
                    "corrections": [
                        {
                            "target_message_id": target_id,
                            "issue": "需明确指出次数定义由最高非零项决定",
                            "clarification": "当 a=0 时最高次幂不再是 2，因此不属于二次函数。",
                        }
                    ],
                    "focal_disagreements": ["形式写法与函数次数定义的区别"],
                    "moderator_summary": "两位席位分别用数值代入与定义前提展开了辨析。",
                    "next_question": "如果 b=0、c=0 但 a!=0，它还是二次函数吗？",
                    "student_invitation": "你更认同举例派还是质疑派的切入角度？说说你的判断。",
                    "source_ids": [],
                },
                "test-model-review",
            )
        if role == "conclude_audit":
            human_ids = payload["allowed_human_turn_ids"]
            return (
                {
                    "summary": "经过多视角辨析，明确了二次函数要求二次项系数非零的核心前提。",
                    "consensus": [
                        {
                            "point": "a=0 会导致函数退化为一次或常函数",
                            "seat_stances": [
                                {"seat": "example", "position": "agree", "reason": "具体数值验证"},
                                {"seat": "skeptic", "position": "agree", "reason": "次数定义一致"},
                            ],
                            "human_turn_ids": human_ids[:1],
                            "source_ids": [],
                        }
                    ],
                    "dissent": [
                        {
                            "point": "教学上是否应先通过图像退化引入定义",
                            "seat_stances": [
                                {"seat": "example", "position": "agree", "reason": "直观易懂"},
                                {"seat": "skeptic", "position": "reserve", "reason": "易掩盖代数次数本质"},
                            ],
                            "human_turn_ids": human_ids[:1],
                            "source_ids": [],
                        }
                    ],
                    "cognitive_conflicts": [
                        {
                            "claim_a": "写出 ax^2+bx+c 形式即视为二次函数",
                            "claim_b": "函数次数由最高非零系数决定，a=0 退化为一次",
                            "learner_position": "已明确 a != 0 为前提",
                            "why_it_matters": "含参问题分类讨论极易忽略二次项系数归零",
                        }
                    ],
                    "hypotheses_to_verify": [
                        {
                            "hypothesis": "能正确处理含参二次表达式在 a=0 与 a!=0 两种情形下的判定",
                            "verification_focus": "给出含参数 m 的表达式检验是否主动分类讨论 m=0",
                            "suggested_evidence_kind": "transfer",
                            "source_ids": [],
                        }
                    ],
                    "open_questions": ["如何判定含参表达式在不同参数下的函数类型？"],
                    "human_turn_ids": human_ids[:1],
                    "source_ids": [],
                },
                "test-model-audit",
            )
        raise AssertionError(f"unexpected role {role}")

    original_model = rt.model_reply
    rt.model_reply = fake_model_reply

    async def run_opening_and_verify_events():
        sub = rt.roundtable_event_hub.subscribe(rt.scope(store), "p", rid)
        events = []
        stop = asyncio.Event()
        task = asyncio.create_task(rt.worker(stop))
        try:
            for _ in range(120):
                while not sub.queue.empty():
                    events.append(sub.queue.get_nowait())
                cur = rt.load(store, "p", rid)
                if cur["state"] == "awaiting_student":
                    break
                await asyncio.sleep(0.05)
            else:
                pytest.fail("worker did not reach awaiting_student")
        finally:
            stop.set()
            await task
            sub.close()
        return events

    try:
        events = asyncio.run(run_opening_and_verify_events())
        assert events, "expected SSE wakeup events"
        after_open = rt.load(store, "p", rid)
        assert after_open["state"] == "awaiting_student"
        assert after_open["ai_turn_count"] == 2
        assert len(after_open["round_reviews"]) == 1
        assert len(after_open["round_reviews"][0]["corrections"]) == 1
        assert [m["role"] for m in after_open["messages"]] == [
            "moderator",
            "seat",
            "seat",
            "review",
        ]

        # Test mid-flight interjection fencing: block first seat of cue, interject mid-flight!
        rt.cue(store, "p", rid, request_id="rt-cue-0001")
        started_evt = threading.Event()
        release_evt = threading.Event()
        late_called = {"count": 0}

        async def blocking_model_reply(role, payload, schema):
            if role == "example" and late_called["count"] == 0:
                late_called["count"] += 1
                started_evt.set()
                await asyncio.to_thread(release_evt.wait, 5.0)
                return (
                    {
                        "stance_point": "过期发言不应写入",
                        "message": "STALE_UNCOMMITTED_OUTPUT",
                        "source_ids": [],
                        "responds_to": [],
                    },
                    "stale-model",
                )
            return await fake_model_reply(role, payload, schema)

        rt.model_reply = blocking_model_reply

        async def run_fencing_scenario():
            stop = asyncio.Event()
            task = asyncio.create_task(rt.worker(stop))
            try:
                assert await asyncio.to_thread(started_evt.wait, 5.0)
                # Student interjects targeting skeptic while example is blocked mid-flight!
                rt.interject(
                    store,
                    "p",
                    rid,
                    "b=0、c=0 但 a=2 时 y=2x^2 依然是二次函数！",
                    request_id="rt-mid-interject-1",
                    target_seat="skeptic",
                )
                release_evt.set()
                for _ in range(120):
                    cur = rt.load(store, "p", rid)
                    if cur["state"] == "awaiting_student":
                        break
                    await asyncio.sleep(0.05)
                else:
                    pytest.fail("worker did not finish interjected round")
            finally:
                stop.set()
                await task

        asyncio.run(run_fencing_scenario())
        after_interject = rt.load(store, "p", rid)
        assert all("STALE_UNCOMMITTED_OUTPUT" not in m["text"] for m in after_interject["messages"])
        assert after_interject["human_turn_count"] == 1
        assert after_interject["ai_turn_count"] == 3  # 2 from opening + 1 targeted skeptic
        assert len(after_interject["round_reviews"]) == 2

        # Finish -> run independent conclusion audit and verify ZERO mastery/BKT/RSI leakage
        rt.model_reply = fake_model_reply
        rt.control(store, "p", rid, "finish", "rt-finish-0001")

        async def run_until_concluded():
            stop = asyncio.Event()
            task = asyncio.create_task(rt.worker(stop))
            try:
                for _ in range(120):
                    if rt.load(store, "p", rid)["state"] == "concluded":
                        return
                    await asyncio.sleep(0.05)
                pytest.fail("worker did not reach concluded")
            finally:
                stop.set()
                await task

        asyncio.run(run_until_concluded())
        final = rt.load(store, "p", rid)
        assert final["state"] == "concluded"
        assert final["conclusion"] is not None
        assert final["conclusion"]["disclaimer"] == rt.NON_MASTERY_DISCLAIMER
        assert len(final["conclusion"]["human_turn_ids"]) == 1
        assert len(final["conclusion"]["consensus"]) == 1
        assert len(final["conclusion"]["dissent"]) == 1

        # Hard invariant check: zero learning_evidence, quiz_attempts, or evolution rows
        progress = store.load("p")
        assert progress.learning_evidence == []
        assert progress.quiz_attempts == []
        assert not progress.evolution
    finally:
        rt.model_reply = original_model


def test_pg_worker_invalid_citation_and_conclusion_stay_retryable(pg_roundtable):
    store, _ = pg_roundtable
    session = rt.create(
        store,
        "p",
        "kp1",
        seats=["example", "skeptic"],
        prompt="测试引用校验与失败重试",
        request_id="rt-bad-cite-1",
    )
    rid = session["id"]
    original_model = rt.model_reply
    fail_mode = {"bad": True}

    async def flaky_model(role, payload, schema):
        if role == "moderate_turn":
            return (
                {
                    "action": "call_seat",
                    "next_seat": payload["remaining_seat_ids"][0],
                    "speaking_focus": "展开辨析",
                    "reason": "按需调度",
                    "student_invitation": "",
                },
                "mod",
            )
        if fail_mode["bad"]:
            return (
                {
                    "stance_point": "伪造引用",
                    "message": "引用一个不存在的片段 S404",
                    "source_ids": ["S404"],
                    "responds_to": [],
                },
                "bad-model",
            )
        if role == "round_review":
            return (
                {
                    "corrections": [],
                    "focal_disagreements": ["边界条件"],
                    "moderator_summary": "本轮已完成辨析",
                    "next_question": "请提出你的看法",
                    "source_ids": [],
                },
                "good-model",
            )
        return (
            {
                "stance_point": "正常立场",
                "message": "不引用不存在的片段，基于知识点本身分析。",
                "source_ids": [],
                "responds_to": [],
            },
            "good-model",
        )

    rt.model_reply = flaky_model

    async def run_until(target_state: str):
        stop = asyncio.Event()
        task = asyncio.create_task(rt.worker(stop))
        try:
            for _ in range(120):
                if rt.load(store, "p", rid)["state"] == target_state:
                    return
                await asyncio.sleep(0.05)
            pytest.fail(f"worker did not reach {target_state}")
        finally:
            stop.set()
            await task

    try:
        asyncio.run(run_until("failed"))
        failed = rt.load(store, "p", rid)
        assert failed["state"] == "failed"
        assert failed["ai_turn_count"] == 0
        assert "校验" in failed["error"]

        # Retry succeeds without losing opening message
        fail_mode["bad"] = False
        rt.control(store, "p", rid, "retry", "rt-retry-0001")
        asyncio.run(run_until("awaiting_student"))
        recovered = rt.load(store, "p", rid)
        assert recovered["ai_turn_count"] == 2
        assert len(recovered["round_reviews"]) == 1

        # Now inject invalid human_turn_id on finish -> fails cleanly, stays non-concluded
        async def bad_conclusion_model(role, payload, schema):
            return (
                {
                    "summary": "伪造人类引用的结论",
                    "consensus": [
                        {
                            "point": "某共识",
                            "seat_stances": [
                                {"seat": "example", "position": "agree", "reason": "理由"}
                            ],
                            "human_turn_ids": ["fabricated-human-id"],
                            "source_ids": [],
                        }
                    ],
                    "dissent": [],
                    "open_questions": [],
                    "human_turn_ids": ["fabricated-human-id"],
                    "source_ids": [],
                },
                "bad-audit",
            )

        rt.model_reply = bad_conclusion_model
        rt.control(store, "p", rid, "finish", "rt-finish-bad-1")
        asyncio.run(run_until("failed"))
        failed_audit = rt.load(store, "p", rid)
        assert failed_audit["state"] == "failed"
        assert failed_audit["conclusion"] is None
    finally:
        rt.model_reply = original_model


def test_pg_worker_marks_stale_on_material_change_mid_step(pg_roundtable):
    store, _ = pg_roundtable
    session = rt.create(
        store, "p", "kp1", seats=["example", "skeptic"], request_id="rt-stale-step-1"
    )
    rid = session["id"]
    original_model = rt.model_reply

    async def mutating_model(role, payload, schema):
        # Simulate learner editing the knowledge point while LLM is generating
        p = store.load("p")
        p.modules[0].knowledge_points[0].name = "修订后的二次函数定义"
        store.save(p)
        if role == "frame_topic":
            return (
                {
                    "topic_question": "旧知识点下的开场议题",
                    "controversy_axis": "旧争议轴",
                    "diagnostic_anchor": "",
                    "opening_seat": "example",
                    "opening_focus": "旧切入点",
                    "source_ids": [],
                },
                "m",
            )
        return (
            {
                "stance_point": "旧知识点下的立场",
                "message": "不应在资料变化后提交此内容",
                "source_ids": [],
                "responds_to": [],
            },
            "m",
        )

    rt.model_reply = mutating_model

    async def run_until_stale():
        stop = asyncio.Event()
        task = asyncio.create_task(rt.worker(stop))
        try:
            for _ in range(120):
                if rt.load(store, "p", rid)["state"] == "stale":
                    return
                await asyncio.sleep(0.05)
            pytest.fail("worker did not mark stale")
        finally:
            stop.set()
            await task

    try:
        asyncio.run(run_until_stale())
        stale_session = rt.load(store, "p", rid)
        assert stale_session["state"] == "stale"
        assert stale_session["stale"] is True
        assert stale_session["ai_turn_count"] == 0
    finally:
        rt.model_reply = original_model


def test_pg_turn_caps_and_pause_resume(pg_roundtable):
    store, _ = pg_roundtable
    session = rt.create(
        store, "p", "kp1", seats=["example", "skeptic"], request_id="rt-caps-create-1"
    )
    rid = session["id"]

    # Pause while running -> revokes token and moves to paused; resume restores running
    paused = rt.control(store, "p", rid, "pause", "rt-caps-pause-1")
    assert paused["state"] == "paused"
    resumed = rt.control(store, "p", rid, "resume", "rt-caps-resume-1")
    assert resumed["state"] == "running"

    # Empty step_queue pause -> resume restores awaiting_student without duplicating turns
    with rt._locked(store, "p", rid) as (c, d):
        d.update(state="awaiting_student", step_queue=[])
        rt._put(c, d)
    rt.control(store, "p", rid, "pause", "rt-caps-pause-2")
    resumed_idle = rt.control(store, "p", rid, "resume", "rt-caps-resume-2")
    assert resumed_idle["state"] == "awaiting_student"

    # Cue idempotency
    cued = rt.cue(store, "p", rid, "rt-caps-cue-001")
    assert cued["state"] == "running"
    cued_replay = rt.cue(store, "p", rid, "rt-caps-cue-001")
    assert cued_replay["round"] == cued["round"]

    # Enforce MAX_HUMAN_MESSAGES cap
    with rt._locked(store, "p", rid) as (c, d):
        d["state"] = "awaiting_student"
        d["step_queue"] = []
        d["messages"] = [
            {"id": f"h-{i}", "role": "human", "round": 1, "text": "x", "at": 1.0}
            for i in range(rt.MAX_HUMAN_MESSAGES)
        ]
        rt._put(c, d)
    with pytest.raises(ValueError, match=str(rt.MAX_HUMAN_MESSAGES)):
        rt.interject(store, "p", rid, "超过上限发言", request_id="rt-human-overflow")

    # Enforce MAX_AI_UTTERANCES cap on cue
    with rt._locked(store, "p", rid) as (c, d):
        d["state"] = "awaiting_student"
        d["step_queue"] = []
        d["messages"] = [
            {"id": f"a-{i}", "role": "seat", "seat": "example", "round": 1, "text": "x", "at": 1.0}
            for i in range(rt.MAX_AI_UTTERANCES)
        ]
        rt._put(c, d)
    with pytest.raises(ValueError, match=str(rt.MAX_AI_UTTERANCES)):
        rt.cue(store, "p", rid, "rt-ai-overflow-1")


def test_pg_http_and_sse_endpoints(pg_roundtable, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from wenjin.api.routers import mastery_path as mp

    store, _ = pg_roundtable
    monkeypatch.setattr(mp, "LearningStore", lambda *a, **kw: store)

    app = FastAPI()
    app.include_router(mp.router, prefix="/api/mastery-paths")
    client = TestClient(app)

    # Create
    res = client.post(
        "/api/mastery-paths/topics/p/roundtables",
        json={
            "objective_id": "kp1",
            "seats": ["example", "skeptic"],
            "prompt": "测试 HTTP 圆桌议题",
            "request_id": "http-create-0001",
        },
    )
    assert res.status_code == 200, res.text
    created = res.json()
    rid = created["id"]
    assert created["state"] == "running"

    # List & load
    listed = client.get("/api/mastery-paths/topics/p/roundtables")
    assert listed.status_code == 200
    assert any(item["id"] == rid for item in listed.json())

    loaded = client.get(f"/api/mastery-paths/topics/p/roundtables/{rid}")
    assert loaded.status_code == 200
    assert loaded.json()["id"] == rid
    assert "owner" not in loaded.json()

    # 409 when cueing an already running roundtable
    conflict = client.post(
        f"/api/mastery-paths/topics/p/roundtables/{rid}/cue",
        json={"request_id": "http-cue-conflict1"},
    )
    assert conflict.status_code == 409

    # 422 when targeting disabled seat
    bad_seat = client.post(
        f"/api/mastery-paths/topics/p/roundtables/{rid}/interject",
        json={
            "text": "点名未启用席位",
            "target_seat": "boundary",
            "request_id": "http-interj-bad1",
        },
    )
    assert bad_seat.status_code == 422

    # Valid interject + pause + resume
    interj = client.post(
        f"/api/mastery-paths/topics/p/roundtables/{rid}/interject",
        json={
            "text": "请举例说明 a=0 的后果",
            "target_seat": "example",
            "request_id": "http-interj-ok01",
        },
    )
    assert interj.status_code == 200
    assert interj.json()["human_turn_count"] == 1

    paused = client.post(
        f"/api/mastery-paths/topics/p/roundtables/{rid}/control",
        json={"action": "pause", "request_id": "http-pause-0001"},
    )
    assert paused.status_code == 200
    assert paused.json()["state"] == "paused"

    # SSE stream emits initial connected event and subsequent published wakeup event
    with client.stream(
        "GET", f"/api/mastery-paths/topics/p/roundtables/{rid}/events"
    ) as stream_resp:
        assert stream_resp.status_code == 200
        assert stream_resp.headers["content-type"].startswith("text/event-stream")
        lines = stream_resp.iter_lines()
        first_line = next(line for line in lines if line.startswith("data:"))
        assert '"event": "connected"' in first_line
        rt.roundtable_event_hub.publish(
            rt.scope(store), "p", rid, "step_committed", {"state": "awaiting_student"}
        )
        next_data = next(line for line in lines if line.startswith("data:"))
        assert '"event": "step_committed"' in next_data

    # 404 for unknown session
    assert client.get("/api/mastery-paths/topics/p/roundtables/nonexistent").status_code == 404

    # 503 when PostgreSQL storage is unconfigured
    monkeypatch.setattr(rt, "storage_configured", lambda: False)
    unavail = client.get("/api/mastery-paths/topics/p/roundtables")
    assert unavail.status_code == 503


def test_pg_handoff_and_diagnostic_activity_without_bkt_leakage(pg_roundtable, monkeypatch):
    from wenjin.learning.diagnostic_datasets import catalogue
    from wenjin.learning.project_continuity import project_handoff

    store, _ = pg_roundtable
    session = rt.create(
        store, "p", "kp1", seats=["example", "skeptic"], request_id="rt-handoff-0001"
    )
    rid = session["id"]
    rt.interject(
        store, "p", rid, "我觉得判别式只和实数根个数有关。", request_id="rt-handoff-int1"
    )
    with rt._locked(store, "p", rid) as (c, d):
        d["state"] = "concluded"
        d["conclusion"] = {
            "summary": "明确了判别式与实数根的关系。",
            "consensus": [],
            "dissent": [
                {
                    "point": "复数根情形是否纳入当前阶段讨论",
                    "seat_stances": [
                        {"seat": "skeptic", "position": "reserve", "reason": "超纲需边界说明"}
                    ],
                    "human_turn_ids": [d["messages"][-1]["id"]],
                    "source_ids": [],
                }
            ],
            "open_questions": ["如何判定重根？"],
            "human_turn_ids": [d["messages"][-1]["id"]],
            "source_ids": [],
            "disclaimer": rt.NON_MASTERY_DISCLAIMER,
        }
        rt._put(c, d)

    progress = store.load("p")
    handoff = project_handoff(progress, store=store)
    assert len(handoff["roundtable"]) == 1
    entry = handoff["roundtable"][0]
    assert entry["roundtable_id"] == rid
    assert entry["unresolved_dissent"] == ["复数根情形是否纳入当前阶段讨论"]
    assert entry["human_excerpts"][0]["text"].startswith("我觉得判别式")
    assert entry["rules"] == rt.NON_MASTERY_DISCLAIMER

    diag = catalogue(store, "p")
    assert diag["rows"] == []
    assert diag["quality"]["eligible"] == 0
    assert len(diag["roundtable_activity"]) == 1
    assert diag["roundtable_activity"][0]["id"] == rid
    assert diag["roundtable_activity"][0]["dissent_count"] == 1

    # Graceful degradation when PG is unconfigured
    monkeypatch.setattr(rt, "storage_configured", lambda: False)
    assert project_handoff(progress, store=store)["roundtable"] == []
    assert project_handoff(progress, store=store)["roundtable_context"] is None
    assert catalogue(store, "p")["roundtable_activity"] == []


def test_inquiry_catalog_is_readonly_and_does_not_mark_assistance_used(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from tests.capabilities.test_inquiry_workspace import spec
    from wenjin.api.routers import mastery_path as mp
    from wenjin.learning.models import (
        InteractionStatus,
        MasteryInteraction,
        PendingQuestion,
    )

    store = LearningStore(tmp_path / "learning")
    store.save(_sample_progress("p"))

    # Create confirmed inquiry task with an AI-mixed artifact version 1 on kp1
    inq_spec = spec()
    inq_spec["milestones"][0]["objective_ids"] = ["kp1"]
    inq_spec["milestones"][1]["objective_ids"] = []
    confirmed = inquiry_command(
        store,
        "p",
        InquiryCommand(
            action="confirm",
            source_revision=store.load("p").version,
            request_id="cat-confirm-0001",
            spec=inq_spec,
        ),
    )
    tid = confirmed["task"]["id"]
    inquiry_command(
        store,
        "p",
        InquiryCommand(
            action="save",
            source_revision=store.load("p").version,
            request_id="cat-save-0000001",
            task_id=tid,
            milestone_id=inq_spec["milestones"][0]["id"],
            content="AI 协助生成的敏感提示答案",
            contribution="mixed",
        ),
    )

    # Register an active independent check question on kp1 with assistance_used=False
    pq = PendingQuestion(
        question_id="q-indep-1",
        knowledge_point_id="kp1",
        question_text="独立核查题：a=0 时还是二次函数吗？",
        assistance_used=False,
    )

    def register_pending(tx):
        tx.progress.pending_question = pq
        tx.put_interaction(
            MasteryInteraction(
                interaction_id="int-indep-1",
                path_id="p",
                session_id="sess-1",
                status=InteractionStatus.AWAITING_INPUT,
                question=pq,
            )
        )

    store.mutate("p", register_pending)
    assert store.load("p").pending_question.assistance_used is False

    monkeypatch.setattr(mp, "LearningStore", lambda *a, **kw: store)
    app = FastAPI()
    app.include_router(mp.router, prefix="/api/mastery-paths")
    client = TestClient(app)

    resp = client.get("/api/mastery-paths/topics/p/inquiry/catalog")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert len(body["tasks"]) == 1
    task_entry = body["tasks"][0]
    assert task_entry["id"] == tid
    assert task_entry["latest_version"] == 1
    assert task_entry["artifact_count"] == 1
    assert task_entry["artifacts"][0]["version"] == 1
    assert task_entry["artifacts"][0]["objective_ids"] == ["kp1"]
    assert task_entry["artifacts"][0]["linkable"] is True
    assert "content" not in task_entry["artifacts"][0]
    assert "AI 协助生成的敏感提示答案" not in resp.text

    # Critical P0 check: pending independent question MUST NOT be marked assisted
    after = store.load("p")
    assert after.pending_question.assistance_used is False
    active = store.get_active_interaction("p")
    assert active.question.assistance_used is False
    assert all(e.event_type != "inquiry.help_exposed" for e in store.list_events("p"))


def test_pg_stale_roundtable_excluded_from_listing_handoff_and_activity(pg_roundtable):
    from wenjin.learning.diagnostic_datasets import catalogue
    from wenjin.learning.project_continuity import project_handoff

    store, _ = pg_roundtable
    s1 = rt.create(store, "p", "kp1", seats=["example", "skeptic"], request_id="rt-stale-all-1")
    rid = s1["id"]
    with rt._locked(store, "p", rid) as (c, d):
        d["state"] = "awaiting_student"
        d["step_queue"] = []
        d["messages"].append(
            {"id": "seat-1", "role": "seat", "seat": "example", "round": 1, "text": "举例", "at": 2.0}
        )
        d["round_reviews"].append(
            {
                "id": "rev-1",
                "round": 1,
                "corrections": [],
                "focal_disagreements": ["旧资料下的核心分歧"],
                "moderator_summary": "总结",
                "next_question": "下一步？",
                "source_ids": [],
            }
        )
        rt._put(c, d)

    # Pin into tutor handoff while still valid
    pinned = rt.tutor_handoff(store, "p", rid)
    assert pinned["roundtable_id"] == rid
    assert project_handoff(store.load("p"), store=store)["roundtable"][0]["roundtable_id"] == rid
    assert (
        project_handoff(store.load("p"), store=store)["roundtable_context"]["roundtable_id"] == rid
    )
    assert rt.listing(store, "p")[0]["stale"] is False
    assert catalogue(store, "p")["roundtable_activity"][0]["stale"] is False

    # Mutate project material_revision -> must immediately invalidate everywhere
    p = store.load("p")
    p.material_revision += 1
    store.save(p)

    assert rt.load(store, "p", rid)["stale"] is True
    assert rt.load(store, "p", rid)["state"] == "stale"
    listed = rt.listing(store, "p")
    assert listed[0]["stale"] is True
    assert listed[0]["state"] == "stale"
    assert project_handoff(store.load("p"), store=store)["roundtable"] == []
    assert project_handoff(store.load("p"), store=store)["roundtable_context"] is None
    assert catalogue(store, "p")["roundtable_activity"][0]["stale"] is True
    with pytest.raises(ValueError, match="已更新"):
        rt.tutor_handoff(store, "p", rid)

    # Even after persisting state='stale', handoff MUST remain empty
    with rt._locked(store, "p", rid) as (c, d):
        d["state"] = "stale"
        d["stale"] = True
        rt._put(c, d)
    assert project_handoff(store.load("p"), store=store)["roundtable"] == []
    assert project_handoff(store.load("p"), store=store)["roundtable_context"] is None


def test_pg_finish_requires_completed_round_review_and_preserves_queue(pg_roundtable):
    store, _ = pg_roundtable
    session = rt.create(
        store,
        "p",
        "kp1",
        seats=["example", "skeptic", "boundary"],
        request_id="rt-finish-gate-1",
    )
    rid = session["id"]

    # Simulate only the first seat having spoken (0 completed round_reviews)
    with rt._locked(store, "p", rid) as (c, d):
        d["messages"].append(
            {
                "id": "seat-only-1",
                "role": "seat",
                "seat": "example",
                "round": 1,
                "text": "第一位席位刚发完言",
                "at": 2.0,
            }
        )
        d["step_queue"] = [{"kind": "moderate_turn", "round": 1, "trigger": "opening"}]
        rt._put(c, d)

    mid = rt.load(store, "p", rid)
    assert mid["ai_turn_count"] == 1
    assert mid["completed_round_count"] == 0
    assert mid["can_finish"] is False

    # Premature finish MUST be rejected and MUST NOT wipe step_queue
    with pytest.raises(ValueError, match="至少一轮完整互辩与独立审校"):
        rt.control(store, "p", rid, "finish", "rt-finish-early1")

    still_mid = rt.load(store, "p", rid)
    assert still_mid["state"] == "running"
    assert still_mid["pending_steps_count"] == 1

    # Once a round_review completes, finish is allowed
    with rt._locked(store, "p", rid) as (c, d):
        d["round_reviews"].append(
            {
                "id": "rev-done-1",
                "round": 1,
                "corrections": [],
                "focal_disagreements": ["分歧"],
                "moderator_summary": "审校完成",
                "next_question": "你的看法？",
                "source_ids": [],
            }
        )
        d["state"] = "awaiting_student"
        d["step_queue"] = []
        rt._put(c, d)

    ready = rt.load(store, "p", rid)
    assert ready["can_finish"] is True
    auditing = rt.control(store, "p", rid, "finish", "rt-finish-ready1")
    assert auditing["state"] == "auditing"


def test_pg_explicit_tutor_handoff_pins_older_roundtable_over_newer_ones(pg_roundtable):
    from wenjin.learning.project_continuity import project_handoff

    store, _ = pg_roundtable
    r1 = rt.create(store, "p", "kp1", prompt="第 1 场旧圆桌", request_id="rt-pin-create-01")["id"]
    with rt._locked(store, "p", r1) as (c, d):
        d["state"] = "concluded"
        d["step_queue"] = []
        d["messages"].append(
            {"id": "h-old-1", "role": "human", "round": 1, "text": "第一场里的关键疑问", "at": 2.0}
        )
        d["conclusion"] = {
            "version": 1,
            "summary": "第一场总结",
            "consensus": [],
            "dissent": [
                {
                    "point": "第一场的未解决分歧",
                    "seat_stances": [{"seat": "skeptic", "position": "reserve", "reason": "边界"}],
                    "human_turn_ids": ["h-old-1"],
                    "source_ids": [],
                }
            ],
            "open_questions": ["第一场待验证问题"],
            "human_turn_ids": ["h-old-1"],
            "source_ids": [],
        }
        rt._put(c, d)

    r2 = rt.create(store, "p", "kp1", prompt="第 2 场圆桌", request_id="rt-pin-create-02")["id"]
    rt.control(store, "p", r2, "pause", "rt-pin-pause-002")
    r3 = rt.create(store, "p", "kp1", prompt="第 3 场圆桌", request_id="rt-pin-create-03")["id"]
    rt.control(store, "p", r3, "pause", "rt-pin-pause-003")

    # Without explicit handoff, recent list only contains r3 and r2
    before = project_handoff(store.load("p"), store=store)
    assert {item["roundtable_id"] for item in before["roundtable"]} == {r2, r3}
    assert before["roundtable_context"] is None

    # Learner explicitly requests tutor handoff from older roundtable r1
    packet = rt.tutor_handoff(store, "p", r1)
    assert packet["roundtable_id"] == r1
    assert packet["conclusion_version"] == 1
    assert packet["unresolved_dissent"] == ["第一场的未解决分歧"]
    assert packet["open_questions"] == ["第一场待验证问题"]
    assert packet["human_turns"][0]["id"] == "h-old-1"

    after = project_handoff(store.load("p"), store=store)
    assert after["roundtable_context"]["roundtable_id"] == r1
    assert after["roundtable_context"]["conclusion_version"] == 1
    assert after["roundtable"][0]["roundtable_id"] == r1


def test_pg_personalized_topic_frame_and_dynamic_early_yield_to_student(pg_roundtable):
    from wenjin.learning.models import DiagnosticContext, LearningEvidence

    store, _ = pg_roundtable
    # Seed a factual historical mistake on kp1
    p = store.load("p")
    p.learning_evidence.append(
        LearningEvidence(
            knowledge_point_id="kp1",
            question_id="q-hist-err",
            evidence_kind="application",
            result="incorrect",
            learner_answer="y=(m-1)x^2+2x 一定是二次函数",
            feedback="漏掉了 m=1 时二次项系数为 0 的情形",
            diagnostic_context=DiagnosticContext(
                assistance="independent",
                task_version="v-hist",
                objective_scope="s-hist",
                task_prompt="判断含参表达式 y=(m-1)x^2+2x 是否恒为二次函数",
            ),
        )
    )
    store.save(p)

    # Create 3-seat roundtable (including new sealed seat 'transfer') with blank prompt
    created = rt.create(
        store,
        "p",
        "kp1",
        seats=["skeptic", "boundary", "transfer"],
        prompt="",
        request_id="rt-stage2-frame1",
    )
    rid = created["id"]
    assert created["topic_mode"] == "personalized"
    original_model = rt.model_reply
    mod_calls = {"n": 0}

    async def stage2_model(role, payload, schema):
        if role == "frame_topic":
            # Verify diagnostic_signals carried the factual recent mistake
            mistakes = payload["diagnostic_signals"]["recent_mistakes"]
            assert len(mistakes) == 1
            assert "m=1" in mistakes[0]["feedback"]
            return (
                {
                    "topic_question": "含参表达式 y=(m-1)x^2+2x 在什么条件下会退化，为何不能直接看平方符号？",
                    "controversy_axis": "符号形式 vs 非零次数定义",
                    "diagnostic_anchor": "上次在含参二次项退化条件上出错",
                    "opening_seat": "skeptic",
                    "opening_focus": "先追问 m=1 时表达式究竟还是不是二次函数",
                    "source_ids": [],
                },
                "stage2-m",
            )
        if role == "moderate_turn":
            mod_calls["n"] += 1
            if mod_calls["n"] == 1:
                # Choose transfer next (non-fixed order!)
                assert payload["can_yield"] is False
                return (
                    {
                        "action": "call_seat",
                        "next_seat": "transfer",
                        "speaking_focus": "换一个含参变式情境检验退化边界",
                        "reason": "质疑派提出退化反例后，让迁移变式派检验陌生参数场景",
                        "student_invitation": "",
                    },
                    "stage2-m",
                )
            # After 2 seats spoke with silent student (human_turn_count=0), yield early to invite student!
            assert payload["can_yield"] is True
            assert payload["learner_participation"]["engagement"] == "silent"
            return (
                {
                    "action": "yield_to_student",
                    "next_seat": None,
                    "speaking_focus": "",
                    "reason": "两席已形成清晰反例与变式冲突，学生尚未表态，先邀请学生判断",
                    "student_invitation": "面对 m=1 的情形，你现在会先检查哪一个条件？",
                },
                "stage2-m",
            )
        if role in {"skeptic", "transfer"}:
            assert payload["moderator_focus"]
            return (
                {
                    "stance_point": f"{role} 聚焦含参退化边界",
                    "message": f"{role} 围绕主持焦点的具体分析与反例说明。",
                    "source_ids": [],
                    "responds_to": [payload["dialogue"][0]["id"]],
                },
                "stage2-m",
            )
        if role == "round_review":
            assert payload["yield_reason"]
            return (
                {
                    "corrections": [],
                    "focal_disagreements": ["含参表达式退化条件的优先检查顺序"],
                    "moderator_summary": "质疑派与迁移变式派已把含参退化冲突摊开。",
                    "next_question": "遇到含参二次表达式时你的第一步检查是什么？",
                    "student_invitation": "你可以直接选：A 先看最高项系数非零，B 先化简再判断。",
                    "source_ids": [],
                },
                "stage2-m",
            )
        raise AssertionError(f"unexpected role {role}")

    rt.model_reply = stage2_model

    async def run_until_wait():
        stop = asyncio.Event()
        task = asyncio.create_task(rt.worker(stop))
        try:
            for _ in range(160):
                if rt.load(store, "p", rid)["state"] == "awaiting_student":
                    return
                await asyncio.sleep(0.05)
            pytest.fail("stage2 worker did not reach awaiting_student")
        finally:
            stop.set()
            await task

    try:
        asyncio.run(run_until_wait())
        after = rt.load(store, "p", rid)
        assert "m-1" in after["topic_question"]
        assert after["framing"]["controversy_axis"] == "符号形式 vs 非零次数定义"
        # Moderator dynamically yielded after 2 seats (skeptic -> transfer) instead of forcing 3rd seat!
        seat_msgs = [m for m in after["messages"] if m["role"] == "seat"]
        assert [m["seat"] for m in seat_msgs] == ["skeptic", "transfer"]
        assert seat_msgs[0]["moderator_focus"]
        review_msg = [m for m in after["messages"] if m["role"] == "review"][0]
        assert "二选一" in review_msg["student_invitation"] or "A 先看" in review_msg["student_invitation"]
    finally:
        rt.model_reply = original_model


def test_pg_start_check_from_roundtable_and_observational_effectiveness(pg_roundtable, monkeypatch):
    import time

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from wenjin.api.routers import mastery_path as mp
    from wenjin.learning.check_cycles import handoff as check_handoff
    from wenjin.learning.check_cycles import objective_scope
    from wenjin.learning.diagnostic_datasets import catalogue
    from wenjin.learning.models import (
        DiagnosticContext,
        InteractionStatus,
        LearningEvidence,
        MasteryInteraction,
        PendingQuestion,
    )

    store, _ = pg_roundtable
    monkeypatch.setattr(mp, "LearningStore", lambda *a, **kw: store)
    app = FastAPI()
    app.include_router(mp.router, prefix="/api/mastery-paths")
    client = TestClient(app)

    # Seed a prior independent incorrect observation BEFORE the roundtable
    p = store.load("p")
    kp = p.modules[0].knowledge_points[0]
    kp_scope = objective_scope(kp, p)
    before_ts = time.time() - 600
    p.learning_evidence.append(
        LearningEvidence(
            knowledge_point_id="kp1",
            question_id="q-before-rt",
            evidence_kind="application",
            result="incorrect",
            timestamp=before_ts,
            diagnostic_context=DiagnosticContext(
                assistance="independent",
                task_version="v-before",
                objective_scope=kp_scope,
                material_revision=p.material_revision,
                task_prompt="前测题",
            ),
        )
    )
    store.save(p)

    # Create and conclude a roundtable with dissent + hypotheses
    created = rt.create(
        store,
        "p",
        "kp1",
        seats=["example", "skeptic"],
        prompt="测试定向核查与复盘效果",
        request_id="rt-check-eff-01",
    )
    rid = created["id"]
    with rt._locked(store, "p", rid) as (c, d):
        d["state"] = "concluded"
        d["step_queue"] = []
        d["round_reviews"].append(
            {
                "id": "rev-eff-1",
                "round": 1,
                "corrections": [],
                "focal_disagreements": ["含参二次项非零条件"],
                "moderator_summary": "总结",
                "next_question": "下一步？",
                "source_ids": [],
            }
        )
        d["messages"].append(
            {"id": "seat-eff-1", "role": "seat", "seat": "example", "round": 1, "text": "举例", "at": time.time()}
        )
        d["conclusion"] = {
            "version": 1,
            "summary": "明确了检验假设。",
            "consensus": [],
            "dissent": [
                {
                    "point": "含参退化判断顺序",
                    "seat_stances": [{"seat": "skeptic", "position": "reserve", "reason": "需分类讨论"}],
                    "human_turn_ids": [],
                    "source_ids": [],
                }
            ],
            "cognitive_conflicts": [
                {
                    "claim_a": "看平方项",
                    "claim_b": "看系数非零",
                    "learner_position": "",
                    "why_it_matters": "分类讨论前提",
                }
            ],
            "hypotheses_to_verify": [
                {
                    "hypothesis": "能主动讨论参数 m=0 的退化边界",
                    "verification_focus": "用全新含参方程检验",
                    "suggested_evidence_kind": "application",
                    "source_ids": [],
                }
            ],
            "open_questions": ["如何检验含参退化？"],
            "human_turn_ids": [],
            "source_ids": [],
        }
        rt._put(c, d)

    # Start targeted independent check via HTTP endpoint
    start_resp = client.post(f"/api/mastery-paths/topics/p/roundtables/{rid}/start-check")
    assert start_resp.status_code == 200, start_resp.text
    started = start_resp.json()
    assert started["pending"] is False
    assert started["roundtable_id"] == rid
    assert "参数 m=0" in started["prompt"]
    assert started["roundtable_focus"]["roundtable_id"] == rid

    # Verify check_cycles handoff carries roundtable_focus
    ch = check_handoff(store.load("p"))
    assert ch["roundtable_focus"]["roundtable_id"] == rid

    # Simulate binding & completing that independent check correctly AFTER the roundtable
    def complete_direct_check(tx):
        cycle = tx.progress.check_cycles["kp1"]
        cycle["rounds"][-1]["questions"].append("q-after-rt")
        tx.progress.learning_evidence.append(
            LearningEvidence(
                knowledge_point_id="kp1",
                question_id="q-after-rt",
                evidence_kind="application",
                result="correct",
                timestamp=time.time() + 10,
                diagnostic_context=DiagnosticContext(
                    assistance="independent",
                    task_version="v-after",
                    objective_scope=kp_scope,
                    material_revision=tx.progress.material_revision,
                    task_prompt="全新含参二次函数核查题",
                ),
            )
        )
        tx.touch()

    store.mutate("p", complete_direct_check)

    diag = catalogue(store, "p")
    act = diag["roundtable_activity"][0]
    assert act["linked_check_directly"] is True
    assert act["pre_check_result"] == "incorrect"
    assert act["post_check_result"] == "correct"
    assert act["outcome_signal"] == "improved_after_roundtable"
    eff = diag["roundtable_effectiveness"]
    assert eff["improved_after_roundtable"] == 1
    assert eff["direct_check_sessions"] == 1
    # Verify RSI evolution state was NEVER mutated
    assert not store.load("p").evolution

    # Verify start-check respects active pending_question without overwriting it
    pq = PendingQuestion(
        question_id="q-active-lock",
        knowledge_point_id="kp1",
        question_text="正在进行的独立题",
        assistance_used=False,
    )

    def add_pending(tx):
        tx.progress.pending_question = pq
        tx.put_interaction(
            MasteryInteraction(
                interaction_id="int-lock",
                path_id="p",
                session_id="sess-lock",
                status=InteractionStatus.AWAITING_INPUT,
                question=pq,
            )
        )
        tx.touch()

    store.mutate("p", add_pending)
    blocked = client.post(f"/api/mastery-paths/topics/p/roundtables/{rid}/start-check")
    assert blocked.status_code == 200
    assert blocked.json()["pending"] is True
    assert blocked.json()["session_id"] == "sess-lock"
    assert store.load("p").pending_question.assistance_used is False


def test_model_reply_reasoning_effort_uses_real_llm_config(monkeypatch):
    import asyncio
    import json

    from wenjin.services.llm.config import LLMConfig

    calls: list[tuple[str | None, int]] = []

    async def fake_complete_with_config(*, config, prompt, max_tokens, messages, **kwargs):
        calls.append((config.reasoning_effort, max_tokens))
        if len(calls) == 1:
            return json.dumps(
                {
                    "action": "call_seat",
                    "next_seat": "skeptic",
                    "speaking_focus": "追问反例",
                    "reason": "推进交锋",
                    "student_invitation": "",
                },
                ensure_ascii=False,
            )
        if len(calls) == 2:
            return "{truncated"
        if len(calls) == 3:
            return json.dumps(
                {
                    "summary": "形成初步分歧。",
                    "consensus": [],
                    "dissent": [
                        {
                            "point": "边界条件",
                            "seat_stances": [
                                {"seat": "skeptic", "position": "reserve", "reason": "需验证零值"}
                            ],
                            "human_turn_ids": [],
                            "source_ids": [],
                        }
                    ],
                    "cognitive_conflicts": [],
                    "hypotheses_to_verify": [],
                    "open_questions": ["乘以 0 是否仍满足等价变形？"],
                    "human_turn_ids": [],
                    "source_ids": [],
                },
                ensure_ascii=False,
            )
        return json.dumps(
            {
                "action": "call_seat",
                "next_seat": "example",
                "speaking_focus": "举例",
                "reason": "开场",
                "student_invitation": "",
            },
            ensure_ascii=False,
        )

    monkeypatch.setattr(
        "wenjin.services.llm.factory.complete_with_config",
        fake_complete_with_config,
    )

    deepseek_cfg = LLMConfig(
        model="deepseek-v4-pro",
        api_key="sk-test",
        binding="deepseek",
        provider_name="deepseek",
    )
    monkeypatch.setattr("wenjin.services.llm.config.get_llm_config", lambda: deepseek_cfg)

    mod_parsed, mod_model = asyncio.run(
        rt.model_reply("moderate_turn", {"remaining_seats": ["skeptic"]}, rt.ModeratorTurnPlan)
    )
    assert mod_model == "deepseek-v4-pro"
    assert mod_parsed["next_seat"] == "skeptic"
    assert calls[0] == ("none", 2048)

    conclude_parsed, _ = asyncio.run(
        rt.model_reply("conclude_audit", {"dialogue": []}, rt.ConclusionCard)
    )
    assert conclude_parsed["summary"] == "形成初步分歧。"
    assert calls[1] == (None, 8192)
    assert calls[2] == ("none", 8192)

    gemini_cfg = LLMConfig(
        model="gemini-3-pro",
        api_key="sk-test",
        binding="gemini",
        provider_name="routing",
    )
    monkeypatch.setattr("wenjin.services.llm.config.get_llm_config", lambda: gemini_cfg)
    asyncio.run(
        rt.model_reply("moderate_turn", {"remaining_seats": ["example"]}, rt.ModeratorTurnPlan)
    )
    assert calls[3] == ("minimal", 2048)




