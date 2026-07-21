"""All OpenRouter (openrouter.ai) calls, isolated here so callers (the copilot router and
any future classifier) never touch the LLM API directly -- mirrors server/sec_client.py.

Every function is defensive: failures return None rather than raising, so a dead API key
degrades a feature instead of 500-ing a request. The one deliberate exception is HTTP 429
(rate limit), which propagates as LLMRateLimitError so a background caller can back off --
the same contract yf_client and sec_client keep with their own rate-limit errors.

OpenRouter speaks the OpenAI chat-completions shape, not Anthropic's. Two consequences
that drove this module's design:

  * The system prompt is a {"role": "system"} message, NOT a top-level kwarg. A dropped
    system prompt does not error -- it just makes the assistant generic -- so it is easy
    to break silently.
  * There is no equivalent of the anthropic SDK's beta tool_runner/until_done agent loop.
    run_tools() below IS that loop, hand-rolled.

Why plain requests instead of the openai SDK: this repo already depends on requests and
already has a house pattern for HTTP clients (module-level _session, one _get/_post choke
point owning timeouts and error policy). The SDK would add a dependency and a second HTTP
stack with its own retry semantics, and would take away the test seam -- _session is
monkeypatchable, a nested SDK client object graph is not.

Key handling: read from OPENROUTER_API_KEY at CALL time, never at import. The previous
Anthropic implementation constructed its client at module import, which coupled router
registration to environment state. Reading at call time also keeps a future per-user
(bring-your-own-key) model a one-function change rather than a rewrite.
"""

import json
import logging
import os

import requests

from server import config, llm_budget

log = logging.getLogger("zlcg.llm")

API_URL = "https://openrouter.ai/api/v1/chat/completions"

_session = requests.Session()


class LLMRateLimitError(Exception):
    """Raised on HTTP 429. Callers back off and retry rather than caching a miss."""


class LLMModelUnavailableError(Exception):
    """Raised on HTTP 404, which from this fixed, correct endpoint means the *model* slug
    is gone, not the URL. Free ':free' models are withdrawn without notice, so run_tools
    catches this and fails over to config.LLM_MODEL_FALLBACK rather than surfacing a
    COPILOT ERROR that a human has to fix by hand-editing config.py."""


def api_key() -> str:
    return os.environ.get("OPENROUTER_API_KEY", "").strip()


def available() -> bool:
    """True when the copilot can actually run. Handlers check this to degrade in-band."""
    return bool(config.LLM_ENABLED and api_key())


def _headers() -> dict:
    return {
        "Authorization": f"Bearer {api_key()}",
        "Content-Type": "application/json",
        # OpenRouter-specific: these attribute traffic on their dashboards/leaderboards.
        # Optional, but omitting them makes usage unattributable.
        "HTTP-Referer": config.LLM_APP_URL,
        "X-Title": config.LLM_APP_TITLE,
    }


def _post(payload: dict, _retrying: bool = False):
    """One POST with the mandatory headers. 429 -> LLMRateLimitError; every other HTTP or
    network error is swallowed to None so a bad call never takes down a request.

    `_retrying` is internal: it marks the one permitted retry so a repeatedly-failing
    upstream cannot recurse. Callers never pass it.
    """
    # Counted before the attempt, not after a success: we cannot know which failures
    # OpenRouter bills, and over-counting stops us early, which is the safe direction.
    llm_budget.note_request()
    try:
        resp = _session.post(API_URL, headers=_headers(), json=payload,
                             timeout=config.LLM_TIMEOUT_SEC)
    except (requests.ConnectionError, requests.Timeout) as exc:
        # Retried once, and only for transport-level failures. A dropped connection or a
        # read timeout says nothing about whether the request was valid, and the user-
        # visible cost of not retrying is a full COPILOT ERROR for a blip. Any other
        # exception is not retried: it is a bug in how we built the request, and repeating
        # it just spends a second request to fail identically.
        log.warning("openrouter %s -- retrying once", type(exc).__name__)
        llm_budget.note_request()
        try:
            resp = _session.post(API_URL, headers=_headers(), json=payload,
                                 timeout=config.LLM_TIMEOUT_SEC)
        except Exception as retry_exc:
            log.warning("openrouter retry also failed (%s)", type(retry_exc).__name__)
            return None
    except Exception as exc:
        log.warning("openrouter request failed (%s)", type(exc).__name__)
        return None
    if resp.status_code == 429:
        raise LLMRateLimitError(payload.get("model", "?"))
    if resp.status_code == 404:
        # A 404 from a fixed, correct endpoint is about the model, not the path: the ':free'
        # slug was withdrawn (they vanish without notice). Unlike other non-200s this is
        # recoverable -- run_tools retries on the fallback slug -- so it raises rather than
        # returning None. Note this is HTTP 404, distinct from a 200-body {"error":{"code":
        # 404}} envelope, which is handled below as an ordinary (non-recoverable) upstream
        # error to avoid a failover storm on a merely-congested provider.
        log.warning("openrouter 404 for model %s -- slug likely withdrawn: %s",
                    payload.get("model", "?"), resp.text[:300])
        raise LLMModelUnavailableError(payload.get("model", "?"))
    if resp.status_code != 200:
        # 401 here almost always means the key is missing/invalid -- surface it loudly.
        if resp.status_code == 401:
            log.error("openrouter rejected the API key (401) -- is OPENROUTER_API_KEY valid?")
        else:
            log.warning("openrouter %s: %s", resp.status_code, resp.text[:300])
        return None
    try:
        body = resp.json()
    except ValueError:
        log.warning("openrouter returned non-JSON")
        return None
    # OpenRouter can return HTTP 200 with an {"error": ...} envelope when the upstream
    # provider fails, so checking the status code alone is not sufficient.
    if isinstance(body, dict) and body.get("error"):
        err = body["error"]
        code = err.get("code") if isinstance(err, dict) else None
        log.warning("openrouter upstream error (code=%s): %s", code, str(err)[:300])
        # 502/503 here means the free-tier provider is momentarily out of capacity --
        # observed live as "Upstream error from Nvidia: ResourceExhausted: Worker local
        # total request limit reached". It is transient and unrelated to our request, and
        # it cost two consecutive questions during testing before this retry existed.
        # Every other code (bad model slug, malformed request, moderation) is permanent
        # and retrying it just spends a second request to be told the same thing.
        if code in (502, 503) and not _retrying:
            log.info("retrying once after a transient upstream %s", code)
            return _post(payload, _retrying=True)
        return None
    return body


