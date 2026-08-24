import json
import logging
import os

import requests

from server import config, llm_budget

log = logging.getLogger("zlcg.llm")

API_URL = "https://openrouter.ai/api/v1/chat/completions"

_session = requests.Session()


class LLMRateLimitError(Exception):
    pass


class LLMModelUnavailableError(Exception):
    pass


def api_key() -> str:
    return os.environ.get("OPENROUTER_API_KEY", "").strip()


def available() -> bool:
    return bool(config.LLM_ENABLED and api_key())


def _headers() -> dict:
    return {
        "Authorization": f"Bearer {api_key()}",
        "Content-Type": "application/json",
        "HTTP-Referer": config.LLM_APP_URL,
        "X-Title": config.LLM_APP_TITLE,
    }


def _post(payload: dict, subject: str, _retrying: bool = False):
    llm_budget.note_request(subject)
    try:
        resp = _session.post(API_URL, headers=_headers(), json=payload,
                             timeout=config.LLM_TIMEOUT_SEC)
    except (requests.ConnectionError, requests.Timeout) as exc:
        log.warning("openrouter %s -- retrying once", type(exc).__name__)
        llm_budget.note_request(subject)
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
        log.warning("openrouter 404 for model %s -- slug likely withdrawn: %s",
                    payload.get("model", "?"), resp.text[:300])
        raise LLMModelUnavailableError(payload.get("model", "?"))
    if resp.status_code != 200:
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
    if isinstance(body, dict) and body.get("error"):
        err = body["error"]
        code = err.get("code") if isinstance(err, dict) else None
        log.warning("openrouter upstream error (code=%s): %s", code, str(err)[:300])
        if code in (502, 503) and not _retrying:
            log.info("retrying once after a transient upstream %s", code)
            return _post(payload, subject, _retrying=True)
        return None
    return body


def _model_chain(primary: str) -> list[str]:
    chain = [primary]
    fallback = config.LLM_MODEL_FALLBACK
    if fallback and fallback not in chain:
        chain.append(fallback)
    return chain


# How many times to re-issue an identical request that came back with nothing at all. The failure
# is independent between calls at roughly one in three, so three retries takes a dead turn from
# about 33% to under 2% -- and they only ever fire on a turn that would otherwise be wasted.
_EMPTY_ROUND_RETRIES = 3


def choice_finish(body: dict) -> str | None:
    """Why the model stopped. 'length' means the token budget ran out mid-answer."""
    try:
        return body["choices"][0].get("finish_reason")
    except (KeyError, IndexError, TypeError):
        return None


def run_tools(messages: list, tools: list, tool_fns: dict, *, subject: str,
              model: str | None = None, max_rounds: int | None = None,
              on_tool_call=None) -> str | None:
    """`on_tool_call(name)` fires once per tool the model actually invokes, if given.

    Additive and optional so no existing caller changes. It exists for the compliance export
    (A7): which tools ran is the only server-side evidence of what an answer was grounded in,
    and this loop is the one place that knows. Note it fires for a tool the model NAMED, which
    includes one that then failed -- an attempt is part of the record too.
    """
    # The assistant message carrying tool_calls must be appended to the transcript
    # verbatim (tool_calls array included) before the tool results, and each result must
    # carry its matching tool_call_id, or the next request 400s.
    model = model or config.LLM_MODEL
    max_rounds = max_rounds or config.LLM_MAX_TOOL_ROUNDS

    for round_no in range(max_rounds):
        final_round = round_no == max_rounds - 1

        payload = {
            "model": model,
            "messages": messages,
            "max_tokens": config.LLM_MAX_TOKENS,
        }
        if tools and not final_round:
            payload["tools"] = tools

        # A reasoning model sometimes finishes its private reasoning and then emits NEITHER a
        # tool call nor a word of content -- finish_reason "stop", a few hundred completion
        # tokens spent, and an empty message. Measured against gpt-oss-20b it happened on about
        # one call in three, and it is the whole reason turns were reaching users blank.
        #
        # An identical retry clears it; a nudge message appended to the transcript does not, which
        # was measured too. So retry the same request rather than trying to talk the model round.
        # Note what is deliberately NOT done: the `reasoning` field is populated on these
        # responses and is never used as an answer. It is private monologue, it routinely contains
        # figures the model is still working out, and surfacing it would put invented numbers in
        # front of a user -- the exact failure this whole copilot is built to prevent.
        msg = body = None
        for attempt in range(_EMPTY_ROUND_RETRIES + 1):
            body = None
            for candidate in _model_chain(model):
                payload["model"] = candidate
                try:
                    body = _post(payload, subject)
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

            if (msg.get("tool_calls") or []) or (msg.get("content") or "").strip():
                break

            usage = body.get("usage") or {}
            log.warning("model %s produced neither content nor a tool call on round %d "
                        "(attempt %d/%d): finish_reason=%s, completion_tokens=%s of %s",
                        model, round_no, attempt + 1, _EMPTY_ROUND_RETRIES + 1,
                        choice_finish(body), usage.get("completion_tokens"),
                        config.LLM_MAX_TOKENS)

        # _EMPTY_ROUND_RETRIES is a module constant of 3, so range(4) always runs at least once
        # and msg is always assigned before here -- every path that leaves it None returns from
        # inside the loop. mypy cannot see that across the loop, and the invariant is worth
        # stating anyway: it is the thing that would break if the constant ever became 0.
        assert msg is not None

        calls = msg.get("tool_calls") or []
        if not calls:
            return msg.get("content") or ""

        messages.append(msg)
        for call in calls:
            fn = call.get("function") or {}
            name = fn.get("name")
            if on_tool_call is not None:
                try:
                    on_tool_call(name)
                except Exception:                        # noqa: BLE001
                    # Same doctrine as audit.record: the observer must never be able to break
                    # the thing it observes. A failed notification loses a line of the record;
                    # a raised one would lose the user's answer.
                    log.warning("on_tool_call raised for %r", name, exc_info=True)
            impl = tool_fns.get(name)
            if impl is None:
                result = f"error: unknown tool {name}"
            else:
                try:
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

    log.warning("tool loop hit max_rounds=%d without a final answer", max_rounds)
    return None


def json_object(text: str | None) -> dict | None:
    """Parse the JSON object out of a model response, or return None.

    Every caller that asks a model for JSON needs this, and each one used to carry its own
    fence-stripper. There is one here now because the naive version is not enough in practice:
    models in this chain wrap the object in a code fence, and they also narrate before it.
    Measured against the real model on a real filing diff, an answer whose twenty citations were
    every one of them valid was thrown away because a sentence of preamble preceded the brace.

    So: try the whole string, then the fenced body, then the first balanced object in it. The
    brace matching is string-aware, because filing text is full of braces and quotation marks.
    """
    if not text:
        return None
    candidates = [text.strip()]

    fenced = text.strip()
    if fenced.startswith("```"):
        fenced = fenced.strip("`")
        if fenced.lower().startswith("json"):
            fenced = fenced[4:]
        candidates.append(fenced.strip())

    extracted = _first_json_object(text)
    if extracted:
        candidates.append(extracted)

    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except (ValueError, TypeError):
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


def _first_json_object(text: str) -> str | None:
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    in_string = False
    escaped = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
    return None
