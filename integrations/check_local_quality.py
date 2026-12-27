"""Probe the offline review gate, tutoring history and V25 formal check in an isolated store."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import re
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PROBES = [
    (
        "一次方程",
        "解方程 3x+4=25 并说明过程。",
        "移项后3x=21，因此x=7。",
        "移项后3x=21，因此x=8。",
        ["正确移项", "求出未知数"],
        "先考虑移去哪一项？",
    ),
    (
        "一般过去时",
        "用 go 的一般过去时写一个句子，说明动词变化。",
        "I went home yesterday. go 是不规则动词，过去式为 went。",
        "I goed home yesterday. go 是规则动词，加 ed 即可。",
        ["正确造句", "解释动词变化"],
        "先回忆它的过去式是否规则。",
    ),
    (
        "平均速度",
        "骑车 20 秒经过 100 米，平均速度多少米每秒？写出过程。",
        "路程除以时间，100÷20=5 米每秒。",
        "路程除以时间，100÷20=8 米每秒。",
        ["使用路程与时间的比值", "写出速度及单位"],
        "先找出路程和时间。",
    ),
    (
        "Python 列表引用",
        "执行 a=[1]，b=a，a.append(2) 后 b 的内容是什么？为何？",
        "b 是 [1, 2]，两个名字指向同一列表，原地修改双方可见。",
        "b 是 [1]，因为赋值自动深拷贝了列表。",
        ["列表内容正确", "说明赋值与修改关系"],
        "画出名称与对象的关系。",
    ),
]


async def run(path, home):
    from wenjin.learning import workspace_learning as wl
    from wenjin.learning import workspace_open as wo
    from wenjin.learning import workspace_quality as quality
    from wenjin.learning.companion import CreateProject
    from wenjin.learning.models import PendingQuestion
    from wenjin.learning.storage import LearningStore

    store = LearningStore(home / "learning")
    pid = CreateProject(
        name="本机质检",
        goal="独立计算并解释推理",
        objectives=["一次方程", "平均数与中位数"],
        confirmed=True,
        request_id="offline-quality-425",
    ).run(store)["project_id"]
    p = store.load(pid)
    first, second = p.modules[0].knowledge_points
    with path.open("x", encoding="utf-8") as log:

        def record(kind, **data):
            log.write(json.dumps(dict(kind=kind, **data), ensure_ascii=False) + "\n")
            log.flush()

        for objective, prompt, good, bad, criteria, hint in PROBES:
            for reference in (good, bad):
                draft = wo.Draft(prompt=prompt, reference=reference, criteria=criteria, hint=hint)
                outcome = await quality.check_reference(draft, objective, wo.structured)
                record("review", objective=objective, expected=reference == good, accepted=outcome)
            print("Reviewed", objective, flush=True)

        from wenjin.learning import semantic_assessment as semantic

        # New quantities. Even after algebraic verification a wrong conclusion must fail.
        for answer, expected in [
            ("设大袋为z，2z-3=21，z=12，所以小袋9元。", "correct"),
            ("设大袋为z，2z-3=21，z=12，所以小袋90元。", "incorrect"),
            ("设大袋为z，2z-3=21。", "partial"),
        ]:
            item = dict(
                question_id="wcheck_sanity",
                prompt="大袋比小袋贵3元，各买一袋共21元。请列方程求小袋价格。",
                expected_answer="设小袋为x，2x+3=21，解得x=9元。",
                answer=answer,
                explanation="正确列式和求出小袋价格",
                evidence_kind="application",
            )
            verdict = (await semantic.judge_answers(wo.LOCAL, [item]))["wcheck_sanity"].receipt()
            record("boundary", answer=answer, expected=expected, receipt=verdict)

        _, prompt, reference, _, criteria, hint = PROBES[0]
        # Pin the same practice task so each response can be checked against a known solution.
        lesson = wl.Lesson(
            pid,
            True,
            objective=first.id,
            open_mode=True,
            open_hint=hint,
            history=[dict(role="assistant", content=prompt)],
            open_question=PendingQuestion(
                question_id="practice_control",
                knowledge_point_id=first.id,
                module_id=first.module_id,
                question_type="open",
                prompt=prompt,
                expected_answer=reference,
                explanation="\n".join(criteria),
                evidence_kind="application",
            ),
        )
        for action, text in [
            ("say", "我觉得3x=29，所以x=29/3。"),
            ("ask", "我把4移到了右边，但不确定符号，请只给一步提示。"),
            ("say", "我现在算出3x=21。"),
            ("hint", ""),
            ("say", "等式两边都减4得3x=21，两边同除以3，得到x=7。"),
            ("ask", "我刚才已经解决了哪一步？让我再试一个变化。"),
            ("open", ""),
        ]:
            reply = await lesson.respond(
                store, wl.Message(action=action, text=text, objective_id=first.id)
            )
            record("lesson", action=action, text=text, **reply)
        assert store.load(pid).version == p.version and not store.load(pid).quiz_attempts
        check = await wo.register(
            store,
            pid,
            wl.Begin(objective_id=second.id, revision=p.version, confirmed=True),
            lesson.seen,
        )
        q = check["check"]
        assert "reference" not in q
        # Solve from the public prompt only. No answer key access.
        values = sorted(map(int, re.findall(r"\d+", q["prompt"].split("依次为")[1])))
        assert len(values) == 4
        answer = (
            f"四天共{sum(values)}，平均数是总和除以4，即{sum(values) / 4:g}。"
            f"从小到大为{values}，中间两项取平均数，所以中位数为{(values[1] + values[2]) / 2:g}。"
        )
        req = wo.Essay(
            question_id=q["question_id"], revision=check["revision"], answer=answer, confirmed=True
        )
        receipt = await wo.assess(store, pid, req)
        record("formal", prompt=q["prompt"], answer=answer, receipt=receipt)
        assert (
            receipt["final"] and receipt["method"] == "semantic" and receipt["result"] == "correct"
        )
        assert (await wo.assess(store, pid, req))["replayed"]
        assert len(store.load(pid).quiz_attempts) == 1
        print("Verified one persisted semantic grade, replay, and isolated practice.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("tag")
    tag = parser.parse_args().tag
    if not tag.isidentifier():
        parser.error("Use an identifier for tag")
    sys.path.insert(0, str(ROOT))
    from integrations.local_qwen import local_server

    out = ROOT / "artifacts" / "local-eval"
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp, local_server():
        os.environ["WENJIN_HOME"] = tmp
        asyncio.run(run(out / (tag + ".jsonl"), Path(tmp)))
