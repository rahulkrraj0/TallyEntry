import { Badge } from "@/components/ui/badge";
import type { JobStatus } from "@/lib/api/schemas";

const VARIANT = {
  QUEUED: "neutral",
  SENT: "primary",
  ACCEPTED: "primary",
  SUCCEEDED: "success",
  FAILED: "destructive",
  UNCERTAIN: "warning",
} as const satisfies Record<JobStatus, "neutral" | "primary" | "success" | "destructive" | "warning">;

const LABEL: Record<JobStatus, string> = {
  QUEUED: "Queued",
  SENT: "Sent",
  ACCEPTED: "Accepted",
  SUCCEEDED: "Succeeded",
  FAILED: "Failed",
  UNCERTAIN: "Uncertain",
};

export function JobStatusBadge({ status }: { status: JobStatus }) {
  return <Badge variant={VARIANT[status]}>{LABEL[status]}</Badge>;
}
