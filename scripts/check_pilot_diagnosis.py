"""Read-only pilot acceptance. Only aggregate counts may leave this process."""

from collections import Counter
import json
import math

from deeptutor.learning import math_bank
from deeptutor.learning.personal_training import connection


def inspect_pilot():
    counts = Counter()
    with connection() as c:
        c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        row = c.execute(
            "SELECT digest FROM math_catalog WHERE batch=%s", (math_bank.BATCH,)
        ).fetchone()
        if not row:
            raise RuntimeError("Pilot catalogue not found")
        resources = math_bank.resources(row[0])
        nodes, _, _, _, bank, _ = resources
        profiles = c.execute(
            "SELECT p.body, q.body FROM math_profiles p "
            "JOIN account_records a ON a.user_id=p.owner "
            "LEFT JOIN math_papers q ON q.owner=p.owner "
            "WHERE p.batch=%s AND a.role='student' AND NOT coalesce((a.body->>'disabled')::boolean,false)",
            (math_bank.BATCH,),
        ).fetchall()
        if not profiles:
            raise RuntimeError("No active pilot profiles")
        for profile, paper in profiles:
            counts["students"] += 1
            if not paper or not profile["snapshots"] or not profile["history"]:
                raise ValueError("Missing paper, diagnostic snapshot or history")
            for snap in profile["snapshots"]:
                if len(snap["vector"]) != 434 or not all(
                    math.isfinite(v) and 0 <= v <= 1 for v in snap["vector"]
                ):
                    raise ValueError("Invalid diagnostic vector")
            view = math_bank.history_view(profile, nodes)
            counts.update(exams=view["exams"], responses=view["count"], snapshots=len(view["days"]))
            seen = set()
            for response in profile["history"]:
                if (
                    response["attempt"] not in paper["attempts"]
                    or response["ref"] not in paper["answers"]
                ):
                    raise ValueError("Missing original paper reference")
                seen.add(math_bank.fingerprint(bank[str(response["pid"])]["text"]))
            # Fixed curriculum probe, no answers or recommendations persisted.
            _, picks = math_bank.recommend(["二元一次方程组"], profile, [], resources, "七年级")
            for item in picks:
                fp = math_bank.fingerprint(item["text"])
                if fp in seen:
                    raise ValueError("Repeated pilot item")
                seen.add(fp)
            counts["with_recommendations"] += bool(picks)
            counts["with_akt_predictions"] += bool(picks) and all(
                item.get("forecast") is not None and 0 <= item["forecast"] <= 1 for item in picks
            )
        counts["practice_submissions"] = c.execute(
            "SELECT count(*) FROM math_trials WHERE batch=%s", (math_bank.BATCH,)
        ).fetchone()[0]
    return dict(counts)


if __name__ == "__main__":
    result = inspect_pilot()
    print(json.dumps(result, sort_keys=True))
    if result["with_akt_predictions"] != result["students"]:
        raise SystemExit("Not every pilot received predictions. Check AKT or question coverage.")

