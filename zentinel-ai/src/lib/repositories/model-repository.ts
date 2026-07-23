import { ApiError, apiPost } from "./api-client";
import type { ModelChatResponse, ModelChatTurn, ModelUploadResponse } from "./types";

export type ModelChatRequest = {
  question: string;
  history: ModelChatTurn[];
  ticker?: string;
  uploadToken?: string;
};

export const modelRepository = {
  chat: (body: ModelChatRequest) => apiPost<ModelChatResponse>("/api/model/chat", body),

  /**
   * Multipart, so it cannot go through apiPost -- setting Content-Type by hand would strip
   * the boundary the server needs to split the parts.
   */
  upload: async (file: File): Promise<ModelUploadResponse> => {
    const form = new FormData();
    form.append("file", file);
    const res = await fetch("/api/model/upload", {
      method: "POST",
      credentials: "include",
      body: form,
    });
    if (!res.ok) throw new ApiError(res.status, await res.text());
    return (await res.json()) as ModelUploadResponse;
  },
};
