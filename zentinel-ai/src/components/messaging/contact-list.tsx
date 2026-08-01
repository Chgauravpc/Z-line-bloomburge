import { useState } from "react";
import { useContacts, useUserSearch } from "@/hooks/use-messages";

/**
 * D5: `GET /api/users` with no `q` now returns only people you've actually exchanged
 * messages with, not every registered username -- so starting a NEW conversation needs a
 * search box rather than picking off a full directory listing.
 */
export function ContactList({
  current,
  onSelect,
}: {
  current: string | null;
  onSelect: (peer: string) => void;
}) {
  const [query, setQuery] = useState("");
  const searching = query.trim().length > 0;
  const { data: contacts, isLoading: contactsLoading } = useContacts(!searching);
  const { data: results, isLoading: searchLoading } = useUserSearch(query, searching);

  const users = searching ? results : contacts;
  const isLoading = searching ? searchLoading : contactsLoading;
  const short = searching && query.trim().length < 2;

  return (
    <div className="hairline-r flex w-48 shrink-0 flex-col overflow-hidden">
      <div className="hairline-b p-2">
        <input
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Find someone to message…"
          className="w-full rounded border border-border bg-surface px-2 py-1 text-[11px] outline-none focus:border-primary"
        />
      </div>
      <div className="overflow-y-auto">
        <div className="px-3 py-2 text-[9px] font-medium tracking-wider text-muted-foreground uppercase">
          {searching ? "Search results" : "Recent conversations"}
        </div>
        {short && (
          <div className="px-3 py-2 text-[10.5px] text-muted-foreground">
            Keep typing -- at least 2 characters.
          </div>
        )}
        {!short && isLoading && (
          <div className="px-3 py-2 text-[10.5px] text-muted-foreground">Loading…</div>
        )}
        {!short && users && users.length === 0 && (
          <div className="px-3 py-2 text-[10.5px] text-muted-foreground">
            {searching
              ? "No matching users."
              : "No conversations yet -- search above to start one."}
          </div>
        )}
        {!short &&
          users?.map((u) => (
            <button
              key={u}
              onClick={() => onSelect(u)}
              className={`flex w-full items-center gap-2 px-3 py-1.5 text-left text-[12px] transition ${
                current === u ? "bg-primary/10 text-primary" : "text-foreground hover:bg-surface"
              }`}
            >
              <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-up" />
              {u}
            </button>
          ))}
      </div>
    </div>
  );
}
