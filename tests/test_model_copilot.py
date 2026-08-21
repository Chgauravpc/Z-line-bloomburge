"""Tests for server/routers/model_copilot.py and server/modeling/uploads.py.

The behaviour under test is the one that keeps a fabricated number out of a workbook: an
incomplete spec must produce a QUESTION back to the model, not a file. build_model is the
only path from the LLM to a workbook, so if that path refuses to guess, nothing else can.
"""

import csv
import io
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import Workbook

from server import config, db, llm
from server.modeling import schema, store, templates, uploads
from server.routers import model_copilot


@pytest.fixture(autouse=True)
def clean_stores():
    store.uploads.clear()
    store.workbooks.clear()
    yield
    store.uploads.clear()
    store.workbooks.clear()


@pytest.fixture(autouse=True)
def _db(zlcg_db):
    # chat() now calls the real llm_budget.decline_reason() before reaching llm.run_tools
    # (unless a test stubs it), which is backed by zlcg.db -- every test in this file needs
    # its own database, or a subset of them would silently touch the real one.
    db.init_db()


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(model_copilot.router)
    return TestClient(app)


@pytest.fixture
def authed(client):
    """A3: upload and download now require a real session. Registers one and returns both
    the authenticated client and that user's id, since a test building a workbook directly
    through `Session(...)` (bypassing the HTTP chat endpoint) has to bind it to the SAME
    owner the client is logged in as, or download() 404s exactly the way it would for a
    stranger's token."""
    from server.routers import auth as auth_router
    client.app.include_router(auth_router.router)
    client.post("/api/auth/register", json={"username": "modeltest", "password": "correct-horse-1"})
    with db.get_db() as conn:
        row = conn.execute("SELECT id FROM users WHERE username = %s", ("modeltest",)).fetchone()
    return client, row["id"]


def session():
    return model_copilot.Session(None)


def good_spec():
    return {
        "model_type": "income_statement",
        "company": "Harbour Freight Rail",
        "periods": ["FY2024", "FY2025"],
        "sections": {"revenue": [{"label": "Intermodal haulage", "values": [800.0, 860.0]}],
                     "operating_expenses": [{"label": "Crew and dispatch",
                                             "values": [300.0, 315.0]}]},
        "assumptions": {"tax_rate": 0.25},
    }


# --- build_model, the only path to a workbook -------------------------------------------

def test_incomplete_spec_asks_rather_than_builds():
    s = session()
    spec = good_spec()
    spec["assumptions"] = {}
    result = model_copilot._build_model(s, spec)
    assert result.startswith("MISSING INPUTS")
    assert "tax_rate" in result
    assert "do not supply these yourself" in result
    assert s.download is None


def test_complete_spec_produces_a_download_token():
    s = session()
    result = model_copilot._build_model(s, good_spec())
    assert "workbook built" in result
    assert s.download["token"]
    assert s.download["filename"] == "harbour-freight-rail-income-statement.xlsx"
    assert s.download["url"].endswith(s.download["token"])
    assert store.workbooks.get(s.download["token"], owner=s.owner_id)["data"][:2] == b"PK"


def test_build_model_accepts_a_json_string_spec():
    """Models occasionally send the object as a JSON string rather than an object."""
    import json
    s = session()
    assert "workbook built" in model_copilot._build_model(s, json.dumps(good_spec()))
    assert s.download is not None


def test_build_model_rejects_a_non_object_spec():
    s = session()
    assert model_copilot._build_model(s, "not json at all").startswith("error")
    assert s.download is None


def test_build_model_reply_carries_no_computed_value():
    s = session()
    result = model_copilot._build_model(s, good_spec())
    # It reports the inputs it used and nothing that looks like an output.
    assert "Intermodal haulage" in result
    assert "must not state what" in result


# --- SEC seeding ------------------------------------------------------------------------

