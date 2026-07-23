import { wsUrl } from "./api-client";

export type LiveQuote = { price: number; chg: number; vol?: number };
export type QuoteMap = Record<string, LiveQuote>;

type Listener = (quotes: QuoteMap) => void;

class QuotesStream {
  private ws: WebSocket | null = null;
  private quotes: QuoteMap = {};
  private listeners = new Set<Listener>();
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private heartbeatTimer: ReturnType<typeof setInterval> | null = null;

  private connect() {
    if (this.ws || typeof window === "undefined") return;
    const ws = new WebSocket(wsUrl("/ws/quotes"));
    this.ws = ws;

    ws.onopen = () => {
      this.heartbeatTimer = setInterval(() => {
        try {
          ws.send("ping");
        } catch {}
      }, 15000);
    };

    ws.onmessage = (ev) => {
      let msg: { type: string; d: Record<string, number[]> };
      try {
        msg = JSON.parse(ev.data);
      } catch {
        return;
      }
      if (msg.type === "snapshot") {
        const next: QuoteMap = {};
        for (const [sym, [price, chg, vol]] of Object.entries(msg.d)) {
          next[sym] = { price, chg, vol };
        }
        this.quotes = next;
      } else if (msg.type === "q") {
        const next = { ...this.quotes };
        for (const [sym, [price, chg]] of Object.entries(msg.d)) {
          next[sym] = { ...next[sym], price, chg };
        }
        this.quotes = next;
      } else {
        return;
      }
      this.emit();
    };

    ws.onclose = () => {
      this.ws = null;
      if (this.heartbeatTimer) {
        clearInterval(this.heartbeatTimer);
        this.heartbeatTimer = null;
      }
      if (this.listeners.size > 0) {
        this.reconnectTimer = setTimeout(() => this.connect(), 3000);
      }
    };
    ws.onerror = () => {
      try {
        ws.close();
      } catch {}
    };
  }

  private emit() {
    for (const l of this.listeners) l(this.quotes);
  }

  subscribe(listener: Listener): () => void {
    this.listeners.add(listener);
    listener(this.quotes);
    if (this.reconnectTimer) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
    this.connect();
    return () => {
      this.listeners.delete(listener);
      if (this.listeners.size === 0 && this.ws) {
        this.ws.close();
        this.ws = null;
      }
    };
  }

  getSnapshot(): QuoteMap {
    return this.quotes;
  }
}

export const quotesStream = new QuotesStream();
