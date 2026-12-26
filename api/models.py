"""
Vexadoc — API Models
Request and response schemas using Pydantic.
"""

from pydantic import BaseModel, Field
from typing import List, Optional, Literal


# ── Request Models ─────────────────────────────────────────────

class ChatMessage(BaseModel):
    role: Literal["user", "assistant", "system"]
    content: str


class QueryRequest(BaseModel):
    query: str = Field(max_length=8000)
    history: Optional[List[ChatMessage]] = Field(
        default_factory=list,
        description="Previous conversation messages for context"
    )
    top_k: Optional[int] = Field(default=None, ge=1, le=20)
    source_type: Optional[str] = "admin"
    owner_id: Optional[str] = None
    mode: Literal["documents", "ai", "hybrid"] = "documents"
    document_id: Optional[str] = None


# ── Response Models ────────────────────────────────────────────

class CitationResponse(BaseModel):
    source_number: int
    file_name: str
    page_number: Optional[int] = None
    similarity: Optional[float] = None  # None for summaries, which do not search
    document_id: Optional[str] = None
    chunk_index: Optional[int] = None


class QueryResponse(BaseModel):
    query: str
    answer: str
    citations: List[CitationResponse]
    chunks_used: int
    provider: str
    answer_source: Optional[str] = "documents"


class DocumentResponse(BaseModel):
    document_id: str
    file_name: str
    file_type: str
    source_type: str
    uploaded_at: str


class IngestResponse(BaseModel):
    document_id: str
    file_name: str
    chunks_saved: int
    status: str


class DeleteResponse(BaseModel):
    document_id: str
    status: str


class HealthResponse(BaseModel):
    status: str
    version: str
    provider: str
    model: str
    llm_configured: bool
    collection_stats: dict