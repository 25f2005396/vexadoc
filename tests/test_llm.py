from types import SimpleNamespace as NS

import groq
import httpx
import pytest

from generation import llm


def api_error(kind, status):
    response = httpx.Response(status, request=httpx.Request("POST", "http://test"))
    return kind("provider details", response=response, body=None)


def chunk(text=None, finish=None):
    return NS(choices=[NS(delta=NS(content=text), finish_reason=finish)])


@pytest.fixture
def script(monkeypatch):
    """Script each model's behaviour: an exception to raise, or chunks to stream."""
    calls = []

    def install(**by_size):
        def fake(model, messages, retries):
            calls.append(model)
            result = by_size["big" if "120b" in model else "small"]
            if isinstance(result, Exception):
                raise result
            return iter(result)
        monkeypatch.setattr(llm, "_open_stream", fake)
        return calls
    return install


def test_citation_brackets_and_spaces_are_normalised(script):
    script(big=[chunk("24\u202fdays 【Source\u00a02】"), chunk(finish="stop")])
    assert llm.generate("q") == "24 days [Source 2]"


def test_rate_limit_switches_model(script):
    calls = script(big=api_error(groq.RateLimitError, 429), small=[chunk("ok")])
    assert llm.generate("q") == "ok"
    assert calls == ["openai/gpt-oss-120b", "openai/gpt-oss-20b"]


def test_empty_answer_switches_model(script):
    script(big=[chunk(finish="length")], small=[chunk("ok")])
    assert llm.generate("q") == "ok"


def test_bad_key_is_reported_without_a_second_call(script):
    calls = script(big=api_error(groq.AuthenticationError, 401), small=[chunk("no")])
    with pytest.raises(llm.LLMError, match="GROQ_API_KEY"):
        llm.generate("q")
    assert len(calls) == 1


def test_rate_limit_on_both_models_returns_429(script):
    error = api_error(groq.RateLimitError, 429)
    script(big=error, small=error)
    with pytest.raises(llm.LLMError) as caught:
        llm.generate("q")
    assert caught.value.status_code == 429
    assert "provider details" not in str(caught.value)


def test_no_model_switch_after_text_was_sent(script):
    def breaks():
        yield chunk("partial")
        raise api_error(groq.InternalServerError, 500)
    calls = script(big=breaks(), small=[chunk("other")])
    stream = llm.generate_stream("q")
    assert next(stream) == "partial"
    with pytest.raises(llm.LLMError):
        next(stream)
    assert len(calls) == 1


def test_cut_off_answers_say_so(script):
    script(big=[chunk("long"), chunk(finish="length")])
    assert "length limit" in llm.generate("q")
