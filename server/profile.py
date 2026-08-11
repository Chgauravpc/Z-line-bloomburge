"""What a user profile IS -- the vocabulary, before anything stores one.

P1-b of the adaptive terminal (CLAUDE.md section 6). Written before the table exists on purpose:
once profiles are persisted, changing what a value MEANS is a data migration, and once one
reaches a system prompt the shape of the field is a security property rather than a modelling
preference.

Three rules hold this together.

**1. Bounded, never free text.** Role and intent are closed sets. A free-text "tell us about your
job" field would key into nothing -- every consumer would have to pattern-match it -- and it would
put attacker-controlled prose inside two system prompts.

**2. The profile never reaches a prompt as text; it SELECTS prompt text.** `prompt_lines` looks a
value up in a table of sentences written here, and returns those. Nothing a user typed is ever
interpolated. That is deliberately stronger than validating the input: even if a bad value were
somehow persisted -- a migration, a manual edit, a bug in a future endpoint -- the worst it can do
is fail to match and contribute nothing. Prompt injection through the profile is not mitigated,
it is structurally unavailable.

**3. Industry is DERIVED from the universe, never listed here.** `config.UNIVERSE` tags every
ticker with its GICS sector and the frontend already builds its filters from the live rows rather
than a constant, precisely so the options cannot drift from what the backend tags. A second
hardcoded list here would be a third copy waiting to disagree with both.

Every value below earns its place by changing something real. A role that selects nothing is
decoration, and it is worse than decoration once a user has told us about themselves and watched
the terminal ignore it.
"""

from server import config
from server.config import UNIVERSE

# --- roles ------------------------------------------------------------------------------------
#
# Chosen against what this terminal actually does rather than against job titles in general. Each
# one names surfaces and model types that already exist -- the modelling engine's fifteen types
# split along these lines almost exactly, which is the strongest evidence the split is real and
# not invented.
ROLES: dict[str, str] = {
    "equity_research": "Equity research",
    "investment_banking": "Investment banking",
    "private_equity": "Private equity / sponsor",
    "credit": "Credit / leveraged finance",
    "corporate_finance": "Corporate finance / FP&A",
    "portfolio_management": "Portfolio management",
    "trading": "Trading",
    "generalist": "Generalist / not stated",
}

# --- intents ----------------------------------------------------------------------------------
#
# What someone is here to do, which is not the same as who they are: a credit analyst screening
# for ideas wants the screener, and the same analyst mid-diligence wants filings. Deliberately the
# smallest of the three and the most speculative -- it is the one most likely to be dropped if it
# turns out to select nothing a role does not already imply. Recorded as a doubt rather than
# discovered as one later.
INTENTS: dict[str, str] = {
    "value_a_company": "Value a specific company",
    "monitor_positions": "Monitor positions and risk",
    "find_ideas": "Screen for ideas",
    "diligence_filings": "Read filings and disclosures",
    "track_macro": "Track macro and rates",
    "unstated": "Not stated",
}

# --- what each value contributes to a system prompt --------------------------------------------
#
# Sentences, written here, selected by key. See rule 2 above: this table is the reason a profile
# cannot carry an injection. Kept factual and about the DATA rather than flattering the user --
# "they work on X, so prefer Y" is context; "you are an expert banker" is roleplay, and this
# codebase has enough trouble with models asserting things without inviting more.
_ROLE_PROMPT: dict[str, str] = {
    "equity_research": (
        "The user works in equity research. Lead with comparables, DCF and the earnings surface; "
        "prefer per-share figures and say which period each is on."),
    "investment_banking": (
        "The user works in investment banking. Comparable companies, precedent transactions and "
        "merger accretion/dilution are the usual deliverables."),
    "private_equity": (
        "The user works at a sponsor. LBO returns, the debt schedule and entry/exit multiples "
        "matter more than public-market screening."),
    "credit": (
        "The user works in credit. Lead with leverage, coverage, the debt schedule and covenant "
        "headroom; equity value is secondary to whether the debt is serviceable."),
    "corporate_finance": (
        "The user works in corporate finance or FP&A. The 13-week cash flow, budget variance and "
        "the three-statement model are the relevant tools; they are modelling their own company, "
        "not valuing someone else's."),
    "portfolio_management": (
        "The user manages a portfolio. Concentration, sector exposure and position-level moves "
        "matter more than single-name deep dives."),
    "trading": (
        "The user trades. Prefer live prices, moves and the options calculator; a workbook is "
        "rarely the answer they want."),
    "generalist": "",
}

