"""AUTH9: find identities and application rows that lost their counterpart, and finish the job.

`routers/account.py` deletes application data first and the Supabase identity second, and raises
a 502 if the second phase fails rather than reporting a success it did not achieve. That ordering
makes a partial erasure *recoverable* -- but only if something later comes along and completes
it. This is that something. Two other sites can leave an orphan too: a registration whose invite
consumption fails after `admin_create_user` has already run, and any crash between the phases.

**The two directions are not symmetric, and treating them as if they were would be the dangerous
mistake here.**

*Identity with no application rows* is an interrupted erasure. The user asked to be deleted, the
data is already gone, and the only thing left is a login that should not exist. Finishing it is
what they asked for, so this direction **acts** -- it deletes the identity.

*Application rows with no identity* is not obviously anything. It could be a half-finished
registration, or it could be a healthy account whose identity the provider failed to return on
this particular call. Deleting a live user's messages because a listing came back short is
unrecoverable, and no amount of logging afterwards undoes it. So this direction **only reports**.
An operator decides.

That asymmetry is also why `supabase_client.admin_list_users` raises rather than returning a
possibly-truncated list, and why `reconcile_identities` refuses to act at all when the listing
looks unusable: every false positive in the reporting direction, and every missed deletion in the
acting direction, traces back to trusting an incomplete list.
"""

import logging
from dataclasses import dataclass, field
from uuid import UUID

from server import audit, supabase_client
from server.db import get_db

log = logging.getLogger("zlcg.reconcile")


@dataclass
class ReconcileReport:
    """What was found, and what was done about it.

    `orphaned_identities` are acted on (deleted, unless `dry_run`); `orphaned_app_rows` never are.
    `failed_deletions` matters because it is the case that will still be here next run -- a
    provider that is refusing deletes does not get quieter by being called again, and an operator
    reading a report of 40 orphans and 40 failures should not have to diff two lists to see that
    nothing actually happened.
    """

    orphaned_identities: list[str] = field(default_factory=list)
    deleted_identities: list[str] = field(default_factory=list)
    failed_deletions: list[str] = field(default_factory=list)
    orphaned_app_rows: list[str] = field(default_factory=list)
    dry_run: bool = True

    @property
    def clean(self) -> bool:
        return not (self.orphaned_identities or self.orphaned_app_rows)

    def summary(self) -> str:
        return (
            f"identities with no application data: {len(self.orphaned_identities)} "
            f"(deleted {len(self.deleted_identities)}, failed {len(self.failed_deletions)}); "
            f"application rows with no identity: {len(self.orphaned_app_rows)} (reported only)"
        )


def reconcile_identities(*, dry_run: bool = True) -> ReconcileReport:
    """Compare the identity store against the local `users` projection, both directions.

    Defaults to `dry_run=True`. A job whose default is to delete things is one nobody can safely
    run once to see what it would do, and the first thing an operator wants from a reconciliation
    tool is exactly that.

    Raises `SupabaseUnavailable`/`SupabaseAuthError` out of the listing rather than degrading:
    with no usable list there is nothing to compare, and the failure modes of guessing are
    deleting a live login or reporting every account as an orphan.
    """
    provider_users = supabase_client.admin_list_users()
    provider_ids = {str(u["id"]) for u in provider_users if u.get("id")}

    with get_db() as db:
        rows = db.execute("SELECT id, username FROM users").fetchall()
    local_ids = {str(r["id"]) for r in rows}
    username_by_id = {str(r["id"]): r["username"] for r in rows}

    report = ReconcileReport(dry_run=dry_run)

    # Direction 1: an identity whose application data is gone. Acted on.
    for identity_id in sorted(provider_ids - local_ids):
        report.orphaned_identities.append(identity_id)
        if dry_run:
            continue
        try:
            supabase_client.delete_user(identity_id)
        except (supabase_client.SupabaseAuthError, supabase_client.SupabaseUnavailable):
            log.error("reconcile: could not delete orphaned identity %s", identity_id)
            report.failed_deletions.append(identity_id)
            continue
        report.deleted_identities.append(identity_id)
        # No user_id: the row it would reference is already gone, and `auth_events.user_id` is
        # a foreign key. The username is likewise unavailable -- the local row that held it was
        # deleted in phase one -- so the identity id is the only durable handle there is.
        audit.record("account_deleted", detail=f"AUTH9 reconciliation: orphaned identity "
                                               f"{identity_id} deleted")

    # Direction 2: application rows whose identity is gone. Reported only -- see the module
    # docstring for why this one must not act.
    for local_id in sorted(local_ids - provider_ids):
        report.orphaned_app_rows.append(local_id)
        log.warning(
            "reconcile: application rows for %s (%r) have no identity at the provider -- NOT "
            "deleted automatically; an operator must confirm this is not a listing failure",
            local_id, username_by_id.get(local_id))

    log.info("reconcile: %s%s", report.summary(), " [dry run]" if dry_run else "")
    return report


def delete_orphaned_identity(identity_id: UUID | str) -> None:
    """Delete one specific orphaned identity, for an operator working from a report.

    Deliberately does not re-check that the identity is orphaned. The caller has a report and a
    decision; a re-check here would race with the same listing problem the report already had to
    reason about, and would make this refuse for reasons the operator cannot see.
    """
    supabase_client.delete_user(str(identity_id))
    audit.record("account_deleted",
                 detail=f"AUTH9 manual reconciliation: identity {identity_id} deleted")
