"use client";

import { Button } from "@/components/ui/button";
import { LogoMark } from "@/components/layout/logo";

export default function GlobalError({ reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return (
    <div className="flex min-h-dvh flex-col items-center justify-center gap-4 px-6 text-center">
      <LogoMark className="size-10" />
      <div className="space-y-1">
        <h1 className="text-lg font-semibold">Something went wrong in TallyEntry</h1>
        <p className="max-w-md text-sm text-muted-foreground">
          The page hit an unexpected error. Your data in Tally is not affected. Try again, or reload the page.
        </p>
      </div>
      <Button onClick={reset}>Try again</Button>
    </div>
  );
}
