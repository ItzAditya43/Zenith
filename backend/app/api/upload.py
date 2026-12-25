from __future__ import annotations

import asyncio

from fastapi import APIRouter, Form, HTTPException, UploadFile

from app.core.logging import get_logger
from app.services import attachments as att_service

log = get_logger(__name__)
router = APIRouter(prefix="/api", tags=["upload"])

MAX_FILE_BYTES = 200 * 1024 * 1024  # 200MB, generous for local video clips


@router.post("/upload")
async def upload(file: UploadFile, conversation_id: str | None = Form(None)):
    """Persist a multipart upload.

    `conversation_id` is optional; if the client knows the active
    conversation at upload time we persist the binding so the file
    survives backend restarts and is eligible for conversation-scoped
    cleanup on delete. If omitted, the upload is treated as a transient
    chip (still persisted to disk + DB, just unbound) and the orphan
    sweeper in `main.lifespan` reaps it after the configured TTL.
    """
    data = await file.read()
    if len(data) > MAX_FILE_BYTES:
        log.warning("upload_too_large", size=len(data))
        raise HTTPException(413, "File too large (200MB limit).")

    try:
        att = att_service.save_upload(
            file.filename or "upload", data, conversation_id=conversation_id
        )
    except att_service.AttachmentError as exc:
        # 4xx: declared extension doesn't match sniffed content, etc.
        log.warning("upload_rejected", error=str(exc))
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # Index documents into the RAG store in the background so "what's on
    # page 300" works via retrieval instead of head+tail truncation.
    if att.kind == "document":
        asyncio.create_task(_index_document(att, conversation_id))

    log.info(
        "upload_saved",
        attachment_id=att.id,
        filename=att.filename,
        kind=att.kind,
        size=len(data),
        conversation_id=conversation_id,
    )
    return {
        "id": att.id,
        "filename": att.filename,
        "kind": att.kind,
        "mime_type": att.mime_type,
        "size": len(data),
    }


@router.get("/import/batches")
async def import_batches():
    from app.services import import_service
    return import_service.list_batches()


@router.delete("/import/batches/{batch_id}")
async def undo_import(batch_id: str):
    from app.services import import_service
    return {"deleted_conversations": import_service.undo_batch(batch_id)}


@router.post("/import")
async def import_history(file: UploadFile, preview: bool = False):
    """Import a ChatGPT/Claude conversations.json, a Zenith export from
    GET /api/export/json, or a chat archive from GET /api/export/archive.
    Which one it is comes from the file itself."""
    import json as _json

    from app.services import archive_service, import_service

    data = await file.read()
    if len(data) > MAX_FILE_BYTES:
        raise HTTPException(413, "File too large (200MB limit).")
    name = (file.filename or "").lower()
    if data[:4] == b"PK\x03\x04":
        try:
            chats = await asyncio.to_thread(archive_service.parse, data)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if not chats:
            raise HTTPException(400, "There are no messages in that archive.")
        if preview:
            return import_service.preview(chats, "zenith")
        result = await asyncio.to_thread(import_service.import_conversations, chats, "zenith")
        for att_id, cid in result.pop("documents"):
            if att := att_service.get(att_id):
                asyncio.create_task(_index_document(att, cid))
        log.info("import_completed", source="zenith-archive", **result)
        return result
    text = data.decode("utf-8", errors="ignore")
    if name.endswith((".md", ".markdown", ".txt")):
        stem = (file.filename or "Imported chat").rsplit(".", 1)[0]
        normalized = import_service.parse_markdown(text, stem)
        if not normalized:
            raise HTTPException(400, "No conversation found — the file needs speaker lines like “## User” / “## Assistant” or “**You:**”.")
        if preview:
            return import_service.preview(normalized, "markdown")
        result = import_service.import_conversations(normalized, "markdown")
        result.pop("documents")
        log.info("import_completed", source="markdown", **result)
        return result
    try:
        parsed_json = _json.loads(text)
    except _json.JSONDecodeError:
        raise HTTPException(400, "That file isn't valid JSON or Markdown — upload the conversations.json from your export.") from None

    if import_service.is_zenith_backup(parsed_json):
        if preview:
            return {"source": "zenith", "conversations": len(parsed_json.get("conversations") or []),
                    "skipped_duplicates": 0, "messages": None, "sample": [], "note": "A Zenith export; also brings memories and settings."}
        result = import_service.import_zenith_backup(parsed_json)
        log.info("import_completed", source="zenith", **result)
        return result

    try:
        normalized = import_service.detect_and_parse(parsed_json)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if not normalized:
        raise HTTPException(400, "No importable conversations found in that file.")
    source = import_service.source_of(parsed_json)
    if preview:
        return import_service.preview(normalized, source)
    result = import_service.import_conversations(normalized, source)
    result.pop("documents")
    log.info("import_completed", source=source, **result)
    return result


async def _index_document(att, conversation_id: str | None) -> None:
    """Best-effort background chunk+embed of an uploaded document."""
    try:
        from app.services import document_service, rag_service

        def read() -> str:
            with att.opened() as path:
                return document_service.extract_text(path)

        text = await asyncio.to_thread(read)
        if text and text.strip():
            n = await asyncio.to_thread(
                rag_service.index_document, att.id, text, conversation_id
            )
            log.info("upload_indexed", attachment_id=att.id, chunks=n)
    except Exception as exc:
        log.warning("upload_index_failed", attachment_id=att.id, error=str(exc))
