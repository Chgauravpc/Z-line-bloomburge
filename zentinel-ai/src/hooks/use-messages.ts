import { useCallback, useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useLogin, useLogout, useMe, useRegister } from "@/hooks/use-auth";
import { messagesRepository } from "@/lib/repositories/messages-repository";
import { olmMessenger } from "@/lib/olm/messenger";
import { messagesStream } from "@/lib/olm/messages-stream";
import type { MessageRow } from "@/lib/olm/idb";
import type { Credentials } from "@/lib/repositories/auth-repository";

export function useMessagingAuth() {
  const { data: me } = useMe();
  const login = useLogin();
  const register = useRegister();
  const logout = useLogout();
  const [cryptoReady, setCryptoReady] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = useCallback(
    async (mode: "login" | "register", creds: Credentials) => {
      setError(null);
      setBusy(true);
      try {
        if (mode === "login") await login.mutateAsync(creds);
        else await register.mutateAsync(creds);
        await olmMessenger.ensureAccount(creds.username, creds.password);
        setCryptoReady(true);
        messagesStream.connect();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
        setCryptoReady(false);
      } finally {
        setBusy(false);
      }
    },
    [login, register],
  );

  const doLogout = useCallback(async () => {
    messagesStream.disconnect();
    olmMessenger.reset();
    setCryptoReady(false);
    await logout.mutateAsync();
  }, [logout]);

  return {
    username: me?.username ?? null,
    cryptoReady,
    isLoggedIn: Boolean(me?.username) && cryptoReady,
    busy,
    error,
    login: (creds: Credentials) => submit("login", creds),
    register: (creds: Credentials) => submit("register", creds),
    logout: doLogout,
  };
}

export function useContacts(enabled: boolean) {
  return useQuery({
    queryKey: ["messages", "users"],
    queryFn: () => messagesRepository.listUsers(),
    enabled,
    refetchInterval: enabled ? 15_000 : false,
  });
}

// D5: the directory search is a SEPARATE query from the contact list -- no `q` returns prior
// contacts only, so starting a conversation with someone new needs its own lookup. The
// backend refuses a query shorter than 2 characters, so this never fires one.
export function useUserSearch(query: string, enabled: boolean) {
  const trimmed = query.trim();
  return useQuery({
    queryKey: ["messages", "search", trimmed],
    queryFn: () => messagesRepository.listUsers(trimmed),
    enabled: enabled && trimmed.length >= 2,
  });
}

export function useThread(peer: string | null) {
  const [rows, setRows] = useState<MessageRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [sendError, setSendError] = useState<string | null>(null);
  const queryClient = useQueryClient();

  const reload = useCallback(async () => {
    if (!peer) return;
    const local = await olmMessenger.loadMessageLog(peer);
    setRows(local);
  }, [peer]);

  useEffect(() => {
    if (!peer) {
      setRows([]);
      return;
    }
    let cancelled = false;
    setLoading(true);
    (async () => {
      await reload();
      try {
        const serverRows = await messagesRepository.history(peer);
        const local = await olmMessenger.loadMessageLog(peer);
        const known = new Set(
          local.map((m) => m.serverMsgId).filter((id): id is number => id != null),
        );
        for (const r of serverRows) {
          if (known.has(r.id) || r.senderUsername === olmMessenger.currentUser) continue;
          try {
            const plaintext = await olmMessenger.decryptFrom(
              r.senderUsername,
              r.msgType,
              r.ciphertext,
            );
            await olmMessenger.logMessage(r.senderUsername, "recv", plaintext, r.createdAt, r.id);
          } catch (e) {
            console.error("failed to decrypt history message", e);
          }
        }
      } catch (e) {
        console.error("history sync failed", e);
      }
      if (!cancelled) {
        await reload();
        setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [peer, reload]);

  useEffect(() => {
    return messagesStream.subscribe((msg) => {
      if (msg.senderUsername === peer) reload();
      queryClient.invalidateQueries({ queryKey: ["messages", "users"] });
    });
  }, [peer, reload, queryClient]);

  const send = useCallback(
    async (text: string): Promise<boolean> => {
      if (!peer || !text.trim()) return false;
      setSendError(null);
      try {
        const enc = await olmMessenger.encryptTo(peer, text);
        const sent = await messagesRepository.send({
          recipientUsername: peer,
          msgType: enc.type,
          ciphertext: enc.body,
        });
        await olmMessenger.logMessage(peer, "sent", text, sent.createdAt, sent.id);
        await reload();
        return true;
      } catch (e) {
        // Encryption-layer failures (a failed TOFU pin check, a bad OTK signature, an
        // exhausted prekey pool) must surface to the user, not disappear as an unhandled
        // promise rejection -- especially the pin check, whose entire value is being visible
        // when it blocks something. Returning false (rather than throwing) lets the caller
        // decide what to do with the text that failed to send -- see ThreadView, which puts
        // it back in the input box instead of discarding it.
        setSendError(e instanceof Error ? e.message : String(e));
        return false;
      }
    },
    [peer, reload],
  );

  return { rows, loading, send, sendError };
}
