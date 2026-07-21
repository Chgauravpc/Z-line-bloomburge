"""Keyword search over docs/*.md, so the copilot can answer questions about the system
itself rather than only about market data.

WHY NO EMBEDDINGS
-----------------
The corpus is ~1,400 lines across five files. A vector store would mean a new dependency,
a build step, and an index that goes stale silently when a doc is edited -- against a
corpus small enough to scan in full on every query in well under a millisecond. This repo
keeps requirements.txt to eight entries and llm.py already argues against adding a
dependency to save one indirection; the same reasoning applies with more force here.

Term-frequency scoring is crude and that is acceptable: these documents are written with
descriptive headings and dense keyword-bearing tables, which is the case TF handles well.
If it ever stops being adequate the fix is better scoring, not a vector database.

WHY SECTIONS AND NOT WHOLE FILES
--------------------------------
DATA-CONTRACTS.md alone is 403 lines. Returning a whole file would blow the context budget
and bury the answer. Splitting on ## / ### headings gives units that are self-contained by
construction, because these docs are written that way.

EVERY RESULT CARRIES A CITATION. Live testing on 2026-07-20 caught the model inventing
figures alongside real ones (see the system prompt's REPORT ONLY rule). Prose carries less
numeric risk than a quote blob, but a `file#section` citation is what lets a reader check
an answer instead of trusting it, so it is not optional.

Read-only, and scoped to docs/ alone. There is deliberately no general file-read tool: the
copilot has no business reading server/*.py, .env, or anything outside this directory.
"""

import logging
import re
from pathlib import Path

log = logging.getLogger("zlcg.docs")

DOCS_DIR = Path(__file__).resolve().parent.parent / "docs"

# Split before a line starting with ## or ### (but not #### or deeper, which are rare here
# and belong with their parent section).
_HEADING = re.compile(r"^(#{2,3})\s+(.*)$", re.MULTILINE)

# Words too common in these documents to discriminate between sections. Scoring on them
# ranks by section length rather than relevance -- "the FERC data" would surface whichever
# section says "data" most often, which is nearly always the longest one.
_STOPWORDS = frozenset("""
a an and are as at be but by do does for from has have how i if in into is it its of on or
that the their then there these they this to was what when where which who why will with
you your can not no does doesn't don't we us our
""".split())

_WORD = re.compile(r"[a-z0-9_]+")

# Crude suffix stripping, applied to both the query and the corpus so they meet in the
# middle. Not a real stemmer and not worth one: without it, "how do I rebuild ferc.db"
# scored no hit at all against the section titled "Rebuilding ferc.db from nothing",
# because `rebuild` and `rebuilding` are different strings. That was the single worst
# retrieval failure in testing, and four suffixes fix it.
#
# Order matters -- "ies" must be tried before "s", or "queries" becomes "querie".
_SUFFIXES = ("ingly", "edly", "ing", "ies", "ed", "es", "s")


def _stem(word: str) -> str:
    for suf in _SUFFIXES:
        if len(word) > len(suf) + 2 and word.endswith(suf):
            base = word[: -len(suf)]
            return base + "y" if suf == "ies" else base
    return word

# Parsed lazily and kept for the process lifetime. These files do not change at runtime;
# a restart is what picks up an edit, which matches how every other constant here behaves.
_sections: list[dict] | None = None


def _tokenize(text: str) -> list[str]:
    return [_stem(w) for w in _WORD.findall(text.lower())
            if w not in _STOPWORDS and len(w) > 1]


def _load() -> list[dict]:
    """Parse docs/*.md into flat sections. Returns [] if docs/ is missing.

    Deliberately .md only: the section split relies on ## / ### headings, and the one flat
    .txt reference in docs/ has none, so it would land as a single huge section that dominates
    term-frequency scoring. That file is instead chunked into the embeddings corpus (see
    rag_index._txt_chunks), where semantic search handles a flat reference well."""
    out: list[dict] = []
    if not DOCS_DIR.is_dir():
        log.warning("docs directory not found at %s", DOCS_DIR)
        return out

    for path in sorted(DOCS_DIR.glob("*.md")):
        try:
            text = path.read_text(encoding="utf-8")
        except Exception:
            log.warning("could not read %s", path.name, exc_info=True)
            continue

        matches = list(_HEADING.finditer(text))
        if not matches:
            # A file with no headings is still worth searching as one unit.
            out.append({"file": path.name, "heading": path.stem, "body": text.strip()})
            continue

        # Anything before the first heading (title, preamble) belongs to the file itself.
        preamble = text[: matches[0].start()].strip()
        if preamble:
            out.append({"file": path.name, "heading": "(intro)", "body": preamble})

        for i, m in enumerate(matches):
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            body = text[m.end():end].strip()
            if not body:
                continue
            out.append({"file": path.name, "heading": m.group(2).strip(), "body": body})

    for s in out:
        # Heading terms are weighted by repetition rather than by a score multiplier --
        # same effect, and it keeps scoring a single flat count with nothing to tune.
        s["_terms"] = _tokenize(s["heading"]) * 3 + _tokenize(s["body"])
    return out


def sections() -> list[dict]:
    global _sections
    if _sections is None:
        _sections = _load()
        log.info("docs index: %d sections from %s", len(_sections), DOCS_DIR.name)
    return _sections


def search(query: str, limit: int = 3, max_chars: int = 1500) -> list[dict]:
    """Return the best-matching doc sections, each with a file#heading citation.

    Scoring counts query-term occurrences, normalised by the square root of section length
    so a long section does not win purely by being long -- sqrt rather than a flat divide
    because full normalisation over-corrects and favours one-line sections that happen to
    contain the term once.
    """
    terms = set(_tokenize(query))
    if not terms:
        return []

    scored = []
    for s in sections():
        hits = sum(1 for t in s["_terms"] if t in terms)
        if not hits:
            continue
        # Require more than a single incidental mention on long sections.
        coverage = len(terms & set(s["_terms"])) / len(terms)
        score = (hits / (len(s["_terms"]) ** 0.5 or 1)) * (0.5 + coverage)
        scored.append((score, s))

    scored.sort(key=lambda x: x[0], reverse=True)

    results = []
    for _score, s in scored[:limit]:
        body = s["body"]
        if len(body) > max_chars:
            body = body[:max_chars].rstrip() + "\n... (section truncated)"
        results.append({
            "source": f"{s['file']}#{s['heading']}",
            "content": body,
        })
    return results


def reset() -> None:
    """Test hook -- drops the parsed index so the next call re-reads from disk."""
    global _sections
    _sections = None
