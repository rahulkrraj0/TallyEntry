import { LogoMark } from "@/components/layout/logo";

export default function Loading() {
  return (
    <div className="flex min-h-dvh items-center justify-center" role="status" aria-label="Loading TallyEntry">
      <LogoMark className="size-10 animate-pulse" />
    </div>
  );
}
