"""
Vexadoc — Document Loader
Orchestrates the full ingestion pipeline:
parse → chunk → embed → return result

Usage:
    from ingestion.loader import ingest_document
    result = ingest_document("data/raw_docs/sample.pdf")
"""

import logging
import os
import time

from ingestion.chunker import DEFAULT_CHUNK_SIZE, DEFAULT_OVERLAP, chunk_document
from ingestion.embedder import embed_chunks
from ingestion.metadata import content_document_id, extract_metadata
from ingestion.parser import DocumentError, parse_file

logger = logging.getLogger("vexadoc.ingestion")


def ingest_document(
    file_path: str,
    source_type: str = "admin",
    owner_id: str | None = None,
    file_name: str | None = None,
) -> dict:
    """
    Run the full ingestion pipeline for a single document.

    Args:
        file_path:   Path to the PDF or DOCX file
        source_type: "admin" (pre-indexed) or "user" (uploaded in chat)
        owner_id:    User ID if source_type is "user", None for admin docs
        file_name:   Original file name, if file_path is a temporary copy

    Returns:
        {
            "metadata": { file info + source_type + owner_id + document_id },
            "chunks":   [ { chunk_index, page_number, text, embedding } ]
        }

    Raises:
        DocumentError: the file cannot be used; the message explains why.
    """
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"File not found: {file_path}")
    if source_type not in ("admin", "user"):
        raise ValueError("source_type must be 'admin' or 'user'")
    if source_type == "user" and not owner_id:
        raise ValueError("owner_id is required when source_type is 'user'")

    start = time.time()
    parsed = parse_file(file_path)

    metadata = extract_metadata(file_path, parsed, file_name)
    metadata["source_type"] = source_type
    metadata["owner_id"] = owner_id or "admin"
    metadata["document_id"] = content_document_id(file_path, metadata["owner_id"])

    chunks = chunk_document(
        parsed,
        int(os.getenv("CHUNK_SIZE", DEFAULT_CHUNK_SIZE)),
        int(os.getenv("CHUNK_OVERLAP", DEFAULT_OVERLAP)),
    )
    if not chunks:
        raise DocumentError(
            "No readable text was found in this file. It is probably a scan or "
            "made of images; run it through OCR first, then upload it again."
        )

    chunks = embed_chunks(chunks)
    logger.info(
        "Ingested %s: %d pages, %d chunks in %.1fs",
        metadata["file_name"], parsed["total_pages"], len(chunks), time.time() - start,
    )
    return {"metadata": metadata, "chunks": chunks}
