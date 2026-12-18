"use client";

import { useState } from "react";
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

const GST_PURCHASE_TEMPLATES = [
  { label: "Care Software 2A", filename: "care_software_2a.xlsx" },
  { label: "ClearTax 2A", filename: "Clear Tax 2a.xlsx" },
  { label: "Computax 2A (1)", filename: "2aComputax.xlsx" },
  { label: "Computax 2A (2)", filename: "2aComputax1.xlsx" },
  { label: "Computax 2A (3)", filename: "2aComputax2.xlsx" },
  { label: "Computax 2A (4)", filename: "2aComputax3.xlsx" },
  { label: "Computax 2A (5)", filename: "2aComputax4.xlsx" },
  { label: "Computax 2B", filename: "2bComputax.xlsx" },
  { label: "Easysol 2A", filename: "easysol_2a.xlsx" },
  { label: "Express GST 2A", filename: "express-gst-2a-1.xlsx" },
  { label: "GST Cafe 2A (v2)", filename: "gst_cafe_2a_2nd.xlsx" },
  { label: "GST Cafe 2A (v3)", filename: "gst_cafe_2a_3.xlsx" },
  { label: "GST Cafe 2A (v4)", filename: "gst_cafe_2a_4.xlsx" },
  { label: "GST Portal 2A (Legacy)", filename: "GST Portal 2A-1.xlsx" },
  { label: "GST Portal 2A", filename: "GST Portal 2A.xlsx" },
  { label: "GST Tax Cafe 2A", filename: "gst_tax_cafe.xlsx" },
  { label: "Marg 2A", filename: "marg_2a_1.xlsx" },
  { label: "Munim GST 2A", filename: "Munim Gst2a.xlsx" },
  { label: "Octa Cloud 2A", filename: "octa_cloud_2a.xlsx" },
  { label: "Opto Tax 2A", filename: "Opto Tax 2a.xlsx" },
  { label: "SciGST 2A", filename: "sciGST_2a.xlsx" },
  { label: "SciGST 2A (Yearly)", filename: "sciGST_2a_2.xlsx" },
  { label: "SciGST 4A", filename: "sciGST_4a.xlsx" },
  { label: "SmartGST 2A (v1)", filename: "smartGST_2a.xlsx" },
  { label: "SmartGST 2A (v2)", filename: "smartGST_2a_2.xlsx" },
  { label: "SmartGST 2A (v3)", filename: "smart_gst_2a_3.xlsx" },
  { label: "Speqta 2A (v1)", filename: "Speqta_2a.xlsx" },
  { label: "Speqta 2A (v2)", filename: "Speqta_2a_2.xlsx" },
  { label: "Sync Info 2A", filename: "Sync Info-2A.xlsx" },
  { label: "Taxpower 2A (v1)", filename: "taxpower_2a.xlsx" },
  { label: "Taxpower 2A (v2)", filename: "taxpower_2a_2.xlsx" },
  { label: "Taxpower 2B", filename: "taxpower_2b_1.xlsx" },
  { label: "Valuesoft GSTR-2A", filename: "Valuesoft-GSTR2A.xlsx" },
] as const;