_INTENT_PROMPT: dict[str, str] = {
    "value_a_company": "Right now they are trying to value a specific company.",
    "monitor_positions": "Right now they are monitoring positions and risk.",
    "find_ideas": "Right now they are screening for ideas rather than working on one name.",
    "diligence_filings": "Right now they are reading filings and disclosures.",
    "track_macro": "Right now they are tracking macro and rates.",
    "unstated": "",
}

# Sequential workflows, sub-plan E (docs/plans/SEQUENTIAL-WORKFLOWS-PLAN.md TRAP 4). One constant
# rather than a table keyed by intent: which STEPS exist is already said by the intent line above
# and by the per-question aiContext suffix the frontend appends (app-shell.tsx); this sentence only
# discloses that a suggested sequence exists at all, so a future intent needs no matching entry
# here to stay covered. Appended INSIDE `prompt_lines`, never at a second injection site -- that is
# what keeps it ranked below the data caveats in `_build_system_prompt`, the same as every other
# line this function returns.
_WORKFLOW_PROMPT_LINE = (
    "The terminal is showing them a suggested sequence of steps for this. Reference it only if "
    "it helps answer the question; never assume they followed it in order, and never treat a step "
    "they have not opened as work they have not done.")


# --- surfaces, and the order they are offered in -----------------------------------------------
#
# The terminal's tabs, in the order everyone gets today. This list is the DEFAULT and also the
# full set: personalisation reorders it and may never shorten it (see `surface_order`).
#
# The `key` is the surface, not its position. That distinction is load-bearing on the frontend,
# where each tab carries a function-key number -- F6 is ECON, F13 is ANALYSER -- and those are
# bound to the SURFACE. Reordering the strip must not move F6 onto whatever now sits sixth, or
# personalisation would silently break the primary navigation of a keyboard-driven terminal for
# the sake of a nicer running order.
#
# "screener" was removed from this set (and from every table below) once it and "universe"
# converged on an identical filter vocabulary -- cap band, day move, P/E, sector -- and the
# separate tab read as a redundant copy rather than a distinct surface. Every promotion that used
# to name "screener" now names "universe" instead; see the git history for the merge if you need
# the exact mapping.
#
# "feed" was removed for a different reason: its Bid/Ask columns were the one thing it had that
# Overview did not, and both were synthetic (server/routers/feed.py's deterministic spread
# formula, honestly flagged `bidAskSynthetic=True`) -- once that went, the page had nothing left
# that Overview's live-repriced rows do not already show. Every promotion that used to name
# "feed" now names "universe" instead, same as the screener merge.
CANONICAL_SURFACES: tuple[str, ...] = (
    "universe", "portfolio", "heatmap", "messages", "econ",
    "earnings", "world", "news", "model", "analysis",
)

# What each role wants nearest to hand, most important first. Only surfaces that exist.
_ROLE_SURFACES: dict[str, tuple[str, ...]] = {
    "equity_research": ("earnings", "model", "universe"),
    "investment_banking": ("model", "universe"),
    "private_equity": ("model", "universe"),
    "credit": ("model", "universe", "econ"),
    "corporate_finance": ("model",),
    "portfolio_management": ("portfolio", "heatmap", "universe"),
    "trading": ("universe", "world", "heatmap"),
    "generalist": (),
}

_INTENT_SURFACES: dict[str, tuple[str, ...]] = {
    "value_a_company": ("model",),
    "monitor_positions": ("portfolio", "heatmap"),
    "find_ideas": ("universe",),
    "diligence_filings": ("news",),
    "track_macro": ("econ", "world"),
    "unstated": (),
}


