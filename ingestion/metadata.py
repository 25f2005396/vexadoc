"""
Vexadoc — Metadata Extractor
Captures information about each document for filtering,
search, and citation purposes.
"""

import hashlib
import os
import uuid
from datetime import datetime, UTC


def content_document_id(file_path: str, owner_id: str) -> str:
    """
    Derive the document ID from the file's content, so uploading the same file
    again replaces it instead of adding a duplicate that crowds search results.
    """
    with open(file_path, "rb") as f:
        digest = hashlib.file_digest(f, "sha256").hexdigest()
    return str(uuid.uuid5(uuid.NAMESPACE_OID, f"vexadoc:{owner_id}:{digest}"))


def extract_metadata(file_path: str, parsed_doc: dict, file_name: str | None = None) -> dict:
    """
    Build a metadata dict for a document.
    This gets stored alongside every chunk in the database.

    Args:
        file_path:  Path to the file on disk
        parsed_doc: Output from parser.parse_file()
        file_name:  Original name to display, if the file on disk is a temp copy
    """
    file_name = file_name or os.path.basename(file_path)

    return {
        "file_name": file_name,
        "file_path": file_path,
        "file_type": os.path.splitext(file_name)[1].lower().lstrip("."),
        "file_size_kb": round(os.path.getsize(file_path) / 1024, 2),
        "total_pages": parsed_doc.get("total_pages", 1),
        "uploaded_at": datetime.now(UTC).isoformat(),
    }
