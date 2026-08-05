/**
 * Device fingerprints and per-contact verification state (tracker D3).
 *
 * Signing one-time keys (messenger.ts) stops the server from MITM-ing a *new* session, but it
 * cannot catch a server that substitutes a contact's *identity* key the very first time it is
 * published -- trust-on-first-use always has this gap, and no server-side check can close it,
 * because the server is exactly who a malicious version of it would need to be verified
 * against. The standard answer (Signal's "safety numbers", Matrix's "device verification") is
 * out-of-band comparison: show both sides a fingerprint derived from the identity keys, let the
 * user confirm it matches what their contact sees over some other channel (in person, a phone
 * call), and remember that confirmation locally so a *later, silent* key change is flagged
 * instead of trusted automatically.
 */

import { idbGet, idbPut } from "./idb";

export type VerifiedContactRow = { peer: string; fingerprint: string; verifiedAt: string };

export async function computeFingerprint(curve25519: string, ed25519: string): Promise<string> {
  const data = new TextEncoder().encode(`${curve25519}|${ed25519}`);
  const digest = await crypto.subtle.digest("SHA-256", data);
  const hex = [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
  return (hex.match(/.{1,4}/g) ?? [hex]).join(" ");
}

export type VerificationStatus = "unverified" | "verified" | "changed";

/**
 * `"changed"` is the case that matters most: the user verified this contact before, and the
 * fingerprint computed just now does not match what was verified. That is exactly what a
 * server swapping a contact's identity key after the fact would produce, and it is reported as
 * a distinct state rather than silently falling back to "unverified" so the UI can warn loudly
 * instead of understating it as routine.
 */
export async function getVerificationStatus(
  peer: string,
  currentFingerprint: string,
): Promise<VerificationStatus> {
  const row = await idbGet<VerifiedContactRow>("verifiedContacts", peer);
  if (!row) return "unverified";
  return row.fingerprint === currentFingerprint ? "verified" : "changed";
}

export async function markVerified(peer: string, fingerprint: string): Promise<void> {
  await idbPut("verifiedContacts", {
    peer,
    fingerprint,
    verifiedAt: new Date().toISOString(),
  } satisfies VerifiedContactRow);
}

export type PinnedIdentityRow = {
  peer: string;
  curve25519: string;
  ed25519: string;
  pinnedAt: string;
};

/**
 * Trust-on-first-use pinning: a default-on backstop alongside the manual fingerprint check
 * above, not a replacement for it. Manual verification only protects a contact the user
 * actually took the out-of-band step to confirm; this protects every contact, silently, by
 * remembering the identity key seen on first contact and refusing to proceed if a later claim
 * ever returns a different one -- the same "safety number changed" default other E2EE clients
 * ship. OTK signing (messenger.ts's otkSignedPayload/verifyEd25519) only proves a one-time key
 * belongs to whatever identity key the server just handed over; it says nothing about whether
 * that identity key is the same one this peer had last time. This is what catches that.
 *
 * Called on every outbound session establishment (messenger.ts's ensureOutboundSession) -- not
 * just the first one, because there is nothing to pin against before that call happens the
 * first time. Throws on mismatch; callers are expected to treat that as fatal for the send,
 * not swallow it.
 */
export async function pinOrVerifyIdentity(
  peer: string,
  curve25519: string,
  ed25519: string,
): Promise<void> {
  const existing = await idbGet<PinnedIdentityRow>("pinnedIdentities", peer);
  if (!existing) {
    await idbPut("pinnedIdentities", {
      peer,
      curve25519,
      ed25519,
      pinnedAt: new Date().toISOString(),
    } satisfies PinnedIdentityRow);
    return;
  }
  if (existing.curve25519 !== curve25519 || existing.ed25519 !== ed25519) {
    throw new Error(
      `${peer}'s identity key changed since it was first pinned on ${existing.pinnedAt} -- ` +
        `refusing to start a session. This could mean ${peer} reinstalled and lost their old ` +
        `keys, or that something is intercepting this conversation. Verify out of band before ` +
        `continuing.`,
    );
  }
}