# --- sequential workflows (docs/plans/SEQUENTIAL-WORKFLOWS-PLAN.md) -----------------------------
#
# A step names EITHER a flat surface (resolved to a route by the CLIENT -- TRAP 1: the three
# places that already know the tab set are terminal-tabs.tsx's TABS, lib/shortcuts.ts's
# FUNCTION_KEYS and this module's CANONICAL_SURFACES, and a fourth copy of routes here would drift
# the first time one moves) or a parameterised route with one named slot. Never both. `why` is one
# short line; the rail is useless without it and becomes a bookmark list.
#
# A route step also carries its own `label`, because it names something that is not in
# CANONICAL_SURFACES and so has no tab for the client to look the label up on. A surface step does
# not carry a label here -- the client already owns that string in `lib/tabs.ts`, and copying it
# into this table would be exactly the silent-drift risk TRAP 1 warns about, just for a caption
# instead of a route. `workflow_for` fills the key in as "" and the client resolves it.
#
# Keep this table SEPARATE from `_INTENT_SURFACES`. That one answers "what to promote in the tab
# strip", this one answers "what order to do the work in", and they are allowed to disagree:
# track_macro starts at econ but a macro user reaches for `world` all day. Collapsing them is the
# obvious refactor and it is wrong.
_INTENT_STEPS: dict[str, tuple[dict, ...]] = {
    "value_a_company": (
        {"surface": "universe", "why": "Pick the name."},
        {"route": "/company/$symbol", "slot": "symbol", "label": "Company",
         "why": "Read the detail and the filings panel."},
        {"surface": "earnings", "why": "Check when it next reports."},
        {"surface": "model", "why": "Build the workbook."},
        {"surface": "analysis", "why": "Sanity-check the output."},
    ),
    "monitor_positions": (
        {"surface": "portfolio", "why": "See what you are holding and how it is doing."},
        {"surface": "universe", "why": "Check today's movers against your positions."},
        {"surface": "news", "why": "Catch anything that explains a move."},
        {"surface": "econ", "why": "See the macro backdrop your positions sit in."},
    ),
    "find_ideas": (
        # Was two separate steps (a dedicated "screener" surface, then a later "compare the
        # candidates side by side" revisit to "universe") before the screener/universe merge.
        # Both jobs land on the same tab now, so they are one step, not a step repeated later in
        # the same sequence -- the rail would otherwise show "OVERVIEW" twice with nothing
        # between them explaining why you are back.
        {"surface": "universe",
         "why": "Filter down to names worth a look, then compare the candidates side by side."},
        {"surface": "heatmap", "why": "See where the moves are concentrated."},
        {"route": "/company/$symbol", "slot": "symbol", "label": "Company",
         "why": "Read the detail on the one you like."},
        {"surface": "model", "why": "Size it up with a workbook."},
    ),
    "diligence_filings": (
        {"route": "/company/$symbol", "slot": "symbol", "label": "Company",
         "why": "Open the filings and disclosures."},
        {"surface": "analysis", "why": "Sanity-check the numbers against the filing."},
        {"surface": "news", "why": "Check for anything the filing does not cover yet."},
        {"surface": "model", "why": "Put the figures into a workbook."},
    ),
    "track_macro": (
        {"surface": "econ", "why": "Start with rates and the macro calendar."},
        {"surface": "world", "why": "See how that is landing across markets."},
        {"surface": "heatmap", "why": "Find where it is showing up in prices."},
        # Was "feed" -- repointed to "universe" when that surface was removed (Overview's own
        # rows already re-price live off the same quote stream Live Feed read from).
        {"surface": "universe", "why": "Watch it play out live."},
    ),
    "unstated": (),   # P0-e: a user who declined to say what they are working on gets no rail.
}


def workflow_for(profile: dict | None) -> dict:
    """The suggested order of work for this profile's stated intent.

    Empty for an absent profile, for `unstated`, for any intent not in the table, and for
    everyone while `config.WORKFLOW_RAIL_ENABLED` is off -- the same defensive `.get(x or "",
    default)` shape `prompt_lines` uses, so a stored value that slipped past `validate` cannot
    raise. An empty `steps` means the client renders no rail at all, which is the documented
    behaviour for someone who declined to say what they are working on (P0-e) and, until the flag
    is flipped, for everyone (section 12 -- ship it inert).

    Every key is always present on every step, with `None` for whichever of surface/route/slot
    does not apply and `""` for a label the client must resolve itself (surface steps -- see the
    comment on `_INTENT_STEPS`). Sparse objects are not emitted: the client would need an `in`
    check on every access, and one missing branch would be a blank rail.
    """
    if not config.WORKFLOW_RAIL_ENABLED:
        return {"intent": None, "label": "", "steps": []}

    intent = (profile or {}).get("intent") if isinstance(profile, dict) else None
    steps = _INTENT_STEPS.get(intent or "", ())
    if not steps:
        return {"intent": None, "label": "", "steps": []}

    return {
        "intent": intent,
        # `intent or ""` for the same reason line 254 needs it: `.get("intent")` is typed
        # `Any | None`, and mypy will not accept that where a `str` key is expected. Reaching this
        # line already proves `intent` is a real key -- a falsy one yields no steps and returns
        # above -- so the `or ""` branch is unreachable, not a fallback. Narrowing it here rather
        # than asserting keeps the two lookups spelled identically.
        "label": INTENTS.get(intent or "", ""),
        "steps": [
            {
                "surface": s.get("surface"),
                "route": s.get("route"),
                "slot": s.get("slot"),
                "label": s.get("label", ""),
                "why": s["why"],
            }
            for s in steps
        ],
    }


