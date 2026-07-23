import { useContacts } from "@/hooks/use-messages";

export function ContactList({
  current,
  onSelect,
}: {
  current: string | null;
  onSelect: (peer: string) => void;
}) {
  const { data: users, isLoading } = useContacts(true);

  return (
    <div className="hairline-r w-48 shrink-0 overflow-y-auto">
      <div className="px-3 py-2 text-[9px] font-medium tracking-wider text-muted-foreground uppercase">
        Registered users
      </div>
      {isLoading && <div className="px-3 py-2 text-[10.5px] text-muted-foreground">Loading…</div>}
      {users && users.length === 0 && (
        <div className="px-3 py-2 text-[10.5px] text-muted-foreground">
          No other users registered yet.
        </div>
      )}
      {users?.map((u) => (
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
  );
}
