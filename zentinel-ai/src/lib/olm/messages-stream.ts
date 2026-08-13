import { wsUrl } from "@/lib/repositories/api-client";
import type { IncomingMessageEvent } from "@/lib/repositories/types";
import { sessionAuth } from "@/lib/session-auth";
import { actionForCloseCode, RefreshGate } from "@/lib/ws-close";
import { olmMessenger } from "./messenger";

export type DecryptedIncoming = {
  senderUsername: string;
  text: string;
  ts: string;
  serverMsgId: number;
};

type Listener = (msg: DecryptedIncoming) => void;

class MessagesStream {
  private ws: WebSocket | null = null;
  private listeners = new Set<Listener>();
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private refreshGate = new RefreshGate();

  connect() {
    if (this.ws || typeof window === "undefined" || !olmMessenger.currentUser) return;
    const ws = new WebSocket(wsUrl("/ws/messages"));
    this.ws = ws;

    // A socket that opened ends the failure episode -- see RefreshGate. This socket had no
    // onopen handler before; it exists only for that.
    ws.onopen = () => {
      this.refreshGate.reset();
    };

    ws.onmessage = async (ev) => {
      let data: IncomingMessageEvent;
      try {
        data = JSON.parse(ev.data);
      } catch {
        return;
      }
      if (data.type !== "message") return;
      try {
        const plaintext = await olmMessenger.decryptFrom(
          data.senderUsername,
          data.msgType,
          data.ciphertext,
        );
        await olmMessenger.logMessage(
          data.senderUsername,
          "recv",
          plaintext,
          data.createdAt,
          data.id,
        );
        for (const l of this.listeners)
          l({
            senderUsername: data.senderUsername,
            text: plaintext,
            ts: data.createdAt,
            serverMsgId: data.id,
          });
      } catch (e) {
        console.error("failed to decrypt incoming message", e);
      }
    };
    ws.onclose = (ev) => {
      this.ws = null;
      if (!olmMessenger.currentUser) return;

      // AUTH12, and the same fix as quotes-stream.ts for the same reason -- except the stakes
      // here are higher. A silent reconnect loop on the quotes socket shows an empty grid; on
      // this one it means incoming messages stop arriving with the MSG tab looking perfectly
      // normal, which is worse than an error.
      const action = actionForCloseCode(ev.code);
      if (action === "stop") {
        console.error(
          `/ws/messages refused with code ${ev.code} -- not retrying. See ` +
            `ZLCG_WS_ALLOWED_ORIGINS in docs/RUNBOOK.md.`,
        );
        return;
      }
      if (action === "refresh") {
        // One attempt per episode. Unbounded here meant a suspended account looped refresh ->
        // reconnect -> 4401 with no backoff, silently, while the MSG tab looked normal.
        if (!this.refreshGate.allow()) {
          console.error(
            `/ws/messages was refused again (code ${ev.code}) immediately after a successful ` +
              `token refresh -- not retrying. Incoming messages will not arrive.`,
          );
          sessionAuth.revalidate();
          return;
        }
        void sessionAuth.refreshTokens().then((ok) => {
          if (ok && olmMessenger.currentUser) this.connect();
        });
        return;
      }
      this.reconnectTimer = setTimeout(() => this.connect(), 3000);
    };
    ws.onerror = () => {
      try {
        ws.close();
      } catch {}
    };
  }

  disconnect() {
    if (this.reconnectTimer) clearTimeout(this.reconnectTimer);
    this.reconnectTimer = null;
    this.ws?.close();
    this.ws = null;
  }

  subscribe(listener: Listener): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }
}

export const messagesStream = new MessagesStream();
