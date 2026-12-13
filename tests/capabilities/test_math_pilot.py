import pytest

from deeptutor.learning import akt_cpu
from deeptutor.learning import math_bank as bank


def fixture():
    nodes = {
        "1": dict(name="二元一次方程组", k=None),
        "2": dict(name="加减消元法", k=0),
        "3": dict(name="消元思想", k=1),
        "4": dict(name="三元一次方程组", k=2),
    }
    items = {}
    for i, n in enumerate(["2", "2", "3", "3"]):
        text = "问题" + str(i // 2)
        items[i] = dict(
            text=text,
            grade="七年级",
            difficulty=1,
            nodes=[n],
            ks=[nodes[n]["k"]],
            fp=bank.fingerprint(text),
        )
    return (
        nodes,
        {"1": {"2", "4"}},
        {"2": {"3"}},
        items,
        {str(i): r for i, r in items.items()},
        False,
    )


def test_mapping_and_zero_untested():
    res = fixture()
    p = dict(history=[], snapshots=[dict(date="2024", vector=[0, 0.2, 0], ref="x")])
    matched, q = bank.recommend(["二元一次方程组"], p, [], res, "七年级")
    assert [i["name"] for i in matched] == ["消元思想", "加减消元法"]
    assert matched[1]["value"] is None
    assert len(q) == 2 and q[0]["name"] == "消元思想"
    assert all("answer" not in item for item in q)
    for name, g in [("历史", "七年级"), ("加减消元法", "八年级")]:
        assert not bank.recommend([name], p, [], res, g)[1]
    p["history"] = [dict(pid=0)]
    assert len(bank.recommend(["加减消元法"], p, [], res, "七年级")[1]) == 1


def test_windows_and_no_label_leak(monkeypatch):
    seen = []
    monkeypatch.setattr(akt_cpu, "predict", lambda events: seen.extend(events) or [0.7])
    history = [dict(ks=[0, 1], pid=i, score=1) for i in range(140)]
    assert bank.prediction(history, [], 3, dict(ks=[0, 1])) == 0.7
    assert len(seen) == 200 and seen[-1] == (0, 3, 0.0)
    monkeypatch.setattr(akt_cpu, "predict", lambda events: (_ for _ in ()).throw(ImportError()))
    assert bank.prediction(history, [], 3, dict(ks=[0])) is None


def test_unknown_cannot_access(monkeypatch):
    monkeypatch.setattr(bank, "get_current_user_or_none", lambda: None)
    with pytest.raises(LookupError):
        bank.run()


@pytest.mark.parametrize("event", [(434, 0, 0), (0, 6737, 1), (-1, 0, 1), (0, 1, 2)])
def test_bounds(event):
    with pytest.raises(ValueError):
        akt_cpu.predict([event])


def test_only_auto_gradable_items():
    valid = dict(answer="A", text="选一项 A．甲 B．乙 C．丙 D．丁")
    assert bank.option(valid)
    assert not bank.option({**valid, "answer": "AB"})
    assert not bank.option({**valid, "text": "如图" + valid["text"]})
    assert not bank.option({**valid, "text": "选一项"})
