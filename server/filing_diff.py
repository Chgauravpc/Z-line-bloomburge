"""Deterministic comparison of two filings of the same form.

The rule this module exists to enforce: **the comparison is computed, the model only narrates
it.** A model asked "what changed between these two 10-Ks" will always produce something --
the same failure A4's counter-case validator was built for, one step worse, because a
fabricated "they added a new supply-chain risk factor" is a claim a reader would act on and
cannot check without opening both filings themselves. So `difflib` decides what changed and
the LLM is never asked a question it could answer by inventing.

Four things here look like over-engineering and are not. Each is a filer that broke the obvious
implementation, found by running this over 32 real filings from 16 filers:

    AAPL NVDA MSFT KO UNH JPM  BRK-B T PFE DUK AMT GS WMT CAT PG TSLA

Across the ten added after the four fixes below, every filer produced the SAME section count in
both of its years -- which is the property that matters, since a count that disagrees between
years is how a misalignment shows itself -- with no duplicate keys, Risk Factors between 21,792
characters (Berkshire, which writes famously short ones) and 139,848 (Goldman), and 26-37% of
sentences touched. Microsoft in its broken state reported nearly the whole document as changed,
so that band is the thing to watch if a new filer is ever added and something looks wrong.

- **Sections are keyed by (part, item), never by item alone.** A 10-Q has an Item 1 in Part I
  (Financial Statements) and another in Part II (Legal Proceedings). Keying on the number alone
  diffs one against the other and reports the entire financial statements as replaced.
- **The table of contents is dropped by preferring a heading that carries a TITLE.** Every
  filing lists its items twice, once in the ToC and once as the real heading. Splitting on the
  first occurrence gives ~30 one-line sections and a final section holding the whole document.
- **Running page headers are furniture, but only when removing text -- never when locating
  headings.** Microsoft's 10-K repeats the bare line "Item 1A" fourteen times and "PART I" on
  every page of Part I. Choosing the LAST occurrence lands on the final page header and yields
  a 1,965-character Risk Factors section against the 65,000-115,000 every other filer produces.
  Deleting those lines before sectioning is worse: it also deletes the PART markers that tell
  Item 1 in Part I from Item 1 in Part II.
- **The unit of comparison is a SENTENCE, and near-identical sentences are paired as edits.**
  Comparing paragraphs reported 54,000 of Apple's 68,000-character Item 1A as changed, because
  a 400-character paragraph with one revised clause counts as wholly removed and wholly added.
  At sentence level with pairing, Nvidia's actual edit reads as what it is: "component
  availability" became "capacity availability". Without pairing that single word is buried in
  a removed sentence and an added one, and the reader has to spot it themselves.
"""

import difflib
import logging
import re
from collections import Counter

from server import config, sec_client
from server.analysis_store import KeyedTTLStore

log = logging.getLogger("zlcg.filing_diff")

# Headings are anchored to line start. `sec_client._filing_to_text` turns every block element
# into a paragraph break, so a cross-reference ("...as described in Item 1A above") lands
# mid-line and cannot match. The length cap is the second guard: a paragraph that happens to
# begin with the word "Item" is prose, not a heading.
_ITEM_RE = re.compile(r"^[ \t]*item[ \t]+(\d{1,2}[A-C]?)[ \t]*[.:–—-]?[ \t]*(.*)$",
                      re.IGNORECASE | re.MULTILINE)
_PART_RE = re.compile(r"^[ \t]*part[ \t]+([IVX]{1,4})\b[ \t]*[.:–—-]?[ \t]*(.*)$",
                      re.IGNORECASE | re.MULTILINE)

_MAX_HEADING_CHARS = 200

# A short line whose DIGIT-MASKED form repeats this often is page furniture -- a running header,
# a page number, a per-page footer. Masking digits is the part that matters: Apple's footer
# "Apple Inc. | 2024 Form 10-K | 5" is unique on every page because of the page number, so an
# exact-text rule catches none of them and they arrive in the diff as content, one per page.
_FURNITURE_MIN_REPEATS = 4
_FURNITURE_MAX_CHARS = 80

