"""Unified project materials, chapter generation and reading recovery."""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
import re
import time
from uuid import NAMESPACE_URL, uuid4, uuid5

from wenjin.learning.models import TopicSource, TopicSourceKind
from wenjin.services.file_io import atomic_write_bytes, atomic_write_text
from wenjin.services.path_service import get_path_service

MAX_UPLOAD_BYTES = 16 * 1024 * 1024
EXTENSIONS = {".txt", ".md", ".pdf", ".docx"}


def upload_root() -> Path:
    return get_path_service().get_workspace_dir() / "learning" / "project_uploads"


def read_upload(source_id: str) -> dict:
    if not re.fullmatch(r"[a-f0-9]{32}", source_id):
        raise ValueError("Invalid material ID")
    path = upload_root() / source_id / "parsed.json"
    if not path.is_file():
        raise ValueError("Material not found in this workspace")
    return json.loads(path.read_text(encoding="utf-8"))


async def import_file(filename: str, data: bytes) -> TopicSource:
    from wenjin.utils.document_extractor import DocumentExtractionError, extract_text_from_bytes

    filename = filename.replace("\\", "/").split("/")[-1][:200]
    suffix = Path(filename).suffix.lower()
    if suffix not in EXTENSIONS:
        raise ValueError("Supported files: TXT, Markdown, PDF and DOCX")
    if not data or len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("Upload a non-empty file up to 16 MB")
    source_id = hashlib.sha256(suffix.encode() + data).hexdigest()[:32]
    root = upload_root() / source_id
    if (root / "parsed.json").is_file():
        parsed = read_upload(source_id)
    else:
        try:
            text = await asyncio.to_thread(
                extract_text_from_bytes,
                filename,
                data,
                max_bytes=MAX_UPLOAD_BYTES,
                max_chars=120000,
            )
        except DocumentExtractionError as exc:
            raise ValueError(
                "Unable to extract document text. Check the file; scanned PDFs require OCR."
            ) from exc
        if not text.strip():
            raise ValueError(
                "No readable text was found. Scanned documents need OCR before upload."
            )
        parsed = {"id": source_id, "filename": filename, "text": text, "created_at": time.time()}
        atomic_write_bytes(root / ("original" + suffix), data)
        atomic_write_text(root / "parsed.json", json.dumps(parsed, ensure_ascii=False))
    return TopicSource(
        id="upload_" + source_id,
        kind=TopicSourceKind.PROJECT_FILE,
        source_id=source_id,
        label=parsed["filename"],
        excerpt=parsed["text"][:8000],
        metadata={
            "text_chars": len(parsed["text"]),
            "excerpt_chars": min(8000, len(parsed["text"])),
        },
    )


def attachment_id(path_id: str, source_id: str) -> str:
    """A project-local attachment stays addressable even after replacing its file."""
    return "upload_" + uuid5(NAMESPACE_URL, f"wenjin:project/{path_id}/upload/{source_id}").hex


def attach_upload(store, path_id: str, source_id: str):
    from wenjin.learning.storage import LearningConflictError

    parsed = read_upload(source_id)
    source = TopicSource(
        id=attachment_id(path_id, source_id),
        kind=TopicSourceKind.PROJECT_FILE,
        source_id=source_id,
        label=parsed["filename"],
        excerpt=parsed["text"][:8000],
    )
    for _ in range(3):
        progress = store.load(path_id)
        topic = store.get_topic(path_id, progress=progress) if progress else None
        if topic is None:
            raise ValueError("Learning project not found")

        def attach(tx):
            if tx.progress.version != progress.version:
                raise LearningConflictError(path_id, progress.version, tx.progress.version)
            sources = tx.topic_sources()
            for item in sources:
                if item.source_id == source.source_id and item.kind == source.kind:
                    return item
            if len([s for s in sources if s.kind != TopicSourceKind.GOAL]) >= 16:
                raise ValueError("每个项目最多添加 16 份资料。")
            source.position = len(sources)
            # A previous attachment may now point to a replacement file.
            if any(item.id == source.id for item in sources):
                source.id = "upload_" + uuid4().hex
            tx.put_topic(topic.metadata, [*sources, source])
            tx.emit("project.material_attached", {"source_id": source.id})
            return source

        try:
            _, attached = store.mutate(path_id, attach)
            return attached
        except LearningConflictError:
            continue
    raise ValueError("The project changed. Please retry adding the material.")


