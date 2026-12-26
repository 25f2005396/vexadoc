"""
Vexadoc — Citations
One numbering for everything: the [Source N] the model sees in the prompt is
the same N shown in the Sources panel.
"""

import re

# Matches [Source 2], [Source 1, 3], [Sources 1 and 3], [Source 1, Source 3]
_CITATION = re.compile(r"\[\s*sources?\b([^\]\[]*)\]", re.IGNORECASE)


def group_sources(chunks: list[dict]) -> list[dict]:
    """
    Group chunks from the same page of the same document into one numbered
    source, in the order the chunks are ranked.
    """
    groups: dict[tuple, dict] = {}

    for chunk in chunks:
        meta = chunk.get("metadata") or {}
        # DOCX files have no page numbers; older uploads stored a fake "1".
        page = meta.get("page_number") if meta.get("file_type") != "docx" else None
        key = (meta.get("document_id") or meta.get("file_name"), page)

        source = groups.setdefault(key, {
            "source_number": len(groups) + 1,
            "file_name": meta.get("file_name", "Unknown"),
            "page_number": page,
            "similarity": chunk.get("similarity"),
            "document_id": meta.get("document_id"),
            "chunk_index": meta.get("chunk_index"),
            "chunks": [],
        })
        if chunk.get("similarity") is not None:
            source["similarity"] = max(source["similarity"] or 0.0, chunk["similarity"])
        source["chunks"].append(chunk)

    for source in groups.values():
        source["chunks"].sort(key=lambda c: (c.get("metadata") or {}).get("chunk_index") or 0)
    return list(groups.values())


def build_citations(chunks: list[dict]) -> list[dict]:
    """Citations for all given chunks, numbered as in the prompt."""
    return [
        {k: v for k, v in source.items() if k != "chunks"}
        for source in group_sources(chunks)
    ]


def cited_only(answer: str, citations: list[dict]) -> list[dict]:
    """Keep only the sources the answer actually refers to."""
    used = {
        int(n) for group in _CITATION.findall(answer) for n in re.findall(r"\d+", group)
    }
    return [c for c in citations if c["source_number"] in used]


def format_citations(citations: list[dict]) -> str:
    """Format citations as readable lines: [Source 1] sample.pdf — Page 3"""
    if not citations:
        return "No sources found."
    return "\n".join(
        f"[Source {c['source_number']}] {c['file_name']}"
        + (f" — Page {c['page_number']}" if c["page_number"] is not None else "")
        for c in citations
    )
