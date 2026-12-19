"""Read-only extraction + transactional import for the authorized 2024 math pilot."""

import argparse
from collections import defaultdict
import csv
import hashlib
import io
import json
from pathlib import Path
import re
import secrets

from diagnosis_archive import Archive
from psycopg.types.json import Jsonb

from deeptutor.learning.akt_cpu import DIGEST, checkpoint, replay
from deeptutor.multi_user import identity
from deeptutor.services.storage import postgres_accounts as accounts

BATCH = "math-2024-pilot-v1"


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


# Functional coverage bands on the official exam totals, not per-row points:
# one shared score can be repeated across multiple imported question stems.
BANDS = (0, 0.30, 0.50, 0.65, 0.80, 1.0)


def sample_stats(history, snaps, attempts, questions, answered):
    dates = {r["date"] for r in history}
    if not snaps or dates != {s["date"] for s in snaps} or len(dates) < 2:
        return None
    if any(not any(s["vector"]) for s in snaps):
        return None
    groups = defaultdict(dict)
    choices = defaultdict(set)
    for r in history:
        att, ref = r["attempt"], r["ref"]
        number, maximum = questions[ref]
        pair = r["points"], maximum
        if not 0 <= pair[0] <= maximum or groups[att].setdefault(number, pair) != pair:
            return None
        if ref in answered:
            choices[att].add(number)
    total = maximum = 0
    for att, blocks in groups.items():
        status, score, full = attempts[att]
        if status != "submitted" or score <= 0 or full <= 0 or len(choices[att]) < 10:
            return None
        if abs(sum(x for x, _ in blocks.values()) - score) > 0.001:
            return None
        if abs(sum(m for _, m in blocks.values()) - full) > 0.001:
            return None
        total += score
        maximum += full
    return total / maximum, len(groups)


def select_sample(histories, snapshots, attempts, questions, answered, preferred):
    groups = defaultdict(list)
    for student, history in histories.items():
        stats = sample_stats(history, snapshots.get(student), attempts, questions, answered)
        if stats is None:
            continue
        rate, count = stats
        band = next(i for i, upper in enumerate(BANDS[1:]) if rate < upper or upper == 1)
        groups[band, count >= 5].append(
            (
                student not in preferred,
                abs(count - (7 if count >= 5 else 2)),
                abs(rate - (BANDS[band] + BANDS[band + 1]) / 2),
                -sum(v > 0 for v in snapshots[student][-1]["vector"]),
                int(student),
                student,
            )
        )
    result = []
    for band in range(len(BANDS) - 1):
        for longer in (False, True):
            matches = groups[band, longer]
            require(matches, "有效样本不足，未放宽作答或分组要求")
            result.append(min(matches)[-1])
    print(
        "eligible", sum(map(len, groups.values())), "retained", len(preferred.intersection(result))
    )
    return result


def existing_uuids():
    with accounts.connect_raw() as db:
        db.execute("SET TRANSACTION READ ONLY")
        if not db.execute("select to_regclass('math_profiles')").fetchone()[0]:
            return set()
        return {
            r[0]
            for r in db.execute("select external_uuid from math_profiles where batch=%s", (BATCH,))
        }


