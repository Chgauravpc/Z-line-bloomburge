"""O9: load/soak harness for docs/plans/RELIABILITY-OPS-PLAN.md.

A manually-invoked tool. NOT imported by server/, NOT collected by `pytest -q` (tests/load/
isn't on pytest's `testpaths`, and this file isn't named test_*.py), and NOT part of any
per-PR CI job -- a multi-minute (often hour-long, to reproduce RUNBOOK.md §4.1's original
measurement window) run against a real running instance belongs nowhere near the fast
feedback loop tests.yml provides.

Usage (see docs/RUNBOOK.md §3/§4.1 for what this re-measures and why):

    .venv/Scripts/pip install -r requirements-dev.txt      # installs locust + websocket-client
    export ZLCG_REGISTRATION_MODE=open                     # so simulated users can self-register
    set -a && . ./.env && set +a && uvicorn server.main:app --host 127.0.0.1 --port 8000 &
    locust -f tests/load/locustfile.py --host http://127.0.0.1:8000

Then open http://localhost:8089, pick a concurrent-user count (10 / 100 / 1000, matching
RUNBOOK.md §10's table shape) and spawn rate, and run for at least an hour to reproduce the
original measurement window. While it runs, watch (and record into RUNBOOK.md §10):

    curl -s localhost:8000/api/stream/health                    # CLIENTS count, reconnects
    grep -c "refresh loop quotes failed" server.log              # sweep failures
    grep -c "no heartbeat" server.log                             # server-side WS drops

Three scenarios, matching the plan's own design:

- UniversePollUser: the read path most users spend most of their time on.
- QuoteStreamUser: holds /ws/quotes open and measures inter-tick latency and reconnects --
  the exact two numbers RUNBOOK.md §4.1's historical measurement tracks, and the scenario that
  actually exercises STREAM_MAX_CLIENTS and the shared CLIENTS registry under concurrency
  (the state O1 is about moving out of a single process).
- CopilotUser: exercises /api/copilot's request latency under load, deliberately staying under
  BOTH the per-user daily LLM budget (config.LLM_DAILY_REQUEST_BUDGET_PER_USER) AND a run-wide
  cap on the account-wide budget (config.LLM_DAILY_REQUEST_BUDGET) -- the per-user cap alone
  multiplies with concurrent user count and can exhaust the much smaller account-wide ceiling
  at the very concurrency levels this harness is meant to run at. This measures server load and
  latency, not the budget system, which already has its own test coverage
  (tests/test_llm_budget*.py). Running it hard enough to trip either limit would be re-testing
  something already covered, not measuring something new.

Every route below requires a session (O2/A1), so `on_start` registers (or logs in, on a
repeat run against the same instance) -- this is also the first load-bearing exercise of the
per-IP/per-account rate limits (RL_LOGIN_PER_IP, RL_REGISTER_PER_IP) under real concurrency,
worth watching for false-positive lockouts at high spawn rates.
"""

import contextlib
import itertools
import json
import os
import sys
import time
from pathlib import Path

from locust import HttpUser, between, events, task

# So `from server...` resolves regardless of the working directory `locust` was invoked from --
# locust adds the locustfile's OWN directory to sys.path, not the repo root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from server import config  # noqa: E402
from server.auth import SESSION_COOKIE  # noqa: E402

_PASSWORD = os.environ.get("LOCUST_PASSWORD", "locust-load-test-pw1")
_user_counter = itertools.count(1)

