"use client";

import { AlertTriangle } from "lucide-react";

import { Button } from "@/components/ui/button";
import { describeError } from "@/lib/api/errors";

export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  return (
    <div role="alert" className="flex flex-col items-start gap-3 rounded-lg border border-destructive/25 bg-destructive/5 p-4">
      <div className="flex items-start gap-2.5 text-sm">
        <AlertTriangle className="mt-0.5 size-4 shrink-0 text-destructive" aria-hidden />
        {/* React escapes this string; API text is never rendered as HTML. */}
        <p>{describeError(error)}</p>
      </div>
      {onRetry ? (
        <Button variant="outline" size="sm" onClick={onRetry}>
          Try again
        </Button>
      ) : null}
    </div>
  );
}