def test_sec_seed_reports_only_what_the_cache_holds(monkeypatch):
    from server.cache import cache
    # `_backend._data` (O1's KVBackend seam), not `cache._data` directly -- isolates this
    # test's cache.set() calls from every other test sharing the global `cache` singleton.
    monkeypatch.setattr(cache._backend, "_data", dict(cache._backend._data), raising=False)
    cache.set("sec:facts", {"NSC": {"rev": 3.1e9, "netIncome": 6.4e8, "assets": 4.2e10,
                                    "asOf": "2025-12-31", "trend": []}})
    out = model_copilot._get_sec_financials("nsc")
    assert "3100000000" in out.replace(".0", "") or "3.1e+09" in out
    assert "NOT a complete statement" in out
    assert "liabilities" not in out
    # The cached entry carries no annual figures, so the annual block must be absent rather than
    # present-and-empty: an empty object reads as "the filer reports nothing", which is a
    # different claim from "we did not fetch it". Matched as a dict key, not as a substring --
    # the note names the block too, and that mention is not the block.
    assert "'annualIncomeStatement':" not in out


def test_the_sec_seed_separates_annual_figures_from_the_latest_quarter(monkeypatch):
    """Mixing the two silently multiplies a margin by about four. The payload keeps them in
    different blocks and the note says which is which, so the model cannot pair them by accident
    without ignoring a label it was handed."""
    from server.cache import cache
    monkeypatch.setattr(cache._backend, "_data", dict(cache._backend._data), raising=False)
    cache.set("sec:facts", {"NSC": {"rev": 3.1e9, "revAnnual": 12.2e9, "cogs": 7.0e9,
                                    "grossProfit": 5.2e9, "da": 1.4e9, "netIncomeAnnual": 2.9e9,
                                    "asOf": "2025-12-31", "trend": []}})
    out = model_copilot._get_sec_financials("nsc")
    assert "'annualIncomeStatement':" in out
    assert "'latestQuarter':" in out
    assert "12200000000" in out.replace(".0", "") or "1.22e+10" in out
    assert "FULL-YEAR" in out and "QUARTER" in out


def test_sec_seed_says_so_when_there_is_nothing(monkeypatch):
    from server.cache import cache
    cache.set("sec:facts", {})
    monkeypatch.setattr("server.sec_client.memoized", lambda *a, **k: {})
    out = model_copilot._get_sec_financials("ZZZZ")
    assert "no SEC financial data" in out
    assert "do not supply your own" in out

# The comps tools (get_peer_candidates, get_comps_financials, build_comps) are covered in
# tests/test_modeling_comps.py, alongside the engine they feed.

# --- uploads ----------------------------------------------------------------------------

def csv_bytes(rows):
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    return buf.getvalue().encode()


def xlsx_bytes(rows):
    wb = Workbook()
    for row in rows:
        wb.active.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


SAMPLE = [
    ["Line item", "FY2024", "FY2025"],
    ["Intermodal haulage", "1,200.5", "1,310.0"],
    ["Bulk commodity haulage", "(45.0)", "52.0"],
    ["see note 4", "n/a", "n/a"],
]


def test_csv_upload_keeps_labels_and_parses_accounting_formats():
    parsed = uploads.parse("actuals.csv", csv_bytes(SAMPLE))
    assert parsed["periods"] == ["FY2024", "FY2025"]
    assert parsed["rows"][0] == {"label": "Intermodal haulage", "values": [1200.5, 1310.0]}
    assert parsed["rows"][1]["values"][0] == -45.0
    assert parsed["skipped"] == ["see note 4"]


def test_xlsx_upload_parses_the_same_way():
    parsed = uploads.parse("actuals.xlsx", xlsx_bytes(SAMPLE))
    assert parsed["periods"] == ["FY2024", "FY2025"]
    assert [r["label"] for r in parsed["rows"]] == ["Intermodal haulage",
                                                    "Bulk commodity haulage"]


def test_summary_reports_what_was_skipped():
    summary = uploads.summarize(uploads.parse("actuals.csv", csv_bytes(SAMPLE)))
    assert "2 line items across 2 periods" in summary
    assert "skipped 1 non-numeric rows" in summary


