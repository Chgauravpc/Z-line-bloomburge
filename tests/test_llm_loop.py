"""Tests for the hand-rolled OpenRouter tool loop in server/llm.py.

These exist because the loop replaced the anthropic SDK's tool_runner, and the parts it
now owns by hand -- transcript accumulation and tool_call_id matching -- fail as an opaque
HTTP 400 from the provider rather than as a local error. A test is the only cheap way to
see that breakage.

Everything here is offline: server/llm.py keeps a module-level `_session`, which is the
monkeypatch seam (the same seam sec_client.py has). No API key, no network.
"""

import json

import pytest

from server import llm


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


class FakeSession:
    """Replays a scripted list of responses and records every request body it was sent."""

    def __init__(self, responses):
        self._responses = list(responses)
        self.requests = []

    def post(self, url, headers=None, json=None, timeout=None):
        self.requests.append(json)
        if not self._responses:
            raise AssertionError("FakeSession ran out of scripted responses")
        return self._responses.pop(0)


def _assistant_tool_call(call_id, name, arguments):
    return FakeResponse({
        "choices": [{
            "message": {
                "role": "assistant",
                "content": None,
                "tool_calls": [{
                    "id": call_id,
                    "type": "function",
                    "function": {"name": name, "arguments": arguments},
                }],
            }
        }]
    })


def _assistant_text(text):
    return FakeResponse({
        "choices": [{"message": {"role": "assistant", "content": text}}]
    })


@pytest.fixture
def patched_session(monkeypatch):
    def _install(responses):
        fake = FakeSession(responses)
        monkeypatch.setattr(llm, "_session", fake)
        monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
        return fake
    return _install


def test_two_turn_tool_exchange(patched_session):
    """The core contract: model asks for a tool, we run it, feed the result back, and the
    model answers. Asserts the transcript is accumulated in the exact shape the API
    validates -- assistant-with-tool_calls first, then a tool message carrying the
    matching tool_call_id."""
    fake = patched_session([
        _assistant_tool_call("call_abc", "get_quote", '{"ticker": "AAPL"}'),
        _assistant_text("AAPL is at 250."),
    ])

    messages = [{"role": "user", "content": "price of AAPL?"}]
    answer = llm.run_tools(
        messages,
        tools=[{"type": "function", "function": {"name": "get_quote"}}],
        tool_fns={"get_quote": lambda ticker: f"{ticker}=250"},
    )

    assert answer == "AAPL is at 250."

    # Transcript: user, assistant(tool_calls), tool, and nothing else.
    assert [m["role"] for m in messages] == ["user", "assistant", "tool"]

    assistant = messages[1]
    assert assistant["tool_calls"][0]["id"] == "call_abc", "assistant msg must be verbatim"

    tool_msg = messages[2]
    assert tool_msg["tool_call_id"] == "call_abc", "tool result must match the call id"
    assert tool_msg["content"] == "AAPL=250"

    # The second request must carry the full transcript, or the provider 400s.
    assert len(fake.requests) == 2
    assert len(fake.requests[1]["messages"]) == 3


def test_malformed_tool_arguments_do_not_raise(patched_session):
    """Models occasionally emit invalid JSON in `arguments`. That must be fed back to the
    model as an error string, not raised -- raising would kill the whole request."""
    patched_session([
        _assistant_tool_call("call_bad", "get_quote", "{not valid json"),
        _assistant_text("Sorry, retrying."),
    ])

    messages = [{"role": "user", "content": "price?"}]
    answer = llm.run_tools(
        messages, tools=[], tool_fns={"get_quote": lambda ticker: "unused"},
    )

    assert answer == "Sorry, retrying."
    assert "error running get_quote" in messages[2]["content"]


def test_raising_tool_is_reported_not_propagated(patched_session):
    """A tool that raises should surface to the model as text, same as bad arguments."""
    def boom(ticker):
        raise ValueError("cache is cold")

    patched_session([
        _assistant_tool_call("call_raise", "get_quote", '{"ticker": "AAPL"}'),
        _assistant_text("Data unavailable."),
    ])

    messages = [{"role": "user", "content": "price?"}]
    answer = llm.run_tools(messages, tools=[], tool_fns={"get_quote": boom})

    assert answer == "Data unavailable."
    assert "cache is cold" in messages[2]["content"]


def test_unknown_tool_name_is_handled(patched_session):
    """The model can hallucinate a tool that does not exist."""
    patched_session([
        _assistant_tool_call("call_ghost", "get_weather", "{}"),
        _assistant_text("I cannot do that."),
    ])

    messages = [{"role": "user", "content": "weather?"}]
    answer = llm.run_tools(messages, tools=[], tool_fns={"get_quote": lambda ticker: "x"})

    assert answer == "I cannot do that."
    assert "unknown tool get_weather" in messages[2]["content"]


def test_max_rounds_bounds_the_loop(patched_session):
    """An unbounded agent loop against a metered API is an unbounded bill. A model that
    only ever calls tools must terminate, returning None rather than looping forever."""
    fake = patched_session([
        _assistant_tool_call(f"call_{i}", "get_quote", '{"ticker": "AAPL"}')
        for i in range(10)
    ])

    messages = [{"role": "user", "content": "loop forever"}]
    answer = llm.run_tools(
        messages, tools=[], tool_fns={"get_quote": lambda ticker: "250"}, max_rounds=3,
    )

    assert answer is None
    assert len(fake.requests) == 3, "must stop at max_rounds, not keep paying"


def test_rate_limit_raises_for_backoff(patched_session):
    """429 is the one error that propagates -- callers back off rather than treating it as
    a permanent failure. Mirrors sec_client's SECRateLimitError contract."""
    patched_session([FakeResponse({}, status_code=429)])

    with pytest.raises(llm.LLMRateLimitError):
        llm.run_tools([{"role": "user", "content": "hi"}], tools=[], tool_fns={})


def test_http_200_with_error_envelope_is_a_failure(patched_session):
    """OpenRouter returns HTTP 200 with an {"error": ...} body when the upstream provider
    fails. Checking the status code alone would treat that as success."""
    patched_session([FakeResponse({"error": {"message": "upstream provider down"}})])

    answer = llm.run_tools([{"role": "user", "content": "hi"}], tools=[], tool_fns={})
    assert answer is None


def test_missing_choices_is_a_failure(patched_session):
    """A malformed response body must degrade to None, not raise a KeyError."""
    patched_session([FakeResponse({"id": "x"})])

    answer = llm.run_tools([{"role": "user", "content": "hi"}], tools=[], tool_fns={})
    assert answer is None


def test_system_prompt_reaches_the_request(patched_session):
    """The system prompt moved from a top-level kwarg (Anthropic) to a role:system message
    (OpenAI shape). Dropping it does not error -- it just makes the assistant generic --
    so it is pinned here."""
    fake = patched_session([_assistant_text("ok")])

    llm.run_tools(
        [{"role": "system", "content": "You are Z-Line Copilot."},
         {"role": "user", "content": "hi"}],
        tools=[], tool_fns={},
    )

    sent = fake.requests[0]["messages"]
    assert sent[0]["role"] == "system"
    assert "Z-Line Copilot" in sent[0]["content"]
