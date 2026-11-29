export type JobStatusName = "QUEUED" | "SENT" | "ACCEPTED" | "SUCCEEDED" | "FAILED" | "UNCERTAIN";

export interface JobStats {
  pending: number;
  succeeded: number;
  failed: number;
  uncertain: number;
  total: number;
}

/** Pending = not finished yet. Computed from the jobs the API returned, nothing else. */
export function countJobs(jobs: ReadonlyArray<{ status: JobStatusName }>): JobStats {
  const stats: JobStats = { pending: 0, succeeded: 0, failed: 0, uncertain: 0, total: jobs.length };
  for (const job of jobs) {
    if (job.status === "QUEUED" || job.status === "SENT" || job.status === "ACCEPTED") stats.pending += 1;
    else if (job.status === "SUCCEEDED") stats.succeeded += 1;
    else if (job.status === "FAILED") stats.failed += 1;
    else stats.uncertain += 1;
  }
  return stats;
}
