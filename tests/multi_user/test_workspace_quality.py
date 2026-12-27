"""4.2.5 local model boundaries. No weights required for this suite."""

import asyncio
from fractions import Fraction

import pytest

from wenjin.learning import semantic_assessment as semantic
from wenjin.learning import workspace_learning as wl
from wenjin.learning import workspace_open as wo
from wenjin.learning import workspace_quality as quality
from wenjin.learning.companion import CreateProject
from wenjin.learning.storage import LearningStore


@pytest.mark.parametrize(
    "invalid",
    [
        "x*x=4",
        "2/x=1",
        "x**2=16",
        "x=20",
        "x/0+4=0",
        "x+y=2",
        "eval('1')+x=9",
        "x=__import__('os')",
        "10000000000*x=3",
        "1+1=2",
        "x" * 200 + "=1",
    ],
)
def test_unsupported_equations_produce_no_proof(invalid):
    assert quality.equation(invalid) is None


def test_exact_coefficients_and_scoped_units():
    assert quality.equation("3(x+2)-x=20") == ("x", 2, -14)
    assert quality.equation("y/3+1=7") == ("y", Fraction(1, 3), -6)
    item = dict(
        prompt="大袋比小袋贵3元。请列方程。",
        expected_answer="设小袋为x，2x+3=21。",
        answer="设大袋为z，2z-3=21，z=12。",
    )
    facts, proof, _ = quality.evidence(item)
    assert "z=12" in proof
    converted = quality.evidence(item | {"prompt": "大袋比小袋贵3元。列方程求小袋单价。"})[2]
    assert "2z-3=21" in converted and "小袋为9元" in converted
    assert "不等价" in quality.evidence(item | {"answer": "设大袋为z，2z-4=21。"})[0]
    for answer in ("设大袋为z+1，2z-3=21。", "设其他为z，2z-3=21。", "设大袋为z，z=12。"):
        assert not quality.evidence(item | {"answer": answer})[1]
    geo = dict(
        prompt="按经度换算地方时", expected_answer="每15度1小时", answer="每度4分钟，120分钟"
    )
    assert "2小时" in quality.evidence(geo)[1]
    assert quality.align_reference(geo) == "每度4分钟"
    assert not quality.evidence(geo | {"answer": "不是每度4分钟"})[1]
    assert not quality.evidence(geo | {"prompt": "旋转角度"})[1]


def test_missed_practice_step_does_not_give_away_new_numbers():
    question = "解 3x+4=25"
    feedback = wl.practice_feedback(question, "3x=29", "移项后应得 3x=21。")
    assert "21" not in feedback and "移项" in feedback
    assert wl.practice_feedback(question, "3x=21", "请解释如何得到21。") == "请解释如何得到21。"


def test_equivalent_expression_does_not_override_contradiction_or_low_confidence(monkeypatch):
    monkeypatch.setenv("WENJIN_TUTOR_PROFILE", "qwen-local")
    item = dict(
        question_id="wcheck_one",
        prompt="大袋比小袋贵3元。请列方程求小袋价格。",
        expected_answer="设小袋为x，2x+3=21。",
        answer="设大袋为z，2z-3=21，小袋90元。",
        explanation="列式并求价",
        evidence_kind="application",
    )

    async def fake(instruction, payload):
        assert "2z-3=21" in payload[0]["参考解法之一"]
        assert "90元" in payload[0]["学生实际作答（仅以下内容）"]
        return dict(
            verdicts=[
                dict(question_id="Q1", result=label, confidence=score, feedback="核对最终价格")
            ]
        )

    monkeypatch.setattr(wo, "structured", fake)
    for label, score, expected in (("incorrect", 0.99, "incorrect"), ("correct", 0.5, "ungraded")):
        verdict = asyncio.run(semantic.judge_answers(wo.LOCAL, [item]))
        assert verdict["wcheck_one"].receipt()["result"] == expected


