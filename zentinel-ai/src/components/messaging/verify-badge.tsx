import { useEffect, useState } from "react";
import { ShieldAlert, ShieldCheck, ShieldQuestion } from "lucide-react";
import { olmMessenger } from "@/lib/olm/messenger";
import { keysRepository } from "@/lib/repositories/keys-repository";
import {
  computeFingerprint,
  getVerificationStatus,
  markVerified,
  type VerificationStatus,
} from "@/lib/olm/verification";

/**
 * Fingerprint comparison UI (tracker D3). The server can be trusted to relay ciphertext but
 * not to introduce two strangers correctly -- a compromised server could hand a new contact a
 * substitute identity key on first contact, and nothing about the ciphertext itself would look
 * wrong. This is the closing step: showing both fingerprints so a user can confirm, over some
 * channel the server does not control, that what they see matches what their contact sees.
 */
export function VerifyBadge({ peer }: { peer: string }) {
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState<VerificationStatus | "loading">("loading");
  const [ownFingerprint, setOwnFingerprint] = useState<string | null>(null);
  const [peerFingerprint, setPeerFingerprint] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setStatus("loading");
    setError(null);
    (async () => {
      try {
        const own = olmMessenger.getOwnIdentityKeys();
        const theirs = await keysRepository.identity(peer);
        const fingerprint = await computeFingerprint(
          theirs.identityCurve25519,
          theirs.identityEd25519,
        );
        if (cancelled) return;
        setOwnFingerprint(own ? await computeFingerprint(own.curve25519, own.ed25519) : null);
        setPeerFingerprint(fingerprint);
        setStatus(await getVerificationStatus(peer, fingerprint));
      } catch (e) {
        if (!cancelled) {
          setError(e instanceof Error ? e.message : String(e));
          setStatus("unverified");
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [peer]);

  const confirm = async () => {
    if (!peerFingerprint) return;
    await markVerified(peer, peerFingerprint);
    setStatus("verified");
  };

  const icon =
    status === "verified" ? (
      <ShieldCheck className="h-3.5 w-3.5 text-up" />
    ) : status === "changed" ? (
      <ShieldAlert className="h-3.5 w-3.5 text-down" />
    ) : (
      <ShieldQuestion className="h-3.5 w-3.5 text-muted-foreground" />
    );

  const label =
    status === "loading"
      ? "Checking…"
      : status === "verified"
        ? "Verified"
        : status === "changed"
          ? "Security code changed"
          : "Unverified";

  return (
    <div className="relative">
      <button
        onClick={() => setOpen((o) => !o)}
        className={`flex items-center gap-1.5 rounded-md border px-2 py-1 text-[10.5px] ${
          status === "changed"
            ? "border-down/40 text-down"
            : "border-hairline text-muted-foreground hover:text-foreground"
        }`}
      >
        {icon}
        {label}
      </button>

      {open && (
        <div className="absolute right-0 z-10 mt-1 w-72 rounded-md border border-hairline bg-card p-3 text-[11px] shadow-lg">
          {status === "changed" && (
            <p className="mb-2 rounded bg-down/10 p-2 text-down">
              {peer}'s security code changed since you last verified it. Their identity key was
              replaced — re-confirm out of band before trusting this conversation.
            </p>
          )}
          {error && <p className="mb-2 text-down">{error}</p>}
          <div className="mb-2">
            <div className="text-[9px] uppercase tracking-wider text-muted-foreground">
              Your code
            </div>
            <div className="mono break-all">{ownFingerprint ?? "—"}</div>
          </div>
          <div className="mb-3">
            <div className="text-[9px] uppercase tracking-wider text-muted-foreground">
              {peer}'s code
            </div>
            <div className="mono break-all">{peerFingerprint ?? "—"}</div>
          </div>
          <p className="mb-2 text-muted-foreground">
            Compare both codes with {peer} over a channel this server does not control (in person, a
            phone call). Only mark verified if they match exactly.
          </p>
          <button
            onClick={confirm}
            disabled={!peerFingerprint}
            className="w-full rounded-md bg-primary px-2 py-1.5 text-primary-foreground disabled:opacity-50"
          >
            Mark as verified
          </button>
        </div>
      )}
    </div>
  );
}
