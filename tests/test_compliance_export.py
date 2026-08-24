"""A7 -- server/routers/compliance.py, the AI-usage audit export.

Two properties carry this feature, and both are ways an export can mislead rather than ways it
can fail:

  - An empty export must not read as "the terminal was not used". The file states the window it
    covers and the date recording began, and warns when the window starts before that date.
  - The file exists to be opened in a spreadsheet, so a cell beginning `=`, `+`, `-` or `@` is
    a formula. Ticker and detail fields are shaped by user input.

Everything else here is scope: a non-admin must not be able to export somebody else's record.
"""

import csv
import io
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from server import audit, config, db
from server.routers import compliance


@pytest.fixture(autouse=True)
def _db(zlcg_db):
    db.init_db()


@pytest.fixture
def app():
    from server.main import app as real_app
    return real_app


def _register(app, username, password, invite=None):
    """Register a user and return (client, user_id).

    The id matters: the export scopes to `user_id`, and an audit row written without one
    belongs to nobody and appears in no user's export.

    Registration is invite-gated (`ZLCG_REGISTRATION_MODE=invite`) for everyone after the very
    first account, so every user past the bootstrap admin needs a code minted for them.
    """
    c = TestClient(app)
    body = {"username": username, "password": password}
    if invite:
        body["inviteCode"] = invite
    r = c.post("/api/auth/register", json=body)
    assert r.status_code == 200, r.text
    with db.get_db() as conn:
        row = conn.execute("SELECT id FROM users WHERE username = %s", (username,)).fetchone()
    return c, row["id"]


def _invited(app, admin_client, username, password):
    code = admin_client.post("/api/admin/invites", json={"uses": 1}).json()["code"]
    return _register(app, username, password, invite=code)


@pytest.fixture
def admin(app):
    """The FIRST account on a virgin database is an admin automatically -- the bootstrap rule
    in routers/auth.py. Naming that here stops a later reader mistaking these for ordinary
    users and concluding the scope checks pass when they were never exercised."""
    return _register(app, "chiefanalyst", "correct-horse-1")


@pytest.fixture
def user_client(app, admin):
    """An ordinary, non-admin account -- the second one registered."""
    admin_client, _ = admin
    client, uid = _invited(app, admin_client, "analyst", "correct-horse-2")
    client.user_id = uid
    return client


def rows_of(csv_text):
    return list(csv.reader(io.StringIO(csv_text)))


def header_map(csv_text):
    """The preamble, as a dict, up to the blank separator row."""
    out = {}
    for row in rows_of(csv_text):
        if not row or not row[0]:
            break
        out[row[0]] = row[1] if len(row) > 1 else ""
    return out


# --- what it contains, and what it must not --------------------------------------------------

def test_the_export_says_it_holds_no_questions_or_answers(user_client):
    body = user_client.get("/api/compliance/export").text
    head = header_map(body)
    assert "does NOT contain" in head
    assert "questions users typed" in head["does NOT contain"]


def test_an_empty_export_is_not_a_finding_that_nothing_happened(user_client):
    """The failure this feature shares with A6's empty diff: absence of evidence rendered as
    evidence of absence."""
    body = user_client.get("/api/compliance/export",
                           params={"since": "2020-01-01T00:00:00+00:00",
                                   "until": "2020-02-01T00:00:00+00:00"}).text
    assert "NOTE" in body
    assert "not a finding that the terminal was unused" in body


def test_a_window_predating_the_audit_trail_says_so(user_client):
    audit.record("copilot_answered", user_id=user_client.user_id, username="analyst", detail="context=none; tools=get_quote")
    body = user_client.get("/api/compliance/export",
                           params={"since": "2000-01-01T00:00:00+00:00"}).text
    assert "WARNING" in body
    assert "EITHER nothing was recorded then OR" in body


def test_the_recorded_events_appear_with_their_basis(user_client):
    audit.record("copilot_answered", user_id=user_client.user_id, username="analyst",
                 detail="context=company; tools=get_quote,search_filings")
    body = user_client.get("/api/compliance/export").text
    assert "copilot_answered" in body
    assert "get_quote,search_filings" in body


