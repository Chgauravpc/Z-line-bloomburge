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

from server import db, llm

SUBJECT = "user:1"


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    # server.llm now charges every _post() to server.llm_budget, which is backed by
    # zlcg.db (server.ratelimit) rather than a process dict -- so every test in this file
    # that reaches run_tools needs its own database, or it would write to the real one.
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "llm_loop.db")
    db.init_db()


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
        # Snapshot the top-level keys at send time. The real requests lib serialises the
        # body immediately, but run_tools reuses one payload dict within a round (mutating
        # `model` to fail over) and rebuilds it across rounds, so recording the reference
        # would make every entry show the *last* model/tools. A shallow copy captures the
        # scalar keys (model) per call; `messages` intentionally stays a live reference so
        # transcript-length assertions still read the final state.
        self.requests.append(dict(json) if json is not None else None)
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
        subject=SUBJECT,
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
        messages, tools=[], tool_fns={"get_quote": lambda ticker: "unused"}, subject=SUBJECT,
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
    answer = llm.run_tools(messages, tools=[], tool_fns={"get_quote": boom}, subject=SUBJECT)

    assert answer == "Data unavailable."
    assert "cache is cold" in messages[2]["content"]


def test_unknown_tool_name_is_handled(patched_session):
    """The model can hallucinate a tool that does not exist."""
    patched_session([
        _assistant_tool_call("call_ghost", "get_weather", "{}"),
        _assistant_text("I cannot do that."),
    ])

    messages = [{"role": "user", "content": "weather?"}]
    answer = llm.run_tools(messages, tools=[], tool_fns={"get_quote": lambda ticker: "x"}, subject=SUBJECT)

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
        messages, tools=[], tool_fns={"get_quote": lambda ticker: "250"}, subject=SUBJECT,
        max_rounds=3,
    )

    assert answer is None
    assert len(fake.requests) == 3, "must stop at max_rounds, not keep paying"


def test_rate_limit_raises_for_backoff(patched_session):
    """429 is the one error that propagates -- callers back off rather than treating it as
    a permanent failure. Mirrors sec_client's SECRateLimitError contract."""
    patched_session([FakeResponse({}, status_code=429)])

    with pytest.raises(llm.LLMRateLimitError):
        llm.run_tools([{"role": "user", "content": "hi"}], tools=[], tool_fns={}, subject=SUBJECT)


def test_http_200_with_error_envelope_is_a_failure(patched_session):
    """OpenRouter returns HTTP 200 with an {"error": ...} body when the upstream provider
    fails. Checking the status code alone would treat that as success."""
    patched_session([FakeResponse({"error": {"message": "upstream provider down"}})])

    answer = llm.run_tools([{"role": "user", "content": "hi"}], tools=[], tool_fns={}, subject=SUBJECT)
    assert answer is None


def test_missing_choices_is_a_failure(patched_session):
    """A malformed response body must degrade to None, not raise a KeyError."""
    patched_session([FakeResponse({"id": "x"})])

    answer = llm.run_tools([{"role": "user", "content": "hi"}], tools=[], tool_fns={}, subject=SUBJECT)
    assert answer is None


def test_system_prompt_reaches_the_request(patched_session):
    """The system prompt moved from a top-level kwarg (Anthropic) to a role:system message
    (OpenAI shape). Dropping it does not error -- it just makes the assistant generic --
    so it is pinned here."""
    fake = patched_session([_assistant_text("ok")])

    llm.run_tools(
        [{"role": "system", "content": "You are Z-Line Copilot."},
         {"role": "user", "content": "hi"}],
        tools=[], tool_fns={}, subject=SUBJECT,
    )

    sent = fake.requests[0]["messages"]
    assert sent[0]["role"] == "system"
    assert "Z-Line Copilot" in sent[0]["content"]


# --- reliability fixes added 2026-07-20 -------------------------------------------------

