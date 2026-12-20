"""Workspace-resolved chapter evidence. Never persist or send a raw source manifest."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
import re

from deeptutor.learning.topic_materials import build_topic_materials


def digest(value):
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


@dataclass(frozen=True)
class Document:
    source: str
    title: str
    text: str
    version: str


def documents(sources):
    # Per-source resolution avoids exhausting the tutoring turn's shared 600k
    # budget before the last upload. The loader enforces workspace boundaries.
    rows = []
    for source in sources:
        if not source.available or source.kind.value == "goal":
            continue
        materials = build_topic_materials([source]).materials
        for m in materials:
            if m.available and m.readable:
                rows.append(Document(source.id, m.name[:200], m.full_text, digest(m.full_text)))
    return rows


def fingerprint(docs):
    return digest([(d.source, d.title, d.version) for d in docs])


def objective_spec(module):
    return module.model_dump(mode="json")


def retire(progress, chapter, reason):
    old = progress.chapter_materials.pop(chapter, None)
    if old:
        # Historical provenance survives revocation, but never the old source
        # excerpts, model context, or body in the active learning aggregate.
        progress.chapter_history = (
            progress.chapter_history
            + [
                {
                    "chapter_id": chapter,
                    "signature": old.get("signature"),
                    "revision": old.get("revision", 0),
                    "created_at": old.get("created_at"),
                    "reason": reason,
                    "content_hash": digest(old.get("content", "")),
                }
            ]
        )[-100:]
    run = progress.chapter_runs.get(chapter)
    if run:
        run["state"] = "obsolete"


def invalidate_sources(tx, metadata, sources):
    previous = tx.topic_sources()

    def identity(items):
        return [
            s.model_dump(mode="json", exclude={"position", "created_at"})
            for s in sorted(items, key=lambda x: x.position)
        ]

    changed = identity(previous) != identity(sources)
    p = tx.progress
    if changed:
        p.material_revision += 1
        if p.evolution:
            # A learner's old observations remain visible, but trial attribution
            # cannot span two sets of teaching materials.
            from deeptutor.learning.strategy_effects import update

            p.evolution["last_candidate_observation_count"] = 0
            p.evolution.pop("evaluation", None)
            update(p)
            tx.emit("project.material_evaluation_reset", {"revision": p.material_revision})
    if not p.chapter_materials and not p.chapter_runs:
        return
    row = tx._conn.execute(
        "SELECT goal FROM mastery_topic_meta WHERE path_id = ?", (p.book_id,)
    ).fetchone()
    if changed or (row["goal"] if row else "") != metadata.goal:
        for chapter in set(p.chapter_materials) | set(p.chapter_runs):
            retire(p, chapter, "sources" if changed else "goal")


def invalidate_outline(progress):
    if not progress.chapter_materials and not progress.chapter_runs:
        return
    current = {m.id: digest(objective_spec(m)) for m in progress.modules}
    for chapter in set(progress.chapter_materials) | set(progress.chapter_runs):
        expected = current.get(chapter)
        items = (progress.chapter_materials.get(chapter), progress.chapter_runs.get(chapter))
        if any(item and item.get("outline") and expected != item["outline"] for item in items):
            retire(progress, chapter, "outline")


def current_materials(progress, sources, docs=None):
    if not progress.chapter_materials:
        return {}
    version = fingerprint(documents(sources) if docs is None else docs)
    outlines = {m.id: digest(objective_spec(m)) for m in progress.modules}
    return {
        key: value
        for key, value in progress.chapter_materials.items()
        if key in outlines
        and value.get("outline") == outlines[key]
        and value.get("revision") == progress.material_revision
        and value.get("corpus") == version
        and value.get("review", {}).get("approved") is True
    }


_TOKEN_RE = re.compile(r"[\u3400-\u9fff]+|[a-z0-9]+")
_STOPWORDS = frozenset({"the", "and", "for", "of", "to", "a", "an"})


def terms(text):
    tokens = set()
    for word in _TOKEN_RE.findall(text.lower()):
        if "\u3400" <= word[0] <= "\u9fff" and len(word) > 1:
            tokens.update(word[i : i + 2] for i in range(len(word) - 1))
            if len(word) <= 24:
                tokens.add(word)
        elif word not in _STOPWORDS:
            tokens.add(word)
    return tokens


def retrieve(docs, spec, supplement="", previous=()):
    """Score every parsed window, reserve one relevant hit per upload, then diversify."""
    query = terms(
        " ".join(
            [
                spec["chapter"]["name"],
                spec["chapter"].get("objective", ""),
                *(k["name"] for k in spec["objectives"]),
            ]
        )
    )
    extra = terms(supplement[:300])
    wanted = query | extra
    if not wanted:
        return []
    weights = {t: (5 if t in extra else 1) * (1 + math.log(len(t))) for t in wanted}
    ranked = []
    seen = {(c["doc"], c["start"]) for c in previous}
    for index, doc in enumerate(docs):
        for start in range(0, len(doc.text), 600):
            if (index, start) in seen:
                continue
            piece = doc.text[start : start + 740]
            if not piece.strip():
                continue
            matches = terms(piece) & wanted
            if matches:
                score = sum(weights[t] for t in sorted(matches))
                ranked.append((-score, index, start))
            if start + 740 >= len(doc.text):
                break
    ranked.sort()
    selected = []
    covered = set()
    limit = 8 if previous else 24
    for unique in (True, False):
        for _, index, start in ranked:
            if len(selected) == limit:
                break
            if (index, start) in seen or (unique and index in covered):
                continue
            covered.add(index)
            seen.add((index, start))
            doc = docs[index]
            selected.append(
                {
                    "id": f"S{len(previous) + len(selected) + 1}",
                    "doc": index,
                    "title": doc.title,
                    "version": doc.version,
                    "start": start,
                    "end": min(len(doc.text), start + 740),
                }
            )
    return selected


def excerpts(docs, hits):
    return [
        {"id": h["id"], "title": h["title"], "text": docs[h["doc"]].text[h["start"] : h["end"]]}
        for h in hits
    ]


def citation(store, path_id, chapter_id, signature, ref):
    p = store.load(path_id)
    topic = store.get_topic(path_id, progress=p) if p else None
    if not p:
        raise ValueError("项目不存在")
    sources = topic.sources if topic else []
    docs = documents(sources)
    saved = current_materials(p, sources, docs).get(chapter_id)
    if not saved or saved.get("signature") != signature:
        raise ValueError("资料或大纲已更新，请重新打开章节。")
    for hit in saved.get("citations", []):
        if hit.get("id") == ref:
            doc_idx = hit.get("doc")
            if not isinstance(doc_idx, int) or not 0 <= doc_idx < len(docs):
                raise ValueError("资料或大纲已更新，请重新打开章节。")
            doc = docs[doc_idx]
            if hit.get("version") and doc.version != hit["version"]:
                raise ValueError("资料或大纲已更新，请重新打开章节。")
            a, b = hit["start"], hit["end"]
            text = doc.text
            return {
                "title": hit["title"],
                "start": a,
                "end": b,
                "before": text[max(0, a - 180) : a],
                "quote": text[a:b],
                "after": text[b : b + 180],
            }
    raise ValueError("未找到当前章节的引用。")
