"""Offline OpenAI-compatible fixture for 4.2.3. Only use against a disposable library."""

import asyncio
from collections import Counter
import json
import os
from pathlib import Path
import sys
import tempfile

from aiohttp import web

CALLS = web.AppKey("calls", list)

PROJECT = dict(
    name="跨学科开放问答 · 模拟体验",
    goal="用证据和推理解释生活中的问题",
    objectives=["惯性", "机会成本", "比喻", "英语一般过去时", "变量与赋值"],
    request_id="offline-423-demo",
    confirmed=True,
)

# Only predefined examples are scored. Other text requests clarification.
SAMPLES = {
    "惯性": (
        [
            "公交车突然刹车时，站着的人为什么会向前倾？请描述脚和上身的运动。",
            "骑车时车轮突然停住，人的上身为什么仍向前运动？请说明原因。",
            "滑板突然被石子挡住，站在板上的人会怎样运动？请解释。",
        ],
        "脚随支撑物减速，上身因惯性保持向前的运动，所以身体相对支撑物前倾。",
        ["说明接触部分先减速", "用惯性解释上身仍向前运动"],
        "分开考虑身体与支撑物接触的部分和上身。",
        ["下半身先减速，上身由于惯性继续向前运动", "脚先停下，上身因惯性继续向前"],
        "上身继续向前运动",
        "惯性使人向后运动",
    ),
    "机会成本": (
        [
            "周末只能在图书馆学习或做兼职。选择学习的机会成本是什么？说明理由。",
            "小林只能选择读书或领取报酬的兼职。读书的机会成本是什么？",
            "学生选择复习而放弃唯一一份兼职，如何理解这次选择的机会成本？",
        ],
        "时间有限且两个选项互斥，所以机会成本是放弃的最佳替代选择所带来的兼职报酬。",
        ["指出选择互斥", "明确最佳放弃选项的收益"],
        "想一想如果不去学习，原本可以得到什么。",
        ["时间有限只能二选一，所以成本是放弃的兼职收入"],
        "放弃的兼职收入",
        "已经支付的学费",
    ),
    "比喻": (
        [
            "分析「月亮像银盘」的修辞手法，说明它抓住了怎样的特征。",
            "「月亮是一只银盘」用了什么修辞手法？请举出本体与喻体的相似点。",
            "「银盘似的月亮挂在天上」怎样让读者看见月色？请分析。",
        ],
        "用比喻把月亮比作银盘，突出圆形和银白光泽，让画面更加鲜明。",
        ["指出本体与喻体", "解释形状或光泽的相似性"],
        "找出句中被比较的两个事物。",
        ["把月亮比作银盘，表现月亮又圆又亮"],
        "用了比喻",
        "这是拟人",
    ),
    "英语一般过去时": (
        [
            "把 I go home 改为昨天发生的事，并说明动词为什么要改变。",
            "写一句表示「我昨天回家」的英语句子，并解释时态。",
            "如何把 I go home 放进昨天的日记？解释动词形式。",
        ],
        "I went home yesterday. 昨天是过去的时间，go 的过去式是 went。",
        ["用 went 表示 go 的过去式", "解释时间标志与过去时"],
        "找到表示过去的时间线索。",
        ["I went home yesterday. 因为是昨天，所以用过去式went"],
        "I went home yesterday",
        "I go home yesterday",
    ),
    "变量与赋值": (
        [
            "执行 x=2、y=x、x=5 后 y 是多少？请解释赋值过程。",
            "在 Python 中先令 x=2，接着 y=x，再把 x 换成 5。y 的值会改变吗？为什么？",
            "同学认为 x=2; y=x; x=5 后 y 也变成 5。你同意吗？请说明理由。",
        ],
        "y 仍是 2。给 x 重新赋值只改变 x 的绑定，不会改变 y 的绑定。",
        ["说明 y 的最终值", "解释重新绑定的影响"],
        "把每次赋值后的两个名字分别记下来。",
        ["y 是 2，因为给 x 重新赋值不影响 y"],
        "y 是 2",
        "y 是 5",
    ),
}


