from collections import defaultdict
from datetime import date
from functools import lru_cache
import re
import unicodedata

from deeptutor.learning import akt_cpu, math_strategy
from deeptutor.learning.bkt import BKTParameters, update
from deeptutor.multi_user.context import get_current_user_or_none
from deeptutor.services.storage import postgres_accounts
from deeptutor.services.workspace.context import current_workspace_id

SCHEMA = """
CREATE TABLE IF NOT EXISTS math_catalog(
 batch text PRIMARY KEY, digest text NOT NULL, body jsonb NOT NULL);
CREATE TABLE IF NOT EXISTS math_profiles(
 owner text PRIMARY KEY REFERENCES account_records(user_id) ON DELETE CASCADE,
 batch text NOT NULL REFERENCES math_catalog(batch) ON DELETE CASCADE,
 external_uuid text UNIQUE NOT NULL,body jsonb NOT NULL);
CREATE TABLE IF NOT EXISTS math_papers(
 owner text PRIMARY KEY REFERENCES math_profiles(owner) ON DELETE CASCADE,
 body jsonb NOT NULL);
CREATE TABLE IF NOT EXISTS math_trials(
 seq bigserial PRIMARY KEY, owner text NOT NULL REFERENCES account_records(user_id) ON DELETE CASCADE,
 batch text NOT NULL REFERENCES math_catalog(batch) ON DELETE CASCADE,
 workspace text NOT NULL, project text NOT NULL, pid int NOT NULL,
 submitted timestamptz NOT NULL DEFAULT now(), body jsonb NOT NULL, UNIQUE(owner,batch,pid));
"""

BATCH = "math-2024-pilot-v1"
RULE = "graph-akt-bkt-v2"


def norm(s):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s or ""))


def fingerprint(text):
    return norm(text).replace("$", "").replace("−", "-")


def option(r):
    text = norm(r["text"])
    # Only complete single-choice text items with a machine-checkable key.
    return (
        r["answer"] in ("A", "B", "C", "D")
        and not re.search(r"图|如表|见表|下表|<img|https?://|!\[|�", text)
        and bool(re.search(r"A[.、:].+?B[.、:].+?C[.、:].+?D[.、:].+", text))
    )


@lru_cache(maxsize=1)
def resources(digest):
    with postgres_accounts.connect_raw() as c:
        catalog = c.execute("select body from math_catalog where digest=%s", (digest,)).fetchone()[
            0
        ]
    nodes = catalog["nodes"]
    children, pre = defaultdict(set), defaultdict(set)
    for a, b, t in catalog["edges"]:
        if t == "parent_child":
            children[a].add(b)
        elif t == "prerequisite":
            pre[b].add(a)
    items = {}
    for pid, r in catalog["bank"].items():
        if not option(r) or not r["nodes"]:
            continue
        ks = [nodes[n]["k"] for n in r["nodes"]]
        if None not in ks:
            items[int(pid)] = {**r, "ks": ks, "fp": fingerprint(r["text"])}
    return nodes, children, pre, items, catalog["bank"], catalog["verified"]


def targets(names, nodes, children):
    result = {}
    aliases = {
        "有理数": "有理数及其运算",
        "二元一次方程的定义": "二元一次方程和二元一次方程组的定义",
        "二元一次方程": "二元一次方程组的概念",
    }
    for name in names:
        label = aliases.get(norm(name), norm(name))
        matches = [
            (len(norm(n["name"])), i)
            for i, n in nodes.items()
            if norm(n["name"]) == label or (len(norm(n["name"])) >= 3 and norm(n["name"]) in label)
        ]
        if not matches:
            continue
        longest = max(matches)[0]
        roots = [i for length, i in matches if length == longest]
        if len(roots) != 1:
            continue
        todo, seen = roots.copy(), set()
        while todo:
            i = todo.pop()
            if i in seen:
                continue
            seen.add(i)
            if "二元一次" in label and "三元" in nodes[i]["name"]:
                continue
            if nodes[i]["k"] is not None:
                result.setdefault(i, name)
            todo.extend(children.get(i, ()))
    return result


