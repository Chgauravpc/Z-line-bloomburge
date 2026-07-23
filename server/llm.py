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


def _post(payload: dict, _retrying: bool = False):
    llm_budget.note_request()
    try:
        resp = _session.post(API_URL, headers=_headers(), json=payload,
                             timeout=config.LLM_TIMEOUT_SEC)
    except (requests.ConnectionError, requests.Timeout) as exc:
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
            return _post(payload, _retrying=True)
        return None
    return body


def _model_chain(primary: str) -> list[str]:
    chain = [primary]
    fallback = config.LLM_MODEL_FALLBACK
    if fallback and fallback not in chain:
        chain.append(fallback)
    return chain


def run_tools(messages: list, tools: list, tool_fns: dict, *,
              model: str | None = None, max_rounds: int | None = None) -> str | None:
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

        messages.append(msg)
        for call in calls:
            fn = call.get("function") or {}
            name = fn.get("name")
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