_NUM_RE = re.compile(r"\d[\d,.]*")


def _skeleton(line: str) -> str:
    return _NUM_RE.sub("#", line)


def _furniture(text: str) -> set[str]:
    """Skeletons of the short lines that repeat often enough to be page furniture.

    Digit masking is what catches a footer whose page number makes every copy unique -- and it
    is also how this rule can eat real content, because "Sentence 1 stands here." and "Sentence
    2 stands here." share a skeleton too. For a diff tool that is the worse failure: a silently
    deleted line is a change that never gets reported.

    So a skeleton-only repeat has to look like furniture as well as repeat like it. Prose ends
    in terminal punctuation and page furniture does not -- "Apple Inc. | 2024 Form 10-K | 5",
    "Item 1A", "PART I". A line that repeats VERBATIM is furniture either way; no filing says
    the same full sentence four times by accident.
    """
    exact: dict[str, int] = {}
    skeletons: dict[str, int] = {}
    prose: set[str] = set()
    for ln in text.split("\n"):
        s = ln.strip()
        if not s or len(s) > _FURNITURE_MAX_CHARS:
            continue
        key = _skeleton(s)
        exact[s] = exact.get(s, 0) + 1
        skeletons[key] = skeletons.get(key, 0) + 1
        if s.endswith((".", "!", "?")):
            prose.add(key)

    repeated_verbatim = {_skeleton(s) for s, n in exact.items() if n >= _FURNITURE_MIN_REPEATS}
    return {k for k, n in skeletons.items()
            if n >= _FURNITURE_MIN_REPEATS and (k in repeated_verbatim or k not in prose)}


def _drop_furniture(body: str, furniture: set[str]) -> str:
    if not furniture:
        return body.strip()
    return "\n".join(ln for ln in body.split("\n")
                     if _skeleton(ln.strip()) not in furniture).strip()


def _marks(text: str, pattern: re.Pattern, kind: str) -> list[dict]:
    out = []
    for m in pattern.finditer(text):
        if len(m.group(0).strip()) > _MAX_HEADING_CHARS:
            continue
        out.append({"kind": kind, "pos": m.start(), "end": m.end(),
                    "value": m.group(1).upper(), "title": (m.group(2) or "").strip()})
    return out


def _headings(text: str) -> list[dict]:
    """Item headings in document order, each tagged with the part it falls under.

    Part attribution is nearest-preceding, which is why repeated running "PART I" headers are
    harmless here -- each one merely restates the part already in force.
    """
    marks = _marks(text, _PART_RE, "part") + _marks(text, _ITEM_RE, "item")
    marks.sort(key=lambda x: x["pos"])
    part = ""
    for mark in marks:
        if mark["kind"] == "part":
            part = mark["value"]
        mark["part"] = part
    return [m for m in marks if m["kind"] == "item"]


def furniture_across(*texts: str) -> set[str]:
    """The union of what each document considers furniture.

    **Why the union, and why it must be computed once.** `_furniture` counts repeats inside ONE
    document against a fixed threshold, so a short line sitting either side of that threshold is
    furniture in one filing and content in the other -- and then it is stripped from one side
    only and surfaces as an added or removed sentence in every section that contains it.
    Measured: a filing with four `"Not applicable."` against one with three (because a single
    item's body genuinely changed) reported Items 4, 5 and 6 as changed off that one real edit.
    `"Not applicable."` and `"None."` are everywhere in a 10-K and their counts move year to
    year, so this was not a corner case.

    The union rather than the intersection: a line that either year treats as furniture is
    dropped from BOTH, so it can never be the difference between them. That can hide a real
    change to a line one year happened to repeat four times, which is the trade this rule
    already makes within a single document -- but it cannot manufacture one, and a false change
    is the worse failure for a diff.
    """
    out: set[str] = set()
    for t in texts:
        out |= _furniture(t)
    return out


