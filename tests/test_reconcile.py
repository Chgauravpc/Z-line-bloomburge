"""AUTH9: the reconciliation job that finishes an interrupted two-phase erasure.

`routers/account.py` deletes application data, then the identity. AUTH9's verification asks for
the case where the process dies between those two: the job must DETECT it and COMPLETE it, and
both orphan directions must be asserted. That is what this file does, and the interrupted
erasure is simulated by actually making phase two fail rather than by hand-building the state
it leaves behind -- a fabricated orphan would pass just as well against a job that only works on
orphans shaped the way the test author imagined.

The two directions are deliberately asymmetric (see `server/reconcile.py`): an identity with no
application data is deleted, application rows with no identity are only reported. The test that
matters most here is the second one -- proving the job does NOT delete a user's data on the
strength of a provider listing, because that mistake is unrecoverable.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import config, db, reconcile, supabase_client
from server.routers import account as account_router
from server.routers import auth as auth_router


@pytest.fixture
def app(zlcg_db, gotrue, monkeypatch):
    db.init_db()
    monkeypatch.setattr(config, "REGISTRATION_MODE", "open")
    application = FastAPI()
    application.include_router(auth_router.router)
    application.include_router(account_router.router)
    return application


def _register(app, username="alice", password="correct-horse-1"):
    client = TestClient(app)
    res = client.post("/api/auth/register", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    return client


def _local_user_ids() -> set[str]:
    with db.get_db() as conn:
        return {str(r["id"]) for r in conn.execute("SELECT id FROM users").fetchall()}


def test_a_clean_deployment_reconciles_to_nothing(app, gotrue):
    _register(app, "alice")
    report = reconcile.reconcile_identities(dry_run=True)
    assert report.clean
    assert report.summary()  # the operator-facing line renders without a live account


def test_an_erasure_interrupted_between_the_phases_is_detected_and_completed(app, gotrue,
                                                                            monkeypatch):
    """AUTH9's headline criterion. Phase one commits, phase two fails, the job finishes it."""
    client = _register(app, "alice")

    def _die(user_id):
        raise supabase_client.SupabaseUnavailable("provider unreachable mid-erasure")

    with monkeypatch.context() as m:
        m.setattr(supabase_client, "delete_user", _die)
        res = client.request("DELETE", "/api/account", json={"password": "correct-horse-1"})
        # The route refuses to report success it did not achieve -- that is what makes this
        # recoverable rather than silent.
        assert res.status_code == 502

    # State after the interruption: application rows gone, identity alive. Asserted rather than
    # assumed, because the whole test is meaningless if phase one did not actually commit.
    assert _local_user_ids() == set()
    assert len(gotrue.users) == 1

    report = reconcile.reconcile_identities(dry_run=False)

    assert len(report.orphaned_identities) == 1
    assert report.deleted_identities == report.orphaned_identities
    assert not report.failed_deletions
    assert gotrue.users == {}, "the orphaned identity survived reconciliation"


def test_a_dry_run_reports_the_orphan_without_deleting_it(app, gotrue, monkeypatch):
    """The default. An operator has to be able to run this once and see what it would do."""
    client = _register(app, "alice")
    with monkeypatch.context() as m:
        m.setattr(supabase_client, "delete_user",
                  lambda user_id: (_ for _ in ()).throw(
                      supabase_client.SupabaseUnavailable("down")))
        client.request("DELETE", "/api/account", json={"password": "correct-horse-1"})

    report = reconcile.reconcile_identities(dry_run=True)
    assert len(report.orphaned_identities) == 1
    assert report.deleted_identities == []
    assert len(gotrue.users) == 1, "a dry run deleted an identity"


def test_application_rows_with_no_identity_are_reported_and_never_deleted(app, gotrue):
    """The other orphan direction, and the one the job must NOT act on.

    A provider listing that comes back short would make every live account look like this. The
    cost of acting is a user's messages, unrecoverably -- so the job reports and stops."""
    _register(app, "alice")
    before = _local_user_ids()
    assert len(before) == 1

    # The identity vanishes without the application rows going with it.
    gotrue.users.clear()

    report = reconcile.reconcile_identities(dry_run=False)

    assert report.orphaned_app_rows == sorted(before)
    assert report.deleted_identities == []
    assert _local_user_ids() == before, "reconciliation deleted application data -- it must not"


def test_a_failed_deletion_is_reported_separately_from_a_successful_one(app, gotrue, monkeypatch):
    """40 orphans and 40 failures must not read like 40 orphans cleaned up."""
    client = _register(app, "alice")
    monkeypatch.setattr(supabase_client, "delete_user",
                        lambda user_id: (_ for _ in ()).throw(
                            supabase_client.SupabaseUnavailable("down")))
    client.request("DELETE", "/api/account", json={"password": "correct-horse-1"})

    # Still failing when the job runs -- a provider refusing deletes does not get quieter.
    report = reconcile.reconcile_identities(dry_run=False)

    assert len(report.orphaned_identities) == 1
    assert report.deleted_identities == []
    assert report.failed_deletions == report.orphaned_identities
    assert "failed 1" in report.summary()


def test_the_listing_walks_every_page(gotrue):
    """`admin_list_users` pages, and a truncation bug there turns live accounts into orphans in
    the reporting direction. Exercised against more users than one page holds."""
    for i in range(7):
        supabase_client.admin_create_user(f"u{i}@example.invalid", "correct-horse-1")
    listed = supabase_client.admin_list_users(page_size=2)
    assert len({u["id"] for u in listed}) == 7


def test_an_unusable_listing_stops_the_job_rather_than_emptying_it(app, gotrue, monkeypatch):
    """With no list there is nothing to compare. Guessing would either delete a live login or
    report every account as an orphan, so the job raises instead."""
    _register(app, "alice")
    monkeypatch.setattr(supabase_client, "admin_list_users",
                        lambda **kw: (_ for _ in ()).throw(
                            supabase_client.SupabaseUnavailable("down")))
    with pytest.raises(supabase_client.SupabaseUnavailable):
        reconcile.reconcile_identities(dry_run=False)
