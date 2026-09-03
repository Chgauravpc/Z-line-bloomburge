import { apiGetWithHeader } from "./api-client";
import type { UniverseItem } from "./types";

export const universeRepository = {
  // I10: `/api/universe` sets `X-As-Of` server-side (server/routers/universe.py) from the
  // quotes-cache timestamp. `apiGetWithHeader` is what actually reads it; the empty string
  // the backend sends before the first sweep completes normalizes to `null` in api-client.ts.
  list: () =>
    apiGetWithHeader<UniverseItem[]>("/api/universe", "X-As-Of").then(({ data, header }) => ({
      items: data,
      asOf: header,
    })),
};
