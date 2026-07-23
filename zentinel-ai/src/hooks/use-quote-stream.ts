import { useSyncExternalStore } from "react";
import { quotesStream, type QuoteMap } from "@/lib/repositories/quotes-stream";

export function useQuoteStream(): QuoteMap {
  return useSyncExternalStore(
    (onChange) => quotesStream.subscribe(onChange),
    () => quotesStream.getSnapshot(),
    () => ({}),
  );
}
