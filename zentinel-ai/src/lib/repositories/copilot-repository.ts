import { apiPost } from "./api-client";
import type { CopilotResponse, CopilotTurn } from "./types";

export type CopilotAskRequest = {
  question: string;
  history: CopilotTurn[];
  context?: string;
};

export const copilotRepository = {
  ask: (body: CopilotAskRequest) => apiPost<CopilotResponse>("/api/copilot", body),
};
