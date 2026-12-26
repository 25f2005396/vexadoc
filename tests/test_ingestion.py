import fitz
import pytest

from ingestion.chunker import chunk_text
from ingestion.parser import DocumentError, parse_file


def upload(api, path, name=None):
    with open(path, "rb") as f:
        return api.post("/ingest", files={"file": (name or path, f)})


def test_pdf_keeps_page_numbers_and_skips_blank_pages(make_pdf):
    pages = parse_file(make_pdf(["First page.", "", "Third page."]))["pages"]
    assert [p["page_number"] for p in pages] == [1, 3]


def test_docx_tables_are_read_in_order_with_their_headers(budget_docx):
    page = parse_file(budget_docx)["pages"][0]
    assert page["page_number"] is None
    assert page["text"].splitlines() == [
        "Project Atlas budget.",
        "Category | Planned | Owner",
        "Category: Testing | Planned: 96,500 | Owner: Lena Fischer",
        "End of budget.",
    ]


def test_chunks_respect_the_limit_and_lose_nothing():
    text = " ".join(f"Sentence number {i} has exactly seven words." for i in range(200))
    chunks = chunk_text(text, 50, 10)
    assert all(len(c.split()) <= 50 for c in chunks)
    joined = " ".join(chunks)
    assert all(f"number {i} has" in joined for i in range(200))
    assert all(c.endswith(".") for c in chunks)


def test_text_without_punctuation_is_still_split():
    words = [f"w{i}" for i in range(450)]
    chunks = chunk_text(" ".join(words), 180, 30)
    assert [len(c.split()) for c in chunks] == [180, 180, 90]
    assert " ".join(chunks).split() == words


def test_default_chunks_fit_the_embedding_model():
    from ingestion.embedder import _get_model
    text = "Employees receive paid annual leave according to the company policy handbook. " * 80
    model = _get_model()
    longest = max(len(model.tokenizer(c)["input_ids"]) for c in chunk_text(text))
    assert longest <= model.max_seq_length


def test_invalid_overlap_is_rejected():
    with pytest.raises(ValueError):
        chunk_text("some text", 50, 50)


def test_uploading_the_same_file_twice_does_not_duplicate_it(api, make_pdf):
    path = make_pdf(["The notice period is two months."])
    first, second = upload(api, path, "a.pdf"), upload(api, path, "b.pdf")
    assert first.status_code == second.status_code == 200
    documents = api.get("/documents").json()
    assert [d["file_name"] for d in documents] == ["b.pdf"]
    assert api.get("/health").json()["collection_stats"]["total_chunks"] == 1


def test_upload_name_cannot_escape_its_folder(api, make_pdf):
    response = upload(api, make_pdf(["Hello there."]), "../../evil.pdf")
    assert response.json()["file_name"] == "evil.pdf"


def test_bad_uploads_explain_the_problem(api, make_pdf, tmp_path):
    scanned = upload(api, make_pdf([""]))
    assert scanned.status_code == 422 and "OCR" in scanned.json()["detail"]

    locked = make_pdf(["secret"], "locked.pdf", encryption=fitz.PDF_ENCRYPT_AES_256,
                      user_pw="u", owner_pw="o")
    assert "password" in upload(api, locked).json()["detail"]

    for name, data, status in (("x.pdf", b"not a pdf", 422), ("x.docx", b"nope", 422),
                               ("x.pdf", b"", 400), ("x.txt", b"hi", 400)):
        path = tmp_path / name
        path.write_bytes(data)
        assert upload(api, str(path)).status_code == status


def test_delete(api, make_pdf):
    document_id = upload(api, make_pdf(["Some text."])).json()["document_id"]
    assert api.delete(f"/documents/{document_id}").status_code == 200
    assert api.get("/documents").json() == []
    assert api.delete(f"/documents/{document_id}").status_code == 404


def test_parser_rejects_other_types():
    with pytest.raises(DocumentError):
        parse_file("notes.txt")