def extract(path, root):
    archive = Archive(path)

    def rows(t, fields):
        for raw in archive.rows(t, *fields.split()):
            yield tuple(
                None
                if v == rb"\N"
                else re.sub(
                    r"\\([\\nrt])",
                    lambda m: dict(n="\n", r="\r", t="\t").get(m[1], "\\"),
                    v.decode(),
                )
                for v in raw
            )

    profiles = {
        s: (code, uid)
        for s, code, uid in rows("accounts_studentprofile", "id student_code student_uuid")
    }
    kc, pid = [
        json.loads((root / f"data/mappings/{k}_id_map.json").read_bytes())
        for k in ("knowledge", "exercise")
    ]
    require(
        sorted(kc.values()) == list(range(434)) and sorted(pid.values()) == list(range(6737)),
        "映射不完整",
    )
    nodes = {
        i: dict(name=name, k=int(k) if k is not None else None)
        for i, name, k in rows("education_knowledgepoint", "id name vector_index")
    }
    require({n["name"]: n["k"] for n in nodes.values() if n["k"] is not None} == kc, "知识映射冲突")
    edges = list(rows("education_knowledgeedge", "source_id target_id edge_type"))
    links = defaultdict(list)
    for i, k in rows("recommendations_resourceknowledgepoint", "resource_id knowledge_point_id"):
        require(k in nodes, "题目知识点缺失")
        links[i].append(k)
    bank = {}
    for i, e, text, answer, solution, diff, grade in rows(
        "recommendations_resource", "id external_id content answer solution difficulty grade_name"
    ):
        bank[str(pid[e])] = dict(
            external=e,
            text=text,
            answer=answer,
            solution=solution,
            difficulty=int(diff),
            grade="七年级" if grade == "7" else grade,
            nodes=links[i],
        )
    require(
        (len(nodes), len(edges), len(bank), sum(map(len, links.values())))
        == (1556, 3609, 6737, 12526),
        "题库或图谱数量错误",
    )
    exams = {e: (date, src) for e, date, src in rows("exams_exam", "id exam_date source_file")}
    questions = {
        q: (pid[e], n, float(m))
        for q, e, n, m in rows("exams_examquestion", "id external_id question_no max_score")
    }
    full = {e: float(m) for e, m in rows("exams_exam", "id total_score")}
    attempts_meta = {
        i: (status, float(total), full[e])
        for i, status, total, e in rows("exams_studentexamattempt", "id status total_score exam_id")
    }
    answered = set()
    blocks = {}
    histories, snapshots = defaultdict(list), defaultdict(list)
    for s, e, q, att, ref, rate, score, answer in rows(
        "exams_studentexamresponse",
        "student_id exam_id question_id attempt_id id score_rate score student_answer",
    ):
        if (answer or "").strip().upper() in {"A", "B", "C", "D"}:
            answered.add(ref)
        blocks[ref] = questions[q][1:]
        histories[s].append(
            dict(
                exam=e,
                date=exams[e][0],
                attempt=att,
                ref=ref,
                pid=questions[q][0],
                score=float(rate),
                points=float(score),
            )
        )
    for s, src, d, vec, ref, exam, ver in rows(
        "diagnosis_diagnosisresult",
        "student_id source exam_date probability_vector id exam_id model_version",
    ):
        if src == "legacy_student_states":
            v = json.loads(vec)
            require(len(v) == 434 and all(0 <= x <= 1 for x in v), "诊断向量异常")
            snapshots[s].append(dict(date=d, vector=v, ref=ref, exam=exam, version=ver))

    for snaps in snapshots.values():
        snaps.sort(key=lambda r: r["date"])
    previous = existing_uuids()
    preferred = {s for s, (_, uid) in profiles.items() if uid in previous}
    selected = select_sample(histories, snapshots, attempts_meta, blocks, answered, preferred)
    lookup = {profiles[i][0]: i for i in selected}
    # Preserve the original input order, including multi-concept items.
    positions = {}
    for exam, (_, source) in exams.items():
        file = (root.parent.parent / source).resolve()
        require(file.is_relative_to(root.resolve()), "考试路径越界")
        try:
            data = file.read_text("utf-8-sig")
        except UnicodeDecodeError:
            data = file.read_text("gbk")
        for pos, r in enumerate(csv.DictReader(io.StringIO(data))):
            s = lookup.get(r["学生编号"].strip())
            if s:
                keys = [
                    kc[x.strip()]
                    for x in re.split(r"[，,；;| \t\n]+", r["知识点标签"])
                    if x.strip() in kc
                ]
                positions[s, exam, pid[r["题目ID"].strip()]] = pos, keys, float(r["题目得分"])
    people = []
    for s in selected:
        for r in histories[s]:
            r["pos"], r["ks"], points = positions[s, r["exam"], r["pid"]]
            require(points == r["points"], "试卷与备份得分不一致")
        histories[s].sort(key=lambda r: (r["date"], r["exam"], r["pos"]))
        code, uid = profiles[s]
        people.append((code, uid, dict(history=histories[s], snapshots=snapshots[s])))
    # Keep original exam details separate from AKT features.
    refs = {r["ref"] for _, _, p in people for r in p["history"]}
    attempts = {r["attempt"] for _, _, p in people for r in p["history"]}
    scores = {
        i: dict(points=float(total), rate=float(rate))
        for i, total, rate in rows("exams_studentexamattempt", "id total_score score_rate")
        if i in attempts
    }
    details = {
        i: dict(number=n, text=t, maximum=float(m))
        for i, n, t, m in rows("exams_examquestion", "id question_no content max_score")
    }
    answers = {
        i: dict(**details[q], answer=ans)
        for i, q, ans in rows("exams_studentexamresponse", "id question_id student_answer")
        if i in refs
    }
    papers = {
        uid: dict(
            answers={r["ref"]: answers[r["ref"]] for r in p["history"]},
            attempts={r["attempt"]: scores[r["attempt"]] for r in p["history"]},
        )
        for _, uid, p in people
    }
    archive.file.close()
    return papers, dict(nodes=nodes, edges=edges, bank=bank, model=DIGEST), people