# Must stay well under HEARTBEAT_TIMEOUT_SEC (40s, server/routers/stream.py) -- this is how
# often a held-open QuoteStreamUser sends a keepalive if no tick arrived in the meantime, not
# a guess at server behaviour.
_HEARTBEAT_INTERVAL_SEC = 20
# How long a single QuoteStreamUser holds one socket open before cycling to a fresh connection
# (so a long soak run exercises reconnect/accept churn too, not just one socket's whole life).
_WS_HOLD_SEC = int(os.environ.get("LOCUST_WS_HOLD_SEC", "300"))
# CopilotUser's self-imposed PER-USER cap, well under LLM_DAILY_REQUEST_BUDGET_PER_USER (12 by
# default) -- see the module docstring for why this must not be "as many as possible".
_MAX_COPILOT_REQUESTS = min(4, max(1, config.LLM_DAILY_REQUEST_BUDGET_PER_USER // 3))

# Found on review, not in the first pass: a per-user cap alone MULTIPLIES with concurrent user
# count, and this harness is explicitly meant to run at 10/100/1000 users (docs/RUNBOOK.md
# §10). At 100 users x 4 requests each, that's 400 requests against the much smaller
# ACCOUNT-WIDE ceiling (LLM_DAILY_REQUEST_BUDGET, 50/day by default) -- enough to exhaust the
# whole account's daily copilot budget for every real user, not just this load test. This
# run-wide counter bounds total copilot spend regardless of how many simulated users are
# running, leaving the rest of the account's daily budget for real traffic.
#
# itertools.count() rather than a plain `int += 1`: next() reads-and-increments in one atomic
# call, safe across Locust's cooperatively-scheduled greenlets within ONE process. This only
# coordinates within a single Locust process -- distributed Locust (`--processes`) would need
# a cross-process counter (the same Redis this app already supports for STATE_BACKEND=redis
# would be the natural choice) if this harness is ever run that way; not built here since
# nothing in this repo's own CI job runs Locust distributed.
_ACCOUNT_WIDE_COPILOT_BUDGET = max(1, config.LLM_DAILY_REQUEST_BUDGET // 2)
_copilot_requests_sent = itertools.count()


def _credentials() -> tuple[str, str]:
    return f"locust{next(_user_counter)}", _PASSWORD


class _AuthedHttpUser(HttpUser):
    abstract = True

    def on_start(self):
        username, password = _credentials()
        res = self.client.post("/api/auth/register",
                                json={"username": username, "password": password},
                                name="/api/auth/register")
        if res.status_code != 200:
            # Already exists (a repeat run against the same instance) or registration is
            # closed/invite-only -- fall back to logging in with the same fixed credentials.
            self.client.post("/api/auth/login", json={"username": username, "password": password},
                              name="/api/auth/login")


class UniversePollUser(_AuthedHttpUser):
    """The read path most users spend most of their time on."""
    wait_time = between(2, 5)

    @task
    def poll_universe(self):
        self.client.get("/api/universe", name="/api/universe")


class QuoteStreamUser(_AuthedHttpUser):
    """Opens /ws/quotes and holds it, measuring inter-tick latency. Raw websocket-client, not
    a Locust-native WS user class: locust's own locust.contrib.socketio speaks the Socket.IO
    protocol, and /ws/quotes is a plain WebSocket -- neither locust core nor locust-plugins
    (checked at the version pinned in requirements-dev.txt) ships a plain-WebSocket user, so
    this fires Locust's own request events by hand to get the ticks into the same report."""
    wait_time = between(1, 3)  # between successive held connections, not between ticks

    @task
    def hold_socket(self):
        import websocket  # imported lazily so a plain `pip install -r requirements.txt`
                           # checkout (no locust) never needs it either

        cookie_value = self.client.cookies.get(SESSION_COOKIE)
        if not cookie_value:
            return  # on_start's register/login failed -- nothing to authenticate the socket with

        ws_url = self.host.replace("https://", "wss://").replace("http://", "ws://") + "/ws/quotes"
        headers = [f"Cookie: {SESSION_COOKIE}={cookie_value}"]

        start = time.monotonic()
        try:
            ws = websocket.create_connection(ws_url, header=headers, timeout=10)
        except Exception as exc:
            events.request.fire(
                request_type="WS", name="/ws/quotes connect",
                response_time=(time.monotonic() - start) * 1000, response_length=0,
                exception=exc, context={})
            return
        events.request.fire(
            request_type="WS", name="/ws/quotes connect",
            response_time=(time.monotonic() - start) * 1000, response_length=0,
            exception=None, context={})

        last_tick = time.monotonic()
        deadline = last_tick + _WS_HOLD_SEC
        try:
            while time.monotonic() < deadline:
                ws.settimeout(_HEARTBEAT_INTERVAL_SEC)
                try:
                    raw = ws.recv()
                except websocket.WebSocketTimeoutException:
                    ws.send("ping")  # anything non-empty keeps the server's heartbeat check alive
                    continue
                now = time.monotonic()
                message = json.loads(raw)
                if message.get("type") == "q":
                    events.request.fire(
                        request_type="WS", name="/ws/quotes tick",
                        response_time=(now - last_tick) * 1000, response_length=len(raw),
                        exception=None, context={})
                    last_tick = now
        except Exception as exc:
            # A drop mid-hold IS a reconnect from the client's point of view -- fired as a
            # failed request rather than swallowed, so it shows up in Locust's own failure
            # count alongside the server-side /api/stream/health reconnect counter.
            events.request.fire(
                request_type="WS", name="/ws/quotes tick", response_time=0, response_length=0,
                exception=exc, context={})
        finally:
            with contextlib.suppress(Exception):
                ws.close()


class CopilotUser(_AuthedHttpUser):
    """Request latency and server load under concurrency -- deliberately not enough volume to
    approach the per-user daily LLM budget (see module docstring)."""
    wait_time = between(30, 60)

    def on_start(self):
        super().on_start()
        self._questions_sent = 0

    @task
    def ask_a_question(self):
        if self._questions_sent >= _MAX_COPILOT_REQUESTS:
            return  # stay under the per-user daily ceiling for the rest of this run
        if next(_copilot_requests_sent) >= _ACCOUNT_WIDE_COPILOT_BUDGET:
            return  # stay under the account-wide ceiling regardless of concurrent user count
        self._questions_sent += 1
        self.client.post("/api/copilot", json={"question": "what is AAPL trading at"},
                          name="/api/copilot")
