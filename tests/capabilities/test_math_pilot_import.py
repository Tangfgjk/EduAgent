from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
try:
    import import_math_pilot as pilot
finally:
    sys.path.pop(0)


def sample(rate=0.5, count=2):
    h, snaps, attempts, questions, answered = [], [], {}, {}, set()
    for i in range(count):
        attempts[i] = ("submitted", 100 * rate, 100)
        snaps.append(dict(date=i, vector=[0.3]))
        for n in range(10):
            ref = (i, n)
            h.append(dict(date=i, ref=ref, attempt=i, points=10 * rate))
            questions[ref] = (n, 10)
            answered.add(ref)
    return h, snaps, attempts, questions, answered


def test_quality_requires_history_positive_totals_choices_and_snapshots():
    assert pilot.sample_stats(*sample(0)) is None
    assert pilot.sample_stats(*sample(count=1)) is None
    h, s, a, q, ans = sample()
    assert pilot.sample_stats(h, s, a, q, ans) == (0.5, 2)
    assert pilot.sample_stats(h, s, a, q, set()) is None
    assert pilot.sample_stats(h, s[:1], a, q, ans) is None
    assert pilot.sample_stats(h, s, a, q, ans - {(0, 1)}) is None
    a[0] = ("submitted", 44, 100)
    assert pilot.sample_stats(h, s, a, q, ans) is None


def test_shared_question_counts_once_and_conflicting_scores_fail():
    h, s, a, q, ans = sample()
    h.append(dict(h[0], ref="part"))
    q["part"] = q[h[0]["ref"]]
    assert pilot.sample_stats(h, s, a, q, ans) == (0.5, 2)
    h[-1]["points"] = 0
    assert pilot.sample_stats(h, s, a, q, ans) is None


def test_reselection_preserves_matches_and_requires_every_band(monkeypatch):
    stats = {
        str(i * 2 + j): (r, n)
        for i, r in enumerate([0.1, 0.4, 0.6, 0.7, 0.85])
        for j, n in enumerate([2, 6])
    }
    stats["11"] = (0.15, 2)
    snaps = {k: [{"vector": [0.2]}] for k in stats}
    monkeypatch.setattr(pilot, "sample_stats", lambda value, *args: value)
    assert pilot.select_sample(stats, snaps, {}, {}, set(), {"0"}) == list(map(str, range(10)))
    del stats["9"]
    with pytest.raises(ValueError):
        pilot.select_sample(stats, snaps, {}, {}, set(), set())


def test_refresh_only_archives_empty_and_never_rebinds():
    people = [(str(i), i, dict(history=[dict(points=1)])) for i in range(10)]
    papers = {i: {} for i in range(10)}
    existing = [(i, i, n, "student", p, papers[i]) for n, i, p in people[1:]]
    blank = dict(attempts={"one": dict(points=0)}, answers={"q": dict(answer="")})
    existing.append((10, 10, "old", "student", dict(history=[dict(points=0)]), blank))
    assert pilot.replacement_plan(existing, people, papers) == (10, people[:1])
    blank["answers"]["q"]["answer"] = "B"
    with pytest.raises(ValueError):
        pilot.replacement_plan(existing, people, papers)
    blank["answers"]["q"]["answer"] = ""
    people[1] = ("different", 1, people[1][2])
    with pytest.raises(ValueError):
        pilot.replacement_plan(existing, people, papers)
