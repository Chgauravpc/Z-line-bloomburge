import { apiGet, apiPost } from "./api-client";
import type { MessageOut } from "./types";

export type SendMessageRequest = {
  recipientUsername: string;
  msgType: number;
  ciphertext: string;
};

export const messagesRepository = {
  /**
   * D5: `GET /api/users` used to hand back every registered username to any signed-in
   * caller -- a full enumeration surface. With no `q` it now returns only people this
   * caller has actually exchanged messages with; pass `q` (2+ characters) to search the
   * directory by username prefix instead.
   */
  listUsers: (q?: string) => apiGet<string[]>("/api/users", q ? { q } : undefined),
  send: (body: SendMessageRequest) => apiPost<MessageOut>("/api/messages/send", body),
  history: (username: string) =>
    apiGet<MessageOut[]>(`/api/messages/history/${encodeURIComponent(username)}`),
};