def test_auth_events_are_not_in_the_ai_export(user_client):
    """A login is a different question with a different audience; GET /api/admin/audit answers
    it. Mixing them makes the AI record harder to read for no gain."""
    audit.record("login_ok", user_id=user_client.user_id, username="analyst")
    audit.record("copilot_answered", user_id=user_client.user_id, username="analyst", detail="context=none; tools=none")
    body = user_client.get("/api/compliance/export").text
    assert "copilot_answered" in body
    assert "login_ok" not in body


# --- the spreadsheet is executable -----------------------------------------------------------

@pytest.mark.parametrize("payload", [
    "=cmd|'/c calc'!A1",
    "+1+1",
    "-2+3",
    "@SUM(A1:A9)",
])
def test_a_formula_in_a_recorded_field_is_neutralised(user_client, payload):
    """Excel, LibreOffice and Sheets all execute a cell that starts with one of these. The
    detail field is shaped by user input, and this export exists to be opened in a spreadsheet.
    """
    audit.record("copilot_answered", user_id=user_client.user_id, username="analyst", detail=payload)
    body = user_client.get("/api/compliance/export").text
    for row in rows_of(body):
        for cell in row:
            assert not cell.startswith(("=", "+", "@")), f"unescaped formula cell: {cell!r}"
            # A bare "-" leads a negative number too, so check the payload specifically.
            if payload in cell:
                assert cell.startswith("'"), f"payload reached a cell unescaped: {cell!r}"


def test_escaping_keeps_the_original_text_readable(user_client):
    audit.record("copilot_answered", user_id=user_client.user_id, username="analyst", detail="=DANGER")
    body = user_client.get("/api/compliance/export").text
    assert "'=DANGER" in body, "the reader must still be able to see what was recorded"


def test_an_ordinary_detail_is_not_mangled(user_client):
    """The positive control. Without it, a version that escaped every cell unconditionally
    would pass every test above while making the file unreadable."""
    audit.record("copilot_answered", user_id=user_client.user_id, username="analyst", detail="context=company; tools=none")
    body = user_client.get("/api/compliance/export").text
    assert "context=company; tools=none" in body
    assert "'context=company" not in body


# --- scope -----------------------------------------------------------------------------------

def test_a_user_cannot_export_another_users_record(user_client):
    r = user_client.get("/api/compliance/export", params={"username": "someone-else"})
    assert r.status_code == 403


def test_a_user_cannot_export_everyone(user_client):
    assert user_client.get("/api/compliance/export", params={"username": "*"}).status_code == 403


def test_a_users_own_export_holds_only_their_own_events(app, admin, user_client):
    admin_client, _ = admin
    _colleague, theirs = _invited(app, admin_client, "colleague", "correct-horse-3")
    audit.record("copilot_answered", user_id=user_client.user_id, username="analyst",
                 detail="mine")
    audit.record("copilot_answered", user_id=theirs, username="colleague", detail="theirs")

    body = user_client.get("/api/compliance/export").text
    assert "mine" in body
    assert "theirs" not in body


def test_an_admin_may_export_another_users_record(app, admin, user_client):
    """The other half of the scope rule -- and the positive control for the two refusals
    above, which would both pass against a route that refused everybody."""
    admin_client, _ = admin
    audit.record("copilot_answered", user_id=user_client.user_id, username="analyst",
                 detail="analyst-activity")
    body = admin_client.get("/api/compliance/export", params={"username": "analyst"}).text
    assert "analyst-activity" in body


def test_an_admin_exporting_everyone_must_ask_for_it(app, admin, user_client):
    """`username=*` is explicit on purpose: the widest answer should be the one you asked for,
    not the one you fall into by omitting a parameter."""
    admin_client, admin_id = admin
    audit.record("copilot_answered", user_id=user_client.user_id, username="analyst",
                 detail="analyst-activity")
    audit.record("copilot_answered", user_id=admin_id, username="chiefanalyst",
                 detail="admin-activity")

    own = admin_client.get("/api/compliance/export").text
    assert "analyst-activity" not in own, "omitting the parameter must not widen the scope"

    everyone = admin_client.get("/api/compliance/export", params={"username": "*"}).text
    assert "analyst-activity" in everyone
    assert "admin-activity" in everyone


def test_an_admin_export_of_an_unknown_user_is_a_404(admin):
    admin_client, _ = admin
    r = admin_client.get("/api/compliance/export", params={"username": "nobody-here"})
    assert r.status_code == 404


# --- honesty about truncation ----------------------------------------------------------------

