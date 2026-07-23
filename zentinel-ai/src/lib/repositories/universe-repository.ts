import { apiGet } from "./api-client";
import type { UniverseItem } from "./types";

export const universeRepository = {
  list: () => apiGet<UniverseItem[]>("/api/universe"),
};
