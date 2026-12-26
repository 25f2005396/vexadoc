"""
Vexadoc — Text Chunker
Splits long text into overlapping chunks ready for embedding.

all-MiniLM-L6-v2 reads at most 256 tokens (about 180 English words) and
silently ignores the rest, so chunks must stay below that or the end of each
chunk cannot be found by semantic search.
"""

import re

DEFAULT_CHUNK_SIZE = 180
DEFAULT_OVERLAP = 30

# Break after sentence punctuation or at a line break, keeping the separator.
_UNIT = re.compile(r".+?(?:[.!?](?=\s)\s*|\n+|$)", re.DOTALL)


def _split_units(text: str, chunk_size: int) -> list[str]:
    """Split into sentences/lines; hard-split any unit longer than a chunk."""
    units = []
    for unit in _UNIT.findall(text):
        words = unit.split()
        if not words:
            continue
        if len(words) <= chunk_size:
            units.append(unit)
        else:
            units.extend(
                " ".join(words[i:i + chunk_size]) + " "
                for i in range(0, len(words), chunk_size)
            )
    return units


def chunk_text(
    text: str,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_OVERLAP,
) -> list[str]:
    """
    Split text into chunks of at most chunk_size words, on sentence or line
    boundaries. Up to `overlap` words of whole sentences are repeated between
    neighbouring chunks.
    """
    if chunk_size < 1:
        raise ValueError("chunk_size must be at least 1.")
    if not 0 <= overlap < chunk_size:
        raise ValueError("overlap must be at least 0 and smaller than chunk_size.")

    chunks: list[str] = []
    current: list[str] = []
    count = 0

    for unit in _split_units(text, chunk_size):
        size = len(unit.split())

        if current and count + size > chunk_size:
            chunks.append("".join(current).strip())

            # Carry trailing sentences over, only if the new unit still fits.
            carried, carried_count = [], 0
            for previous in reversed(current):
                n = len(previous.split())
                if carried_count + n > overlap or carried_count + n + size > chunk_size:
                    break
                carried.insert(0, previous)
                carried_count += n
            current, count = carried, carried_count

        current.append(unit)
        count += size

    if current:
        chunks.append("".join(current).strip())
    return chunks


def chunk_document(
    parsed_doc: dict,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    overlap: int = DEFAULT_OVERLAP,
) -> list[dict]:
    """
    Chunk an entire parsed document (output from parser.py).
    Preserves page number in each chunk for citation later.
    """
    all_chunks = []
    for page in parsed_doc["pages"]:
        for text in chunk_text(page["text"], chunk_size, overlap):
            all_chunks.append({
                "chunk_index": len(all_chunks),
                "page_number": page["page_number"],
                "text": text,
            })
    return all_chunks
