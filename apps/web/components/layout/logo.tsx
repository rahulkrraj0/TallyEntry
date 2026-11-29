import { cn } from "@/lib/utils/cn";

/** TallyEntry mark: a ledger page with a ruled line and a posted-entry tick. */
export function LogoMark({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" role="img" aria-label="TallyEntry" className={cn("size-8", className)}>
      <rect width="32" height="32" rx="8" className="fill-primary" />
      <path d="M9 10h14M9 16h8M9 22h6" stroke="white" strokeWidth="2.2" strokeLinecap="round" opacity="0.9" />
      <path d="M18.5 21.5l2.8 2.8 5-5.6" stroke="white" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" fill="none" />
    </svg>
  );
}

export function Logo({ collapsed = false, className }: { collapsed?: boolean; className?: string }) {
  return (
    <div className={cn("flex items-center gap-2.5", className)}>
      <LogoMark />
      {collapsed ? null : <span className="text-[15px] font-semibold tracking-tight">TallyEntry</span>}
    </div>
  );
}
