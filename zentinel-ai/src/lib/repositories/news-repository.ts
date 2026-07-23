import { apiGet } from "./api-client";
import type { AlertItem, NewsItem } from "./types";

export const newsRepository = {
  list: () => apiGet<NewsItem[]>("/api/news"),
  alerts: () => apiGet<AlertItem[]>("/api/alerts"),
};