const GST_SALES_TEMPLATES = [
  { label: "Busy R1", filename: "busy-r1.xlsx" },
  { label: "Computax R1 (v1)", filename: "computax_R1.xlsx" },
  { label: "Computax R1 (v2)", filename: "computax_R1_2.xlsx" },
  { label: "Desire ERP R1", filename: "desire_erp_r1_1.xlsx" },
  { label: "E-Invoice GST Portal (v1)", filename: "E invoice GST Portal.xlsx" },
  { label: "E-Invoice GST Portal (v2)", filename: "E invoice GST Portal_1.xlsx" },
  { label: "Express GST R1", filename: "express_gst_r1.xlsx" },
  { label: "GST Cafe R1 (v1)", filename: "GST CAFE R1.xlsx" },
  { label: "GST Cafe R1 (v2)", filename: "GST_Cafe_R1_2.xlsx" },
  { label: "GST2K R1", filename: "gst2k_r1_1.xlsx" },
  { label: "Marg R1", filename: "marg_1.xlsx" },
  { label: "Munim GSTR-1", filename: "Munim GSTR1.xlsx" },
  { label: "Octa Cloud R1 (v1)", filename: "octa_cloud_r1.xlsx" },
  { label: "Octa Cloud R1 (v2)", filename: "octa_cloud_r1_2.xlsx" },
  { label: "Opto Tax R1", filename: "opto tax r1.xlsx" },
  { label: "Retail Ultimate R1", filename: "retail_ultimate_r1.xlsx" },
  { label: "SAP R1 (CSV)", filename: "SAP_R1.csv" },
  { label: "Saral R1", filename: "saral_r1.xlsx" },
  { label: "Speqta GSTR-1 (v1)", filename: "Speqta GSTR-1 format.xlsx" },
  { label: "Speqta GSTR-1 (v2)", filename: "Speqta GSTR-1 format 2.xlsx" },
  { label: "Sync Info R1", filename: "sync_info_r1.xlsx" },
  { label: "Tally R1", filename: "tally_r1_1.xlsx" },
  { label: "Taxpower R1 (v1)", filename: "taxpower r1.xlsx" },
  { label: "Taxpower R1 (v2)", filename: "taxpower r1 2.xlsx" },
  { label: "Tech Cherry R1", filename: "tech-cherry-r1-1.xlsx" },
  { label: "Valuesoft GSTR-1", filename: "Valuesoft-GSTR1.xlsx" },
  { label: "Vyapar R1 (v1)", filename: "vyapar r1.xlsx" },
  { label: "Vyapar R1 (v2)", filename: "vyapar r1 2.xlsx" },
  { label: "Vyapar R1 (v3)", filename: "vyapar_r1_3.xlsx" },
  { label: "Winman R1", filename: "winman r1.xlsx" },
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
  const [filter, setFilter] = useState("");
  const query = filter.trim().toLowerCase();

  const templates = section === "vouchers"
    ? VOUCHER_TEMPLATES.filter((template) => !voucherType || template.section === voucherType)
    : BANK_TEMPLATES;
  const folder = section === "vouchers" ? "vouchers" : "bank-statements";

  const showGstPurchases = section === "vouchers" && (!voucherType || voucherType === "purchase");
  const showGstSales = section === "vouchers" && (!voucherType || voucherType === "sales");
  const filteredPurchases = showGstPurchases
    ? GST_PURCHASE_TEMPLATES.filter((t) => !query || t.label.toLowerCase().includes(query) || t.filename.toLowerCase().includes(query))
    : [];
  const filteredSales = showGstSales
    ? GST_SALES_TEMPLATES.filter((t) => !query || t.label.toLowerCase().includes(query) || t.filename.toLowerCase().includes(query))
    : [];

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
      <div className="absolute left-0 top-full z-50 mt-1 max-h-[28rem] min-w-72 overflow-y-auto rounded-lg border bg-popover p-1.5 text-popover-foreground shadow-pop">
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

        {(showGstPurchases || showGstSales) && (
          <div className="mt-1.5 border-t pt-1.5">
            <input
              type="search"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              placeholder="Search GST software format…"
              aria-label="Search GST template"
              className="mb-1.5 w-full rounded-md border bg-background px-2 py-1 text-xs outline-none focus-visible:ring-1 focus-visible:ring-ring"
            />
            {showGstPurchases && (
              <details open={Boolean(query)}>
                <summary className="cursor-pointer rounded-md px-2 py-1 text-xs font-medium text-muted-foreground hover:bg-muted">
                  GST Purchase templates ({filteredPurchases.length})
                </summary>
                <div className="mt-0.5 grid">
                  {filteredPurchases.map((template) => (
                    <a
                      key={template.filename}
                      className="rounded-md px-2 py-1 text-xs outline-none hover:bg-muted focus-visible:bg-muted"
                      href={`/templates/gst-purchases/${template.filename}`}
                      download={template.filename}
                    >
                      {template.label}
                    </a>
                  ))}
                </div>
              </details>
            )}
            {showGstSales && (
              <details open={Boolean(query)}>
                <summary className="cursor-pointer rounded-md px-2 py-1 text-xs font-medium text-muted-foreground hover:bg-muted">
                  GST Sales templates ({filteredSales.length})
                </summary>
                <div className="mt-0.5 grid">
                  {filteredSales.map((template) => (
                    <a
                      key={template.filename}
                      className="rounded-md px-2 py-1 text-xs outline-none hover:bg-muted focus-visible:bg-muted"
                      href={`/templates/gst-sell/${template.filename}`}
                      download={template.filename}
                    >
                      {template.label}
                    </a>
                  ))}
                </div>
              </details>
            )}
          </div>
        )}
      </div>
    </details>
  );
}