def test_the_final_round_withholds_tools_so_the_model_must_answer():
    """Observed live: a question spent all six rounds calling tools, hit the bound, and
    returned None -- surfacing as COPILOT ERROR after six metered requests were already
    spent. Withholding the tools on the last round turns that request into an answer
    instead of a seventh tool call, at no extra cost."""
    import server.llm as llm_mod

    # A model that would call a tool forever if allowed to.
    responses = [_assistant_tool_call(f"c{i}", "t", "{}") for i in range(3)]
    responses.append(_assistant_text("answering with what I have"))
    fake = FakeSession(responses)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(llm_mod, "_session", fake)
        mp.setenv("OPENROUTER_API_KEY", "test-key")
        out = llm_mod.run_tools(
            [{"role": "user", "content": "q"}],
            [{"type": "function", "function": {"name": "t", "parameters": {}}}],
            {"t": lambda: "tool output"},
            subject=SUBJECT,
            max_rounds=4,
        )

    assert out == "answering with what I have", "a bounded loop must still produce an answer"
    assert "tools" in fake.requests[0], "tools are offered on ordinary rounds"
    assert "tools" not in fake.requests[-1], (
        "the final round must withhold tools, or the model can ask for another call it "
        "will never get to make"
    )


def test_a_connection_error_is_retried_once(monkeypatch):
    """A dropped connection says nothing about whether the request was valid. Not retrying
    turned a transient blip into a user-visible COPILOT ERROR."""
    import requests as requests_mod

    calls = {"n": 0}

    class FlakySession:
        requests = []

        def post(self, url, headers=None, json=None, timeout=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise requests_mod.ConnectionError("connection reset")
            return _assistant_text("recovered")

    monkeypatch.setattr(llm, "_session", FlakySession())
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")

    out = llm.run_tools([{"role": "user", "content": "q"}], [], {}, subject=SUBJECT)
    assert out == "recovered"
    assert calls["n"] == 2, "exactly one retry, not a retry storm"


def test_a_retry_that_also_fails_gives_up(monkeypatch):
    import requests as requests_mod

    calls = {"n": 0}

    class DeadSession:
        def post(self, url, headers=None, json=None, timeout=None):
            calls["n"] += 1
            raise requests_mod.ConnectionError("down")

    monkeypatch.setattr(llm, "_session", DeadSession())
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")

    assert llm.run_tools([{"role": "user", "content": "q"}], [], {}, subject=SUBJECT) is None
    assert calls["n"] == 2, "one attempt plus one retry, then stop"


def test_a_non_transport_error_is_not_retried(monkeypatch):
    """A malformed request fails identically on a second attempt -- retrying just spends
    another metered request to learn the same thing."""
    calls = {"n": 0}

    class BrokenSession:
        def post(self, url, headers=None, json=None, timeout=None):
            calls["n"] += 1
            raise TypeError("not JSON serialisable")

    monkeypatch.setattr(llm, "_session", BrokenSession())
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")

    assert llm.run_tools([{"role": "user", "content": "q"}], [], {}, subject=SUBJECT) is None
    assert calls["n"] == 1, "a bug in the request is not retried"


def test_a_retry_is_counted_against_the_daily_budget(monkeypatch):
    """The retry is a real outbound request and must be counted, or the budget guard
    silently under-counts exactly when the network is worst."""
    import requests as requests_mod
    from server import llm_budget

    llm_budget.reset()
    calls = {"n": 0}

    class FlakySession:
        def post(self, url, headers=None, json=None, timeout=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise requests_mod.Timeout("slow")
            return _assistant_text("ok")

    monkeypatch.setattr(llm, "_session", FlakySession())
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")

    llm.run_tools([{"role": "user", "content": "q"}], [], {}, subject=SUBJECT)
    assert llm_budget.used() == 2, "both the attempt and its retry are billable"
    llm_budget.reset()


def test_a_transient_upstream_502_is_retried_once(monkeypatch):
    """Observed live twice in one test session: OpenRouter returns HTTP 200 carrying
    {"error": {"code": 502, "message": "Upstream error from Nvidia: ResourceExhausted"}}
    when the free-tier provider is momentarily out of capacity. It is transient and
    unrelated to our request, but it surfaced as COPILOT ERROR."""
    fake = FakeSession([
        FakeResponse({"error": {"code": 502, "message": "Upstream error: ResourceExhausted"}}),
        _assistant_text("recovered"),
    ])
    monkeypatch.setattr(llm, "_session", fake)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")

    assert llm.run_tools([{"role": "user", "content": "q"}], [], {}, subject=SUBJECT) == "recovered"
    assert len(fake.requests) == 2


def test_a_permanent_upstream_error_is_not_retried(monkeypatch):
    """A bad model slug or malformed request fails identically on a second attempt."""
    fake = FakeSession([
        FakeResponse({"error": {"code": 400, "message": "not a valid model"}}),
    ])
    monkeypatch.setattr(llm, "_session", fake)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")

    assert llm.run_tools([{"role": "user", "content": "q"}], [], {}, subject=SUBJECT) is None
    assert len(fake.requests) == 1


def test_a_repeated_upstream_502_gives_up_rather_than_recursing(monkeypatch):
    fake = FakeSession([
        FakeResponse({"error": {"code": 502, "message": "down"}}),
        FakeResponse({"error": {"code": 502, "message": "still down"}}),
    ])
    monkeypatch.setattr(llm, "_session", fake)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")

    assert llm.run_tools([{"role": "user", "content": "q"}], [], {}, subject=SUBJECT) is None
    assert len(fake.requests) == 2, "exactly one retry, no recursion"


# --- model failover added 2026-07-21 ----------------------------------------------------

def _model_404():
    """The shape a withdrawn ':free' slug takes: HTTP 404, not a 200-body error."""
    return FakeResponse(
        {"error": {"code": 404, "message": "This model is unavailable for free"}},
        status_code=404,
    )


def test_a_withdrawn_model_fails_over_to_the_fallback(monkeypatch):
    """The gap this closes: LLM_MODEL_FALLBACK was defined but unread, so a slug withdrawn
    without notice meant a COPILOT ERROR until a human hand-edited config.py. A 404 now
    retries the round on the fallback slug."""
    from server import config

    fake = FakeSession([_model_404(), _assistant_text("answered on the fallback")])
    monkeypatch.setattr(llm, "_session", fake)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")

    out = llm.run_tools([{"role": "user", "content": "q"}], [], {}, subject=SUBJECT)
    assert out == "answered on the fallback"
    assert len(fake.requests) == 2, "primary once, then the fallback"
    assert fake.requests[0]["model"] == config.LLM_MODEL
    assert fake.requests[1]["model"] == config.LLM_MODEL_FALLBACK


def test_both_models_withdrawn_returns_none(monkeypatch):
    """If even the fallback is gone there is nothing left to try -- degrade, do not loop."""
    fake = FakeSession([_model_404(), _model_404()])
    monkeypatch.setattr(llm, "_session", fake)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")

    assert llm.run_tools([{"role": "user", "content": "q"}], [], {}, subject=SUBJECT) is None
    assert len(fake.requests) == 2, "primary and fallback, then give up -- no third try"


def test_the_fallback_sticks_for_the_rest_of_the_loop(monkeypatch):
    """Once we have failed over, the dead primary must not be re-probed every round -- that
    would spend a wasted 404 request per round. After the first failover, subsequent rounds
    go straight to the fallback slug."""
    from server import config

    fake = FakeSession([
        _model_404(),                                       # round 0: primary is gone
        _assistant_tool_call("c1", "t", "{}"),              # round 0: fallback calls a tool
        _assistant_text("done"),                            # round 1: fallback answers
    ])
    monkeypatch.setattr(llm, "_session", fake)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")

    out = llm.run_tools(
        [{"role": "user", "content": "q"}],
        [{"type": "function", "function": {"name": "t", "parameters": {}}}],
        {"t": lambda: "tool output"},
        subject=SUBJECT,
    )
    assert out == "done"
    assert len(fake.requests) == 3
    assert [r["model"] for r in fake.requests] == [
        config.LLM_MODEL, config.LLM_MODEL_FALLBACK, config.LLM_MODEL_FALLBACK
    ], "no second 404 probe of the withdrawn primary on the next round"


def test_failover_is_disabled_when_no_fallback_is_configured(monkeypatch):
    """LLM_MODEL_FALLBACK = "" means the operator opted out; a 404 then degrades to None
    rather than retrying the same dead slug."""
    monkeypatch.setattr(llm.config, "LLM_MODEL_FALLBACK", "")
    fake = FakeSession([_model_404()])
    monkeypatch.setattr(llm, "_session", fake)
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")

    assert llm.run_tools([{"role": "user", "content": "q"}], [], {}, subject=SUBJECT) is None
    assert len(fake.requests) == 1, "no fallback configured -- exactly one attempt"


# --- a round that produces nothing is retried ------------------------------------------------
#
# gpt-oss-20b finishes its private reasoning and then emits NEITHER a tool call nor content --
# finish_reason "stop", a few hundred completion tokens spent, an empty message. Measured at
# roughly one call in three, and it was the reason turns reached users blank.

def _reply(content=None, tool_calls=None):
    msg = {"role": "assistant"}
    if content is not None:
        msg["content"] = content
    if tool_calls:
        msg["tool_calls"] = tool_calls
    return {"choices": [{"message": msg, "finish_reason": "stop"}], "usage": {}}


EMPTY = {"choices": [{"message": {"role": "assistant", "content": "",
                                  "reasoning": "I have worked out the answer privately"},
                      "finish_reason": "stop"}], "usage": {"completion_tokens": 224}}


def test_an_empty_round_is_retried_until_the_model_answers(monkeypatch):
    posts = []

    def fake_post(payload, subject=None):
        posts.append(payload)
        return EMPTY if len(posts) < 3 else _reply("here is the answer")

    monkeypatch.setattr(llm, "_post", fake_post)
    assert llm.run_tools([{"role": "user", "content": "hi"}], [], {}, subject=SUBJECT) == "here is the answer"
    assert len(posts) == 3, "the dead rounds must be retried, not passed through"


def test_the_retry_reissues_an_identical_request(monkeypatch):
    """A nudge appended to the transcript was measured NOT to recover it, so the retry must be
    the same request rather than a different conversation."""
    seen = []
    calls = []

    def fake_post(payload, subject=None):
        seen.append([dict(m) for m in payload["messages"]])
        calls.append(1)
        return EMPTY if len(calls) < 2 else _reply("done")

    monkeypatch.setattr(llm, "_post", fake_post)
    llm.run_tools([{"role": "user", "content": "hi"}], [], {}, subject=SUBJECT)
    assert seen[0] == seen[1], "the retry must not alter the transcript"


def test_a_good_round_is_not_retried(monkeypatch):
    calls = []

    def fake_post(payload, subject=None):
        calls.append(1)
        return _reply("straight away")

    monkeypatch.setattr(llm, "_post", fake_post)
    assert llm.run_tools([{"role": "user", "content": "hi"}], [], {}, subject=SUBJECT) == "straight away"
    assert len(calls) == 1


def test_retries_are_bounded(monkeypatch):
    calls = []

    def fake_post(payload, subject=None):
        calls.append(1)
        return EMPTY

    monkeypatch.setattr(llm, "_post", fake_post)
    llm.run_tools([{"role": "user", "content": "hi"}], [], {}, subject=SUBJECT, max_rounds=1)
    assert len(calls) == llm._EMPTY_ROUND_RETRIES + 1


def test_private_reasoning_is_never_returned_as_the_answer(monkeypatch):
    """It is monologue, not an answer, and it routinely contains figures the model is still
    working out. Surfacing it would put invented numbers in front of a user, which is the exact
    failure this copilot exists to prevent."""
    monkeypatch.setattr(llm, "_post", lambda payload, subject=None: EMPTY)
    out = llm.run_tools([{"role": "user", "content": "hi"}], [], {}, subject=SUBJECT, max_rounds=1)
    assert out == ""
    assert "worked out the answer privately" not in (out or "")
