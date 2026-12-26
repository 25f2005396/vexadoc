"""
Tests run against a temporary database and never call the real LLM.
These variables must be set before any Vexadoc module is imported.
"""
import os
import tempfile

os.environ["CHROMA_PATH"] = tempfile.mkdtemp(prefix="vexadoc_test_")
os.environ["GROQ_API_KEY"] = "test-key"
os.environ["LLM_MODEL"] = "openai/gpt-oss-120b"
os.environ["LLM_FALLBACK_MODEL"] = "openai/gpt-oss-20b"

import fitz  # noqa: E402
import pytest  # noqa: E402
from docx import Document  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture(scope="session")
def api():
    from api.main import app
    return TestClient(app)


@pytest.fixture(autouse=True)
def empty_database():
    from storage.chroma_db import collection
    ids = collection.get(include=[])["ids"]
    if ids:
        collection.delete(ids=ids)


@pytest.fixture
def make_pdf(tmp_path):
    def make(pages, name="sample.pdf", **save_options):
        doc = fitz.open()
        for text in pages:
            page = doc.new_page()
            page.insert_textbox(fitz.Rect(50, 50, 550, 800), text, fontsize=10)
        path = tmp_path / name
        doc.save(str(path), **save_options)
        return str(path)
    return make


@pytest.fixture
def budget_docx(tmp_path):
    doc = Document()
    doc.add_paragraph("Project Atlas budget.")
    table = doc.add_table(rows=0, cols=3)
    for row in (("Category", "Planned", "Owner"), ("Testing", "96,500", "Lena Fischer")):
        for cell, text in zip(table.add_row().cells, row):
            cell.text = text
    doc.add_paragraph("End of budget.")
    path = tmp_path / "budget.docx"
    doc.save(str(path))
    return str(path)