def sample_server():
    app = web.Application()
    count = Counter()
    app[CALLS] = []

    async def reply(request):
        body = await request.json()
        messages = body["messages"]
        app[CALLS].append(messages)
        if len(app[CALLS]) > 30:
            app[CALLS].pop(0)
        system = messages[0]["content"]
        if "跨学科出题教师" in system:
            ctx = json.loads(messages[1]["content"])
            point = ctx["objective"]
            prompts, key, rubric, hint, *_ = SAMPLES[point]
            choices = [p for p in prompts if p not in ctx["previous"]]
            if not choices:
                result = {}
            else:
                i = count[point] % len(choices)
                count[point] += 1
                result = dict(prompt=choices[i], reference=key, criteria=rubric, hint=hint)
        elif "Assess each actual learner" in system:
            item = json.loads(messages[1]["content"])[0]
            sample = next(s for s in SAMPLES.values() if item["prompt"] in s[0])
            answer = item["answer"].rstrip("。")
            _, _, criteria, _, good, part, wrong = sample
            if answer == "模拟断线":
                return web.Response(status=503)
            if answer == "模拟格式错误":
                result = {"verdicts": []}
            else:
                decision, score, feedback = "ungraded", 0.4, "请补充理由。"
                if answer in good:
                    decision, score, feedback = "correct", 0.95, "回答同时覆盖两个评分要点。"
                elif answer == part:
                    decision, score, feedback = (
                        "partial",
                        0.91,
                        "已说出部分结论，还需要说明理由。" + criteria[-1] + "。",
                    )
                elif answer == wrong:
                    decision, score, feedback = (
                        "incorrect",
                        0.93,
                        "结论与题目条件不符。建议重新检查。" + criteria[0] + "。",
                    )
                elif answer == "模拟低置信":
                    decision, score, feedback = "correct", 0.63, "不确定"
                result = {
                    "verdicts": [
                        dict(
                            question_id=item["question_id"],
                            result=decision,
                            confidence=score,
                            feedback=feedback,
                        )
                    ]
                }
        else:
            result = "先把观察与解释分开。你观察到了什么？哪个条件能解释这个现象？"
        return web.json_response(
            {
                "choices": [
                    {
                        "message": {
                            "content": result
                            if isinstance(result, str)
                            else json.dumps(result, ensure_ascii=False)
                        }
                    }
                ]
            }
        )

    app.router.add_post("/v1/chat/completions", reply)
    return app


async def demo():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    with tempfile.TemporaryDirectory(prefix="wenjin-demo-") as folder:
        os.environ["WENJIN_HOME"] = folder
        os.environ["WENJIN_TUTOR_MODEL"] = "wenjin-demo-423"
        from wenjin.learning.companion import CreateProject
        from wenjin.learning.storage import LearningStore
        from wenjin.learning.workspace_server import launch

        store = LearningStore(Path(folder) / "learning")
        pid = CreateProject(**PROJECT).run(store)["project_id"]
        runner = web.AppRunner(sample_server(), access_log=None)
        await runner.setup()
        try:
            await web.TCPSite(runner, "127.0.0.1", 0).start()
            os.environ["WENJIN_TUTOR_PORT"] = str(runner.addresses[0][1])
            if "--test" in sys.argv:
                from wenjin.learning.workspace_server import OpenLearningSession, Workspace

                ws = Workspace(store)
                try:
                    link = await ws.issue(OpenLearningSession(project_id=pid, confirmed=True))
                    print(link["workspace_url"], flush=True)
                    await asyncio.to_thread(sys.stdin.readline)
                finally:
                    await ws.close()
            else:
                await launch(store, pid, "--browser" in sys.argv, True)
        finally:
            await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(demo())