def history_view(profile, nodes):
    labels = {r["k"]: r["name"] for r in nodes.values() if r["k"] is not None}
    days = []
    for s in reversed(profile["snapshots"]):
        values = sorted([(x, labels[k]) for k, x in enumerate(s["vector"]) if x > 0])
        days.append(
            dict(
                date=s["date"],
                ref=s["ref"],
                points=values,
                delta=s.get("replay", {}).get("max_error"),
            )
        )
    return dict(
        days=days,
        count=len(profile["history"]),
        exams=len({r["attempt"] for r in profile["history"]}),
    )


def recommend(names, profile, logs, res, grade, seen=(), due=()):
    matched, picks, _ = select_questions(names, profile, logs, res, grade, seen, due)
    return matched, picks


def select_questions(
    names, profile, logs, res, grade, seen, due, active=None, prepare=False, requested=None
):
    nodes, children, pre, items, bank, verified = res
    focus = targets(names, nodes, children)
    historical = {}
    for snap in profile["snapshots"]:
        for k, v in enumerate(snap["vector"]):
            if v > 0:
                historical[k] = (v, snap["date"])
    used = {fingerprint(bank[str(r["pid"])]["text"]) for r in profile["history"] + logs}
    used.update(fingerprint(bank[str(i)]["text"]) for i in seen)
    personal = defaultdict(list)
    estimates = {}
    for log in logs:
        if log.get("bkt") is not None:
            estimates[log["ks"][0]] = log["bkt"]
        for k in log["ks"]:
            personal[k].append(log["score"])

    def need(i):
        k = nodes[i]["k"]
        recent = personal[k][-3:]
        # One unit of prior evidence prevents a single response from flipping the ranking.
        prior = historical.get(k, (0.5, None))[0]
        estimate = (prior + sum(recent)) / (1 + len(recent))
        if k in estimates:
            estimate = 0.7 * estimate + 0.3 * estimates[k]
        return 1 - estimate

    reasons = {i: ("项目复查" if focus[i] in due else "项目相关") for i in focus}
    for i in list(focus):
        for j in sorted(pre.get(i, ())):
            if nodes[j]["k"] is not None and need(j) > 0.5:
                reasons[j] = "优先核查前置知识 · " + nodes[i]["name"]
                focus.setdefault(j, focus[i])

    def priority(i):
        return (
            need(i)
            + (0.4 if norm(nodes[i]["name"]) == norm(focus[i]) else 0)
            + (0.25 if focus[i] in due else 0)
            + (0.35 if reasons[i].startswith("优先") else 0)
        )

    ranked = sorted(focus, key=lambda n: (-priority(n), int(n)))
    matches = []
    for i in ranked:
        k = nodes[i]["k"]
        value, measured = historical.get(k, (None, None))
        try:
            age = (
                max(0, (date.today() - date.fromisoformat(measured)).days // 30)
                if measured
                else None
            )
        except ValueError:
            age = None
        matches.append(
            dict(
                name=nodes[i]["name"],
                source=focus[i],
                reason=reasons[i],
                date=measured,
                age_months=age,
                value=value,
                recent=len(personal[k]),
                node=i,
                skill=k,
                bkt=estimates.get(k),
                levels=[],
                prerequisite=reasons[i].startswith("优先"),
                due=focus[i] in due,
            )
        )
    candidates = defaultdict(list)
    for pid, r in items.items():
        if r["grade"] != grade or r["fp"] in used:
            continue
        hits = set(r["nodes"]).intersection(focus)
        if not hits or r["difficulty"] not in math_strategy.DIFFICULTY:
            continue
        for i in hits:
            base = 100 * (0.5 + priority(i)) * len(hits) / len(r["nodes"])
            candidates[i].append((base, pid))
    for m in matches:
        m["levels"] = sorted({items[pid]["difficulty"] for _, pid in candidates[m["node"]]})
        m["available"] = len({items[pid]["fp"] for _, pid in candidates[m["node"]]})
    if prepare:
        return matches, [], None
    if active and not candidates.get(active["node"]):
        active = None
    pool = []
    # Round-robin over targets and difficulty bands; never let one large chapter
    # consume the entire inference budget. Deduplicate before spending a slot.
    queues = {}
    for m in matches:
        i = m["node"]
        if not m["levels"] or (active and i != active["node"]):
            continue
        preferred = (
            active["plan"]["difficulty"]
            if active
            else math_strategy.local_strategy(m, logs).difficulty
        )
        for level in sorted(m["levels"], key=lambda d: abs(d - preferred)):
            queues[i, level] = sorted(
                (v for v in candidates[i] if items[v[1]]["difficulty"] == level)
            )
    while queues and len(pool) < 30:
        for key in list(queues):
            i, level = key
            queue = queues[key]
            while queue:
                score, pid = queue.pop()
                r = items[pid]
                if r["fp"] in used:
                    continue
                used.add(r["fp"])
                pool.append(
                    dict(
                        pid=pid,
                        text=r["text"],
                        difficulty=level,
                        score=score,
                        reason=reasons[i],
                        name=nodes[i]["name"],
                        source=focus[i],
                        node=i,
                        tags=r["nodes"],
                        primary_skill=r["ks"][0],
                    )
                )
                break
            if not queue:
                del queues[key]
            if len(pool) == 30:
                break
    picks, info = math_strategy.rank(pool, matches, profile, logs, active, requested)
    return matches, picks, info


def prediction(history, logs, pid, r):
    # Query the first KC only. Feeding other tags of this same answer would leak its label.
    events = [(k, x["pid"], x["score"]) for x in history + logs for k in x["ks"]]
    try:
        return akt_cpu.predict(events[-199:] + [(r["ks"][0], pid, 0.0)])[-1]
    except (ImportError, OSError, ValueError, RuntimeError):
        return None


def run(
    store=None,
    path_id=None,
    grade="七年级",
    pid=None,
    answer=None,
    objective="",
    surface="diagnosis",
    round_id=None,
    *,
    prepare=False,
):
    user = get_current_user_or_none()
    if user is None or not postgres_accounts.enabled():
        raise LookupError("需要登录并启用 PostgreSQL")
    from psycopg.types.json import Jsonb

    workspace = current_workspace_id()
    if path_id is not None:
        p = store.load(path_id)
        if not p:
            raise LookupError("项目不存在")
        names = [
            k.name
            for m in p.modules
            for k in m.knowledge_points
            if not objective or k.id == objective
        ]
        if not objective:
            names.append(p.name)
        elif not names:
            raise ValueError("知识点已调整，请刷新")
        if surface != "diagnosis" and not objective:
            raise ValueError("请指定当前知识点")
        if pid is not None and p.pending_question:
            raise ValueError("请先完成或暂缓当前待答任务")
    with postgres_accounts.connect_raw() as c:
        if not c.execute("select to_regclass('math_catalog')").fetchone()[0]:
            return {"available": False}
        row = c.execute(
            "select digest from math_catalog where batch=%s for share", (BATCH,)
        ).fetchone()
        if not row:
            return {"available": False}
        if pid is not None:
            c.execute("select pg_advisory_xact_lock(hashtext(%s))", ("math:" + user.id,))
        data = c.execute(
            "select body from math_profiles where owner=%s and batch=%s", (user.id, BATCH)
        ).fetchone()
        profile = data[0] if data else dict(history=[], snapshots=[])
        res = resources(row[0])
        hist = history_view(profile, res[0])
        if data and surface == "diagnosis" and not prepare and pid is None:
            paper = c.execute("select body from math_papers where owner=%s", (user.id,)).fetchone()
            if paper:
                exams = {}
                for r in profile["history"]:
                    exam = exams.setdefault(
                        r["attempt"],
                        dict(
                            date=r["date"],
                            ref=r["attempt"],
                            items=[],
                            **paper[0]["attempts"][r["attempt"]],
                        ),
                    )
                    exam["items"].append(
                        dict(ref=r["ref"], points=r["points"], **paper[0]["answers"][r["ref"]])
                    )
                hist["papers"] = list(exams.values())[::-1]
        if not path_id:
            return dict(available=bool(data), **hist)
        logs = [
            dict(body, seq=seq, date=str(when.date()))
            for seq, when, body in c.execute(
                "select seq,submitted,body from math_trials where owner=%s and batch=%s and workspace=%s and project=%s order by seq",
                (user.id, BATCH, workspace, path_id),
            )
        ]
        seen = [
            i
            for (i,) in c.execute(
                "select pid from math_trials where owner=%s and batch=%s", (user.id, BATCH)
            )
        ]
        from deeptutor.learning.math_teaching import guidance

        guide = guidance(p, logs, objective, surface)
        context = math_strategy.scope(p, grade, objective, surface, row[0])
        active = math_strategy.current(store, p, context, logs)
        if active and not objective:
            guide = guidance(p, logs, active["objective_id"], surface)
        if pid is None and not prepare and guide.get("objective"):
            from deeptutor.learning.diagnostic_agent import advice

            point = next(
                (k for m in p.modules for k in m.knowledge_points if k.id == guide["objective"]),
                None,
            )
            guide["suggestion"] = (
                advice(store, p, point, latest_trial=logs[-1]["seq"] if logs else None)
                or guide["suggestion"]
            )
        due = {r["name"] for r in guide["review"]}
        matches, picks, selection = select_questions(
            names, profile, logs, res, grade, seen, due, active, prepare, pid
        )
        if prepare:
            return dict(
                active=bool(
                    active and any(m["node"] == active["node"] and m["levels"] for m in matches)
                ),
                progress=p,
                records=logs,
                context=context,
                options=[m for m in matches if m["levels"]],
            )
        if round_id is not None and round_id != ((selection or {}).get("request") or "local"):
            raise ValueError("选题策略已更新，请刷新后重试")
        if pid is not None:
            chosen = next((q for q in picks if q["pid"] == pid), None)
            if not chosen or answer not in ("A", "B", "C", "D"):
                raise ValueError("该题已提交或推荐已变化，请刷新")
            r = res[3][pid]
            k = r["ks"][0]
            score = int(answer == r["answer"])
            prior = next(
                (x["bkt"] for x in reversed(logs) if x["ks"][0] == k), BKTParameters().prior
            )
            from deeptutor.learning.goal_contract import assessment_version

            body = dict(
                surface=surface,
                objective=objective
                or next(
                    (
                        k.id
                        for m in p.modules
                        for k in m.knowledge_points
                        if k.name == chosen["source"]
                    ),
                    None,
                ),
                project_revision=p.version,
                goal_version=assessment_version(p),
                pid=pid,
                ks=r["ks"],
                score=score,
                answer=answer,
                key=r["answer"],
                model=akt_cpu.DIGEST,
                selection=selection,
                akt=chosen["forecast"],
                bkt=update(prior, bool(score), BKTParameters()),
                rule=RULE,
                grade=grade,
                recommendation=chosen,
                primary=next(n["name"] for n in res[0].values() if n["k"] == k),
            )
            from deeptutor.learning.math_teaching import scope_key

            body["objective_scope"] = next(
                (
                    scope_key(k)
                    for m in p.modules
                    for k in m.knowledge_points
                    if k.id == body["objective"]
                ),
                None,
            )

            future = logs + [dict(body, date=date.today().isoformat())]
            due = {r["name"] for r in guidance(p, future, objective, surface)["review"]}
            next_active = None
            if active and selection["request"] and active["remaining"] > 1:
                next_active = dict(active, remaining=active["remaining"] - 1)
            _, following, _ = select_questions(
                names, profile, future, res, grade, seen, due, next_active
            )
            from deeptutor.learning.diagnostic_summary import bank_signals

            body["signals"] = bank_signals(profile, res, k, following, chosen["source"] in due)
            if following:
                next_id = following[0]["pid"]
                body.update(
                    next_pid=next_id,
                    next_akt=following[0]["forecast"],
                )
            saved = c.execute(
                """insert into math_trials(owner,batch,workspace,project,pid,body)
                values (%s,%s,%s,%s,%s,%s) returning seq""",
                (user.id, BATCH, workspace, path_id, pid, Jsonb(body)),
            )
            return dict(**body, seq=saved.fetchone()[0], solution=r["solution"])
        from deeptutor.learning.diagnostic_agent import personal_config

        try:
            configured = p.diagnostic_agent_enabled and personal_config() is not None
        except Exception:
            configured = False
        return dict(
            personal_ready=configured,
            guidance=guide,
            selection=None if p.pending_question else selection,
            agent_enabled=p.diagnostic_agent_enabled,
            available=True,
            history=hist,
            matched=matches,
            questions=[] if p.pending_question else picks,
            pending=bool(p.pending_question),
            logs=logs[::-1],
            model=akt_cpu.DIGEST[:12],
            rule=RULE,
            exact=res[5],
        )
