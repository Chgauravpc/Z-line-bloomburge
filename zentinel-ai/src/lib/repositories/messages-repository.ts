import { apiGet, apiPost } from "./api-client";
import type { MessageOut } from "./types";

export type SendMessageRequest = {
  recipientUsername: string;
  msgType: number;
  ciphertext: string;
};

export const messagesRepository = {
  listUsers: () => apiGet<string[]>("/api/users"),
  send: (body: SendMessageRequest) => apiPost<MessageOut>("/api/messages/send", body),
  history: (username: string) =>
    apiGet<MessageOut[]>(`/api/messages/history/${encodeURIComponent(username)}`),
};
