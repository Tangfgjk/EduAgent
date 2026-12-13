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


def select_sample(histories, snapshots):
    # Five score bands, one lighter and one heavier history per band.
    def stats(i):
        h = histories[i]
        return sum(r["score"] for r in h) / len(h), int(i)

    order = sorted(histories, key=stats)
    result = []
    for band in range(5):
        group = order[len(order) * band // 5 : len(order) * (band + 1) // 5]
        for low in (True, False):
            # Prefer broad coverage among students near each target volume.
            target = 24 if low else 168
            result.append(
                min(
                    (i for i in group if i not in result),
                    key=lambda i: (
                        abs(len(histories[i]) - target),
                        -sum(v > 0 for v in snapshots[i][-1]["vector"]),
                        abs(stats(i)[0] - (band + 0.5) / 5),
                        int(i),
                    ),
                )
            )
    return result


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
    questions = {q: pid[e] for q, e in rows("exams_examquestion", "id external_id")}
    histories, snapshots = defaultdict(list), defaultdict(list)
    for s, e, q, att, ref, rate, score in rows(
        "exams_studentexamresponse", "student_id exam_id question_id attempt_id id score_rate score"
    ):
        histories[s].append(
            dict(
                exam=e,
                date=exams[e][0],
                attempt=att,
                ref=ref,
                pid=questions[q],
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
    selected = select_sample(histories, snapshots)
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


def commit(catalog, people, papers):
    import os

    from deeptutor.learning.math_bank import SCHEMA
    from deeptutor.services.auth import hash_password

    fingerprint = hashlib.sha256(json.dumps([catalog, people], sort_keys=True).encode()).hexdigest()
    with accounts.AccountLock():
        db = accounts._current.get()
        db.execute(SCHEMA)
        previous = db.execute("select digest from math_catalog where batch=%s", (BATCH,)).fetchone()
        if previous:
            require(
                previous[0] == fingerprint
                and db.execute(
                    "select count(*) from math_profiles where batch=%s", (BATCH,)
                ).fetchone()[0]
                == 10,
                "导入批次发生变动，请先检查",
            )
            supplement(db, papers)
            print("already imported")
            return
        db.execute(
            "insert into math_catalog values (%s,%s,%s)", (BATCH, fingerprint, Jsonb(catalog))
        )
        require(
            db.execute("select count(*) from account_records where role='admin'").fetchone()[0],
            "请先建立管理账号",
        )
        credentials = []
        for code, uid, profile in people:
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
        with (private / (BATCH + "-" + secrets.token_hex(4) + ".json")).open(
            "x", encoding="utf8"
        ) as f:
            json.dump(credentials, f, indent=2)
    print("committed", len(people))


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
    if args.apply:
        commit(catalog, people, papers)


if __name__ == "__main__":
    main()
