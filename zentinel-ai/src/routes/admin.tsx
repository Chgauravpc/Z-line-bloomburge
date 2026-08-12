import { createFileRoute } from "@tanstack/react-router";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Copy, ShieldAlert } from "lucide-react";
import { AppShell } from "@/components/app-shell";
import { PanelEmpty, PanelError, PanelLoading } from "@/components/panel-state";
import { ApiError } from "@/lib/repositories/api-client";
import { adminRepository, type MintedInvite } from "@/lib/repositories/admin-repository";

export const Route = createFileRoute("/admin")({
  head: () => ({
    meta: [
      { title: "Admin · Z Terminal" },
      { name: "description", content: "Mint and review the invite codes that gate registration." },
    ],
  }),
  component: AdminPage,
});

/**
 * Minting invite codes, which until now had no UI at all.
 *
 * Registration is invite-gated by default (`ZLCG_REGISTRATION_MODE=invite`, AC5) and the only
 * exemption is the first account on an empty database. So on any deployment past its first user,
 * handing someone a code is the ONLY way they can register -- and the only ways to produce one were
 * `POST /api/admin/invites` by hand or `python -m server.admin_cli mint-invite` on the box. An
 * invite gate whose codes require shell access is a gate nobody can open.
 *
 * **Only invites, deliberately.** The backend's admin router also exposes the audit trail, metrics,
 * the user list, role changes and suspend/reinstate. Those are worth surfacing too, and each is its
 * own screen with its own destructive-action questions (suspending an account, demoting an admin) --
 * not something to bundle into the page that mints a code.
 *
 * **How this page learns whether you are an admin: it asks.** `GET /api/auth/me` returns only a
 * username and `users.app_role` is deliberately absent from it, so there is nothing local to
 * branch on. The list query runs, and a 403 renders the not-an-admin state below. That is one
 * wasted request for a non-admin who navigates here, in exchange for never guessing at authority
 * the browser does not actually hold.
 */