def _drop_untitled_duplicates(marks: list[dict]) -> list[dict]:
    """Keep an untitled heading only for items that are untitled everywhere in the document.

    "ITEM 1A. RISK FACTORS" is a heading; a bare "Item 1A" is a table-of-contents line or a
    running page header. Dropping the bare ones up front -- rather than choosing between them
    per (part, item) key -- is what handles JPMorgan, whose body carries a running "Part I"
    header on every page and whose real PART II/III/IV markers appear ONLY in the table of
    contents. Every body heading there is attributed to Part I while the ToC entries sit under
    Parts II-IV, so per-key selection keeps both and yields 37 sections instead of 23, with the
    exhibit index counted as 9,322 sentences added because the two years disagreed about which
    part it belonged to.
    """
    titled_items = {m["value"] for m in marks if m["title"]}
    return [m for m in marks if m["title"] or m["value"] not in titled_items]


def _choose(candidates: list[dict]) -> dict:
    """Pick the real heading from every remaining occurrence of one (part, item) key.

    The last wins, because the table of contents precedes the body.
    """
    return candidates[-1]


def split_sections(text: str, *, furniture: set[str] | None = None) -> list[dict]:
    """Split a converted filing into (part, item) sections with their body text.

    Returns [] when the document has no recognisable item headings -- some exhibits and older
    filings genuinely have none. Callers must treat an empty list as "cannot section this", not
    as a document with no content: the difference decides whether a diff is unavailable or
    empty, and those must never be reported the same way.
    """
    if not text:
        return []
    marks = _drop_untitled_duplicates(_headings(text))
    if not marks:
        return []

    grouped: dict[tuple[str, str], list[dict]] = {}
    for mark in marks:
        grouped.setdefault((mark["part"], mark["value"]), []).append(mark)
    chosen = sorted((_choose(v) for v in grouped.values()), key=lambda x: x["pos"])

    # Caller-supplied when two filings are being compared, so both sides strip the same lines.
    # Falls back to this document alone, which is right for a single-document call.
    furniture = _furniture(text) if furniture is None else furniture
    sections = []
    for i, mark in enumerate(chosen):
        stop = chosen[i + 1]["pos"] if i + 1 < len(chosen) else len(text)
        body = _drop_furniture(text[mark["end"]:stop], furniture)
        sections.append({
            "part": mark["part"],
            "item": mark["value"],
            "title": mark["title"],
            "key": (f"Part {mark['part']} Item {mark['value']}" if mark["part"]
                    else f"Item {mark['value']}"),
            "body": body,
            "chars": len(body),
        })
    return sections


# --- The comparison -------------------------------------------------------------------------

# Sentence splitting. Filings are dense with abbreviations, and splitting "sales outside the
# U.S. representing a majority" into two sentences puts a fragment in front of the reader that
# they have to reassemble. The lookbehinds are the abbreviations that actually occur in this
# corpus; the cost of missing one is a split sentence, not a wrong answer.
_ABBR = (r"(?<!\bU\.S)(?<!\bInc)(?<!\bCorp)(?<!\bLtd)(?<!\bNo)(?<!\bMr)(?<!\bMs)"
         r"(?<!\bDr)(?<!\bSt)(?<!\bJr)(?<!\bCo)")
_SENT_RE = re.compile(_ABBR + r"(?<=[.!?])[ \t]+(?=[\"'(“]?[A-Z0-9])")

# Above this, two sentences are the same sentence with an edit; below, they are different
# sentences. 0.75 was chosen against the measured pairs -- Nvidia's one-word supply-chain
# revision scores 0.96 and Apple's economic-conditions rewrite 0.88, while genuinely unrelated
# risk-factor sentences from the same section sit well under 0.6.
_EDIT_SIMILARITY = 0.75

# Pairing is O(old x new) inside one replaced block. Financial-statement sections produce blocks
# of several hundred a side, so the product is capped and the block falls back to plain
# add/remove past it. `pairingSkipped` reports when that happened rather than letting the
# section quietly look more rewritten than it is.
_MAX_PAIRING_PRODUCT = 40_000


def _sentences(body: str) -> list[str]:
    out: list[str] = []
    for para in (p.strip() for p in body.split("\n")):
        if para:
            out.extend(s.strip() for s in _SENT_RE.split(para) if s.strip())
    return out