def _model_chain(primary: str) -> list[str]:
    """The order to attempt models in for one round: the primary, then LLM_MODEL_FALLBACK
    if it is set and distinct. Deduped so a fallback equal to the primary is not tried
    twice, and so that once run_tools has already failed over, the dead primary is not
    re-probed on every subsequent round."""
    chain = [primary]
    fallback = config.LLM_MODEL_FALLBACK
    if fallback and fallback not in chain:
        chain.append(fallback)
    return chain


def run_tools(messages: list, tools: list, tool_fns: dict, *,
              model: str | None = None, max_rounds: int | None = None) -> str | None:
    """Agentic loop: call the model, run any tools it asks for, feed the results back.

    Hand-rolled replacement for the anthropic SDK's tool_runner/until_done. Returns the
    final assistant text, or None if the call failed.

    Message accumulation is the part that has to be exactly right: the assistant message
    carrying tool_calls must be appended to the transcript VERBATIM (tool_calls array
    included) BEFORE the tool results, and each result must carry its matching
    tool_call_id. Drop either and the next request 400s, because the API validates that
    every tool_call has a corresponding tool message.

    `messages` is mutated in place (the transcript grows as the loop runs), matching what
    the caller needs if it ever wants to inspect or persist the exchange.
    """
    model = model or config.LLM_MODEL
    max_rounds = max_rounds or config.LLM_MAX_TOOL_ROUNDS

    for round_no in range(max_rounds):
        # On the LAST round, send no tools. The model then cannot request another call and
        # must answer from what it has already gathered.
        #
        # This was observed failing live (2026-07-20): a question spent all six rounds
        # calling tools, hit the bound, and returned None -- surfacing as COPILOT ERROR
        # after six metered requests had already been spent. Throwing away work the user
        # paid for, to report a generic failure, is the worst of both. Withholding the
        # tools converts the last round into an answer instead of a seventh tool call, and
        # costs nothing extra: that request was going to be made regardless.
        final_round = round_no == max_rounds - 1

        payload = {
            "model": model,
            "messages": messages,
            "max_tokens": config.LLM_MAX_TOKENS,
        }
        if tools and not final_round:
            payload["tools"] = tools

        # A ':free' slug can be withdrawn mid-flight, which comes back as a 404 (see
        # _post). Fail over to the configured fallback once, then keep whatever answered as
        # `model` for the rest of the loop so the dead slug is not re-probed every round.
        body = None
        for candidate in _model_chain(model):
            payload["model"] = candidate
            try:
                body = _post(payload)
            except LLMModelUnavailableError:
                log.warning("model %s unavailable -- trying next in the chain", candidate)
                continue
            model = candidate
            break
        else:
            log.error("no usable model: every slug in %s was withdrawn",
                      _model_chain(model))
            return None

        if body is None:
            return None

        try:
            msg = body["choices"][0]["message"]
        except (KeyError, IndexError, TypeError):
            log.warning("openrouter response had no choices[0].message")
            return None

        calls = msg.get("tool_calls") or []
        if not calls:
            return msg.get("content") or ""

        messages.append(msg)  # verbatim, tool_calls included -- see docstring
        for call in calls:
            fn = call.get("function") or {}
            name = fn.get("name")
            impl = tool_fns.get(name)
            if impl is None:
                result = f"error: unknown tool {name}"
            else:
                try:
                    # Arguments arrive as a JSON *string*, not an object, and models do
                    # occasionally emit malformed JSON. Raising would kill the whole
                    # request, so feed the error back and let the model correct itself.
                    args = json.loads(fn.get("arguments") or "{}")
                    result = impl(**args)
                except Exception as exc:
                    log.warning("tool %s failed: %s", name, exc)
                    result = f"error running {name}: {exc}"
            messages.append({
                "role": "tool",
                "tool_call_id": call.get("id"),
                "content": str(result),
            })

    # A bound on the loop is a deliberate change from until_done(): an unbounded agent
    # loop against a metered API is an unbounded bill.
    #
    # Reaching here should now be rare: the final round withholds tools, so the model is
    # not able to ask for another call and normally returns text. It is still reachable if
    # that last response comes back empty, or if max_rounds is 0.
    log.warning("tool loop hit max_rounds=%d without a final answer", max_rounds)
    return None
