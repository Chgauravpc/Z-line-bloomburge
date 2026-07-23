import { apiPost } from "./api-client";
import type { CopilotResponse } from "./types";

export const copilotRepository = {
  ask: (question: string) => apiPost<CopilotResponse>("/api/copilot", { question }),
};