def test_a_truncated_export_says_it_is_truncated(user_client, monkeypatch):
    """A compliance record that is short of the truth without admitting it is worse than no
    export: it reads as the complete answer."""
    monkeypatch.setattr(config, "COMPLIANCE_EXPORT_MAX_ROWS", 3)
    for i in range(5):
        audit.record("copilot_answered", user_id=user_client.user_id, username="analyst", detail=f"row {i}")
    body = user_client.get("/api/compliance/export").text
    assert "WARNING" in body
    assert "NOT the complete record" in body


def test_an_untruncated_export_makes_no_such_claim(user_client, monkeypatch):
    monkeypatch.setattr(config, "COMPLIANCE_EXPORT_MAX_ROWS", 50)
    audit.record("copilot_answered", user_id=user_client.user_id, username="analyst", detail="row")
    body = user_client.get("/api/compliance/export").text
    assert "NOT the complete record" not in body


# --- the shape of the response ---------------------------------------------------------------

def test_the_csv_downloads_as_a_file(user_client):
    r = user_client.get("/api/compliance/export")
    assert r.status_code == 200
    assert "text/csv" in r.headers["content-type"]
    assert "attachment;" in r.headers["content-disposition"]
    assert r.headers["content-disposition"].endswith('.csv"')


def test_json_carries_the_same_caveats_as_the_csv(user_client):
    audit.record("copilot_answered", user_id=user_client.user_id, username="analyst", detail="context=none; tools=none")
    body = user_client.get("/api/compliance/export", params={"fmt": "json"}).json()
    assert "doesNotContain" in body
    assert body["window"]["start"] < body["window"]["end"]
    assert body["truncated"] is False
    assert any(e["event"] == "copilot_answered" for e in body["events"])


def test_an_inverted_window_is_refused(user_client):
    r = user_client.get("/api/compliance/export",
                        params={"since": "2026-02-01T00:00:00+00:00",
                                "until": "2026-01-01T00:00:00+00:00"})
    assert r.status_code == 400


def test_an_unknown_format_is_refused(user_client):
    assert user_client.get("/api/compliance/export",
                           params={"fmt": "pdf"}).status_code == 422


def test_exporting_is_itself_recorded(user_client):
    user_client.get("/api/compliance/export")
    events = audit.recent(limit=10, event="compliance_exported")
    assert events, "an export reads someone's record and should leave a mark"
    assert "subject=analyst" in events[0]["detail"]


def test_the_export_can_be_disabled(user_client, monkeypatch):
    monkeypatch.setattr(config, "COMPLIANCE_EXPORT_ENABLED", False)
    assert user_client.get("/api/compliance/export").status_code == 404


# --- the events being recorded at all --------------------------------------------------------

def test_every_ai_event_the_export_reads_is_registered():
    """An unregistered event name is written but logs a warning and is invisible to anyone
    reading the trail by name -- so the export would silently miss it."""
    assert compliance.AI_EVENTS <= audit.EVENTS


def test_the_copilot_records_which_tools_ran(monkeypatch):
    """The tools that ran are the only server-side evidence of what an answer rested on."""
    from server.routers import copilot

    recorded = {}
    monkeypatch.setattr(copilot.audit, "record",
                        lambda event, **kw: recorded.update({"event": event, **kw}))

    class Req:
        client = None

    copilot._record_answer({"id": "u1", "username": "analyst"}, Req(), "company",
                           ["get_quote", "search_filings"])
    assert recorded["event"] == "copilot_answered"
    assert "get_quote,search_filings" in recorded["detail"]
    assert recorded["username"] == "analyst"


def test_the_copilot_record_holds_no_question_or_answer(monkeypatch):
    from server.routers import copilot

    recorded = {}
    monkeypatch.setattr(copilot.audit, "record",
                        lambda event, **kw: recorded.update(kw))

    class Req:
        client = None

    copilot._record_answer({"id": "u1", "username": "analyst"}, Req(), "company", ["get_quote"])
    assert "?" not in recorded["detail"], "a question mark suggests the question leaked in"
    assert recorded["detail"] == "context=company; tools=get_quote"