def validate(root, people):
    data = (root / "dignosis_model/model_cpu.pt").read_bytes()
    require(hashlib.sha256(data).hexdigest() == DIGEST, "模型哈希不符")
    checkpoint().parent.mkdir(parents=True, exist_ok=True)
    if not checkpoint().exists():
        checkpoint().write_bytes(data)
    errors = []
    for _, _, person in people:
        for snap in person["snapshots"]:
            runs = []
            for exam in {r["exam"] for r in person["history"] if r["date"] == snap["date"]}:
                v = replay([r for r in person["history"] if r["exam"] == exam])
                runs.append((max(abs(v.get(k, 0) - x) for k, x in enumerate(snap["vector"])), exam))
            if runs:
                delta, exam = min(runs)
                snap["replay"] = dict(max_error=delta, exam=exam)
                errors.append(delta)
    print(
        "replay",
        len(errors),
        "within 0.0001",
        sum(x <= 0.00010001 for x in errors),
        "max error",
        max(errors),
    )
    require(
        len(errors) == sum(len(p["snapshots"]) for _, _, p in people) and max(errors) <= 0.003,
        "回放超出试点容差",
    )
    return (
        len(errors) == sum(len(p["snapshots"]) for _, _, p in people) and max(errors) <= 0.00010001
    )


def supplement(db, papers):
    for uid, paper in papers.items():
        owner = db.execute(
            "select owner from math_profiles where batch=%s and external_uuid=%s", (BATCH, uid)
        ).fetchone()[0]
        db.execute(
            "insert into math_papers values(%s,%s) on conflict(owner) do nothing",
            (owner, Jsonb(paper)),
        )
        require(
            db.execute("select body from math_papers where owner=%s", (owner,)).fetchone()[0]
            == paper,
            "历史作答明细不一致",
        )


def replacement_plan(existing, people, papers):
    """Refuse unrelated drift, ownership changes, or removal of a scored history."""
    incoming = {uid: (name, profile) for name, uid, profile in people}
    require(len(incoming) == len(existing) == 10 and len(people) == 10, "试点人数不符")
    removed = []
    for owner, uid, name, role, profile, paper in existing:
        require(role == "student", "试点角色不符")
        if uid in incoming:
            require(incoming[uid] == (name, profile) and papers[uid] == paper, "原学生记录发生变化")
            continue
        require(
            profile["history"]
            and paper["answers"]
            and paper["attempts"]
            and all(r["points"] == 0 for r in profile["history"])
            and all(r["points"] == 0 for r in paper["attempts"].values())
            and not any((r["answer"] or "").strip() for r in paper["answers"].values()),
            "拒绝替换有作答或得分的账号",
        )
        removed.append(owner)
    old = {row[1] for row in existing}
    added = [p for p in people if p[1] not in old]
    require(len(removed) == len(added) == 1, "只允许单个无效样本替换")
    return removed[0], added


def refresh_sample(db, catalog, fingerprint, people, papers):
    require(
        db.execute(
            "select body = %s from math_catalog where batch=%s", (Jsonb(catalog), BATCH)
        ).fetchone()[0],
        "公共题库或权重变动，请单独处理",
    )
    existing = db.execute(
        """select p.owner, p.external_uuid, a.username, a.role, p.body, q.body
           from math_profiles p join account_records a on a.user_id=p.owner
           join math_papers q on q.owner=p.owner where p.batch=%s for update""",
        (BATCH,),
    ).fetchall()
    owner, added = replacement_plan(existing, people, papers)
    db.execute("select pg_advisory_xact_lock(hashtext(%s))", ("math:" + owner,))
    require(
        not db.execute(
            "select 1 from math_trials where owner=%s and batch=%s limit 1", (owner, BATCH)
        ).fetchone(),
        "该账号已有本地题库作答，停止替换",
    )
    db.execute("""create table if not exists math_pilot_archive(
        owner text references account_records(user_id) on delete cascade,
        batch text references math_catalog(batch) on delete cascade,
        external_uuid text not null, profile jsonb not null, paper jsonb not null,
        archived_at timestamptz not null default now(), primary key(owner,batch))""")
    moved = db.execute(
        """insert into math_pilot_archive(owner,batch,external_uuid,profile,paper)
        select p.owner,p.batch,p.external_uuid,p.body,q.body from math_profiles p
        join math_papers q on p.owner=q.owner where p.owner=%s and p.batch=%s""",
        (owner, BATCH),
    )
    require(moved.rowcount == 1, "未能归档无效样本")
    # Only detach the archived pilot data, never reuse or remove the account.
    detached = db.execute("delete from math_profiles where owner=%s and batch=%s", (owner, BATCH))
    require(detached.rowcount == 1, "试点绑定发生变化")
    db.execute("update math_catalog set digest=%s where batch=%s", (fingerprint, BATCH))
    return added


