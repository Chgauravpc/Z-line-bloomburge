import { apiGet } from "./api-client";
import type { WorldResponse } from "./types";

export const worldRepository = {
  get: () => apiGet<WorldResponse>("/api/world"),
};
