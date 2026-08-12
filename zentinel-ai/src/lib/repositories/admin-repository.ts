import { apiGet, apiPost } from "./api-client";

/**
 * The admin-only surface, as far as the browser needs it.
 *
 * Only the invite endpoints so far. The backend's admin router also exposes the audit trail,
 * metrics, the user list, role changes and suspend/reinstate (`server/routers/admin.py`) and none
 * of that has a UI yet -- adding one endpoint at a time, as a screen actually needs it, rather
 * than a repository full of methods nothing calls.
 *
 * Every route here answers **403** for a signed-in non-admin and **401** for nobody, via
 * `Depends(require_admin)`. That is the only way the browser can find out whether the caller is an
 * admin: `GET /api/auth/me` returns just a username, and `users.app_role` is deliberately not in
 * it. So the admin page asks and handles the refusal, instead of guessing from local state.
 */

export type InviteCode = {
  code: string;
  created_at: string;
  expires_at: string | null;
  max_uses: number;
  used_count: number;
  note: string | null;
};

export type MintedInvite = {
  code: string;
  uses: number;
  expiresAt: string | null;
  note: string | null;
};

export const adminRepository = {
  listInvites: () => apiGet<InviteCode[]>("/api/admin/invites"),

  /**
   * `days: null` means the code never expires -- bounded only by `uses`.
   *
   * The response is the ONE place the freshly minted code is returned by this call; the route's
   * own comment says so. `listInvites` can read it back afterwards, so it is not lost, but a
   * caller that discards this response has to go and look it up again.
   */
  mintInvite: (body: { uses: number; days: number | null; note: string | null }) =>
    apiPost<MintedInvite>("/api/admin/invites", body),
};