def _classify_edit(before: str, after: str) -> str:
    return "numbers" if _skeleton(before) == _skeleton(after) else "wording"


def _pair_block(old: list[str], new: list[str]) -> tuple[list[dict], list[str], list[str]]:
    """Match near-identical sentences within one replaced block, so a revised sentence reads as
    an edit rather than as an unrelated deletion beside an unrelated insertion."""
    if len(old) * len(new) > _MAX_PAIRING_PRODUCT:
        return [], list(old), list(new)

    edits: list[dict] = []
    pool = list(new)
    leftover_old: list[str] = []
    for o in old:
        best, score = None, 0.0
        for cand in pool:
            m = difflib.SequenceMatcher(None, o, cand)
            # quick_ratio is an upper bound, so a candidate that cannot clear the threshold
            # cheaply never pays for the real comparison.
            if m.quick_ratio() < _EDIT_SIMILARITY:
                continue
            r = m.ratio()
            if r > score:
                best, score = cand, r
        if best is not None and score >= _EDIT_SIMILARITY:
            pool.remove(best)
            if best != o:
                edits.append({"before": o, "after": best,
                              "kind": _classify_edit(o, best),
                              "similarity": round(score, 3)})
        else:
            leftover_old.append(o)
    return edits, leftover_old, pool