def test_run_tools_reports_each_tool_the_model_calls(monkeypatch):
    """The seam the copilot record depends on. Additive and optional, so no existing caller
    changes -- which also means nothing else would notice if it stopped firing."""
    from server import llm

    seen = []
    bodies = [
        {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [
            {"id": "1", "function": {"name": "get_quote", "arguments": "{}"}}]}}]},
        {"choices": [{"message": {"role": "assistant", "content": "done"}}]},
    ]
    monkeypatch.setattr(llm, "_post", lambda payload, subject: bodies.pop(0))
    out = llm.run_tools([{"role": "user", "content": "x"}],
                        [{"type": "function", "function": {"name": "get_quote"}}],
                        {"get_quote": lambda: "AAPL 100"},
                        subject="test", on_tool_call=seen.append)
    assert out == "done"
    assert seen == ["get_quote"]


def test_a_raising_observer_cannot_break_the_answer(monkeypatch):
    """Same doctrine as audit.record: the trail must never be able to 500 the thing it audits."""
    from server import llm

    bodies = [
        {"choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [
            {"id": "1", "function": {"name": "get_quote", "arguments": "{}"}}]}}]},
        {"choices": [{"message": {"role": "assistant", "content": "done"}}]},
    ]
    monkeypatch.setattr(llm, "_post", lambda payload, subject: bodies.pop(0))

    def boom(_name):
        raise RuntimeError("observer failed")

    out = llm.run_tools([{"role": "user", "content": "x"}],
                        [{"type": "function", "function": {"name": "get_quote"}}],
                        {"get_quote": lambda: "AAPL 100"},
                        subject="test", on_tool_call=boom)
    assert out == "done"


def test_the_filing_diff_records_an_unavailable_comparison_as_unavailable():
    """The audit trail must not let "we could not fetch the prior 10-K" read later as
    "nothing changed" -- the same confusion A6 guards against at every other layer."""
    from server.routers import filing_diff as diff_router

    captured = {}

    class Req:
        client = None

    original = diff_router.audit.record
    try:
        diff_router.audit.record = lambda event, **kw: captured.update({"event": event, **kw})
        diff_router._record_view({"id": "u1", "username": "analyst"}, Req(), "XOM", "10-K",
                                 {"available": False, "reason": "XOM has 0 10-K on file"})
    finally:
        diff_router.audit.record = original
    assert captured["event"] == "filing_diff_viewed"
    assert "unavailable=" in captured["detail"]
    assert "0 10-K on file" in captured["detail"]


# --- what the A7 review found ----------------------------------------------------------------

def test_an_unparseable_window_is_refused_not_silently_empty(user_client):
    """`since=banana` compares lexicographically against every real timestamp and matches
    nothing. An empty export is a finding-shaped answer, so a window nobody can state has to
    be refused rather than answered."""
    # Each of these sorts BEFORE a real timestamp, so it slips past the since>until ordering
    # check and reaches the comparison as a window nobody can state. Values that sort AFTER
    # (like "banana") are refused by the ordering guard whether parsing exists or not, so
    # testing only those would pass against a route that never parsed anything.
    for bad in ("1999-99-99", "0000-not-a-date", "1999-13-45T99:99", "1970-02-30"):
        r = user_client.get("/api/compliance/export", params={"since": bad})
        assert r.status_code in (400, 422), f"{bad!r} produced {r.status_code}"

    # An EMPTY value is not unparseable, it is absent -- the default window applies.
    assert user_client.get("/api/compliance/export",
                           params={"since": ""}).status_code == 200


def test_a_non_utc_offset_is_normalised_before_it_is_compared(user_client):
    """`at` is an ISO string compared lexicographically, so an offset taken at face value
    silently narrows the window the header claims to cover. 00:00+05:30 is really 18:30 the
    previous day, and an event at 20:00 UTC on that previous day is inside the window."""
    audit.record("copilot_answered", user_id=user_client.user_id, username="analyst",
                 detail="edge-case-event")

    now = datetime.now(timezone.utc)
    # A boundary that is BEFORE the event in real time, but sorts AFTER it as a raw string.
    shifted = (now + timedelta(hours=2)).replace(tzinfo=timezone(timedelta(hours=5, minutes=30)))
    body = user_client.get("/api/compliance/export",
                           params={"since": shifted.isoformat()}).text
    head = header_map(body)
    assert head["window start (UTC)"].endswith("+00:00"), "the window must be stated in UTC"
    assert "edge-case-event" in body, (
        "an event inside the real window was dropped because the offset was compared as text")


