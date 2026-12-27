"""Real loopback model benchmark. Use only synthetic projects and fixed answers."""

import argparse
import asyncio
from contextlib import nullcontext
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import uuid

import httpx

ROOT = Path(__file__).resolve().parents[1]
LABELS = ("correct", "partial", "incorrect", "ungraded")


async def evaluate(args, home):
    from wenjin.learning import semantic_assessment as semantic
    from wenjin.learning import workspace_learning as lessons
    from wenjin.learning import workspace_open as tasks
    from wenjin.learning.companion import CreateProject
    from wenjin.learning.models import PendingQuestion
    from wenjin.learning.storage import LearningStore

    if not tasks.configured():
        raise SystemExit("Set WENJIN_TUTOR_PORT to the loopback model port.")
    port = int(os.environ["WENJIN_TUTOR_PORT"])
    headers = {}
    if key := os.getenv("WENJIN_TUTOR_SESSION_KEY"):
        headers["Authorization"] = "Bearer " + key
    with httpx.Client(trust_env=False, headers=headers) as client:
        models = client.get(f"http://127.0.0.1:{port}/v1/models").raise_for_status().json()
    if os.environ["WENJIN_TUTOR_MODEL"] not in {m["id"] for m in models["data"]}:
        raise SystemExit("Unexpected model")
    suites = ["transfer", "eval"] if args.suite == "both" else [args.suite]
    cases = [
        (suite, *row)
        for suite in suites
        for row in json.loads(
            Path(__file__).with_name(f"local_{suite}_cases.json").read_text("utf-8")
        )
    ]
    store = LearningStore(home / "learning")
    out = ROOT / "artifacts" / "local-eval"
    out.mkdir(parents=True, exist_ok=True)
    scores = []
    teaching = []
    with (out / (args.tag + ".jsonl")).open("x", encoding="utf-8") as log:

        def save(row, start):
            row["seconds"] = round(time.perf_counter() - start, 3)
            log.write(json.dumps(row, ensure_ascii=False) + "\n")
            log.flush()

        for suite, split, subject, point, prompt, reference, criteria, answers in cases:
            if args.split not in ("all", split) or (args.subject and args.subject != subject):
                continue
            meta = dict(
                suite=suite,
                split=split,
                subject=subject,
                model=os.environ["WENJIN_TUTOR_MODEL"],
                profile="baseline" if args.baseline else "qwen-local",
            )
            if args.mode != "teach":
                q = PendingQuestion(
                    question_id="wcheck_" + uuid.uuid5(uuid.NAMESPACE_DNS, subject).hex,
                    knowledge_point_id="topic_eval_m0_kp0",
                    module_id="m0",
                    question_type="open",
                    prompt=prompt,
                    expected_answer=reference,
                    explanation="评分要点\n· " + "\n· ".join(criteria),
                    evidence_kind="application" if subject in ("数学", "地理") else "explanation",
                )
                for label, answer in zip(LABELS, answers, strict=True):
                    start = time.perf_counter()
                    row = dict(**meta, kind="grade", label=label, result="error")
                    item = dict(**semantic.question_contract(q), answer=answer, source_evidence={})
                    try:
                        verdict = (await semantic.judge_answers(tasks.LOCAL, [item]))[q.question_id]
                        row.update(verdict.receipt(), raw_result=verdict.result)
                    except semantic.AssessmentUnavailable as exc:
                        row.update(error=str(exc))
                    save(row, start)
                    scores.append(row["result"] == label)
            if args.mode != "grade":
                pid = CreateProject(
                    name=subject + "基础",
                    goal="独立理解并应用" + point,
                    objectives=[point],
                    confirmed=True,
                    request_id="eval-" + uuid.uuid4().hex,
                ).run(store)["project_id"]
                progress = store.load(pid)
                kp = progress.modules[0].knowledge_points[0]
                start = time.perf_counter()
                row = dict(**meta, kind="teach")
                try:
                    question, hint, _ = await tasks.generate(store, progress, kp, False, [])
                    row.update(
                        prompt=question.prompt,
                        reference=question.expected_answer,
                        criteria=question.explanation,
                        hint=hint,
                    )
                    row["tutor"] = await lessons.local_model(
                        point,
                        1,
                        [{"role": "assistant", "content": question.prompt}],
                        "我不知道从哪开始，请只给一步提示，不要说答案。",
                    )
                except semantic.AssessmentUnavailable as exc:
                    row.update(error=str(exc))
                teaching.append("tutor" in row)
                save(row, start)
            print(split, subject, "done", flush=True)
    if scores:
        print("Matching classifications:", sum(scores), "/", len(scores))
    if teaching:
        print("Generated question and tutor reply:", sum(teaching), "/", len(teaching))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("tag")
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--subject", help="Run one subject, e.g. 数学")
    parser.add_argument("--managed", action="store_true", help="Start the offline Qwen server")
    parser.add_argument("--suite", default="eval", choices=["eval", "transfer", "both"])
    parser.add_argument("--split", default="all", choices=["dev", "holdout", "all"])
    parser.add_argument("--mode", default="all", choices=["grade", "teach", "all"])
    args = parser.parse_args()
    if not args.tag.isidentifier():
        parser.error("tag must be an identifier")
    sys.path.insert(0, str(ROOT))
    from integrations.local_qwen import local_server

    with tempfile.TemporaryDirectory() as tmp, local_server() if args.managed else nullcontext():
        os.environ["WENJIN_TUTOR_PROFILE"] = "" if args.baseline else "qwen-local"
        os.environ["WENJIN_HOME"] = tmp
        asyncio.run(evaluate(args, Path(tmp)))


if __name__ == "__main__":
    main()
