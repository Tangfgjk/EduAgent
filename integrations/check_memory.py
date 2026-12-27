"""Run the real Qwen tutor against a throw-away library, including workspace restart."""

import asyncio
from contextlib import asynccontextmanager
import os
from pathlib import Path
import re
import sys
import tempfile

import httpx

ROOT = Path(__file__).resolve().parents[1]


@asynccontextmanager
async def session(home, pid):
    from wenjin.learning.storage import LearningStore
    from wenjin.learning.workspace_server import OpenLearningSession, Workspace

    ws = Workspace(LearningStore(home / "learning"))
    try:
        url = (await ws.issue(OpenLearningSession(project_id=pid, confirmed=True)))["workspace_url"]
        origin, ticket = url.split("/#")
        async with httpx.AsyncClient(
            base_url=origin, trust_env=False, timeout=40, headers={"Origin": origin}
        ) as c:
            key = (
                (await c.post("/session", headers={"Authorization": "Bearer " + ticket}))
                .raise_for_status()
                .json()["session"]
            )
            c.headers["Authorization"] = "Bearer " + key

            async def post(path, **body):
                r = await c.post("/" + path, json=body)
                return r.raise_for_status().json()

            yield post
    finally:
        await ws.close()


def solve(prompt):
    numbers = sorted(map(int, re.findall(r"\d+", prompt.split("依次为")[1])))
    assert len(numbers) == 4
    total = sum(numbers)
    return f"合计{total}，平均数是{total}除以4即{total / 4:g}。排序为{numbers}，中位数取中间两项的平均值，得到{sum(numbers[1:3]) / 2:g}。"


async def verify(home):
    from wenjin.learning.companion import CreateProject
    from wenjin.learning.storage import LearningStore

    store = LearningStore(home / "learning")
    pid = CreateProject(
        name="跨会话验收",
        goal="独立分析数据",
        objectives=["惯性", "平均数与中位数", "一次方程"],
        confirmed=True,
        request_id="memory-426",
    ).run(store)["project_id"]
    async with session(home, pid) as post:
        overview = await post("overview")
        key = overview["objectives"][1]["objective_id"]
        base = dict(objective_id=key, confirmed=True)
        prefs = "先帮我找出排序中的问题，每次只问一个问题。"
        profile = await post(
            "profile",
            revision=overview["revision"],
            prior_knowledge="会加减乘除",
            preferences=prefs,
            time_budget="每天15分钟",
            confirmed=True,
        )
        first = await post("tutor", objective_id=key, action="open")
        print("练习", first["reply"], flush=True)
        response = await post(
            "tutor", objective_id=key, action="say", text="我认为中位数和平均数都是把总和除以5。"
        )
        print("反馈", response, flush=True)
        saved = await post("bookmark", **base, action="save", revision=profile["revision"])
        assert not store.load(pid).quiz_attempts
    async with session(home, pid) as post:
        overview = await post("overview")
        assert (
            overview["profile"]["preferences"] == prefs and overview["next"]["action"] == "resume"
        )
        resumed = await post("bookmark", **base, action="resume", revision=saved["revision"])
        assert (
            resumed["history"][0]["content"] in first["reply"]
            and resumed["history"][-1]["content"] == response["reply"]
        )
        print("恢复", resumed["stage"], flush=True)
        print(
            "追问",
            await post(
                "tutor", objective_id=key, action="ask", text="我上次混淆了什么？请只给一步提示。"
            ),
            flush=True,
        )
        check = await post("check/open", **base, revision=saved["revision"])
        wrong = await post(
            "check/essay",
            revision=check["revision"],
            question_id=check["check"]["question_id"],
            answer="平均数和中位数都是0，因为这些数据加起来是零。",
            confirmed=True,
        )
        print("首次正式核查", wrong["result"], flush=True)
        assert wrong["result"] == "incorrect" and wrong["final"]
    async with session(home, pid) as post:
        overview = await post("overview")
        print("推荐", overview["next"], flush=True)
        assert overview["next"]["action"] == "mistake" and overview["next_objective_id"] == key
        cards = (await post("mistakes"))["cards"]
        assert len(cards) == 1 and cards[0]["prompt"] == check["check"]["prompt"]
        drill = await post("tutor", objective_id=key, action="open")
        print("巩固", drill["reply"], flush=True)
        assert cards[0]["prompt"] not in drill["reply"]
        assert resumed["history"][0]["content"] not in drill["reply"]
        assert len((await post("mistakes"))["cards"]) == 1
        retry = await post("check/open", revision=overview["revision"], **base)
        q = retry["check"]
        assert q["prompt"] != cards[0]["prompt"]
        result = await post(
            "check/essay",
            question_id=q["question_id"],
            answer=solve(q["prompt"]),
            confirmed=True,
            revision=retry["revision"],
        )
        print("独立新题", q["prompt"], result, flush=True)
        assert result["result"] == "correct" and result["independent"] and result["due_at"]
    async with session(home, pid) as post:
        current = await post("overview")
        row = current["objectives"][1]
        print("重开后", row, current["next"], flush=True)
        assert not (await post("mistakes"))["cards"]
        assert row["independent_n"] == 2 and row["status"] == "waiting"
        assert current["next_objective_id"] != key
        assert len(store.load(pid).quiz_attempts) == 2
        print("PASS: four workspace sessions, profile, practice, review and new path")


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    from integrations.local_qwen import local_server

    with tempfile.TemporaryDirectory(prefix="wenjin-memory-") as folder, local_server():
        os.environ["WENJIN_HOME"] = folder
        asyncio.run(verify(Path(folder)))
