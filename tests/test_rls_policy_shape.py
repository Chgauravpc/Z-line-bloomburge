"""AUTH6: row-level-security policies read `app.user_id`, never `auth.uid()`.

Two halves, and they answer different questions.

**The static half** scans every migration for the Supabase-project spellings that cannot work
against a self-hosted Postgres (`auth.uid()`, `auth.jwt()`, `request.jwt.claims`, the
`auth.` schema) and for `USING (true)`, the end state of the failure chain AUTH6 describes:
migration errors on an unknown function -> someone stubs it -> the stub returns NULL -> a NULL
comparison matches nothing -> the "fix" is `USING (true)`, which reads like RLS is enabled and
enforces nothing. That chain is why the ban is mechanical rather than a review convention.

**The live half** proves the canonical predicate actually fails closed, against a real
Postgres, because "an unset setting returns NULL and NULL comparisons match no rows" is exactly
the kind of claim that is obviously true right up until it isn't. It also pins the DB6/PG8
finding below, which is the reason none of this is switched on yet.

**Why RLS is not enabled on any real table yet, and this file does not enable one.** Enabling
it is DB5's job and DB5 depends on DB1 (Postgres self-hosted on the VPS, which does not exist
yet) and on PG8's three separate roles. Measured on the current managed instance: the role the
application connects as (`postgres`) has `rolbypassrls = true`. A role with BYPASSRLS ignores
every policy on every table, so policies added today would be decorative in the precise sense
DB6 warns about -- present in `pg_policies`, enforcing nothing, and looking correct in any
review that does not check the role. The live test below therefore does its work as a
purpose-made NOBYPASSRLS role and asserts the decorative case too, so the difference is
recorded as a fact rather than a footnote.
"""

import uuid

import psycopg
import pytest

from server import db

# Every spelling that must never appear in a migration, with why it is fatal.
_FORBIDDEN = [
    ("auth.uid()", "Supabase-only function; does not exist on a self-hosted Postgres"),
    ("auth.jwt()", "Supabase-only function; does not exist on a self-hosted Postgres"),
    ("request.jwt.claims", "Supabase/PostgREST-only setting; nothing sets it here"),
    ("auth.users", "the identity store is a DIFFERENT database (AUTH1) -- no FK, no join"),
]


def test_no_migration_reaches_for_a_supabase_only_identity_function():
    """AUTH6's first verification criterion, checked over the real migration list."""
    for i, ddl in enumerate(db.MIGRATIONS, start=1):
        lowered = ddl.lower()
        for needle, why in _FORBIDDEN:
            assert needle.lower() not in lowered, (
                f"migration {i} contains {needle!r} -- {why}. Use "
                f"current_setting('{db.RLS_USER_ID_SETTING}', true) instead; see server/db.py's "
                f"RLS_USER_ID_SETTING comment."
            )


def test_no_migration_writes_a_policy_that_enforces_nothing():
    """`USING (true)` is the end of the failure chain AUTH6 exists to interrupt, and it is the
    one that looks fine: RLS enabled, a policy present, every row visible to everyone."""
    for i, ddl in enumerate(db.MIGRATIONS, start=1):
        collapsed = " ".join(ddl.lower().split())
        assert "using (true)" not in collapsed, (
            f"migration {i} contains a `USING (true)` policy -- that enables RLS and enforces "
            f"nothing, which is worse than leaving it off because it reads as protection."
        )


def test_any_policy_in_a_migration_reads_the_canonical_setting():
    """No migration creates a policy yet (that is DB5). This asserts the rule the moment one
    does, rather than being a comment somebody has to remember to honour."""
    for i, ddl in enumerate(db.MIGRATIONS, start=1):
        collapsed = " ".join(ddl.lower().split())
        if "create policy" in collapsed:
            assert db.RLS_USER_ID_SETTING in collapsed, (
                f"migration {i} creates a policy that never reads "
                f"{db.RLS_USER_ID_SETTING!r} -- every policy must scope on the verified claim."
            )


# --- The live half ------------------------------------------------------------------------

_CANONICAL_PREDICATE = (
    f"user_id = current_setting('{db.RLS_USER_ID_SETTING}', true)::uuid"
)

ADA = "11111111-1111-4111-8111-111111111111"
BOB = "22222222-2222-4222-8222-222222222222"


