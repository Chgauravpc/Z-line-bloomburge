import { createFileRoute } from "@tanstack/react-router";
import { AppShell } from "@/components/app-shell";
import { UniverseTable } from "@/components/universe-table";
import { FirstRun } from "@/components/first-run";

export const Route = createFileRoute("/")({
  head: () => ({
    meta: [
      { title: "Universe · Z Terminal" },
      {
        name: "description",
        content: "Live markets universe with AI insights, watchlist, and news.",
      },
      { property: "og:title", content: "Universe · Z Terminal" },
      {
        property: "og:description",
        content: "AI-native markets dashboard by Z-Line Capital Group.",
      },
    ],
  }),
  component: MarketsDashboard,
});

function MarketsDashboard() {
  return (
    <AppShell aiContext="Universe · Markets">
      <FirstRun />
      <PageHeader
        eyebrow="Markets"
        title="Universe"
        subtitle="Full coverage universe · live quotes · click a row to open ticker detail"
      />
      <div className="mt-5">
        <UniverseTable />
      </div>
    </AppShell>
  );
}

function PageHeader({
  eyebrow,
  title,
  subtitle,
}: {
  eyebrow: string;
  title: string;
  subtitle: string;
}) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-3">
      <div>
        <div className="text-[10px] font-semibold tracking-[0.2em] text-primary uppercase">
          {eyebrow}
        </div>
        <h1 className="mt-1 text-2xl font-semibold tracking-tight text-foreground">{title}</h1>
        <p className="mono mt-1 text-[11.5px] text-muted-foreground">{subtitle}</p>
      </div>
    </div>
  );
}
