"use client";

import { useState } from "react";

import { ConfirmDialog } from "@/components/dialogs/confirm-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import type { MutationResult } from "@/lib/api/schemas";
import { formatAmount } from "@/lib/utils/amount";

import { useCancelVoucher, useVoucherDetail } from "./api";
import { VoucherFormDialog } from "./voucher-form-dialog";

export function VoucherDetailDialog({
  companyId,
  guid,
  open,
  ledgers = [],
  onClose,
  onResult,
}: {
  companyId: string;
  guid: string | null;
  open: boolean;
  ledgers?: string[];
  onClose: () => void;
  onResult: (result: MutationResult, what: string) => void;
}) {
  const detail = useVoucherDetail(open ? companyId : null, guid);
  const cancel = useCancelVoucher(companyId);
  const [confirmCancel, setConfirmCancel] = useState(false);
  const [editOpen, setEditOpen] = useState(false);

  const v = detail.data;

  function handleCancel() {
    if (!v) return;
    cancel.mutate(
      { guid: v.guid, voucher_type: v.voucher_type },
      {
        onSuccess: (result) => {
          onResult(result, `Cancel ${v.voucher_type} #${v.number}`);
          setConfirmCancel(false);
          onClose();
        },
      },
    );
  }

  return (
    <>
      <Dialog
        open={open}
        onClose={onClose}
        className="max-w-3xl"
        title={v ? `${v.voucher_type} #${v.number || "(no number)"}` : "Voucher details"}
      >
        {detail.isPending ? (
          <div className="space-y-3">
            <Skeleton className="h-5 w-48" />
            <Skeleton className="h-24 w-full" />
          </div>
        ) : detail.isError ? (
          <p className="text-sm text-destructive">{detail.error.message}</p>
        ) : v ? (
          <div className="space-y-4">
            {/* Header info */}
            <div className="grid gap-2 text-sm sm:grid-cols-2">
              <div>
                <span className="text-muted-foreground">Type: </span>
                <span className="font-medium">{v.voucher_type}</span>
              </div>
              <div>
                <span className="text-muted-foreground">Date: </span>
                <span className="font-medium">{v.date ?? "—"}</span>
              </div>
              <div>
                <span className="text-muted-foreground">Amount: </span>
                <span className="num font-medium">{formatAmount(v.amount)}</span>
              </div>
              <div>
                <span className="text-muted-foreground">{v.voucher_type.toLowerCase().startsWith("purchase") ? "Seller reference: " : "Reference: "}</span>
                <span className="font-mono text-xs">{v.reference || "—"}</span>
              </div>
              {v.party ? (
                <div>
                  <span className="text-muted-foreground">Party: </span>
                  <span className="font-medium">{v.party}</span>
                </div>
              ) : null}
              <div className="flex items-center gap-2">
                {v.is_cancelled ? <Badge variant="destructive">Cancelled</Badge> : null}
                {v.is_optional ? <Badge variant="neutral">Optional</Badge> : null}
              </div>
            </div>

            {v.narration ? (
              <div className="text-sm">
                <span className="text-muted-foreground">Narration: </span>
                <span>{v.narration}</span>
              </div>
            ) : null}

            {/* Accounting entries */}
            {v.entries.length > 0 ? (
              <div>
                <p className="mb-1 text-xs font-medium text-muted-foreground">Accounting entries</p>
                <div className="overflow-x-auto rounded-md border">
                  <table className="w-full text-left text-sm">
                    <thead className="border-b bg-muted/50 text-xs text-muted-foreground">
                      <tr>
                        <th className="px-3 py-2 font-medium">Ledger</th>
                        <th className="px-3 py-2 text-right font-medium">Dr</th>
                        <th className="px-3 py-2 text-right font-medium">Cr</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y">
                      {v.entries.map((e, i) => (
                        <tr key={i}>
                          <td className="px-3 py-2">{e.ledger}</td>
                          <td className="num px-3 py-2 text-right">{e.side === "Dr" ? formatAmount(e.amount) : ""}</td>
                          <td className="num px-3 py-2 text-right">{e.side === "Cr" ? formatAmount(e.amount) : ""}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            ) : null}

            {/* Inventory lines */}
            {v.inventory.length > 0 ? (
              <div>
                <p className="mb-1 text-xs font-medium text-muted-foreground">Inventory lines</p>
                <div className="overflow-x-auto rounded-md border">
                  <table className="w-full text-left text-sm">
                    <thead className="border-b bg-muted/50 text-xs text-muted-foreground">
                      <tr>
                        <th className="px-3 py-2 font-medium">Stock Item</th>
                        <th className="px-3 py-2 font-medium">Godown</th>
                        {v.inventory.some((inv) => Boolean(inv.accounting_ledger)) ? (
                          <th className="px-3 py-2 font-medium">Accounting ledger</th>
                        ) : null}
                        <th className="num px-3 py-2 text-right font-medium">Qty</th>
                        <th className="px-3 py-2 font-medium">Unit</th>
                        <th className="num px-3 py-2 text-right font-medium">Rate</th>
                        <th className="num px-3 py-2 text-right font-medium">Amount</th>
                        <th className="px-3 py-2 font-medium">Dir</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y">
                      {v.inventory.map((inv, i) => (
                        <tr key={i}>
                          <td className="px-3 py-2">{inv.stock_item}</td>
                          <td className="px-3 py-2">{inv.godown || "—"}</td>
                          {v.inventory.some((row) => Boolean(row.accounting_ledger)) ? (
                            <td className="px-3 py-2">{inv.accounting_ledger || "—"}</td>
                          ) : null}
                          <td className="num px-3 py-2 text-right">{inv.quantity}</td>
                          <td className="px-3 py-2">{inv.unit || "—"}</td>
                          <td className="num px-3 py-2 text-right">{inv.rate}</td>
                          <td className="num px-3 py-2 text-right">{formatAmount(inv.amount)}</td>
                          <td className="px-3 py-2">{inv.direction === "in" ? "↓ In" : "↑ Out"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            ) : null}

            {/* Actions */}
            <div className="flex justify-end gap-2 border-t pt-3">
              {!v.is_cancelled ? (
                <>
                  <Button variant="outline" size="sm" onClick={() => setEditOpen(true)}>
                    Edit voucher
                  </Button>
                  <Button variant="destructive" size="sm" onClick={() => setConfirmCancel(true)}>
                    Cancel voucher
                  </Button>
                </>
              ) : null}
              <Button variant="outline" onClick={onClose}>
                Close
              </Button>
            </div>
          </div>
        ) : null}
      </Dialog>

      {v && !v.is_cancelled ? (
        <VoucherFormDialog
          companyId={companyId}
          family={null}
          voucher={v}
          open={editOpen}
          ledgers={ledgers}
          onClose={() => setEditOpen(false)}
          onResult={(result, what) => {
            onResult(result, what);
            setEditOpen(false);
            onClose();
          }}
        />
      ) : null}

      <ConfirmDialog
        open={confirmCancel}
        title={`Cancel ${v?.voucher_type ?? "voucher"} #${v?.number ?? ""}?`}
        description="The voucher will be marked as cancelled in Tally. This cannot be undone."
        confirmLabel="Cancel voucher"
        destructive
        pending={cancel.isPending}
        error={cancel.error}
        onClose={() => {
          setConfirmCancel(false);
          cancel.reset();
        }}
        onConfirm={handleCancel}
      />
    </>
  );
}
