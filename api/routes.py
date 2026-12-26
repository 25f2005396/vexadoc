"""
Vexadoc — API Routes
All endpoints for the Vexadoc REST API.

Endpoints:
    GET    /health              — health check
    POST   /query               — ask a question
    POST   /query/stream        — ask a question, streamed token by token
    POST   /ingest              — upload and index a document
    GET    /documents           — list all documents
    DELETE /documents/{id}      — delete a document
"""

import json
import logging
import os
import re
import tempfile
from dataclasses import dataclass, field

from fastapi import APIRouter, UploadFile, File, HTTPException
from fastapi.responses import StreamingResponse

from api.models import (
    QueryRequest, QueryResponse,
    DocumentResponse, IngestResponse, DeleteResponse, HealthResponse
)
from generation.citations import build_citations, cited_only
from generation.llm import DEFAULT_MODEL, LLMError, generate, generate_stream
from generation.prompt import (
    MAX_CONTEXT_CHARS, NOT_FOUND_ANSWER, build_ai_prompt, build_hybrid_prompt,
    build_prompt, build_summary_prompt, fit_ranked, sample_evenly
)
from ingestion.loader import ingest_document
from ingestion.parser import DocumentError
from retrieval.query import (
    find_named_document, is_summary_query, search_text, wants_all_documents
)
from retrieval.search import search, search_user_docs
from storage.chroma_db import get_collection, get_collection_stats
from storage.vector_store import save_document, delete_document, list_documents

VERSION = "0.2.0"
MAX_SUMMARY_DOCUMENTS = 8

logger = logging.getLogger("vexadoc.api")
router = APIRouter(tags=["Vexadoc"])

# Marker that separates streamed answer text from trailing JSON metadata.
# Must match STREAM_METADATA_MARKER in ui/lib/api.ts exactly.
STREAM_METADATA_MARKER = "\u241E__VEXADOC_STREAM_META__\u241E"

NO_DOCUMENTS_ANSWER = (
    "There are no uploaded documents yet. Upload a PDF or DOCX file first, "
    "or switch to AI mode for general questions."
)


@dataclass
class Plan:
    """What to do for a question: answer directly, or call the LLM."""
    answer_source: str
    direct_answer: str | None = None
    messages: list = field(default_factory=list)
    citations: list = field(default_factory=list)
    chunks_used: int = 0


def fetch_all_chunks(document_id: str) -> list[dict]:
    """Every chunk of one document, in reading order."""
    raw = get_collection().get(
        where={"document_id": document_id}, include=["documents", "metadatas"]
    )
    chunks = [
        {"text": text, "metadata": metadata, "similarity": 1.0}
        for text, metadata in zip(raw["documents"], raw["metadatas"])
    ]
    chunks.sort(key=lambda c: c["metadata"].get("chunk_index") or 0)
    return chunks


def _plan_summary(request: QueryRequest, document_ids: list[str]) -> Plan:
    share = MAX_CONTEXT_CHARS // len(document_ids)
    chunks, total = [], 0
    for document_id in document_ids:
        all_chunks = fetch_all_chunks(document_id)
        total += len(all_chunks)
        chunks.extend(sample_evenly(all_chunks, share))

    if not chunks:
        return Plan("not_found", direct_answer=NOT_FOUND_ANSWER)
    return Plan(
        request.mode,
        messages=build_summary_prompt(
            request.query, chunks, total, hybrid=request.mode == "hybrid"),
        citations=build_citations(chunks),
        chunks_used=len(chunks),
    )


def _plan_answer(request: QueryRequest) -> Plan:
    """Shared by /query and /query/stream so they behave identically."""
    if request.mode == "ai":
        return Plan("ai", messages=build_ai_prompt(request.query, request.history))

    by_user = request.source_type == "user" and request.owner_id
    documents = [
        d for d in list_documents()
        if (d["owner_id"] == request.owner_id if by_user else d["source_type"] == "admin")
    ]
    if not documents:
        if request.mode == "hybrid":
            return Plan("ai", messages=build_ai_prompt(request.query, request.history))
        return Plan("not_found", direct_answer=NO_DOCUMENTS_ANSWER)

    document_id = request.document_id
    if document_id and all(d["document_id"] != document_id for d in documents):
        return Plan("not_found", direct_answer=(
            "The selected document is no longer available. "
            "Choose another one in the Document Manager or upload it again."))

    # A file named in the question acts like selecting it.
    question = request.query
    if not document_id:
        named = find_named_document(request.query, documents)
        if named:
            document_id = named["document_id"]
            question = named["remaining_query"]

    if is_summary_query(question):
        if document_id:
            return _plan_summary(request, [document_id])
        # Copies of one file count once; documents are listed newest first.
        distinct = list({d["file_name"]: d["document_id"] for d in reversed(documents)}.values())
        distinct.reverse()
        if wants_all_documents(question):
            return _plan_summary(request, distinct[:MAX_SUMMARY_DOCUMENTS])
        return _plan_summary(request, distinct[:1])

    text = search_text(request.query, request.history)
    if by_user:
        found = search_user_docs(text, request.owner_id, request.top_k, document_id)
    else:
        found = search(text, request.top_k, document_id)
    chunks = fit_ranked(found["results"])

    if request.mode == "hybrid":
        messages = build_hybrid_prompt(request.query, chunks, request.history)
    elif chunks:
        messages = build_prompt(request.query, chunks, request.history)
    else:
        return Plan("not_found", direct_answer=NOT_FOUND_ANSWER)

    return Plan(
        request.mode if chunks else "ai",
        messages=messages, citations=build_citations(chunks), chunks_used=len(chunks),
    )


