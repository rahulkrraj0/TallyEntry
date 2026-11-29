"use client";

import { Download } from "lucide-react";

import { buttonVariants } from "@/components/ui/button";
import { cn } from "@/lib/utils/cn";

const VOUCHER_TEMPLATES = [
  { section: "journal", label: "Journal", filename: "journal.xlsx" },
  { section: "sales", label: "Sales - Itemized", filename: "sales-itemized.xlsx" },
  { section: "sales", label: "Sales - Non-itemized", filename: "sales-non-itemized.xlsx" },
  { section: "purchase", label: "Purchase - Itemized", filename: "purchase-itemized.xlsx" },
  { section: "purchase", label: "Purchase - Non-itemized", filename: "purchase-non-itemized.xlsx" },
  { section: "credit-note", label: "Credit Note - Itemized", filename: "credit-note-itemized.xlsx" },
  { section: "credit-note", label: "Credit Note - Non-itemized", filename: "credit-note-non-itemized.xlsx" },
  { section: "debit-note", label: "Debit Note - Itemized", filename: "debit-note-itemized.xlsx" },
  { section: "debit-note", label: "Debit Note - Non-itemized", filename: "debit-note-non-itemized.xlsx" },
] as const;

const BANK_TEMPLATES = [
  { label: "Withdrawals and Deposits columns", filename: "bank-statement-withdrawals-deposits.xlsx" },
  { label: "Amount and Debit/Credit columns", filename: "bank-statement-amount-dr-cr.xlsx" },
] as const;

type VoucherTemplateSection = (typeof VOUCHER_TEMPLATES)[number]["section"];

export function TemplateDownloadMenu({
  section,
  voucherType,
}: {
  section: "vouchers" | "bank-statements";
  voucherType?: VoucherTemplateSection;
}) {
  const templates = section === "vouchers"
    ? VOUCHER_TEMPLATES.filter((template) => !voucherType || template.section === voucherType)
    : BANK_TEMPLATES;
  const folder = section === "vouchers" ? "vouchers" : "bank-statements";

  return (
    <details className="relative">
      <summary
        className={cn(
          buttonVariants({ variant: "outline" }),
          "list-none cursor-pointer [&::-webkit-details-marker]:hidden",
        )}
      >
        <Download aria-hidden="true" /> Template
      </summary>
      <div className="absolute left-0 top-full z-50 mt-1 max-h-96 min-w-56 overflow-y-auto rounded-lg border bg-popover p-1 text-popover-foreground shadow-pop">
        <p className="px-2 py-1.5 text-xs font-medium text-muted-foreground">
          {section === "bank-statements" ? "Bank statement templates" : voucherType ? `${templates[0]?.label.split(" - ")[0]} templates` : "Voucher templates"}
        </p>
        <div className="grid">
          {templates.map((template) => (
            <a
              key={template.filename}
              className="rounded-md px-2 py-1.5 text-sm outline-none hover:bg-muted focus-visible:bg-muted"
              href={`/templates/${folder}/${template.filename}`}
              download={template.filename}
            >
              {template.label}
            </a>
          ))}
        </div>
      </div>
    </details>
  );
}