@pytest.mark.parametrize("name,data,fragment", [
    ("model.pdf", b"%PDF-1.4", "not accepted"),
    ("model.csv", b"", "empty"),
    ("model.csv", b"only one column\nand another\n", "one column per period"),
    ("model.csv", b"Line item,FY2025\nsee note,n/a\n", "no numeric rows"),
])
def test_bad_uploads_are_rejected_with_a_reason(name, data, fragment):
    with pytest.raises(uploads.UploadRejected) as exc:
        uploads.parse(name, data)
    assert fragment in str(exc.value)


def test_oversize_upload_is_rejected(monkeypatch):
    monkeypatch.setattr(config, "MODELING_UPLOAD_MAX_BYTES", 32)
    with pytest.raises(uploads.UploadRejected) as exc:
        uploads.parse("actuals.csv", csv_bytes(SAMPLE))
    assert "over the" in str(exc.value)


# --- HTTP surface -----------------------------------------------------------------------

def test_upload_endpoint_returns_a_token(authed):
    client, owner_id = authed
    res = client.post("/api/model/upload",
                      files={"file": ("actuals.csv", csv_bytes(SAMPLE), "text/csv")})
    assert res.status_code == 200
    body = res.json()
    assert body["uploadToken"]
    assert body["rowCount"] == 2
    assert store.uploads.get(body["uploadToken"], owner=owner_id)["periods"] == ["FY2024", "FY2025"]


def test_upload_endpoint_reports_a_rejection_in_band(authed):
    client, _owner_id = authed
    res = client.post("/api/model/upload",
                      files={"file": ("notes.pdf", b"%PDF-1.4", "application/pdf")})
    assert res.status_code == 200
    assert "not accepted" in res.json()["error"]


def test_upload_and_download_401_without_a_session(client):
    """A1/A3 belt and braces: these two routes carry their own strict dependency, not just
    the router-level one main.py adds -- so a bare-router mount (no AUTHENTICATED list) still
    refuses an anonymous caller."""
    res = client.post("/api/model/upload",
                      files={"file": ("actuals.csv", csv_bytes(SAMPLE), "text/csv")})
    assert res.status_code == 401
    assert client.get("/api/model/download/whatever").status_code == 401


def test_download_serves_the_workbook_with_the_right_content_type(authed):
    client, owner_id = authed
    s = model_copilot.Session(None, owner_id=owner_id)
    model_copilot._build_model(s, good_spec())
    res = client.get(f"/api/model/download/{s.download['token']}")
    assert res.status_code == 200
    assert res.headers["content-type"] == model_copilot.XLSX_MEDIA
    assert s.download["filename"] in res.headers["content-disposition"]
    assert res.content[:2] == b"PK"


def test_download_of_someone_elses_token_404s_identically_to_an_expired_one(authed):
    """A distinguishable response would be an oracle telling an attacker which tokens exist."""
    client, owner_id = authed
    # A fresh uuid4 rather than `owner_id + 1000`: AUTH5 made owner ids UUIDs, which have no
    # arithmetic. `uuid4()` is a stronger statement of intent anyway -- "some other owner",
    # not "the neighbouring id" -- and the collision probability is nil.
    other_owner = uuid4()
    assert other_owner != owner_id
    s = model_copilot.Session(None, owner_id=other_owner)
    model_copilot._build_model(s, good_spec())
    res = client.get(f"/api/model/download/{s.download['token']}")
    expired = client.get("/api/model/download/nope")
    assert res.status_code == expired.status_code == 404
    assert res.text == expired.text


def test_download_of_an_expired_token_says_so(authed):
    client, _owner_id = authed
    res = client.get("/api/model/download/nope")
    assert res.status_code == 404
    assert "expired" in res.text


def test_chat_is_offline_without_a_key(client, monkeypatch):
    monkeypatch.setattr(llm, "available", lambda: False)
    res = client.post("/api/model/chat", json={"question": "build me a DCF"})
    assert res.status_code == 200
    assert "MODELING OFFLINE" in res.json()["answer"]