def commit(catalog, people, papers, *, refresh=False):
    import os

    from deeptutor.learning.math_bank import SCHEMA
    from deeptutor.services.auth import hash_password

    fingerprint = hashlib.sha256(json.dumps([catalog, people], sort_keys=True).encode()).hexdigest()
    with accounts.AccountLock():
        db = accounts._current.get()
        db.execute(SCHEMA)
        previous = db.execute(
            "select digest from math_catalog where batch=%s for update", (BATCH,)
        ).fetchone()
        new_people = people
        if previous:
            require(
                db.execute(
                    "select count(*) from math_profiles where batch=%s", (BATCH,)
                ).fetchone()[0]
                == 10,
                "试点人数发生变化",
            )
            if previous[0] == fingerprint:
                supplement(db, papers)
                print("already imported")
                return
            require(refresh, "导入批次发生变动，请先检查")
            new_people = refresh_sample(db, catalog, fingerprint, people, papers)
        else:
            require(not refresh, "原试点不存在")
            db.execute(
                "insert into math_catalog values (%s,%s,%s)", (BATCH, fingerprint, Jsonb(catalog))
            )
        require(
            db.execute("select count(*) from account_records where role='admin'").fetchone()[0],
            "请先建立管理账号",
        )
        credentials = []
        for code, uid, profile in new_people:
            password = secrets.token_urlsafe(16)
            user = identity.save_user(
                code, hash_password(password), role="student", preset="standard", create_only=True
            )
            require(identity.set_must_change_password(code, True), "初始口令配置失败")
            db.execute(
                "insert into math_profiles(owner,batch,external_uuid,body) values (%s,%s,%s,%s)",
                (user["id"], BATCH, uid, Jsonb(profile)),
            )
            credentials.append(dict(username=code, password=password))
        supplement(db, papers)
        require(
            db.execute("select count(*) from math_profiles where batch=%s", (BATCH,)).fetchone()[0]
            == 10,
            "更新后试点人数不符",
        )
        # Local operator-only folder, never under a Git or web root.
        private = Path(os.environ["LOCALAPPDATA"]) / "WenjinPilot"
        private.mkdir(exist_ok=True)
        import subprocess

        who = (
            "*"
            + re.search(rb"S-1-[0-9-]+", subprocess.check_output(["whoami", "/user"]))
            .group()
            .decode()
        )
        subprocess.run(
            ["icacls", str(private), "/inheritance:r", "/grant:r", who + ":(OI)(CI)F"],
            check=True,
            stdout=subprocess.DEVNULL,
        )
        tag = secrets.token_hex(4)
        with (private / (BATCH + "-" + tag + ".json")).open("x", encoding="utf8") as f:
            json.dump(credentials, f, indent=2)
        roster = [
            dict(
                username=code,
                exams=len(papers[uid]["attempts"]),
                responses=len(profile["history"]),
                snapshots=len(profile["snapshots"]),
                new_account=any(c["username"] == code for c in credentials),
            )
            for code, uid, profile in people
        ]
        with (private / (BATCH + "-roster-" + tag + ".json")).open("x", encoding="utf8") as f:
            json.dump(roster, f, indent=2)
    print("committed", len(people), "new accounts", len(new_people), "local roster tag", tag)


def revoke():
    from deeptutor.services.auth import hash_password

    # Remove pilot data only. Never delete accounts, learning projects or native BKT evidence.
    with accounts.AccountLock():
        db = accounts._current.get()
        for (name,) in db.execute(
            """select username from account_records join math_profiles
                on user_id=owner where batch=%s and (account_records.body->>'must_change_password')::boolean""",
            (BATCH,),
        ).fetchall():
            identity.set_password(name, hash_password(secrets.token_hex(32)))
        db.execute("delete from math_catalog where batch=%s", (BATCH,))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dump", type=Path)
    ap.add_argument("--legacy", type=Path)
    actions = ap.add_mutually_exclusive_group()
    actions.add_argument("--apply", action="store_true")
    actions.add_argument("--refresh-sample", action="store_true")
    actions.add_argument("--revoke", action="store_true")
    args = ap.parse_args()
    require(accounts.enabled(), "PostgreSQL 账户未启用")
    if args.revoke:
        revoke()
        return
    if not args.dump or not args.legacy:
        ap.error("--dump and --legacy are required")
    papers, catalog, people = extract(args.dump, args.legacy)
    print(
        "selected",
        len(people),
        "responses",
        [len(p["history"]) for _, _, p in people],
        "snapshots",
        sum(len(p["snapshots"]) for _, _, p in people),
    )
    catalog["verified"] = validate(args.legacy, people)
    if args.apply or args.refresh_sample:
        commit(catalog, people, papers, refresh=args.refresh_sample)


if __name__ == "__main__":
    main()
