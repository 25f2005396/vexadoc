"""
Vexadoc — Query Understanding
Decides what to search for. Plain rules, so it costs no extra LLM request.
"""

import re

_DOCUMENT_WORDS = {
    "document", "documents", "doc", "docs", "file", "files", "pdf", "pdfs", "docx",
    "content", "contents",
}
_SUMMARY_WORDS = {
    "summarize", "summarise", "summarizing", "summary", "summaries", "overview", "gist",
    "tldr", "takeaway", "takeaways", "highlights",
}
_POINT_WORDS = {"points", "point", "topics", "information", "details", "ideas"}
_POINT_QUALIFIERS = {"key", "main", "important", "major", "covered"}
_DESCRIBE_WORDS = {
    "explain", "describe", "analyze", "analyse", "review", "read", "tell", "what", "whats",
    "contain", "contains", "cover", "covers", "about",
}
# Words that do not name a topic. If anything else is left in the question, it
# asks about something specific and must go through search instead.
_FILLER = _DOCUMENT_WORDS | _SUMMARY_WORDS | _POINT_WORDS | _POINT_QUALIFIERS | _DESCRIBE_WORDS | set(
    """a an the this that these those my our your all every each both of in on for from to with and
    is are was does do did can could would will you i me us we it its s please give provide write
    create make generate show list get want need uploaded entire whole complete full overall
    short brief quick detailed simple concise long say says talk talks include includes included
    given go through there here have has hi hello hey just now again briefly quickly shortly
    line lines sentence sentences word words bullet bullets paragraph paragraphs one two three
    four five six seven eight nine ten""".split()
)

_REFERS_BACK = set(
    """it its they them their theirs that those these this he him his she her hers one ones
    same former latter above previous other others another else more""".split()
)
_CONTINUES = ("and ", "also ", "but ", "so ", "or ", "what about", "how about", "why", "then ")
_QUESTION_WORDS = set(
    """a an the is are was were do does did what which who whom when where why how much many of
    in on for to and or about can could tell me explain give please""".split()
)


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", text.lower().replace("'", "").replace("’", ""))


def is_summary_query(query: str) -> bool:
    """
    True if the user wants an overview of a whole document.

    "What is this document about?" → True
    "What is this policy's notice period?" → False: it names a topic.
    """
    words = _words(query)
    unique = set(words)
    if not words or any(w not in _FILLER and not w.isdigit() for w in words):
        return False
    if unique & _SUMMARY_WORDS or (unique & _POINT_WORDS and unique & _POINT_QUALIFIERS):
        return True
    if unique & _DOCUMENT_WORDS and unique & _DESCRIBE_WORDS:
        return True
    return words in (["what", "is", "this"], ["whats", "this"], ["what", "is", "this", "about"],
                     ["whats", "this", "about"])


def wants_all_documents(query: str) -> bool:
    return bool(set(_words(query)) & {"documents", "docs", "files", "pdfs"})


def _is_follow_up(query: str) -> bool:
    words = _words(query)
    if query.strip().lower().startswith(_CONTINUES) or set(words) & _REFERS_BACK:
        return True
    return len([w for w in words if w not in _QUESTION_WORDS]) <= 1


def search_text(query: str, history: list | None) -> str:
    """
    Text to search with. A follow-up such as "and for secondary ones?" finds
    nothing by itself, so the questions it builds on are added.
    """
    if not _is_follow_up(query):
        return query

    parts = [query]
    questions = [m.content for m in (history or []) if m.role == "user" and m.content.strip()]
    for previous in reversed(questions[-3:]):
        parts.insert(0, previous[:500])
        if not _is_follow_up(previous):
            break
    return "\n".join(parts)


def find_named_document(query: str, documents: list[dict]) -> dict | None:
    """The document whose file name appears in the question, if exactly one does."""
    text = f" {' '.join(_words(query))} "
    matches = {}
    for document in documents:  # newest first
        stem = " ".join(_words(document["file_name"].rsplit(".", 1)[0]))
        full = " ".join(_words(document["file_name"]))
        for name in (full, stem):
            # Short or everyday names ("report") would match by accident.
            if len(name) >= 5 and (name == full or " " in name) and f" {name} " in text:
                matches.setdefault(document["file_name"], (document, name))
                break
    if len(matches) != 1:
        return None
    document, name = next(iter(matches.values()))
    return {**document, "remaining_query": text.replace(f" {name} ", " ").strip()}