def test_chat_is_offline_when_the_feature_flag_is_off(client, monkeypatch):
    monkeypatch.setattr(config, "MODELING_ENABLED", False)
    res = client.post("/api/model/chat", json={"question": "build me a DCF"})
    assert "MODELING OFFLINE" in res.json()["answer"]


def test_chat_returns_the_download_when_a_tool_built_one(authed, monkeypatch):
    client, _owner_id = authed
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr("server.llm_budget.decline_reason", lambda subject: None)

    def fake_run_tools(messages, tools, fns, **kw):
        fns["build_model"](spec=good_spec())
        return "Workbook ready. Assumptions used: tax rate 25%."

    monkeypatch.setattr(llm, "run_tools", fake_run_tools)
    res = client.post("/api/model/chat", json={"question": "income statement please"})
    body = res.json()
    assert body["download"]["filename"] == "harbour-freight-rail-income-statement.xlsx"
    assert client.get(body["download"]["url"]).status_code == 200


def test_chat_omits_download_when_nothing_was_built(client, monkeypatch):
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr("server.llm_budget.decline_reason", lambda subject: None)
    monkeypatch.setattr(llm, "run_tools",
                        lambda *a, **k: "What tax rate should I use?")
    body = client.post("/api/model/chat", json={"question": "dcf for us"}).json()
    assert "download" not in body
    assert "tax rate" in body["answer"]


def test_chat_tells_the_model_a_file_is_attached(client, monkeypatch):
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr("server.llm_budget.decline_reason", lambda subject: None)
    token = store.uploads.put(uploads.parse("actuals.csv", csv_bytes(SAMPLE)), owner=None)
    seen = {}

    def fake_run_tools(messages, tools, fns, **kw):
        seen["user"] = messages[-1]["content"]
        seen["upload"] = fns["get_uploaded_inputs"]()
        return "ok"

    monkeypatch.setattr(llm, "run_tools", fake_run_tools)
    client.post("/api/model/chat",
                json={"question": "use my file", "uploadToken": token, "ticker": "nsc"})
    assert "actuals.csv" in seen["user"]
    assert "NSC" in seen["user"]
    assert "Intermodal haulage" in seen["upload"]


def test_uploaded_inputs_tool_without_a_file_says_to_ask(client):
    assert "no file is attached" in model_copilot._get_uploaded_inputs(session())


def test_rate_limit_is_reported_in_band(client, monkeypatch):
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr("server.llm_budget.decline_reason", lambda subject: None)

    def boom(*a, **k):
        raise llm.LLMRateLimitError("x")

    monkeypatch.setattr(llm, "run_tools", boom)
    res = client.post("/api/model/chat", json={"question": "hi"})
    assert res.status_code == 200
    assert "MODELING BUSY" in res.json()["answer"]


# --- store ------------------------------------------------------------------------------

def test_store_expires_entries(monkeypatch):
    s = store.TTLStore(ttl=0.0, max_entries=4)
    token = s.put({"a": 1}, owner=1)
    assert s.get(token, owner=1) is None


def test_store_evicts_beyond_its_cap():
    s = store.TTLStore(ttl=60, max_entries=2)
    tokens = [s.put(i, owner=1) for i in range(4)]
    alive = [t for t in tokens if s.get(t, owner=1) is not None]
    assert len(alive) == 2
    assert tokens[-1] in alive


def test_store_refuses_a_token_owned_by_someone_else():
    s = store.TTLStore(ttl=60, max_entries=4)
    token = s.put("secret", owner=1)
    assert s.get(token, owner=1) == "secret"
    assert s.get(token, owner=2) is None, "a token owned by a different user must not resolve"