def change_upload(store, path_id, current_id, revision, replacement=None):
    progress = store.load(path_id)
    topic = store.get_topic(path_id, progress=progress) if progress else None
    if not topic:
        raise ValueError("项目不存在")
    parsed = read_upload(replacement) if replacement else None

    def change(tx):
        if tx.progress.version != progress.version or tx.progress.material_revision != revision:
            raise ValueError("项目已更新，请刷新后再试。")
        sources = tx.topic_sources()
        source = next(
            (s for s in sources if s.id == current_id and s.kind == TopicSourceKind.PROJECT_FILE),
            None,
        )
        # Older clients send the upload receipt rather than the attachment id.
        # Resolve it only against files still attached to this project.
        if source is None and re.fullmatch(r"upload_[a-f0-9]{32}", current_id):
            scoped_id = attachment_id(path_id, current_id.removeprefix("upload_"))
            source = next(
                (
                    s
                    for s in sources
                    if s.kind == TopicSourceKind.PROJECT_FILE and s.id == scoped_id
                ),
                None,
            )
        if not source:
            raise ValueError("该文件不属于当前项目。")
        if parsed is not None:
            if any(
                s.source_id == replacement and s.kind == TopicSourceKind.PROJECT_FILE
                for s in sources
            ):
                raise ValueError("项目已包含这份资料，请选择不同的文件。")
            source.source_id = replacement
            source.label = parsed["filename"]
            source.excerpt = parsed["text"][:8000]
            source.metadata = {"text_chars": len(parsed["text"])}
            source.available = True
            source.created_at = time.time()
        else:
            sources.remove(source)
            for module in tx.progress.modules:
                for point in module.knowledge_points:
                    point.topic_source_ids = [
                        sid for sid in point.topic_source_ids if sid != source.id
                    ]
        tx.put_topic(topic.metadata, sources)
        tx.emit(
            "project.material_replaced" if parsed else "project.material_detached",
            {"source": source.id, "revision": tx.progress.material_revision},
        )
        return {"revision": tx.progress.material_revision}

    return store.mutate(path_id, change)[1]


def chapter_view(progress, module, goal):
    from wenjin.learning.chapter_sources import digest, objective_spec

    return {
        "chapter": module.model_dump(mode="json", exclude={"knowledge_points"}),
        "objectives": [{"name": p.name, "type": p.type.value} for p in module.knowledge_points],
        "goal": goal,
        "outline": digest(objective_spec(module)),
        "revision": progress.material_revision,
        "prior_knowledge": progress.learner_profile.prior_knowledge
        if progress.learner_profile
        else "",
    }


def chapter_snapshot(store, path_id, chapter_id):
    from wenjin.learning.chapter_sources import digest, documents, fingerprint

    progress = store.load(path_id)
    if not progress:
        raise ValueError("项目不存在")
    module = next((m for m in progress.modules if m.id == chapter_id), None)
    if not module:
        raise ValueError("章节不存在")
    topic = store.get_topic(path_id, progress=progress)
    sources = topic.sources if topic else []
    spec = chapter_view(progress, module, topic.metadata.goal if topic else "")
    docs = documents(sources)
    spec["corpus"] = fingerprint(docs)
    spec["unreadable"] = sum(
        s.kind != TopicSourceKind.GOAL and s.id not in {d.source for d in docs} for s in sources
    )
    return progress, spec, digest(spec), docs


def chapter_transition(store, path_id, chapter_id, spec, signature, run_id, stage, **values):
    from wenjin.learning.chapter_sources import retire

    def change(tx):
        p = tx.progress
        module = next((m for m in p.modules if m.id == chapter_id), None)
        row = tx._conn.execute(
            "SELECT goal FROM mastery_topic_meta WHERE path_id = ?", (path_id,)
        ).fetchone()
        if not module or chapter_view(p, module, "")["outline"] != spec["outline"]:
            raise ValueError("章节大纲已变更，请重新打开章节。")
        if (row["goal"] if row else "") != spec["goal"]:
            raise ValueError("学习目标已更新，请重新打开章节。")
        if (p.learner_profile.prior_knowledge if p.learner_profile else "") != spec[
            "prior_knowledge"
        ]:
            raise ValueError("学习起点已变更，请重试。")
        if p.material_revision != spec["revision"]:
            raise ValueError("项目资料已更新，请重新打开章节。")
        run = p.chapter_runs.get(chapter_id, {})
        now = time.time()
        if stage == "retrieval":
            cached = p.chapter_materials.get(chapter_id, {})
            if cached.get("signature") == signature and cached.get("review", {}).get("approved"):
                return cached
            if (
                run.get("state") == "running"
                and run.get("signature") == signature
                and now - run.get("updated", 0) < 240
            ):
                return {"pending": True, "run_id": run["id"]}
            retire(p, chapter_id, "regenerated")
            run = {
                "id": run_id,
                "state": "running",
                "signature": signature,
                "outline": spec["outline"],
                "revision": spec["revision"],
                "steps": [],
            }
            p.chapter_runs[chapter_id] = run
        elif run.get("id") != run_id or run.get("state") != "running":
            raise ValueError("本次生成已取消或已被新任务替代。")
        run.update(stage=stage, updated=now)
        if stage == "published":
            p.chapter_materials[chapter_id] = values.pop("chapter")
            run["state"] = "published"
        elif stage == "failed":
            run["state"] = "failed"
        run["steps"].append({"stage": stage, "at": now, **values})
        tx.emit(
            "project.chapter_generated" if stage == "published" else "project.chapter_stage",
            {"chapter_id": chapter_id, "run_id": run_id, "stage": stage, "signature": signature},
        )
        return p.chapter_materials.get(chapter_id) if stage == "published" else None

    return store.mutate(path_id, change)[1]


