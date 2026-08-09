"""Pins the one concrete fix docs/plans/SECRETS-REMEDIATION-PLAN.md's T2 makes: the maintainer's
personal email address is no longer a shipped default. A rule nothing enforces is a rule that
gets re-broken by someone who never read that document -- the same reasoning behind the "C item
3" tool-description pins.

Scoped narrowly and honestly, per the plan's own T3: assert the SPECIFIC address is absent
rather than attempting to detect "a personal email" in general, which is not decidable and would
false-positive on an unrelated address in a fixture. The four plan documents that record what
was true when THEY were written (S8) are deliberately exempt -- rewriting them would turn a plan
into something other than a record of what it found.
"""

from pathlib import Path

_ADDRESS = "zlinecapital@gmail.com"

_REPO_ROOT = Path(__file__).resolve().parent.parent

_FAIL_MESSAGE = (
    "'{path}' contains the personal address the secrets remediation removed -- see "
    "docs/plans/SECRETS-REMEDIATION-PLAN.md (S1/S2/S8/T2/T3). If this is a live default or a "
    "live document, put ZLCG_SEC_USER_AGENT back to an empty default (or fix the doc) rather "
    "than reintroducing this address. If this is a NEW plan document recording a past state, "
    "add it to the exemption list in this test alongside the other four."
)

# S8: dated records of what was true when they were written. Rewriting them retroactively is
# how a plan document stops being evidence.
_EXEMPT_DOCS = {
    _REPO_ROOT / "docs" / "DEPLOYABILITY.md",
    _REPO_ROOT / "docs" / "RELIABILITY-OPS-PLAN.md",
    _REPO_ROOT / "docs" / "DATA-PROTECTION-SUPABASE.md",
    _REPO_ROOT / "docs" / "DEPLOYMENT-READINESS-SHEET.csv",
}


def _offenders(paths):
    hits = []
    for path in paths:
        if path in _EXEMPT_DOCS or path.is_relative_to(_REPO_ROOT / "docs" / "plans"):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, FileNotFoundError):
            continue
        if _ADDRESS in text:
            hits.append(path)
    return hits


def test_the_personal_address_is_absent_from_server_source():
    hits = _offenders((_REPO_ROOT / "server").rglob("*.py"))
    assert not hits, _FAIL_MESSAGE.format(path=hits[0] if hits else "")


def test_the_personal_address_is_absent_from_env_example_and_compose():
    hits = _offenders([_REPO_ROOT / ".env.example", _REPO_ROOT / "docker-compose.yml"])
    assert not hits, _FAIL_MESSAGE.format(path=hits[0] if hits else "")


def test_the_personal_address_is_absent_from_live_documentation():
    hits = _offenders((_REPO_ROOT / "docs").glob("*.md"))
    assert not hits, _FAIL_MESSAGE.format(path=hits[0] if hits else "")