function AdminPage() {
  const queryClient = useQueryClient();
  const invites = useQuery({
    queryKey: ["admin", "invites"],
    queryFn: () => adminRepository.listInvites(),
    retry: false, // a 403 will not succeed on a second attempt
  });

  const [uses, setUses] = useState(1);
  const [days, setDays] = useState<string>("7");
  const [note, setNote] = useState("");
  const [minted, setMinted] = useState<MintedInvite | null>(null);
  const [copied, setCopied] = useState(false);

  const mint = useMutation({
    mutationFn: () =>
      adminRepository.mintInvite({
        uses,
        // Empty means no expiry -- bounded only by `uses`. Sent as null rather than omitted so the
        // intent is explicit at the API boundary.
        days: days.trim() === "" ? null : Number(days),
        note: note.trim() || null,
      }),
    onSuccess: (result) => {
      setMinted(result);
      setCopied(false);
      queryClient.invalidateQueries({ queryKey: ["admin", "invites"] });
    },
  });

  const forbidden = invites.error instanceof ApiError && invites.error.status === 403;
  const unauthenticated = invites.error instanceof ApiError && invites.error.status === 401;

  return (
    <AppShell aiContext="Admin — invite codes">
      <div className="mx-auto w-full max-w-3xl space-y-4 p-4">
        <header className="space-y-1">
          <h1 className="text-[13px] font-medium tracking-wider uppercase">Invite codes</h1>
          <p className="text-[11.5px] text-muted-foreground">
            Registration is invite-only on this deployment. Anyone who is not the very first account
            needs a code from here.
          </p>
        </header>

        {(forbidden || unauthenticated) && (
          <section
            className="flex flex-col items-center gap-2 rounded-lg border border-hairline bg-card p-8 text-center"
            role="alert"
          >
            <ShieldAlert className="h-5 w-5 text-muted-foreground" />
            <p className="text-[12.5px] text-foreground">
              {forbidden ? "This page is for administrators." : "Sign in to continue."}
            </p>
            <p className="max-w-sm text-[11px] text-muted-foreground">
              {forbidden
                ? "Your account does not have the admin role. An existing admin can grant it, or " +
                  "`python -m server.admin_cli grant-admin <username>` can on the server."
                : "Invite codes are only visible to a signed-in administrator."}
            </p>
          </section>
        )}

        {!forbidden && !unauthenticated && (
          <>
            <section className="space-y-3 rounded-lg border border-hairline bg-card p-4">
              <h2 className="text-[11px] tracking-wider text-muted-foreground uppercase">
                Mint a code
              </h2>
              <div className="flex flex-wrap gap-3">
                <label className="flex flex-col gap-1">
                  <span className="text-[10.5px] text-muted-foreground">Uses</span>
                  <input
                    type="number"
                    min={1}
                    value={uses}
                    onChange={(e) => setUses(Math.max(1, Number(e.target.value) || 1))}
                    className="mono w-24 rounded-md border border-hairline bg-background px-3 py-2 text-[13px] outline-none focus:border-primary"
                  />
                </label>
                <label className="flex flex-col gap-1">
                  <span className="text-[10.5px] text-muted-foreground">Expires in (days)</span>
                  <input
                    type="number"
                    min={1}
                    value={days}
                    onChange={(e) => setDays(e.target.value)}
                    placeholder="never"
                    className="mono w-32 rounded-md border border-hairline bg-background px-3 py-2 text-[13px] outline-none focus:border-primary"
                  />
                </label>
                <label className="flex min-w-[12rem] flex-1 flex-col gap-1">
                  <span className="text-[10.5px] text-muted-foreground">Note (optional)</span>
                  <input
                    value={note}
                    onChange={(e) => setNote(e.target.value)}
                    placeholder="who it is for"
                    className="w-full rounded-md border border-hairline bg-background px-3 py-2 text-[13px] outline-none focus:border-primary"
                  />
                </label>
              </div>
              <p className="text-[10.5px] text-muted-foreground">
                Leave the days field empty for a code that never expires — bounded only by its use
                count.
              </p>
              <button
                onClick={() => mint.mutate()}
                disabled={mint.isPending}
                className="rounded-md border border-hairline bg-foreground px-3 py-1.5 text-[11.5px] font-medium text-background disabled:opacity-60"
              >
                {mint.isPending ? "Minting…" : "Mint code"}
              </button>
              {mint.error && <PanelError error={mint.error} compact />}
            </section>

            {minted && (
              <section className="space-y-2 rounded-lg border border-primary bg-card p-4">
                <h2 className="text-[11px] tracking-wider text-primary uppercase">New code</h2>
                <div className="flex items-center gap-2">
                  <code className="mono flex-1 rounded-md border border-hairline bg-background px-3 py-2 text-[14px] break-all">
                    {minted.code}
                  </code>
                  <button
                    onClick={() => {
                      void navigator.clipboard.writeText(minted.code).then(() => setCopied(true));
                    }}
                    aria-label="Copy invite code"
                    className="rounded-md border border-hairline bg-card p-2 text-muted-foreground hover:text-foreground"
                  >
                    {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
                  </button>
                </div>
                {/* Treat it like a password: an unexpired, unspent invite is a credential, which is
                    why the server records the minting event in the audit trail WITHOUT the code
                    itself. It stays readable in the table below, so this is about how it travels,
                    not about losing it. */}
                <p className="text-[10.5px] text-muted-foreground">
                  Send this the way you would a password. It is worth one account
                  {minted.uses > 1 ? `, ${minted.uses} times` : ""}.
                </p>
              </section>
            )}

            <section className="rounded-lg border border-hairline bg-card">
              <h2 className="border-b border-hairline px-4 py-2 text-[11px] tracking-wider text-muted-foreground uppercase">
                Existing codes
              </h2>
              {invites.isLoading && <PanelLoading label="Loading codes…" />}
              {invites.error && !forbidden && !unauthenticated && (
                <PanelError error={invites.error} onRetry={() => invites.refetch()} />
              )}
              {invites.data?.length === 0 && (
                <PanelEmpty
                  message="No invite codes exist."
                  hint="Nobody can register until one is minted — except the first account on an empty database, which needs none."
                />
              )}
              {invites.data && invites.data.length > 0 && (
                <div className="overflow-x-auto">
                  <table className="w-full text-[11.5px]">
                    <caption className="sr-only">Invite codes on this deployment</caption>
                    <thead className="text-muted-foreground">
                      <tr className="border-b border-hairline">
                        <th scope="col" className="px-4 py-2 text-left font-medium">
                          Code
                        </th>
                        <th scope="col" className="px-4 py-2 text-left font-medium">
                          Used
                        </th>
                        <th scope="col" className="px-4 py-2 text-left font-medium">
                          Expires
                        </th>
                        <th scope="col" className="px-4 py-2 text-left font-medium">
                          Note
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {invites.data.map((c) => {
                        const spent = c.used_count >= c.max_uses;
                        const expired =
                          c.expires_at !== null && new Date(c.expires_at) < new Date();
                        return (
                          <tr key={c.code} className="border-b border-hairline last:border-0">
                            <td className="mono px-4 py-2 break-all">
                              <span className={spent || expired ? "text-muted-foreground" : ""}>
                                {c.code}
                              </span>
                            </td>
                            <td className="mono px-4 py-2">
                              {c.used_count}/{c.max_uses}
                              {spent && (
                                <span className="ml-2 text-[10px] text-muted-foreground uppercase">
                                  spent
                                </span>
                              )}
                            </td>
                            <td className="mono px-4 py-2">
                              {c.expires_at === null ? (
                                <span className="text-muted-foreground">never</span>
                              ) : (
                                <>
                                  {c.expires_at.slice(0, 10)}
                                  {expired && (
                                    <span className="ml-2 text-[10px] text-down uppercase">
                                      expired
                                    </span>
                                  )}
                                </>
                              )}
                            </td>
                            <td className="px-4 py-2 text-muted-foreground">{c.note ?? "—"}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          </>
        )}
      </div>
    </AppShell>
  );
}