def test_tool_schema_descriptions_forbid_supplying_derived_values():
    build = next(t for t in model_copilot.TOOL_SCHEMAS
                 if t["function"]["name"] == "build_model")
    desc = build["function"]["description"]
    assert "never a subtotal" in desc
    assert "dcf" in desc
    # Whatever is advertised, the prohibition is what the description must carry: the agent may
    # name sections and assumptions and never a computed figure. The statement types made this
    # sharper rather than softer -- they are the models with the most subtotals to smuggle.
    for key in ("income_statement", "balance_sheet", "cash_flow", "three_statement"):
        assert key in desc
    derived = {d.key for m in schema.MODEL_TYPES.values() for d in m.derived}
    for key in ("gross_profit", "net_income", "ebitda", "balance_check"):
        assert key in derived
        assert f"'{key}'" not in desc, f"{key} is derived and must not read as a field to supply"


def _desc(name):
    return " ".join(next(t["function"]["description"] for t in model_copilot.TOOL_SCHEMAS
                         if t["function"]["name"] == name).split())


def _session():
    return model_copilot.Session(None)


def test_every_advertised_tool_has_an_implementation_and_a_dispatch_entry():
    """The roster, the impl map and the dispatch must name the same tools.

    `TOOL_IMPLS` exists so a description can be checked against the function that serves it:
    `_tools` binds most of them into session-carrying lambdas, and a lambda has no docstring,
    which is the mechanical reason this router never got the schema/docstring guard
    `copilot.py` has had since the get_quote incident. A map that drifts out of step with the
    schemas would silently exempt whatever fell out of it.
    """
    advertised = {t["function"]["name"] for t in model_copilot.TOOL_SCHEMAS}
    assert advertised == set(model_copilot.TOOL_IMPLS), "TOOL_IMPLS is out of step with the schemas"
    assert advertised == set(model_copilot._tools(_session())), "dispatch is out of step"
    for name, fn in model_copilot.TOOL_IMPLS.items():
        assert callable(fn), f"{name} maps to something that is not callable"


def test_tool_descriptions_do_not_contradict_their_implementations():
    """Three descriptions had drifted into saying the opposite of what the code does.

    A description is not documentation -- it is the prompt text the model reads to decide when
    and how to call a tool -- so each of these was a live behaviour bug. They are pinned
    individually rather than by comparing text with the docstring, because unlike `copilot.py`
    this router deliberately writes descriptions for the model and docstrings for the engineer,
    and forcing them equal would wreck both.
    """
    # Ranked by SIC industry first since the peer-selection fix; sector-and-size ranking is the
    # DISCARDED approach that handed Norfolk Southern a peer set of Honeywell and Northrop.
    peers = _desc("get_peer_candidates").lower()
    assert "industry" in peers, "the ranking is industry-first and the model needs to know"
    assert "same gics sector, ranked by market-cap proximity" not in peers, (
        "this advertises the ranking the code was changed to stop doing")

    # Reaches every advertised type, not just the DCF. The opening sentence outlived the v1
    # scope lock by thirteen model types.
    build = _desc("build_model")
    assert not build.startswith("Build a DCF valuation workbook"), (
        "build_model introduces itself as the DCF tool but serves "
        f"{len(model_copilot._ADVERTISED)} types")
    for key in ("three_statement", "lbo", "merger", "sotp"):
        assert key in build, f"{key} is advertised but the model is never told build_model does it"

    # Read-only. build_comps re-reads every figure server-side, so retyping from here is wasted
    # rounds against a guardrail the description used to argue against.
    financials = _desc("get_comps_financials").lower()
    assert "not an input path" in financials or "not for" in financials, (
        "the docstring calls this explicitly not an input path; the description must agree")
    assert "for use as comps model inputs" not in financials


