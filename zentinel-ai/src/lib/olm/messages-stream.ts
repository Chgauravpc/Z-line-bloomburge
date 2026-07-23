import { wsUrl } from "@/lib/repositories/api-client";
import type { IncomingMessageEvent } from "@/lib/repositories/types";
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

  connect() {
    if (this.ws || typeof window === "undefined" || !olmMessenger.currentUser) return;
    const ws = new WebSocket(wsUrl("/ws/messages"));
    this.ws = ws;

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
    ws.onclose = () => {
      this.ws = null;
      if (olmMessenger.currentUser) this.reconnectTimer = setTimeout(() => this.connect(), 3000);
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