def cancel_chapter(store, path_id, chapter_id, run_id):
    def cancel(tx):
        run = tx.progress.chapter_runs.get(chapter_id, {})
        if run.get("id") != run_id or run.get("state") != "running":
            raise ValueError("当前任务已结束，请刷新章节。")
        run.update(state="cancelled", stage="cancelled", updated=time.time())
        tx.emit("project.chapter_cancelled", {"chapter_id": chapter_id, "run_id": run_id})
        return {"state": "cancelled"}

    return store.mutate(path_id, cancel)[1]


async def generate_chapter(store, path_id: str, chapter_id: str):
    from uuid import uuid4

    from wenjin.learning.chapter_review import compose
    from wenjin.learning.chapter_sources import documents, fingerprint

    p, spec, signature, docs = await asyncio.to_thread(chapter_snapshot, store, path_id, chapter_id)
    cached = p.chapter_materials.get(chapter_id, {})
    if cached.get("signature") == signature and cached.get("review", {}).get("approved"):
        return cached
    run_id = uuid4().hex

    def advance(stage, **values):
        if stage not in ("failed", "retrieval"):
            topic = store.get_topic(path_id)
            if fingerprint(documents(topic.sources if topic else [])) != spec["corpus"]:
                raise ValueError("原始资料已变化，已停止生成，请重新打开章节。")
        return chapter_transition(
            store, path_id, chapter_id, spec, signature, run_id, stage, **values
        )

    async def record(stage, **values):
        return await asyncio.to_thread(advance, stage, **values)

    existing = await record("retrieval", documents=len(docs))
    if existing:
        return existing
    try:
        result = await compose(spec, docs, record)
        result.update(
            chapter_id=chapter_id,
            signature=signature,
            created_at=time.time(),
            outline=spec["outline"],
            revision=spec["revision"],
            corpus=spec["corpus"],
        )
        return await record("published", chapter=result)
    except (Exception, asyncio.CancelledError):
        # Never let a late response change a replacement or cancelled run.
        try:
            await record("failed")
        except ValueError:
            pass
        raise


def save_location(store, path_id: str, chapter_id: str, position: float, surface: str = "reading"):
    def save(tx):
        if not any(m.id == chapter_id for m in tx.progress.modules):
            raise ValueError("Chapter not found")
        tx.progress.learning_location = {
            "chapter_id": chapter_id,
            "position": position,
            "surface": surface,
            "updated_at": time.time(),
        }
        tx.emit("project.reading_position", tx.progress.learning_location)

    progress, _ = store.mutate(path_id, save)
    return progress.learning_location


def append_chapter_materials(materials, progress, sources=()):
    """Make saved chapter prose readable through the tutor's native read_source tool."""
    from dataclasses import replace

    from wenjin.learning.chapter_sources import current_materials
    from wenjin.learning.topic_materials import MAX_TOTAL_CHARS, TopicMaterial

    saved_chapters = current_materials(progress, sources)
    selected = progress.learning_location.get("chapter_id")
    modules = sorted(progress.modules, key=lambda m: m.id != selected)
    # Reserve space in this turn's index only. Uploaded files remain intact.
    preferred = next((saved_chapters[m.id] for m in modules if m.id in saved_chapters), None)
    if not preferred:
        return
    reserve = min(24000, len(preferred["content"]))
    budget = MAX_TOTAL_CHARS - sum(len(m.full_text) for m in materials.materials)
    for i in reversed(range(len(materials.materials))):
        if budget >= reserve:
            break
        item = materials.materials[i]
        trim = min(reserve - budget, len(item.full_text))
        if trim:
            materials.materials[i] = replace(item, full_text=item.full_text[:-trim])
            budget += trim
    for module in modules:
        saved = saved_chapters.get(module.id)
        if not saved or budget <= 0:
            continue
        text = str(saved.get("content", ""))[: min(24000, budget)]
        if not text:
            continue
        materials.materials.append(
            TopicMaterial(
                sid="chapter:" + module.id,
                kind="generated_chapter",
                name=module.name,
                outline="Generated learning explanation, not independent evidence of mastery.",
                full_text=text,
            )
        )
        budget -= len(text)
