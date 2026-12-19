"""Frozen AKT inference. No student data or checkpoint is sent to a provider."""

from functools import lru_cache
import hashlib
import io
from threading import Lock

DIGEST = "93e7749a3ec872ccb3d5631f9ff76f748ae5dc82abfddd507eb866035cc7dbde"
_lock = Lock()


def checkpoint():
    from deeptutor.runtime.home import get_runtime_home

    return get_runtime_home() / "data/system/akt" / (DIGEST + ".pt")


@lru_cache(maxsize=1)
def load():
    import torch

    data = checkpoint().read_bytes()
    if hashlib.sha256(data).hexdigest() != DIGEST:
        raise ValueError("AKT 权重校验失败")
    return torch.jit.load(io.BytesIO(data), map_location="cpu").eval()


def predict(events):
    """Return pre-response probabilities, never a posterior mastery estimate."""
    if not events:
        return []
    if len(events) > 200 or any(
        not (0 <= k < 434 and 0 <= p < 6737 and 0 <= score <= 1) for k, p, score in events
    ):
        raise ValueError("无效的 AKT 序列")
    import torch

    q = torch.zeros(1, 200, dtype=torch.long)
    qa, pid, scores = q.clone(), q.clone(), q.float()
    for t, (k, p, score) in enumerate(events):
        q[0, t], qa[0, t], pid[0, t], scores[0, t] = k, k + 434 * int(score > 0.6), p, score
    with _lock, torch.no_grad():
        values = load()(q, qa, scores, pid)[1].flatten()[: len(events)]
        if len(values) != len(events) or not ((values >= 0) & (values <= 1)).all():
            raise ValueError("AKT 返回异常")
        return values.tolist()


def predict_candidates(events, targets):
    """Each row contains the same past and exactly one unseen (skill, item)."""
    if not targets:
        return []
    if len(targets) > 30:
        raise ValueError("单次最多预测 30 道题")
    prefix = events[-199:]
    if any(
        not (0 <= k < 434 and 0 <= pid < 6737 and 0 <= s <= 1)
        for k, pid, s in prefix + [(k, pid, 0) for k, pid in targets]
    ):
        raise ValueError("无效的 AKT 候选序列")
    import torch

    n, t = len(targets), len(prefix)
    q = torch.zeros(n, 200, dtype=torch.long)
    qa, pid, scores = q.clone(), q.clone(), q.float()
    if prefix:
        skills, items, rates = zip(*prefix)
        q[:, :t] = torch.tensor(skills)
        pid[:, :t] = torch.tensor(items)
        scores[:, :t] = torch.tensor(rates)
        qa[:, :t] = torch.tensor([k + 434 * int(s > 0.6) for k, _, s in prefix])
    q[:, t], pid[:, t] = (torch.tensor(column) for column in zip(*targets))
    qa[:, t] = q[:, t]
    with _lock, torch.no_grad():
        values = load()(q, qa, scores, pid)[1].reshape(n, 200)[:, t]
        if not ((values >= 0) & (values <= 1)).all():
            raise ValueError("AKT 批量预测返回异常")
        return values.tolist()


def replay(rows):
    from collections import defaultdict

    events = [(k, r["pid"], r["score"]) for r in rows for k in r["ks"]]
    by_k = defaultdict(list)
    for (k, _, _), p in zip(events, predict(events), strict=True):
        by_k[k].append(p)
    return {k: round(sum(ps) / len(ps), 4) for k, ps in by_k.items()}
