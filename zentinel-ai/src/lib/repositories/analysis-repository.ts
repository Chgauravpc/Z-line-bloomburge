import { apiGet, apiPost } from "./api-client";
import type {
  AnalysisAskRequest,
  AnalysisAskResponse,
  AnalysisReport,
  AnalysisRequest,
} from "./types";

export const analysisRepository = {
  get: (req: AnalysisRequest) =>
    apiGet<AnalysisReport>(`/api/analysis/${encodeURIComponent(req.ticker)}`, {
      capital: req.capital,
      horizonMonths: req.horizonMonths,
    }),

  ask: (body: AnalysisAskRequest) =>
    apiPost<AnalysisAskResponse>(`/api/analysis/${encodeURIComponent(body.ticker)}/ask`, body),
};
