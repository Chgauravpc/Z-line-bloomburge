import logging
import re
from pathlib import Path

log = logging.getLogger("zlcg.docs")

DOCS_DIR = Path(__file__).resolve().parent.parent / "docs"

_HEADING = re.compile(r"^(#{2,3})\s+(.*)$", re.MULTILINE)

_STOPWORDS = frozenset("""
a an and are as at be but by do does for from has have how i if in into is it its of on or
that the their then there these they this to was what when where which who why will with
you your can not no does doesn't don't we us our
""".split())

_WORD = re.compile(r"[a-z0-9_]+")

# Order matters -- "ies" must be tried before "s", or "queries" becomes "querie".
_SUFFIXES = ("ingly", "edly", "ing", "ies", "ed", "es", "s")


def _stem(word: str) -> str:
    for suf in _SUFFIXES:
        if len(word) > len(suf) + 2 and word.endswith(suf):
            base = word[: -len(suf)]
            return base + "y" if suf == "ies" else base
    return word

_sections: list[dict] | None = None


def _tokenize(text: str) -> list[str]:
    return [_stem(w) for w in _WORD.findall(text.lower())
            if w not in _STOPWORDS and len(w) > 1]


def _load() -> list[dict]:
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
            out.append({"file": path.name, "heading": path.stem, "body": text.strip()})
            continue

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
        s["_terms"] = _tokenize(s["heading"]) * 3 + _tokenize(s["body"])
    return out


def sections() -> list[dict]:
    global _sections
    if _sections is None:
        _sections = _load()
        log.info("docs index: %d sections from %s", len(_sections), DOCS_DIR.name)
    return _sections


def search(query: str, limit: int = 3, max_chars: int = 1500) -> list[dict]:
    terms = set(_tokenize(query))
    if not terms:
        return []

    scored = []
    for s in sections():
        hits = sum(1 for t in s["_terms"] if t in terms)
        if not hits:
            continue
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
    global _sections
    _sections = None