# What each tool's description MUST say and MUST NOT say, as lowercase substrings.
#
# The pins above cover the three that had already drifted. This covers the roster, and it exists
# because of how the drift got in: nothing forced a NEW tool's description to be checked at all.
# `get_segment_candidates` was added to a router with a guard on it and slipped past that guard
# entirely, which is the same unguarded-roster problem one level up.
#
# Deliberately not a docstring comparison and not a keyword heuristic. This router writes
# descriptions for the model and docstrings for engineers, and two implementations have no
# docstring at all, so equality would wreck both; and a "does the description repeat a guardrail"
# rule flags tools whose description is perfectly accurate. Making the CHECKS roster-complete is
# the honest version: adding a tool means stating what its prompt text has to claim.
_DESCRIPTION_PINS = {
    # "never a complete statement" is the honest bit: the tool is a seed, and a model told
    # otherwise backs operating expenses out of the totals it was given.
    "get_sec_financials":     (["as-filed", "never a complete statement"], []),
    "get_uploaded_inputs":    (["attached"], []),
    "get_peer_candidates":    (["industry"], ["same gics sector, ranked by market-cap"]),
    "get_segment_candidates": (["suggestion", "confirm", "source"], ["sourced segments"]),
    "get_comps_financials":   (["read-only"], ["for use as comps model inputs"]),
    "get_cost_of_capital":    (["read-only"], []),
    "build_model":            (["model_type"], ["build a dcf valuation workbook"]),
    "build_comps":            (["only the target"], []),
    "build_ratios":           (["ticker"], []),
    "build_spread":           (["tie-out", "single historical period"], []),
}


def test_every_tool_in_the_roster_has_its_description_pinned():
    """A tool added without a pin is a description nobody checks -- which is how this started."""
    advertised = {t["function"]["name"] for t in model_copilot.TOOL_SCHEMAS}
    assert advertised == set(_DESCRIPTION_PINS), (
        "state what the new tool's description must and must not say: "
        f"{sorted(advertised ^ set(_DESCRIPTION_PINS))}")


@pytest.mark.parametrize("name", sorted(_DESCRIPTION_PINS))
def test_a_tool_description_claims_what_it_should_and_nothing_it_should_not(name):
    desc = _desc(name).lower()
    must, must_not = _DESCRIPTION_PINS[name]
    for phrase in must:
        assert phrase in desc, f"{name}: description no longer says {phrase!r}"
    for phrase in must_not:
        assert phrase not in desc, f"{name}: description has drifted back to {phrase!r}"


def test_comps_tools_are_scoped_and_numberless():
    names = {t["function"]["name"] for t in model_copilot.TOOL_SCHEMAS}
    assert {"get_peer_candidates", "get_comps_financials", "build_comps"} <= names
    comps = next(t for t in model_copilot.TOOL_SCHEMAS
                 if t["function"]["name"] == "build_comps")
    desc = comps["function"]["description"].lower()
    # The agent passes only tickers; it must not pass figures or multiples.
    assert "only the target" in desc and "do not pass any numbers" in desc


def test_system_prompt_forbids_inventing_and_renaming():
    p = model_copilot.SYSTEM_PROMPT
    assert "NEVER INVENT A FIGURE" in p
    assert "LINE ITEMS ARE THE USER'S" in p
    assert "ASK THE USER FOR IT" in p


def test_every_advertised_model_type_is_one_the_engine_can_actually_build():
    """The list was widened one entry at a time as each model was finished, rather than exposing
    everything in MODEL_TYPES -- which would offer a model the moment it existed in the engine,
    tested or not. Now that all of them are finished the guard inverts: nothing may be advertised
    that the engine cannot build, so a key deleted or renamed in the schema fails here instead of
    at a user's request."""
    build = next(t for t in model_copilot.TOOL_SCHEMAS
                 if t["function"]["name"] == "build_model")
    desc = build["function"]["description"]
    assert "dcf" in desc and "debt_schedule" in desc
    for key in model_copilot._ADVERTISED:
        assert key in schema.MODEL_TYPES, f"{key} is advertised but not a model type"
        assert key in templates.BUILDERS, f"{key} is advertised with no builder"
        assert key in desc, f"{key} is advertised but absent from the tool description"
    # comps and ratios have their own tools, because they source their own figures rather than
    # taking a spec of the user's rows.
    assert "comps" not in model_copilot._ADVERTISED
    assert "ratios" not in model_copilot._ADVERTISED


def test_no_model_type_is_stranded_in_the_engine():
    """The v1 scope lock is fully lifted, so every type the engine can build is reachable --
    through build_model, or through a tool of its own. A type in MODEL_TYPES that no tool exposes
    is dead weight a reader would mistake for a feature."""
    own_tool = {"comps", "ratios"}
    stranded = set(schema.MODEL_TYPES) - set(model_copilot._ADVERTISED) - own_tool
    assert not stranded, f"built but unreachable: {sorted(stranded)}"