def _finish(plan: Plan, answer: str) -> tuple[list, str]:
    """Citations and source label that match what the answer really used."""
    cited = cited_only(answer, plan.citations)
    if plan.answer_source == "documents":
        if answer.strip().replace("’", "'").startswith(NOT_FOUND_ANSWER.rstrip(".")) and not cited:
            return [], "not_found"
        # The model forgot to cite: show what it was given rather than nothing.
        return cited or plan.citations, "documents"
    if plan.answer_source == "hybrid" and not cited:
        return [], "ai"
    return cited, plan.answer_source


def _prepare(request: QueryRequest) -> Plan:
    if not request.query.strip():
        raise HTTPException(status_code=400, detail="Query cannot be empty.")
    try:
        return _plan_answer(request)
    except Exception:
        logger.exception("Could not prepare an answer")
        raise HTTPException(status_code=500, detail="The documents could not be searched.")


def _provider() -> str:
    return os.getenv("LLM_PROVIDER", "groq")


# ── Health ─────────────────────────────────────────────────────
@router.get("/health", response_model=HealthResponse)
def health():
    """Check if the API and database are running."""
    return {
        "status":           "ok",
        "version":          VERSION,
        "provider":         _provider(),
        "model":            os.getenv("LLM_MODEL", DEFAULT_MODEL),
        "llm_configured":   bool(os.getenv("GROQ_API_KEY")),
        "collection_stats": get_collection_stats()
    }


# ── Query ──────────────────────────────────────────────────────
@router.post("/query", response_model=QueryResponse)
def query(request: QueryRequest):
    """Ask a question and get an AI-generated answer."""
    plan = _prepare(request)
    try:
        answer = plan.direct_answer or generate(plan.messages)
    except LLMError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e))

    citations, answer_source = _finish(plan, answer)
    return {
        "query":         request.query,
        "answer":        answer,
        "citations":     citations,
        "chunks_used":   plan.chunks_used,
        "provider":      _provider(),
        "answer_source": answer_source,
    }


# ── Query (Streaming) ──────────────────────────────────────────
@router.post("/query/stream")
def query_stream(request: QueryRequest):
    """
    Same as /query but streams the answer as it is written.
    Ends with STREAM_METADATA_MARKER + JSON, which holds the citations, the
    answer source, and an error message if the answer broke off.
    """
    plan = _prepare(request)

    if plan.direct_answer:
        pieces = iter([plan.direct_answer])
    else:
        pieces = generate_stream(plan.messages)

    # Wait for the first piece before responding, so that failures such as a
    # rate limit get a real HTTP error status.
    try:
        first = next(pieces)
    except LLMError as e:
        raise HTTPException(status_code=e.status_code, detail=str(e))

    # A plain generator: Starlette runs it in a thread, so a slow answer does
    # not block other requests.
    def stream():
        answer, error = first, None
        yield first
        try:
            for piece in pieces:
                answer += piece
                yield piece
        except LLMError as e:
            error = str(e)
        citations, answer_source = _finish(plan, answer)
        yield STREAM_METADATA_MARKER + json.dumps({
            "citations": citations, "answer_source": answer_source, "error": error,
        })

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ── Ingest ─────────────────────────────────────────────────────
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "20"))


# A plain `def` so FastAPI runs it in a worker thread: parsing and embedding
# are slow and would otherwise freeze every other request.
@router.post("/ingest", response_model=IngestResponse)
def ingest(file: UploadFile = File(...)):
    """Upload and index a document (PDF or DOCX)."""
    # Keep only the last path part: the client controls this name.
    file_name = re.split(r"[\\/]", file.filename or "")[-1].strip()
    extension = os.path.splitext(file_name)[1].lower()
    if extension not in (".pdf", ".docx"):
        raise HTTPException(
            status_code=400,
            detail="Unsupported file type. Please upload a PDF or DOCX file.",
        )

    contents = file.file.read(MAX_UPLOAD_MB * 1024 * 1024 + 1)
    if not contents:
        raise HTTPException(status_code=400, detail="This file is empty.")
    if len(contents) > MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(
            status_code=413, detail=f"File must be smaller than {MAX_UPLOAD_MB} MB."
        )

    # A unique temp name, so simultaneous uploads cannot overwrite each other.
    with tempfile.TemporaryDirectory(prefix="vexadoc_") as folder:
        path = os.path.join(folder, f"upload{extension}")
        with open(path, "wb") as f:
            f.write(contents)
        try:
            return save_document(
                ingest_document(path, source_type="admin", file_name=file_name)
            )
        except DocumentError as e:
            raise HTTPException(status_code=422, detail=str(e))
        except Exception:
            logger.exception("Ingestion failed for %s", file_name)
            raise HTTPException(
                status_code=500, detail="The document could not be processed."
            )


# ── List Documents ─────────────────────────────────────────────
@router.get("/documents", response_model=list[DocumentResponse])
def get_documents():
    """List all documents currently indexed in Vexadoc."""
    try:
        return list_documents()
    except Exception:
        logger.exception("Could not list documents")
        raise HTTPException(status_code=500, detail="The documents could not be listed.")


# ── Delete Document ────────────────────────────────────────────
@router.delete("/documents/{document_id}", response_model=DeleteResponse)
def remove_document(document_id: str):
    """Delete a document and all its chunks from the database."""
    try:
        return delete_document(document_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Document not found.")
    except Exception:
        logger.exception("Could not delete %s", document_id)
        raise HTTPException(status_code=500, detail="The document could not be deleted.")