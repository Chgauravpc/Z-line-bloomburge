import * as OlmModule from "@matrix-org/olm";

(globalThis as { OLM_OPTIONS?: unknown }).OLM_OPTIONS ??= {};

export interface OlmAccount {
  create(): void;
  identity_keys(): string;
  // Signs with this account's ed25519 identity key. Used to sign published one-time keys so a
  // claimant can verify they were not substituted by the server (tracker D3).
  sign(message: string): string;
  one_time_keys(): string;
  mark_keys_as_published(): void;
  generate_one_time_keys(count: number): void;
  remove_one_time_keys(session: OlmSession): void;
  pickle(key: string): string;
  unpickle(key: string, pickle: string): void;
}

export interface OlmUtility {
  // Throws if the signature does not verify -- there is no boolean return.
  ed25519_verify(key: string, message: string, signature: string): void;
  free(): void;
}

export interface OlmSession {
  create_outbound(account: OlmAccount, theirIdentityKey: string, theirOneTimeKey: string): void;
  create_inbound(account: OlmAccount, oneTimeKeyMessage: string): void;
  encrypt(plaintext: string): { type: 0 | 1; body: string };
  decrypt(messageType: number, message: string): string;
  pickle(key: string): string;
  unpickle(key: string, pickle: string): void;
}

type OlmModuleShape = {
  init(opts?: { locateFile?: () => string }): Promise<void>;
  Account: new () => OlmAccount;
  Session: new () => OlmSession;
  Utility: new () => OlmUtility;
};

const olmDefault = (OlmModule as { default?: unknown }).default ?? OlmModule;

export const Olm = olmDefault as unknown as OlmModuleShape;