@pytest.fixture
def rls_probe(zlcg_db):
    """A scratch table with the canonical policy, plus a NOBYPASSRLS role to read it as.

    A fresh role name per run: roles are cluster-level, so unlike everything else here they
    survive `zlcg_db`'s drop-and-recreate of the public schema, and a fixed name would collide
    with a leftover from an interrupted run.
    """
    role = f"rls_probe_{uuid.uuid4().hex[:12]}"
    conn = psycopg.connect(zlcg_db, autocommit=True)
    cur = conn.cursor()
    try:
        cur.execute("CREATE TABLE public.rls_probe (user_id uuid NOT NULL, note text)")
        cur.execute("INSERT INTO public.rls_probe VALUES (%s,'ada'), (%s,'bob')", (ADA, BOB))
        cur.execute("ALTER TABLE public.rls_probe ENABLE ROW LEVEL SECURITY")
        # FORCE, so the policy applies to the table's OWNER too -- without it, whoever created
        # the table is exempt, which on a single-role deployment means everyone.
        cur.execute("ALTER TABLE public.rls_probe FORCE ROW LEVEL SECURITY")
        cur.execute(f"CREATE POLICY own_rows ON public.rls_probe USING ({_CANONICAL_PREDICATE})")
        cur.execute(f'CREATE ROLE "{role}" NOLOGIN NOBYPASSRLS')
        cur.execute(f'GRANT USAGE ON SCHEMA public TO "{role}"')
        cur.execute(f'GRANT SELECT ON public.rls_probe TO "{role}"')
        try:
            # Needed when the connecting role is not a true superuser (Supabase's `postgres`
            # has rolsuper=false). A real superuser may SET ROLE without it, so a failure here
            # is not fatal on its own -- the SET ROLE below is what actually has to work.
            cur.execute(f'GRANT "{role}" TO CURRENT_USER WITH SET TRUE')
        except psycopg.Error:
            conn.rollback()
        yield cur, role
    finally:
        try:
            cur.execute("RESET ROLE")
            cur.execute("DROP TABLE IF EXISTS public.rls_probe")
            cur.execute(f'REVOKE ALL ON SCHEMA public FROM "{role}"')
            cur.execute(f'DROP OWNED BY "{role}"')
            cur.execute(f'REVOKE "{role}" FROM CURRENT_USER')
            cur.execute(f'DROP ROLE IF EXISTS "{role}"')
        except psycopg.Error:
            pass
        conn.close()


def test_an_unscoped_connection_sees_zero_rows_not_every_row(rls_probe):
    """AUTH6's sharpest criterion. The failure it rules out is not "an error" -- it is a
    connection with no claim set reading EVERY user's rows, which is what a stubbed
    identity function returning NULL, or a `USING (true)` rescue, both produce."""
    cur, role = rls_probe
    cur.execute(f'SET ROLE "{role}"')
    cur.execute("SELECT count(*) FROM public.rls_probe")
    assert cur.fetchone()[0] == 0, "an unscoped connection could read rows -- RLS is not closed"


def test_a_scoped_connection_sees_only_its_own_rows(rls_probe):
    """The positive control. Without this, the test above passes just as happily against a
    policy that returns nothing to anybody, which would be a broken app, not a secure one."""
    cur, role = rls_probe
    cur.execute(f'SET ROLE "{role}"')
    cur.execute("SELECT set_config(%s, %s, false)", (db.RLS_USER_ID_SETTING, ADA))
    rows = cur.execute("SELECT note FROM public.rls_probe").fetchall()
    assert rows == [("ada",)]

    cur.execute("SELECT set_config(%s, %s, false)", (db.RLS_USER_ID_SETTING, BOB))
    rows = cur.execute("SELECT note FROM public.rls_probe").fetchall()
    assert rows == [("bob",)]


def test_an_empty_claim_is_treated_as_no_claim(rls_probe):
    """`set_config(..., '')` is what a bug that formats a missing user as an empty string
    produces. It must fail closed the same way an unset setting does, not raise a 500 and not
    match everything -- an empty string is not a valid uuid, so the cast decides this."""
    cur, role = rls_probe
    cur.execute(f'SET ROLE "{role}"')
    cur.execute("SELECT set_config(%s, '', false)", (db.RLS_USER_ID_SETTING,))
    try:
        count = cur.execute("SELECT count(*) FROM public.rls_probe").fetchone()[0]
    except psycopg.errors.InvalidTextRepresentation:
        cur.execute("ROLLBACK")
        return  # refusing outright is also fail-closed, and is what an invalid cast does
    assert count == 0, "an empty claim leaked rows"


def test_a_bypassrls_role_makes_the_policy_decorative(rls_probe):
    """The DB6/PG8 finding, pinned rather than described. The connecting role on the managed
    instance has BYPASSRLS, so it reads every row THROUGH an enabled policy with FORCE set.
    This is why DB5 cannot be called done just because policies exist, and why PG8's separate
    application role is a prerequisite rather than a tidiness measure.

    If this test ever starts failing because the connecting role no longer has BYPASSRLS, that
    is good news -- delete it and revisit DB5/PG8."""
    cur, _role = rls_probe
    cur.execute("SELECT rolbypassrls OR rolsuper FROM pg_roles WHERE rolname = current_user")
    exempt = cur.fetchone()[0]
    if not exempt:
        pytest.skip("connecting role is neither superuser nor BYPASSRLS -- nothing to pin here")
    cur.execute("SELECT count(*) FROM public.rls_probe")
    assert cur.fetchone()[0] == 2, (
        "expected the exempt role to see all rows; if it does not, RLS enforcement changed "
        "and docs/ARCHITECTURE.md's AUTH6 note needs revisiting"
    )
