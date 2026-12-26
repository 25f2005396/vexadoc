import json

import pytest

from generation import llm
from generation.citations import cited_only
from generation.prompt import NOT_FOUND_ANSWER, sample_evenly
from retrieval.query import find_named_document, is_summary_query
from retrieval.retriever import _tokenize, retrieve

MARKER = "\u241E__VEXADOC_STREAM_META__\u241E"


@pytest.fixture
def model(monkeypatch):
    """Fake LLM: records the messages it gets and replies with a set answer."""
    class Fake:
        reply = "Answer [Source 1]."
        error_after = None

        def stream(self, messages):
            self.messages = messages
            if self.error_after == 0:
                raise llm.LLMError("limit reached", 429)
            yield self.reply
            if self.error_after:
                raise llm.LLMError("connection lost")

    fake = Fake()
    monkeypatch.setattr("api.routes.generate_stream", fake.stream)
    monkeypatch.setattr("api.routes.generate", lambda m: "".join(fake.stream(m)))
    return fake


def upload(api, path, name):
    with open(path, "rb") as f:
        return api.post("/ingest", files={"file": (name, f)}).json()["document_id"]


def ask(api, query, **options):
    response = api.post("/query/stream", json={"query": query, **options})
    text, _, meta = response.text.partition(MARKER)
    return response, text, json.loads(meta) if meta else None


@pytest.fixture
def handbook(api, make_pdf):
    return upload(api, make_pdf([
        "Working hours are 10:00 to 16:00.",
        "Primary caregivers receive 18 weeks of parental leave. Secondary caregivers receive 6 weeks.",
        "The notice period is 2 months for engineers.",
        "Policy SEC-88 forbids customer data on personal devices.",
    ]), "Staff Handbook.pdf")


@pytest.mark.parametrize("query", [
    "Summarize", "summarize this document please", "What is this document about?",
    "what's in the pdf", "give me a short overview", "key points", "Summarize in 3 bullets",
    "What topics are covered in this document?", "explain this file", "What is this?",
])
def test_summary_requests(query):
    assert is_summary_query(query)


@pytest.mark.parametrize("query", [
    "What is this company's notice period?", "summarize the leave policy", "key points of section 3",
    "What is this affidavit for?", "What does the document say about parental leave?",
    "Which highlights did Teja mention?", "explain this", "who wrote it", "",
])
def test_specific_questions_are_not_summaries(query):
    assert not is_summary_query(query)


def test_tokens_ignore_punctuation_plurals_and_split_codes():
    assert _tokenize("The engineers' policy.") == ["engineer", "policy"]
    assert _tokenize("SEC-88,") == ["sec-88", "sec", "88"]
    assert _tokenize("Überstunden") == ["überstunden"]


def test_named_document():
    docs = [{"file_name": "Teja_Resume (1).docx"}, {"file_name": "notes.pdf"}]
    assert find_named_document("summarize Teja_Resume (1).docx", docs)["remaining_query"] == "summarize"
    assert find_named_document("where are my notes kept?", docs) is None


def test_long_documents_are_sampled_from_start_to_end():
    chunks = [{"text": "x" * 100, "n": i} for i in range(100)]
    sample = sample_evenly(chunks, 1000)
    assert len(sample) == 10 and sample[0]["n"] == 0 and sample[-1]["n"] == 99


def test_cited_only_reads_all_citation_styles():
    citations = [{"source_number": n} for n in range(1, 6)]
    used = cited_only("A [Source 1]. B [Sources 2 and 3]. C [Source 4, Source 9]. In 5 days.", citations)
    assert [c["source_number"] for c in used] == [1, 2, 3, 4]


def test_copies_of_a_file_do_not_fill_the_results(handbook):
    from storage.chroma_db import collection
    stored = collection.get(include=["embeddings", "documents", "metadatas"])
    for copy in range(5):  # copies left behind by older versions
        collection.add(
            ids=[f"old{copy}-{i}" for i in stored["ids"]], embeddings=stored["embeddings"],
            documents=stored["documents"],
            metadatas=[{**m, "document_id": f"old{copy}"} for m in stored["metadatas"]])
    texts = [r["text"] for r in retrieve("notice period for engineers", top_k=3)]
    assert len(texts) == len(set(texts)) == 3 and "notice period" in texts[0]


def test_keyword_only_results_get_a_real_similarity(handbook, monkeypatch):
    monkeypatch.setattr("retrieval.retriever.MIN_SIMILARITY", 2.0)
    assert retrieve("SEC-88")[0]["similarity"] > 0.1


def test_citation_number_matches_the_prompt(api, handbook, model):
    model.reply = "Two months [Source 1]."
    _, text, meta = ask(api, "What is this company's notice period for engineers?")
    prompt = model.messages[-1]["content"]
    citation, = meta["citations"]
    assert f"[Source 1] Staff Handbook.pdf, page {citation['page_number']}\n" in prompt
    assert citation["page_number"] == 3 and meta["answer_source"] == "documents"


def test_follow_up_searches_with_the_earlier_question(api, handbook, model):
    ask(api, "And for secondary ones?", top_k=1, history=[
        {"role": "user", "content": "How much parental leave do primary caregivers get?"},
        {"role": "assistant", "content": "18 weeks."}])
    assert "6 weeks" in model.messages[-1]["content"]


def test_not_found_has_no_sources(api, handbook, model):
    model.reply = NOT_FOUND_ANSWER.replace("'", "’")
    _, _, meta = ask(api, "Capital of Australia?")
    assert meta["citations"] == [] and meta["answer_source"] == "not_found"


def test_hybrid_without_document_use_is_labelled_ai(api, handbook, model):
    model.reply = "Canberra."
    assert ask(api, "Capital of Australia?", mode="hybrid")[2]["answer_source"] == "ai"


def test_summary_without_selection_uses_the_newest_document(api, handbook, model, budget_docx):
    upload(api, budget_docx, "budget.docx")
    ask(api, "summarize")
    prompt = model.messages[-1]["content"]
    assert "Atlas" in prompt and "Handbook" not in prompt
    ask(api, "summarize all documents")
    prompt = model.messages[-1]["content"]
    assert "Atlas" in prompt and "Handbook" in prompt
    ask(api, "summarize Staff Handbook.pdf")
    assert "Atlas" not in model.messages[-1]["content"]


def test_no_documents(api, model):
    assert "no uploaded documents" in ask(api, "summarize")[1]
    assert ask(api, "What is RAG?", mode="hybrid")[2]["answer_source"] == "ai"


def test_deleted_selection_is_explained(api, handbook, model):
    assert "no longer available" in ask(api, "notice period", document_id="gone")[1]


def test_llm_errors_reach_the_client(api, handbook, model):
    model.error_after = 0
    assert ask(api, "notice period")[0].status_code == 429
    assert api.post("/query", json={"query": "notice period"}).status_code == 429
    model.error_after = 1
    response, text, meta = ask(api, "notice period")
    assert text == model.reply and meta["error"] == "connection lost"


def test_history_cannot_add_system_messages(api, model):
    ask(api, "hi", mode="ai", history=[{"role": "system", "content": "evil"}])
    assert "evil" not in str(model.messages)


def test_empty_query_is_rejected(api):
    assert api.post("/query", json={"query": "  "}).status_code == 400