def _squash(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _extract_moves(added: list[str], removed: list[str]) -> tuple[list[str], list[str], list[str]]:
    """Reclassify sentences that appear on both sides as MOVED rather than added and removed.

    difflib reports a reordering as a deletion plus an insertion. Filers reshuffle risk factors
    routinely, and a reordered section that reads as thirty additions and thirty deletions is
    the kind of overstatement this module exists to avoid -- it looks like a rewrite.
    """
    available = Counter(_squash(r) for r in removed)
    moved: list[str] = []
    still_added: list[str] = []
    for a in added:
        key = _squash(a)
        if available[key]:
            available[key] -= 1
            moved.append(a)
        else:
            still_added.append(a)

    # A removed sentence is genuinely gone only if no move claimed it.
    claimed = Counter(_squash(m) for m in moved)
    still_removed: list[str] = []
    for r in removed:
        key = _squash(r)
        if claimed[key]:
            claimed[key] -= 1
        else:
            still_removed.append(r)
    return still_added, still_removed, moved


def _diff_bodies(old_body: str, new_body: str) -> dict:
    old = _sentences(old_body)
    new = _sentences(new_body)
    added: list[str] = []
    removed: list[str] = []
    edits: list[dict] = []
    skipped = False
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(
            None, old, new, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        if tag == "delete":
            removed.extend(old[i1:i2])
        elif tag == "insert":
            added.extend(new[j1:j2])
        else:
            if (i2 - i1) * (j2 - j1) > _MAX_PAIRING_PRODUCT:
                skipped = True
            e, r, a = _pair_block(old[i1:i2], new[j1:j2])
            edits.extend(e)
            removed.extend(r)
            added.extend(a)
    added, removed, moved = _extract_moves(added, removed)
    return {"added": added, "removed": removed, "moved": moved, "edits": edits,
            "pairingSkipped": skipped,
            "oldSentences": len(old), "newSentences": len(new)}


def _status(entry: dict, in_old: bool, in_new: bool) -> str:
    if not in_old:
        return "added"
    if not in_new:
        return "removed"
    if entry["added"] or entry["removed"] or any(
            e["kind"] == "wording" for e in entry["edits"]):
        return "changed"
    if entry["edits"]:
        return "numbers only"
    # Moves are ranked below real edits but above "unchanged": the words are the same, their
    # order is not, and calling that unchanged is a claim the comparison cannot support.
    if entry["moved"]:
        return "reordered"
    return "unchanged"


def _align(old_secs: list[dict], new_secs: list[dict]) -> list[tuple[str, dict | None, dict | None]]:
    """Pair each section in one filing with its counterpart in the other.

    Exact (part, item) keys first. Whatever is left over is then matched on the ITEM NUMBER
    alone, but only where exactly one section on each side is still unclaimed for that number.
    The restriction is what keeps a 10-Q's Part I Item 1 away from its Part II Item 1: both are
    matched by exact key in the first pass, so neither is ever a leftover.

    Without the second pass, a filer who moves an item between parts between years -- or whose
    part markers are read differently in the two documents -- has that item reported as wholly
    removed from one part and wholly added to another. On JPMorgan that read as 9,322 sentences
    added and 9,434 removed, when the section had merely been re-attributed.
    """
    old_by = {s["key"]: s for s in old_secs}

    pairs: list[tuple[str, dict | None, dict | None]] = []
    matched_old: set[str] = set()
    unmatched_new: list[dict] = []
    for n in new_secs:
        o = old_by.get(n["key"])
        if o is not None:
            matched_old.add(n["key"])
            pairs.append((n["key"], o, n))
        else:
            unmatched_new.append(n)

    leftover_old = [s for s in old_secs if s["key"] not in matched_old]
    old_by_item: dict[str, list[dict]] = {}
    new_by_item: dict[str, list[dict]] = {}
    for s in leftover_old:
        old_by_item.setdefault(s["item"], []).append(s)
    for s in unmatched_new:
        new_by_item.setdefault(s["item"], []).append(s)

    claimed_old: set[int] = set()
    for n in unmatched_new:
        cands = old_by_item.get(n["item"], [])
        if len(cands) == 1 and len(new_by_item.get(n["item"], [])) == 1:
            o = cands[0]
            claimed_old.add(id(o))
            pairs.append((n["key"], o, n))
        else:
            pairs.append((n["key"], None, n))

    for o in leftover_old:
        if id(o) not in claimed_old:
            pairs.append((o["key"], o, None))
    return pairs


# A single section holding this much of the document, with most others empty, is not a filing
# whose Item 7 is long -- it is a document whose headings were never found in the body.
_COLLAPSE_SHARE = 0.9


def _collapsed(sections: list[dict]) -> bool:
    """Did sectioning silently fail, leaving one bucket holding the whole filing?

    `_drop_untitled_duplicates` prefers a titled mark over an untitled one, which is right when
    both are real headings. When a filing's ToC lines carry titles and its BODY headings do not
    -- the ordinary result of flattening table- or div-based headings to text -- every real body
    heading loses to its ToC entry, so the marks all land in the table of contents and one
    trailing section absorbs the rest of the document.

    Nothing caught this: `split_sections` returns marks, so `sectioned` reads True, and the
    "same section count in both years" property holds whenever both years share the shape. The
    result is an available-looking diff in which one pseudo-section swallows the filing.

    Both conditions are required, so a filing that genuinely is mostly Item 8 is not refused: one
    section holds nearly everything AND half or more of the rest are completely empty.
    """
    if len(sections) < 3:
        return False
    total = sum(s["chars"] for s in sections)
    if total <= 0:
        return True
    if max(s["chars"] for s in sections) / total < _COLLAPSE_SHARE:
        return False
    empty = sum(1 for s in sections if s["chars"] == 0)
    return empty >= (len(sections) - 1) / 2


def compare(old_text: str, new_text: str) -> dict:
    """Compare two filings section by section. Pure computation -- no model involved.

    `sectioned` is False when either document could not be split into items. That is NOT the
    same as "nothing changed", and a caller must not render it as an empty diff: it means the
    comparison could not be made at all.
    """
    # ONE furniture set for both documents -- see `furniture_across`. Computing it per document
    # let a repeat-count crossing the threshold in one year masquerade as a changed sentence.
    furniture = furniture_across(old_text, new_text)
    old_secs = split_sections(old_text, furniture=furniture)
    new_secs = split_sections(new_text, furniture=furniture)
    if not old_secs or not new_secs:
        return {"sectioned": False, "sections": [],
                "reason": "one or both filings could not be split into numbered items"}
    if _collapsed(old_secs) or _collapsed(new_secs):
        return {"sectioned": False, "sections": [],
                "reason": "the filing's item headings could not be located in its body, so the "
                          "text could not be attributed to sections"}

    sections = []
    for key, o, n in _align(old_secs, new_secs):
        # _align only ever emits a pair drawn from one of the two documents, so at least one
        # side is present. mypy cannot see that through the tuple, and the invariant is the
        # thing that would break if _align ever gained a third case.
        present = n if n is not None else o
        assert present is not None
        entry = _diff_bodies(o["body"] if o else "", n["body"] if n else "")
        wording = [e for e in entry["edits"] if e["kind"] == "wording"]
        numeric = [e for e in entry["edits"] if e["kind"] == "numbers"]
        sections.append({
            "key": key,
            "title": present["title"],
            "status": _status(entry, o is not None, n is not None),
            "addedSentences": len(entry["added"]),
            "removedSentences": len(entry["removed"]),
            "movedSentences": len(entry["moved"]),
            "editedSentences": len(wording),
            "numericEdits": len(numeric),
            "oldSentences": entry["oldSentences"],
            "newSentences": entry["newSentences"],
            "pairingSkipped": entry["pairingSkipped"],
            "added": entry["added"],
            "removed": entry["removed"],
            "moved": entry["moved"],
            "edits": wording,
            "numericOnly": numeric,
        })
    return {"sectioned": True, "sections": sections}


diffs = KeyedTTLStore(config.FILING_DIFF_CACHE_TTL_SEC,
                      config.FILING_DIFF_STORE_MAX_ENTRIES)


# --- Fetching and shaping one comparison -----------------------------------------------------
#
# This layer lives beside the comparison rather than in the router because there are two
# callers: the HTTP route and the AI console's `get_filing_changes` tool. One fetch path, one
# cache, one definition of "unavailable" -- a second copy would be a second place for the
# available/unchanged distinction to be got wrong, which is the one thing this feature cannot
# afford (see the router's module docstring).

def _cap_chars(s: str) -> str:
    """One passage, capped. Factored out because the edit pairs need the same rule and were
    going out uncapped -- two implementations of a length limit is two places to forget one."""
    limit = config.FILING_DIFF_MAX_PASSAGE_CHARS
    return s if len(s) <= limit else s[:limit].rstrip() + "..."


def _passage_cap(items: list[str]) -> list[str]:
    return [_cap_chars(s) for s in items[:config.FILING_DIFF_MAX_PASSAGES_PER_SECTION]]


def _significance(section: dict) -> int:
    """Order sections by how much genuinely changed. Moved and numbers-only changes are not
    counted -- a reordered section is not a rewritten one, and letting churn outrank substance
    is how the financial statements crowd out Risk Factors."""
    return (section["addedSentences"] + section["removedSentences"]
            + section["editedSentences"])


def _public_sections(sections: list[dict]) -> list[dict]:
    out = []
    for s in sections:
        added = _passage_cap(s["added"])
        removed = _passage_cap(s["removed"])
        edits = s["edits"][:config.FILING_DIFF_MAX_PASSAGES_PER_SECTION]
        numeric_shown = min(s["numericEdits"], config.FILING_DIFF_MAX_PASSAGES_PER_SECTION)
        out.append({
            "key": s["key"],
            "title": s["title"],
            "status": s["status"],
            "counts": {
                "added": s["addedSentences"],
                "removed": s["removedSentences"],
                "edited": s["editedSentences"],
                "moved": s["movedSentences"],
                "numbersOnly": s["numericEdits"],
                "sentencesNow": s["newSentences"],
                "sentencesBefore": s["oldSentences"],
            },
            "added": added,
            "removed": removed,
            # `added`/`removed` go through `_passage_cap`; these did not, so one long
            # sentence -- financial-statement footnotes routinely pass 2 KB -- went out in full
            # over the wire and into the model's context, twice, per edit.
            "edits": [{"before": _cap_chars(e["before"]), "after": _cap_chars(e["after"]),
                       "similarity": e["similarity"]} for e in edits],
            # Say when the lists are shorter than the counts, rather than letting a capped list
            # read as the complete set of changes.
            # The numbers-only list obeys the same cap, so leaving it out of this reported
            # `truncated: false` on a section with 200 numeric edits and 12 of them shown.
            "truncated": (len(added) < s["addedSentences"]
                          or len(removed) < s["removedSentences"]
                          or len(edits) < s["editedSentences"]
                          or numeric_shown < s["numericEdits"]),
            "pairingSkipped": s["pairingSkipped"],
        })
    return out


def _unavailable(ticker: str, form: str, found: list[dict], reason: str,
                 *, transient: bool = False) -> dict:
    """`transient` separates "EDGAR did not answer just now" from "this filer has one 10-K".

    Both are honest unavailable answers, but only the second is durable. Caching the first for
    six hours would pin a momentary rate-limit or timeout as the standing answer for the rest of
    the afternoon, long after the outage that caused it had passed.
    """
    return {
        "ticker": ticker, "form": form, "available": False, "reason": reason,
        "transient": transient,
        "filingsFound": [{"filed": f["filed"], "accession": f["accession"]} for f in found],
        "sections": [], "summary": None,
    }


def _build(ticker: str, form: str) -> dict:
    try:
        series = sec_client.filing_series(ticker, form, 2)
    except sec_client.SECUnavailableError as exc:
        # NOT cached. An unreachable EDGAR says nothing about how many 10-Ks this filer has, and
        # the branch below -- which does not set `transient` -- was answering as though it did.
        return _unavailable(ticker, form, [],
                            f"EDGAR could not be reached to list {ticker}'s {form} filings "
                            f"({exc}).", transient=True)
    except sec_client.SECRateLimitError:
        # Only main.py's sweeps catch this today, so without it a 429 leaves the route 500ing
        # and the AI console's tool raising an exception string the model has to interpret.
        return _unavailable(ticker, form, [],
                            "EDGAR is rate-limiting this terminal right now; the filings could "
                            "not be fetched.", transient=True)
    if len(series) < 2:
        return _unavailable(
            ticker, form, series,
            f"{ticker} has {len(series)} {form} on file through EDGAR; a comparison needs two.")

    new_doc, old_doc = series[0], series[1]
    try:
        new_text = sec_client.rag_filing_text(new_doc)
        old_text = sec_client.rag_filing_text(old_doc)
    except sec_client.SECRateLimitError:
        return _unavailable(ticker, form, series,
                            "EDGAR is rate-limiting this terminal right now; the filing text "
                            "could not be fetched.", transient=True)
    if not new_text or not old_text:
        missing = new_doc if not new_text else old_doc
        return _unavailable(ticker, form, series,
                            f"could not fetch the text of the {form} filed "
                            f"{missing['filed']}.", transient=True)

    result = compare(old_text, new_text)
    if not result["sectioned"]:
        return _unavailable(ticker, form, series, result["reason"])

    sections = _public_sections(result["sections"])
    changed = [s for s in sections if s["status"] not in ("unchanged", "reordered")]
    return {
        "ticker": ticker,
        "form": form,
        "available": True,
        "comparing": {
            "new": {"filed": new_doc["filed"], "accession": new_doc["accession"],
                    "url": new_doc["url"]},
            "old": {"filed": old_doc["filed"], "accession": old_doc["accession"],
                    "url": old_doc["url"]},
        },
        "sectionsCompared": len(sections),
        "sectionsChanged": len(changed),
        "sections": sections,
        "raw": result["sections"],
    }


def build_diff(ticker: str, form: str, *, use_cache: bool = True) -> dict:
    """The comparison for one filer and form, cached.

    The cache is not an optimisation here so much as a courtesy to EDGAR: a miss fetches two
    complete filings, which for a bank runs to about 1.4 million characters apiece.

    `raw` is left on the returned dict deliberately -- it carries every changed sentence, which
    the summariser needs and an HTTP response does not. Callers serving this over the wire pop
    it; `_public_sections` is the capped view meant for that.
    """
    key = f"{ticker.upper()}:{form}"
    if use_cache:
        cached = diffs.get(key)
        if cached is not None:
            return cached
    built = _build(ticker.upper(), form)
    # A transient failure is not an answer worth keeping for six hours -- see _unavailable.
    if not built.get("transient"):
        diffs.set(key, built)
    return built
