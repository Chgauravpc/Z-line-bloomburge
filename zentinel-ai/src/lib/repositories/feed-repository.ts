import { apiGet } from "./api-client";
import type { FeedItem } from "./types";

export const feedRepository = {
  list: () => apiGet<FeedItem[]>("/api/feed"),
};