def test_a_date_without_a_time_is_accepted(user_client):
    """The form a human types. Treated as UTC midnight rather than refused."""
    audit.record("copilot_answered", user_id=user_client.user_id, username="analyst",
                 detail="dated-event")
    r = user_client.get("/api/compliance/export", params={"since": "2026-01-01"})
    assert r.status_code == 200
    assert "dated-event" in r.text


def test_recording_start_is_measured_for_the_AI_events_not_the_whole_trail(user_client):
    """The auth trail is older than the AI events -- A10 shipped long before A7. Answering
    with the trail's overall start date would tell a deployment with a year of login history
    that AI recording began a year ago too, suppressing the warning in the one case that
    needs it: a feature reporting its own silence as coverage.
    """
    old = (datetime.now(timezone.utc) - timedelta(days=400)).isoformat()
    with db.get_db() as conn:
        conn.execute(
            "INSERT INTO auth_events (at, event, user_id, username) VALUES (%s, %s, %s, %s)",
            (old, "login_ok", user_client.user_id, "analyst"))
    audit.record("copilot_answered", user_id=user_client.user_id, username="analyst",
                 detail="recent-ai-event")

    body = user_client.get("/api/compliance/export",
                           params={"since": (datetime.now(timezone.utc)
                                             - timedelta(days=200)).isoformat()}).text
    head = header_map(body)
    assert head["oldest event retained"] > old, (
        "the header reported the auth trail's start, not the AI events'")
    assert "WARNING" in body
    assert "EITHER nothing was recorded then OR" in body


# --- rate limiting ---------------------------------------------------------------------------

def test_the_export_is_rate_limited_per_user(user_client, monkeypatch):
    """An export scans up to COMPLIANCE_EXPORT_MAX_ROWS rows and an admin can ask for every
    user at once, so it is bounded the way every other repeatable route here is."""
    monkeypatch.setattr(config, "RL_COMPLIANCE_EXPORT_PER_USER", (2, 3600))
    assert user_client.get("/api/compliance/export").status_code == 200
    assert user_client.get("/api/compliance/export").status_code == 200
    third = user_client.get("/api/compliance/export")
    assert third.status_code == 429
    assert "Retry-After" in third.headers


def test_a_rate_limited_export_is_recorded(user_client, monkeypatch):
    """`rate_limited` is an existing registered event -- a refusal nobody can see afterwards
    is a refusal nobody can distinguish from an outage."""
    monkeypatch.setattr(config, "RL_COMPLIANCE_EXPORT_PER_USER", (1, 3600))
    user_client.get("/api/compliance/export")
    user_client.get("/api/compliance/export")
    events = audit.recent(limit=20, event="rate_limited")
    assert any(e["detail"] == "compliance_export" for e in events)


def test_the_filing_diff_is_rate_limited_per_user(user_client, monkeypatch):
    """The most expensive UPSTREAM call the terminal makes on a cache miss -- a submissions
    payload plus two complete filing documents. SEC throttles on the User-Agent, so being
    blocked takes out the grid and filing search for every user, not just this route.
    """
    from server import filing_diff as core
    from server.routers import filing_diff as diff_router

    monkeypatch.setattr(config, "RL_FILING_DIFF_PER_USER", (1, 3600))
    monkeypatch.setattr(diff_router.sec_client, "available", lambda: True)
    monkeypatch.setattr(core, "build_diff", lambda t, f: {
        "available": False, "reason": "stubbed", "sections": [], "summary": None,
        "transient": False, "filingsFound": []})

    first = user_client.get("/api/sec/AAPL/diff")
    assert first.status_code == 200
    second = user_client.get("/api/sec/AAPL/diff")
    assert second.status_code == 429
    assert "Retry-After" in second.headers


def test_the_filing_diff_limit_counts_cache_hits_too(user_client, monkeypatch):
    """Counted BEFORE the cache is consulted. A limit that only counted misses would let a
    caller walk the 1,513-ticker universe at full speed -- the store holds 60 entries, so by
    the time they came back round every one would be a miss again.
    """
    from server import filing_diff as core
    from server.routers import filing_diff as diff_router

    calls = []
    monkeypatch.setattr(config, "RL_FILING_DIFF_PER_USER", (2, 3600))
    monkeypatch.setattr(diff_router.sec_client, "available", lambda: True)
    monkeypatch.setattr(core, "build_diff", lambda t, f: calls.append(1) or {
        "available": False, "reason": "stubbed", "sections": [], "summary": None,
        "transient": False, "filingsFound": []})

    user_client.get("/api/sec/AAPL/diff")
    user_client.get("/api/sec/AAPL/diff")
    assert user_client.get("/api/sec/AAPL/diff").status_code == 429
    assert len(calls) == 2, "the third request must be refused before any work is done"


