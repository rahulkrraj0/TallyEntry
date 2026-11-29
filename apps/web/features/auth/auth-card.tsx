import type { ReactNode } from "react";

import { Logo } from "@/components/layout/logo";
import { Card, CardContent } from "@/components/ui/card";

export function AuthCard({ title, description, children, footer }: { title: string; description?: string; children: ReactNode; footer?: ReactNode }) {
  return (
    <div className="w-full max-w-md space-y-6">
      <Logo className="justify-center" />
      <Card>
        <CardContent className="space-y-5 p-7">
          <div className="space-y-1">
            <h1 className="text-lg font-semibold tracking-tight">{title}</h1>
            {description ? <p className="text-sm text-muted-foreground">{description}</p> : null}
          </div>
          {children}
        </CardContent>
      </Card>
      {footer ? <div className="text-center text-sm text-muted-foreground">{footer}</div> : null}
      <p className="text-center text-[11px] text-muted-foreground">
        TallyEntry is an independent product, not affiliated with or endorsed by Tally Solutions.
      </p>
    </div>
  );
}
