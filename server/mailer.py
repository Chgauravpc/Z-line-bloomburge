"""Outbound transactional email, for the password-reset code and nothing else yet.

Two rules this module exists to enforce, both of which a caller would otherwise get wrong:

**It never raises.** `send()` returns True or False and swallows everything -- a timeout, a
DNS failure, a 500 from the provider, a malformed response. `/api/auth/forgot-password`
answers identically whether or not an account exists, and that property dies the moment a
delivery failure can change the status code or the latency in a way an attacker can measure.
A caller that wants to know what happened reads the return value; the HTTP response must not.

**It never logs the code.** Only whether a send was attempted and how it ended. The same rule
`audit.record`'s own docstring states, applied here because this is the other place a live
credential passes through.
"""
from __future__ import annotations

import logging
import os

import requests

log = logging.getLogger("zlcg.mail")

_ENDPOINT = "https://api.resend.com/emails"

# Connect and read, matching sec_client's shape. Kept short: this runs inside a request, and
# an unreachable provider must not hold the handler open long enough to be a timing signal.
_TIMEOUT = (5, 10)

_session = requests.Session()

# Resend's shared sender. Deliverability note, because it WILL surprise whoever deploys this:
# with an unverified domain, Resend only accepts recipients that match the Resend account
# owner's own address, and rejects anything else with a 403. That is a provider policy, not a
# bug here -- verify a domain in the Resend dashboard and set ZLCG_MAIL_FROM to an address on
# it, and arbitrary recipients start working with no code change. See docs/RUNBOOK.md.
_DEFAULT_FROM = "Z-Line Terminal <onboarding@resend.dev>"


def configured() -> bool:
    """Whether a send would even be attempted. Callers use this to log the code in dev."""
    return bool(os.environ.get("RESEND_API_KEY"))


def send(*, to: str, subject: str, text: str) -> bool:
    """Deliver one plain-text message. True on accepted, False on anything else."""
    api_key = os.environ.get("RESEND_API_KEY")
    if not api_key:
        log.warning("RESEND_API_KEY is not set -- no mail sent")
        return False

    sender = os.environ.get("ZLCG_MAIL_FROM") or _DEFAULT_FROM
    try:
        resp = _session.post(
            _ENDPOINT,
            headers={"Authorization": f"Bearer {api_key}"},
            json={"from": sender, "to": [to], "subject": subject, "text": text},
            timeout=_TIMEOUT,
        )
    except Exception as exc:
        # Type only. The exception's own string can carry the URL and, on some adapters, the
        # request body -- which is the one thing that must not reach a log line.
        log.warning("mail send failed (%s)", type(exc).__name__)
        return False

    if resp.status_code >= 400:
        # Status only, never resp.text: on a 403 for an unverified domain Resend echoes the
        # recipient back, and the recipient is exactly what the anti-enumeration property is
        # protecting. The status is enough to tell a misconfiguration from an outage.
        log.warning("mail provider rejected the send (HTTP %s)", resp.status_code)
        return False

    log.info("reset mail accepted by the provider")
    return True
