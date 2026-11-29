import { Badge } from "@/components/ui/badge";
import { Card, CardContent } from "@/components/ui/card";

const FIGURES = ["Total Sales", "Total Purchases", "Receivables", "Payables", "Cash Balance", "Bank Balance"] as const;

/**
 * The dashboard's summary figures are not yet aggregated from the available report endpoints.
 * Charts use the live reports directly; no accounting values are estimated here.
 */
export function FigureCards() {
  return (
    <section aria-labelledby="figures-heading" className="space-y-3">
      <h2 id="figures-heading" className="sr-only">
        Accounting figures
      </h2>
      <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
        {FIGURES.map((label) => (
          <Card key={label}>
            <CardContent className="space-y-2 p-5">
              <div className="flex items-center justify-between">
                <p className="text-xs font-medium text-muted-foreground">{label}</p>
                <Badge variant="neutral">Unavailable</Badge>
              </div>
              <p className="num text-2xl font-semibold text-muted-foreground/60" aria-label="No data">
                —
              </p>
            </CardContent>
          </Card>
        ))}
      </div>
      <p className="text-xs text-muted-foreground">
        Open the Reports section for detailed figures. Dashboard summaries are not estimated.
      </p>
    </section>
  );
}