def surface_order(profile: dict | None) -> dict:
    """The order to offer the terminal's surfaces in, and what to say about it.

    **Reorders; never hides.** The result is always a permutation of `CANONICAL_SURFACES` --
    a test asserts it, because the tempting version of this feature quietly drops the tabs a
    role "does not need" and that is the `withFallback` failure wearing a new costume: a user
    who cannot see a surface cannot tell whether it is missing, broken, or merely deprioritised.
    Ordering is a suggestion the eye can override; hiding is a claim that something is not there.

    **Says so.** `personalised` and `because` exist so the interface can disclose that it has
    been arranged, and offer the way back. An adaptation nobody can see is one nobody can
    report as wrong.

    Promotion is stable: promoted surfaces come first in the order the role asked for, and
    everything else keeps its canonical order behind them. So the change between two profiles is
    legible rather than a reshuffle.
    """
    role = (profile or {}).get("role")
    intent = (profile or {}).get("intent")

    promoted: list[str] = []
    for key in (*_ROLE_SURFACES.get(role or "", ()), *_INTENT_SURFACES.get(intent or "", ())):
        if key in CANONICAL_SURFACES and key not in promoted:
            promoted.append(key)

    rest = [s for s in CANONICAL_SURFACES if s not in promoted]
    reasons = []
    if role and role in ROLES and _ROLE_SURFACES.get(role):
        reasons.append(ROLES[role].lower())
    if intent and intent in INTENTS and _INTENT_SURFACES.get(intent):
        reasons.append(INTENTS[intent].lower())

    return {
        "order": promoted + rest,
        "default": list(CANONICAL_SURFACES),
        "personalised": bool(promoted),
        "because": (" and ".join(reasons)) if promoted else "",
    }


# Roles that want a finer alert tripwire than the house default. Only ever FINER -- see
# `alert_threshold_pct`, where that is enforced rather than left to whoever edits this table.
_ROLE_ALERT_PCT: dict[str, float] = {
    "trading": 1.5,
    "portfolio_management": 2.0,
}


def alert_threshold_pct(profile: dict | None, default: float) -> float:
    """The move a price has to make before it is worth telling this user about.

    **Personalisation may only ever LOWER this**, and the `min` below is the rule rather than a
    coincidence of the table above. A threshold is a filter, and the tabs' "reorder, never hide"
    rule has to mean something here too: raising it would quietly remove alerts a user would
    otherwise have seen, and an alert you never got is not something you can notice was missing.
    Lowering it only ever surfaces more, which is a change the user can see and dismiss.

    So a role that wants fewer alerts cannot have them this way -- that has to be an explicit
    setting the user chooses, not an inference drawn from their job title.
    """
    wanted = _ROLE_ALERT_PCT.get((profile or {}).get("role") or "")
    return min(default, wanted) if wanted is not None else default


def universe_defaults(profile: dict | None) -> dict:
    """Where to start the Overview/universe table's filters for this user.

    Named `universe_defaults` since the screener/universe merge -- this used to pre-fill the
    now-removed Screener tab specifically; the Universe tab absorbed that job along with the
    rest of Screener's filters (cap band, day move, P/E), so this pre-fills it there instead.

    Only the sector, and only when the profile names **exactly one** industry. Two or more is
    not a default, it is a guess about which of them they meant today -- and unlike a tab order,
    a pre-applied filter genuinely removes rows from view. The control shows the value, so the
    filter is visible and one click from "All"; that visibility is the whole reason this is
    allowed to pre-fill anything at all.
    """
    sectors = [s for s in (profile or {}).get("industries") or [] if s in set(industries())]
    return {"sector": sectors[0]} if len(sectors) == 1 else {}


# A sector has to be this much of a watchlist, and appear this many times, before it is worth
# interrupting someone about. Below either, the "pattern" is a coincidence of a short list.
_SUGGEST_SHARE = 0.4
_SUGGEST_MIN_NAMES = 3
# Under this many names in total, any concentration is noise -- three of four is 75% and means
# nothing. The suggestion is still offered, but it says so.
_THIN_EVIDENCE_BELOW = 6


