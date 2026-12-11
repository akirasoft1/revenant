"""Tests for agent._summarize_llm_error — single-line LLM error formatter."""
from src.agent import _summarize_llm_error


class _FakeClientError(Exception):
    """Mimics google.genai.errors.ClientError surface area: code + status."""
    def __init__(self, code, status, message):
        super().__init__(message)
        self.code = code
        self.status = status


def test_summarizes_googlegenai_404_compactly():
    e = _FakeClientError(404, "NOT_FOUND", "Model 'gemini-3-flash' not found")
    out = _summarize_llm_error(e, model_spec="gemini-3-flash")
    assert "model=gemini-3-flash" in out
    assert "status=404" in out
    assert "reason=NOT_FOUND" in out
    assert "_FakeClientError" in out


def test_long_first_line_is_kept_in_full():
    """Never truncate log messages: a 200-char cap cut Claude's 400 diagnosis
    ("...The block is bound to a different conversation... starting at
    messages.N") off exactly where it named the cause (2026-12-10)."""
    tail = "starting at `messages.2`."
    e = Exception("x" * 500 + tail)
    out = _summarize_llm_error(e, model_spec="m")
    assert out.endswith(tail)
    assert "x" * 500 in out


def test_only_first_line_kept():
    e = Exception("first line\nstack frame 1\nstack frame 2")
    out = _summarize_llm_error(e, model_spec="m")
    assert "first line" in out
    assert "stack frame" not in out


def test_unknown_error_shape_still_summarized():
    e = ValueError("malformed input")
    out = _summarize_llm_error(e, model_spec="openai/gpt-6-luna")
    assert "model=openai/gpt-6-luna" in out
    assert "ValueError" in out
    assert "malformed input" in out


def test_json_body_opening_on_the_first_line_is_kept_whole():
    """litellm's OpenAI errors read 'OpenAIException - {' and put the JSON
    body (type, code, message) on the following lines; first-line-only kept
    just '{', hiding whether a 429 was rate limiting or exhausted quota."""
    e = Exception('RateLimitError: OpenAIException - {\n  "error": {\n    "code": "rate_limit_exceeded",\n'
                  '    "message": "Rate limit reached for gpt-6.2-sol on tokens per min"\n  }\n}')
    out = _summarize_llm_error(e, model_spec="m")
    assert "rate_limit_exceeded" in out and "tokens per min" in out
    assert "\n" not in out
