"""Tests for the PUDL Form 1 ingest.

Both tests here exist because of defects found by running the real module against a real
PUDL nightly build on 2026-07-19. Neither would have been caught by a fixture written from
the same assumptions that produced the bugs.
"""

from server import ferc_form1


def test_consolidate_sums_subsidiaries_rather_than_last_write_wins():
    """The bug this function exists to fix.

    Form 1 is filed per operating company; form1_facts is keyed by ticker. Duke files as
    eight respondents, so before consolidation the upsert kept whichever subsidiary was
    inserted last and silently dropped the rest -- 5,186 of 8,533 facts on a real load,
    reporting one subsidiary's revenue as Duke's.
    """
    facts = [
        ("DUK", 1, 2023, "total_revenue", 8_000_000_000.0, "USD"),
        ("DUK", 2, 2023, "total_revenue", 6_000_000_000.0, "USD"),
        ("DUK", 3, 2023, "total_revenue", 4_000_000_000.0, "USD"),
    ]
    out = ferc_form1.consolidate(facts)

    assert len(out) == 1, "one row per (ticker, year, metric)"
    ticker, rid, year, metric, value, units = out[0]
    assert value == 18_000_000_000.0, "additive across legal entities, not last-write-wins"
    assert rid is None, "naming one of three respondents would misattribute the total"


def test_consolidate_keeps_respondent_id_for_a_single_filer():
    """A single-respondent ticker loses no provenance -- only rollups go NULL."""
    facts = [("MGEE", 42, 2023, "total_revenue", 1.0, "USD")]
    (ticker, rid, year, metric, value, units), = ferc_form1.consolidate(facts)
    assert rid == 42


def test_every_metric_declares_filters_for_long_tables():
    """PUDL models Form 1 as long/tagged tables: the income statement has ONE value column
    (dollar_value) and a tag column (income_type) covering revenues, expenses AND
    calculated subtotals. Summing it unfiltered produces a meaningless number that still
    looks like money, so a metric reading dollar_value/ending_balance must pin its tag.
    """
    for metric, (tables, value_cols, filters) in ferc_form1.METRICS.items():
        if value_cols[0] in ("dollar_value", "ending_balance"):
            assert filters, f"{metric} reads a long table and must declare filters"
            assert "utility_type" in filters, (
                f"{metric}: without utility_type, a combination utility is counted once "
                "per type and again in the 'total' rollup"
            )