def test_the_debt_schedule_tranche_shape_is_documented_for_the_model():
    build = next(t for t in model_copilot.TOOL_SCHEMAS
                 if t["function"]["name"] == "build_model")
    desc = build["function"]["description"]
    assert "tranches" in desc
    assert "FRACTIONS" in desc, "a rate sent as 7.5 rather than 0.075 is a hundredfold error"


def test_precedents_is_advertised_with_its_source_requirement():
    """The terminal cannot source deal data, so the tool description has to say the figures are the
    user's -- otherwise the model has no reason not to supply them from memory."""
    build = next(t for t in model_copilot.TOOL_SCHEMAS
                 if t["function"]["name"] == "build_model")
    desc = build["function"]["description"]
    assert "precedents" in desc
    assert "source` is REQUIRED" in desc or "source is REQUIRED" in desc
    assert "cannot source deal data" in desc


def test_the_prompt_forbids_supplying_transactions_from_memory():
    p = model_copilot.SYSTEM_PROMPT
    assert "THE TERMINAL HAS NO DEAL DATA" in p
    assert "Do NOT list deals from memory" in p
    assert "invented history" in p


def test_merger_is_advertised_with_its_mix_constraint():
    build = next(t for t in model_copilot.TOOL_SCHEMAS
                 if t["function"]["name"] == "build_model")
    desc = build["function"]["description"]
    assert "merger" in desc
    assert "MUST sum to 1" in desc
    assert "both are derived" in desc, "the model must not supply pro-forma EPS or the accretion"


def test_the_prompt_makes_the_copilot_ask_how_a_deal_is_funded():
    """A deal can be accretive on one mix and dilutive on another, so assuming all cash is not a
    harmless default."""
    p = model_copilot.SYSTEM_PROMPT
    assert "accretive on one mix and dilutive on another" in p
    assert "ask rather than assuming all cash" in p
    assert "breakeven synergies" in p


def test_sotp_is_advertised_with_its_sourcing_and_negative_segment_rules():
    build = next(t for t in model_copilot.TOOL_SCHEMAS
                 if t["function"]["name"] == "build_model")
    desc = build["function"]["description"]
    assert "sotp" in desc
    assert "REQUIRED per segment" in desc
    assert "negative segment" in desc


def test_the_prompt_records_why_segments_are_not_auto_sourced():
    """The measurement behind the decision, where the copilot will see it: without the reason, a
    future change could quietly wire the unreliable scraper back in."""
    p = model_copilot.SYSTEM_PROMPT
    assert "segment reader is unreliable" in p
    assert "Corporate And Eliminations" in p


# --- a turn must never reach the user blank --------------------------------------------------
#
# run_tools reports "the model produced no text" as "" and the router only guarded against None,
# so an empty string passed straight through as an empty chat bubble. Measured against the live
# model this happened on roughly two first attempts in five.

def _chat(client, monkeypatch, answers, key="k"):
    """Drive one turn with a scripted sequence of run_tools return values."""
    calls = []

    def fake(messages, tools, fns, **kw):
        calls.append(1)
        return answers[min(len(calls) - 1, len(answers) - 1)]

    monkeypatch.setattr(model_copilot.llm, "run_tools", fake)
    monkeypatch.setattr(model_copilot.llm, "available", lambda: True)
    r = client.post("/api/model/chat", json={"question": "build me something", "history": []})
    return r, calls


def test_an_empty_answer_with_no_workbook_is_retried_once(client, monkeypatch):
    r, calls = _chat(client, monkeypatch, ["", "here is your model"])
    assert len(calls) == 2, "the nothing-at-all case must be retried"
    assert r.json()["answer"] == "here is your model"


def test_a_normal_answer_is_not_retried(client, monkeypatch):
    _r, calls = _chat(client, monkeypatch, ["all done"])
    assert len(calls) == 1, "a retry on a good turn would double latency and token spend"