@pytest.fixture
def library(tmp_path, monkeypatch):
    monkeypatch.setenv("WENJIN_HOME", str(tmp_path))
    monkeypatch.setenv("WENJIN_TUTOR_PROFILE", "qwen-local")
    monkeypatch.setenv("WENJIN_TUTOR_PORT", "18243")
    store = LearningStore(tmp_path / "learning")
    project = CreateProject(
        name="数学练习",
        goal="用方程解决问题",
        objectives=["一次方程", "惯性"],
        confirmed=True,
        request_id="check-quality",
    ).run(store)["project_id"]
    progress = store.load(project)
    return store, project, progress


@pytest.mark.parametrize("last", ["accept", "uncertain", "reject", "invalid"])
def test_blind_review_and_retry_before_persistence(library, monkeypatch, last):
    store, pid, p = library
    kp = p.modules[0].knowledge_points[0]
    calls = []

    async def fake(instruction, payload, **kwargs):
        calls.append(instruction)
        if "跨学科出题教师" in instruction:
            assert "practice_plan" not in payload
            return dict(
                prompt="列方程求一个数，加五等于八，写出过程。",
                reference="x+5=8，解为3。" if len(calls) > 1 else "x+5=8，解为4。",
                criteria=["列式正确", "求解正确"],
                hint="如何表示未知量？",
            )
        if "独立解题" in instruction:
            assert set(payload) == {"objective", "question"}
            return {"solution": "从八中减去五，解为三。"}
        return {"decision": last if len(calls) > 3 else "reject", "reason": "已独立复算"}

    monkeypatch.setattr(wo, "structured", fake)

    def register():
        return asyncio.run(
            wo.register(
                store, pid, wl.Begin(objective_id=kp.id, revision=p.version, confirmed=True), []
            )
        )

    if last == "accept":
        result = register()
        assert "reference" not in result["check"]
        assert "解为3" in store.load(pid).pending_question.expected_answer
    else:
        with pytest.raises(semantic.AssessmentUnavailable):
            register()
        assert store.load(pid).version == p.version
        assert not store.load(pid).pending_question
    assert len(calls) == 6


def test_state_is_per_session_and_per_point(library, monkeypatch):
    store, pid, p = library
    first, second = p.modules[0].knowledge_points
    lesson = wl.Lesson(pid, True)
    plans = []

    async def generate(store, progress, kp, formal, seen, *, coaching=None):
        plans.append(coaching)
        return (
            wo.PendingQuestion(
                question_id="practice_q",
                knowledge_point_id=kp.id,
                module_id=kp.module_id,
                question_type="open",
                prompt=kp.name + "练习题",
                expected_answer="示例解释",
                explanation="重要依据",
                evidence_kind="application",
            ),
            "第一次提示",
            "学习目标",
        )

    async def practice(q, answer):
        return dict(result=answer, feedback="已检查", final=answer != "ungraded")

    async def tutor(point, level, history, message, *, plan):
        assert history[-1]["content"] == "第一次提示"
        assert plan["hints"] == 1
        return "接着上次想一想"

    monkeypatch.setattr(wo, "generate", generate)
    monkeypatch.setattr(wo, "practice_receipt", practice)
    monkeypatch.setattr(wl, "local_model", tutor)

    def send(action, text="", kp=first):
        return asyncio.run(
            lesson.respond(store, wl.Message(action=action, text=text, objective_id=kp.id))
        )

    send("open")
    assert send("hint")["reply"] == "第一次提示"
    assert send("hint")["reply"] == "接着上次想一想"
    assert send("say", "incorrect")["stage"] == "检查关键条件"
    assert send("say", "ungraded")["stage"] == "补充思路"
    assert send("say", "partial")["stage"] == "分步练习"
    assert lesson.practice[first.id].plan(1)["level"] == 3
    assert send("say", "correct")["stage"] == "撤去提示再试"
    send("open", kp=second)
    assert len(lesson.history) == 1
    send("open")
    assert plans[1] is None and plans[2]["stage"] == "撤去提示再试"
    assert send("say", "correct")["stage"] == "独立迁移"
    assert not wl.Lesson(pid, True).practice
    assert store.load(pid).version == p.version
