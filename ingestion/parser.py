"""
Vexadoc — Document Parser
Reads PDF and DOCX files and returns plain text.
"""

import fitz  # PyMuPDF


class DocumentError(ValueError):
    """The uploaded file itself is the problem. The message is safe to show users."""


def parse_pdf(file_path: str) -> dict:
    """Parse a PDF file into one text entry per non-empty page."""
    try:
        doc = fitz.open(file_path)
    except Exception as e:
        raise DocumentError("This PDF could not be opened. It may be damaged.") from e

    with doc:
        if doc.needs_pass:
            raise DocumentError(
                "This PDF is password-protected. Remove the password and upload it again."
            )

        pages = []
        for page_num, page in enumerate(doc):
            text = page.get_text().strip()
            if text:
                pages.append({"page_number": page_num + 1, "text": text})

        return {
            "pages": pages,
            "total_pages": len(doc),
            "file_path": file_path,
            "file_type": "pdf",
        }


def _table_lines(table) -> list[str]:
    """
    Render a table as text, repeating the header in every row so a row still
    makes sense when it is retrieved on its own:
        Category: Hardware | Planned: 420,000 | Owner: Tomas Berg
    """
    rows = []
    for row in table.rows:
        cells, previous = [], None
        for cell in row.cells:
            # A merged cell is returned once per column it spans.
            if cell._tc is previous:
                continue
            previous = cell._tc
            cells.append(" ".join(cell.text.split()))
        if any(cells):
            rows.append(cells)

    if len(rows) < 2:
        return [" | ".join(c for c in row if c) for row in rows]

    header, lines = rows[0], []
    # With two columns the first is usually a label, not a header row.
    use_header = len(header) > 2 and all(header)
    if not use_header:
        return [" | ".join(c for c in row if c) for row in rows]

    lines.append(" | ".join(header))
    for row in rows[1:]:
        if len(row) == len(header):
            lines.append(" | ".join(f"{h}: {c}" for h, c in zip(header, row) if c))
        else:
            lines.append(" | ".join(c for c in row if c))
    return lines


def parse_docx(file_path: str) -> dict:
    """
    Parse a DOCX file, keeping paragraphs and tables in document order.

    DOCX files do not store page numbers, so page_number is None rather than
    a made-up value that would end up in a citation.
    """
    from docx import Document
    from docx.table import Table

    try:
        doc = Document(file_path)
    except Exception as e:
        raise DocumentError("This DOCX file could not be opened. It may be damaged.") from e

    lines = []
    for block in doc.iter_inner_content():
        if isinstance(block, Table):
            lines.extend(_table_lines(block))
        elif block.text.strip():
            lines.append(block.text.strip())

    text = "\n".join(lines)
    return {
        "pages": [{"page_number": None, "text": text}] if text else [],
        "total_pages": 1,
        "file_path": file_path,
        "file_type": "docx",
    }


def parse_file(file_path: str) -> dict:
    """Auto-detect file type and parse accordingly. Supports: PDF, DOCX."""
    if file_path.lower().endswith(".pdf"):
        return parse_pdf(file_path)
    if file_path.lower().endswith(".docx"):
        return parse_docx(file_path)
    raise DocumentError("Unsupported file type. Please upload a PDF or DOCX file.")