def test_two_empty_answers_report_the_failure_rather_than_a_blank(client, monkeypatch):
    r, calls = _chat(client, monkeypatch, ["", ""])
    assert len(calls) == 2
    answer = r.json()["answer"]
    assert answer.strip(), "a blank chat bubble is not an answer"
    assert "returned nothing" in answer


def test_whitespace_only_counts_as_empty(client, monkeypatch):
    r, _calls = _chat(client, monkeypatch, ["   \n  ", "  "])
    assert "returned nothing" in r.json()["answer"]


def test_an_empty_answer_that_built_a_workbook_describes_the_file(client, monkeypatch):
    """The model can finish its tool calls and then say nothing. There IS something to report,
    and it is not the figures -- those live in the workbook where they can be seen computed."""
    built = {"token": "abc", "filename": "demo-dcf.xlsx", "url": "/api/model/download/abc"}

    def fake(messages, tools, fns, **kw):
        # Reach into the session the router passed to the tools and record a download, the way a
        # real build_model call does.
        fake.session.download = built
        return ""

    real_tools = model_copilot._tools

    def spy(session):
        fake.session = session
        return real_tools(session)

    monkeypatch.setattr(model_copilot, "_tools", spy)
    monkeypatch.setattr(model_copilot.llm, "run_tools", fake)
    monkeypatch.setattr(model_copilot.llm, "available", lambda: True)
    r = client.post("/api/model/chat", json={"question": "build a dcf", "history": []})
    d = r.json()
    assert d["download"]["filename"] == "demo-dcf.xlsx"
    assert "demo-dcf.xlsx" in d["answer"]
    assert "live formula" in d["answer"]


def test_a_failed_call_is_still_distinguished_from_an_empty_one(client, monkeypatch):
    """None means the call failed; "" means the model said nothing. Different causes, and the
    user is told which."""
    monkeypatch.setattr(model_copilot.llm, "run_tools", lambda *a, **k: None)
    monkeypatch.setattr(model_copilot.llm, "available", lambda: True)
    r = client.post("/api/model/chat", json={"question": "x", "history": []})
    assert "model call failed" in r.json()["answer"]


# --- sourcesAvailableFor spoke a different vocabulary from `sources` -----------------------

def test_revenue_can_actually_be_reported_as_sourced():
    """`RATIO_DRIVERS` declares `revenue`; the payload calls it `rev`/`revAnnual`. Matching driver
    names against `sources` directly meant the most important driver in the set could NEVER be
    listed as sourced, however complete its provenance was."""
    from server.routers import model_copilot as mc
    src = {"revAnnual": {"tag": "Revenues", "accn": "a"},
           "netIncomeAnnual": {"tag": "NetIncomeLoss", "accn": "a"},
           "netIncome": {"tag": "NetIncomeLoss", "basis": "quarterly", "accn": "a"}}
    available = sorted(n for n, fk in mc._RATIO_DRIVER_FACT.items() if src.get(fk))
    assert "revenue" in available
    assert sorted(k for k in src if k in schema.RATIO_DRIVERS) == ["netIncome"], (
        "the old expression found only the quarterly net income")


def test_net_income_resolves_to_the_figure_the_ratios_actually_used():
    """`netIncome` IS a key in `sources`, but it is the QUARTERLY figure; the ratio sheet uses
    `netIncomeAnnual`. The provenance offered to the model described a number it had not used."""
    from server.routers import model_copilot as mc
    assert mc._RATIO_DRIVER_FACT["netIncome"] == "netIncomeAnnual"
    assert mc._RATIO_DRIVER_FACT["revenue"] == "revAnnual"


def test_every_declared_ratio_driver_has_a_fact_key():
    """If the two ever diverge, a driver silently stops being reportable -- which is how the
    original defect went unnoticed."""
    from server.routers import model_copilot as mc
    assert set(mc._RATIO_DRIVER_FACT) == set(schema.RATIO_DRIVERS)
