import { apiGet } from "./api-client";
import type { EconResponse } from "./types";

export const econRepository = {
  get: () => apiGet<EconResponse>("/api/econ"),
};
