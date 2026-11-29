import { describeError } from "@/lib/api/errors";

export function FormError({ error, showApiMessage = false }: { error: unknown; showApiMessage?: boolean }) {
  if (!error) return null;
  return (
    <p role="alert" className="rounded-md border border-destructive/25 bg-destructive/5 px-3 py-2 text-sm text-destructive">
      {showApiMessage && error instanceof Error ? error.message : describeError(error)}
    </p>
  );
}