def suggest_industries(sector_counts: dict, profile: dict | None) -> dict | None:
    """Industries worth ASKING about, from what the user already keeps. Never applied.

    Sub-plan 6.6, shaped like `get_peer_candidates`: a shortlist, a `note` that states the basis
    in the user's own terms, and a `WARNING:` when the evidence is thin. Nothing here writes
    anything -- the only way a profile changes is the user submitting `PUT /api/profile`, and a
    test asserts this function has no path to a write.

    **The evidence is the watchlist, because nothing else exists.** The plan imagined "you opened
    utilities eleven times this week", which would need usage tracking this system does not have
    and which is a decision about collecting behavioural data rather than a step in this feature.
    A watchlist is something the user built deliberately and can see, which makes it both honest
    evidence and evidence they can argue with.

    Only aggregate counts reach here -- how many names per sector, never which. The book and the
    watchlist are browser-local by design (ARCHITECTURE section 8); this keeps them that way.
    """
    counts = {k: v for k, v in (sector_counts or {}).items()
              if isinstance(v, int) and v > 0 and k in set(industries())}
    total = sum(counts.values())
    if not total:
        return None

    followed = set((profile or {}).get("industries") or [])
    candidates = [
        s for s, n in sorted(counts.items(), key=lambda kv: -kv[1])
        if s not in followed and n >= _SUGGEST_MIN_NAMES and n / total >= _SUGGEST_SHARE
    ]
    if not candidates:
        return None

    thin = total < _THIN_EVIDENCE_BELOW
    lead = candidates[0]
    note = (f"{counts[lead]} of the {total} names you follow are {lead}, and your profile does "
            f"not list it.")
    if thin:
        note = ("WARNING: this is based on a very short watchlist, so it may be a coincidence "
                "rather than a pattern. " + note)

    return {
        "industries": candidates,
        "basis": {s: counts[s] for s in candidates},
        "total": total,
        "thin": thin,
        "note": note + " Nothing changes unless you accept it.",
    }


def industries() -> list[str]:
    """The GICS sectors the terminal actually covers, read off the universe.

    Derived, not declared. `config.UNIVERSE` is the single place a ticker's sector is set, the
    frontend's filters already build themselves from the live rows for the same reason, and a
    hardcoded list here would be a third copy free to disagree with both.
    """
    return sorted({row[3] for row in UNIVERSE if len(row) > 3 and row[3]})


def validate(profile: dict) -> list[str]:
    """Problems with a profile, phrased as things to ask the user for. Empty means valid.

    Mirrors `schema.validate` in the modelling engine: a list of corrections rather than an
    exception, because the caller is usually assembling something and wants all of them at once.
    Every field is optional -- a user who tells us nothing gets the default terminal, and that
    has to stay a supported state rather than an error.
    """
    problems: list[str] = []
    if not isinstance(profile, dict):
        return ["a profile object with any of: role, intent, industries"]

    role = profile.get("role")
    if role is not None and role not in ROLES:
        problems.append(f"role must be one of {', '.join(sorted(ROLES))} (got {role!r})")

    intent = profile.get("intent")
    if intent is not None and intent not in INTENTS:
        problems.append(f"intent must be one of {', '.join(sorted(INTENTS))} (got {intent!r})")

    sectors = profile.get("industries")
    if sectors is not None:
        if not isinstance(sectors, list):
            problems.append("industries must be a list of GICS sectors")
        else:
            known = set(industries())
            unknown = [s for s in sectors if s not in known]
            if unknown:
                problems.append(
                    f"unknown industries {unknown} -- use the GICS sectors the universe is "
                    f"tagged with: {', '.join(sorted(known))}")
            if len(sectors) != len(set(sectors)):
                problems.append("each industry once")
    return problems


def prompt_lines(profile: dict | None) -> list[str]:
    """Sentences to append to a system prompt for this profile. Never the user's own text.

    Returns [] for an absent, empty or unrecognised profile, which is what keeps the
    unpersonalised terminal the default rather than a special case. Industries are named from the
    DERIVED set rather than echoed from the profile, so even a stored value that slipped past
    `validate` cannot put arbitrary text in front of the model.
    """
    if not isinstance(profile, dict):
        return []
    out: list[str] = []

    line = _ROLE_PROMPT.get(profile.get("role") or "", "")
    if line:
        out.append(line)

    line = _INTENT_PROMPT.get(profile.get("intent") or "", "")
    if line:
        out.append(line)

    known = set(industries())
    sectors = [s for s in (profile.get("industries") or []) if s in known]
    if sectors:
        out.append(
            "They follow these GICS sectors: " + ", ".join(sorted(sectors)) + ". Prefer examples "
            "and comparables from those sectors when the question does not name a company.")

    # Reuses workflow_for rather than re-deriving "does this intent have a sequence", so this
    # line respects the same ZLCG_WORKFLOW_RAIL_ENABLED gate the rail itself does (section 12) --
    # off, workflow_for returns no steps and the prompt stays byte-identical to before this line
    # existed, same as everything else this feature ships inert behind.
    if workflow_for(profile)["steps"]:
        out.append(_WORKFLOW_PROMPT_LINE)

    return out
