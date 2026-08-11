import { createFileRoute } from "@tanstack/react-router";
import { useState } from "react";
import { AppShell } from "@/components/app-shell";
import { MessagingAuthForm } from "@/components/messaging/auth-form";
import { ContactList } from "@/components/messaging/contact-list";
import { ThreadView } from "@/components/messaging/thread-view";
import { useMessagingAuth } from "@/hooks/use-messages";
import { ShieldCheck, LogOut } from "lucide-react";

export const Route = createFileRoute("/messages")({
  head: () => ({
    meta: [
      { title: "Messages · Z Terminal" },
      { name: "description", content: "End-to-end encrypted messaging (Olm / Double Ratchet)." },
    ],
  }),
  component: MessagesPage,
});

function MessagesPage() {
  const {
    isLoggedIn,
    username,
    logout,
    login,
    register,
    busy,
    error,
    staleIdentity,
    startNewIdentity,
  } = useMessagingAuth();
  const [peer, setPeer] = useState<string | null>(null);

  return (
    <AppShell aiContext="Messages">
      <div className="mb-5 flex flex-wrap items-end justify-between gap-3">
        <div>
          <div className="text-[10px] font-semibold tracking-[0.2em] text-primary uppercase">
            Messages
          </div>
          <h1 className="mt-1 text-2xl font-semibold tracking-tight">End-to-end encrypted chat</h1>
        </div>
        {isLoggedIn && (
          <div className="flex items-center gap-3">
            <span className="mono flex items-center gap-1.5 text-[11px] text-up">
              <ShieldCheck className="h-3.5 w-3.5" /> {username} · E2EE active
            </span>
            <button
              onClick={() => logout()}
              className="flex items-center gap-1 rounded-md border border-hairline px-2 py-1 text-[11px] text-muted-foreground hover:text-foreground"
            >
              <LogOut className="h-3 w-3" /> Log out
            </button>
          </div>
        )}
      </div>

      {isLoggedIn ? (
        <section className="flex h-[620px] overflow-hidden rounded-lg border border-hairline bg-card">
          <ContactList current={peer} onSelect={setPeer} />
          <ThreadView peer={peer} />
        </section>
      ) : (
        <MessagingAuthForm
          login={login}
          register={register}
          busy={busy}
          error={error}
          staleIdentity={staleIdentity}
          startNewIdentity={startNewIdentity}
        />
      )}
    </AppShell>
  );
}
