import { CircleSlash, Hammer } from "lucide-react";
import Link from "next/link";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";

/** Page body for something the backend cannot do yet. Explains what is missing instead of faking it. */
export function UnavailableFeature({ title, missing }: { title: string; missing: string }) {
  return (
    <Card>
      <CardContent className="flex flex-col items-start gap-4 p-8">
        <div className="flex size-10 items-center justify-center rounded-lg bg-muted text-muted-foreground">
          <CircleSlash className="size-5" aria-hidden />
        </div>
        <div className="space-y-1.5">
          <div className="flex items-center gap-2">
            <h2 className="text-base font-semibold">{title} is not available yet</h2>
            <Badge variant="neutral">Backend contract missing</Badge>
          </div>
          <p className="max-w-xl text-sm text-muted-foreground">
            TallyEntry only shows real data from your Tally company. This module needs: {missing}
          </p>
          <p className="max-w-xl text-xs text-muted-foreground">
            No figures or actions are simulated here. See docs/BACKEND_CONTRACT.md for the full list of missing endpoints.
          </p>
        </div>
        <Button asChild variant="outline" size="sm">
          <Link href="/dashboard">Back to dashboard</Link>
        </Button>
      </CardContent>
    </Card>
  );
}

/** Page body for something the backend supports but whose screen is built in a later phase. */
export function PlannedFeature({ title, phase }: { title: string; phase: number }) {
  return (
    <Card>
      <CardContent className="flex flex-col items-start gap-4 p-8">
        <div className="flex size-10 items-center justify-center rounded-lg bg-accent text-accent-foreground">
          <Hammer className="size-5" aria-hidden />
        </div>
        <div className="space-y-1.5">
          <div className="flex items-center gap-2">
            <h2 className="text-base font-semibold">{title} is being built</h2>
            <Badge variant="primary">Phase {phase}</Badge>
          </div>
          <p className="max-w-xl text-sm text-muted-foreground">
            The API already supports this module. The screen is scheduled for phase {phase} of the TallyEntry build.
          </p>
        </div>
      </CardContent>
    </Card>
  );
}