def test_the_export_does_not_claim_recording_began_when_rows_were_pruned():
    """The housekeeping loop deletes events older than AUTH_EVENT_RETENTION_DAYS, so the
    oldest row is not the start of recording -- it is whatever survived. Labelling it as the
    start would tell an auditor the terminal was not recording before that date when in fact
    it was and the rows were deleted on schedule. Those are different answers and this export
    must not pick the flattering one.
    """
    from server.routers import compliance as comp

    # len >= 2 skips the single-cell title row.
    head = {r[0]: r[1] for r in comp._preamble(
        "analyst", "2020-01-01T00:00:00+00:00", "2026-08-22T00:00:00+00:00", [],
        "2026-05-24T00:00:00+00:00") if len(r) >= 2}
    assert "oldest event retained" in head
    assert "audit recording began" not in head, (
        "a pruned trail must not be described as the start of recording")
    assert str(config.AUTH_EVENT_RETENTION_DAYS) in head["retention policy"]


def test_the_warning_names_deletion_as_a_possible_cause():
    from server.routers import compliance as comp

    flat = " ".join(c for row in comp._preamble(
        "analyst", "2020-01-01T00:00:00+00:00", "2026-08-22T00:00:00+00:00", [],
        "2026-05-24T00:00:00+00:00") for c in row)
    assert "EITHER nothing was recorded then OR" in flat
    assert "retention policy" in flat
    assert "cannot tell you which" in flat


def test_no_warning_when_the_window_sits_inside_the_retained_period():
    """The positive control -- without it every assertion above would pass against a preamble
    that warned unconditionally, which would be noise rather than honesty."""
    from server.routers import compliance as comp

    flat = " ".join(c for row in comp._preamble(
        "analyst", "2026-06-01T00:00:00+00:00", "2026-08-22T00:00:00+00:00", [{"at": "x"}],
        "2026-05-24T00:00:00+00:00") for c in row)
    assert "EITHER nothing was recorded then OR" not in flat


# --- the filing diff's internal payload ------------------------------------------------------

def _raw_section(marker):
    """A `raw` section with the full shape `_summary_material` reads -- an abbreviated stub
    crashes there, which is itself a reminder that `raw` is an internal contract."""
    return {"key": "Part I Item 1A", "title": "Risk Factors", "status": "changed",
            "added": [marker], "removed": [], "edits": [], "moved": [],
            "addedSentences": 1, "removedSentences": 0, "editedSentences": 0,
            "movedSentences": 0, "numericEdits": 0, "numericOnly": [],
            "oldSentences": 1, "newSentences": 2, "pairingSkipped": False}


def _stub_diff(monkeypatch, store):
    """Point the route at a built comparison we control, keeping the real cache semantics."""
    from server import filing_diff as core
    from server.routers import filing_diff as diff_router

    monkeypatch.setattr(diff_router.sec_client, "available", lambda: True)
    monkeypatch.setattr(core, "build_diff", lambda t, f: store)
    monkeypatch.setattr(diff_router, "_summarise", lambda *a, **k: None)
    return diff_router


def test_the_route_never_returns_the_internal_raw_payload(user_client, monkeypatch):
    """`raw` carries every changed sentence uncapped -- 4.4x the public view on a real Apple
    comparison, 243 KB against 55 KB. It exists for the summariser, not for the wire, and
    shipping it would also contradict the `truncated` flag sitting beside it.
    """
    store = {"available": True, "comparing": {}, "sectionsChanged": 1, "sectionsCompared": 1,
             "sections": [], "raw": [_raw_section("secret internals")]}
    _stub_diff(monkeypatch, store)

    body = user_client.get("/api/sec/AAPL/diff").json()
    assert "raw" not in body
    assert "secret internals" not in str(body)


def test_stripping_raw_does_not_strip_it_from_the_cache(user_client, monkeypatch):
    """The subtle half, and the reason the route builds a COPY rather than popping.

    `build_diff` caches the built comparison, and the summariser needs `raw` from it. Popping
    would serve the first request correctly and leave the cached object mutilated for every
    request after it -- a bug that only shows up on the second call.
    """
    store = {"available": True, "comparing": {}, "sectionsChanged": 1, "sectionsCompared": 1,
             "sections": [], "raw": [_raw_section("internals")]}
    _stub_diff(monkeypatch, store)

    user_client.get("/api/sec/AAPL/diff")
    assert "raw" in store, "the first response mutated the cached comparison"

    second = user_client.get("/api/sec/AAPL/diff").json()
    assert "raw" not in second
    assert "raw" in store, "the second response mutated the cached comparison"

def test_the_export_survives_the_planned_timestamptz_migration(user_client, monkeypatch):
    """DB2 migrates these TEXT timestamp columns to `timestamptz`. Its own plan says that
    "kills the lexicographic string comparison", and the deployment-readiness sheet already
    records DB2 breaking a wire contract elsewhere, so this is a scheduled change rather than
    a hypothetical one.

    After it, `earliest_at` returns a datetime while the window is an ISO string, and
    `_preamble` compares the two: `'<' not supported between instances of 'str' and
    'datetime.datetime'` -- a 500 on every export, on the day an unrelated migration lands.
    """
    from server import audit as audit_mod

    monkeypatch.setattr(audit_mod, "earliest_at",
                        lambda events=None: datetime(2026, 5, 24, tzinfo=timezone.utc))
    r = user_client.get("/api/compliance/export",
                        params={"since": "2020-01-01T00:00:00+00:00"})
    assert r.status_code == 200
    head = header_map(r.text)
    assert head["oldest event retained"].startswith("2026-05-24")
    assert "EITHER nothing was recorded then OR" in r.text, (
        "the warning must still fire when the column type changes underneath it")


# --- review findings ------------------------------------------------------------------------

def test_a_truncated_export_keeps_the_most_recent_activity(_db, monkeypatch):
    """`in_range` was `ORDER BY at ASC ... LIMIT`, so hitting the row cap kept the OLDEST rows
    and silently dropped the newest. On the default 90-day window that is the end an auditor is
    looking for, and the WARNING said only "narrow it and export again"."""
    for i in range(6):
        audit.record("copilot_answered", user_id=None, username="reviewer",
                     detail=f"seq={i}")

    rows = audit.in_range(user_id=None, events=frozenset({"copilot_answered"}),
                          since=None, until=None, limit=3)
    details = [r["detail"] for r in rows]
    assert details == ["seq=3", "seq=4", "seq=5"], (
        "kept %r -- a truncated export must keep the newest, and still return them "
        "oldest-first" % details)


def test_the_console_and_the_route_share_one_filing_diff_allowance(_db, monkeypatch):
    """Only the HTTP route charged `RL_FILING_DIFF_PER_USER`; the console tool called
    `build_diff` directly. Two entry points to two complete filing fetches, against one shared
    SEC User-Agent, and one of them was free."""
    from server import config, filing_diff, ratelimit
    from server.routers import copilot

    monkeypatch.setattr(config, "RL_FILING_DIFF_PER_USER", (1, 3600))
    monkeypatch.setattr(filing_diff, "build_diff", lambda t, f: {
        "available": True, "comparing": {}, "sectionsChanged": 0, "sectionsCompared": 3,
        "sections": []})

    user = {"id": "00000000-0000-0000-0000-0000000000aa", "username": "reviewer"}
    actor_id, _ = audit.identity(user)

    # Spend the single allowance the way the ROUTE spends it.
    first = ratelimit.take(f"filing_diff:user:{actor_id}", limit=1, window_sec=3600)
    assert first.allowed

    # Registration is gated on the filings tool being enabled, which it is not in the test
    # environment -- so put it in the roster explicitly and exercise the real binding.
    monkeypatch.setitem(copilot.TOOL_FNS, "get_filing_changes", copilot.get_filing_changes)

    # The console must now be refused off the same bucket, not handed a second allowance.
    tool = copilot._bound_tools(user)["get_filing_changes"]
    out = tool("AAPL", "10-K")
    assert "rate-limited" in out
    assert "NOT a finding" in out, "a refusal the model could soften into a finding"
