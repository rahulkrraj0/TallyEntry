import type { ImportVoucher, ImportVoucherEdit } from "./api";

export type TallyLedgerOption = { id: string; name: string };

export type PartyOption = { value: string; label: string };

export function counterpartyRoleLabel(voucherType: string): "Buyer" | "Seller" | "Party" {
  const normalized = voucherType.trim().toLowerCase();
  if (normalized.includes("sales") || normalized.includes("credit note")) return "Buyer";
  if (normalized.includes("purchase") || normalized.includes("debit note")) return "Seller";
  return "Party";
}

export function buildInvoicePartyOptions(
  voucher: Pick<ImportVoucher, "party" | "seller_name" | "buyer_name" | "voucher_type">,
  tallyLedgers: TallyLedgerOption[] | undefined,
  extraNames: string[] = [],
): PartyOption[] {
  const options: PartyOption[] = [];
  const seen = new Set<string>();
  const tallyNames = new Set((tallyLedgers ?? []).map((ledger) => ledger.name.trim().toLowerCase()));
  const buyerKey = voucher.buyer_name.trim().toLowerCase();
  const sellerKey = voucher.seller_name.trim().toLowerCase();

  const tagFor = (name: string): string => {
    const key = name.trim().toLowerCase();
    const tags: string[] = [];
    if (buyerKey && key === buyerKey) tags.push("detected buyer");
    if (sellerKey && key === sellerKey) tags.push("detected seller");
    if (tallyLedgers && !tallyNames.has(key)) tags.push("not in Tally");
    return tags.length ? `${name} (${tags.join(" · ")})` : name;
  };

  const addOption = (rawName: string) => {
    const name = rawName.trim();
    if (!name) return;
    const key = name.toLowerCase();
    if (seen.has(key)) return;
    seen.add(key);
    options.push({ value: name, label: tagFor(name) });
  };

  const role = counterpartyRoleLabel(voucher.voucher_type);
  const primaryDetected = role === "Seller" ? voucher.seller_name : voucher.buyer_name;
  const secondaryDetected = role === "Seller" ? voucher.buyer_name : voucher.seller_name;

  addOption(primaryDetected);
  addOption(secondaryDetected);
  addOption(voucher.party);
  for (const extra of extraNames) addOption(extra);
  for (const ledger of tallyLedgers ?? []) {
    addOption(ledger.name);
  }
  return options;
}

export function applyPartySelection(
  current: ImportVoucherEdit,
  voucher: Pick<ImportVoucher, "seller_name" | "seller_gstin" | "buyer_name" | "buyer_gstin" | "total">,
  selectedParty: string,
): ImportVoucherEdit {
  const normalized = selectedParty.trim().toLowerCase();
  let nextGstin = current.gstin;
  if (normalized && normalized === voucher.buyer_name.trim().toLowerCase() && voucher.buyer_gstin) {
    nextGstin = voucher.buyer_gstin;
  } else if (normalized && normalized === voucher.seller_name.trim().toLowerCase() && voucher.seller_gstin) {
    nextGstin = voucher.seller_gstin;
  }

  const hasPartyLine = current.lines.some((line) => line.is_party);
  const isPurchase = current.voucher_type.trim().toLowerCase().includes("purchase");
  const fallbackAmount = current.invoice_total ?? voucher.total;
  const nextLines = hasPartyLine
    ? current.lines.map((line) => (line.is_party ? { ...line, ledger: selectedParty } : line))
    : selectedParty.trim() && Number(fallbackAmount) > 0
      ? [
          ...current.lines,
          {
            ledger: selectedParty.trim(),
            amount: fallbackAmount,
            side: (isPurchase ? "Cr" : "Dr") as "Dr" | "Cr",
            is_party: true,
          },
        ]
      : current.lines;

  return {
    ...current,
    party: selectedParty,
    gstin: nextGstin,
    lines: nextLines,
  };
}

export function applySellerBuyerSelection(
  current: ImportVoucherEdit,
  voucher: Pick<ImportVoucher, "seller_name" | "seller_gstin" | "buyer_name" | "buyer_gstin" | "total">,
  role: "seller" | "buyer",
  selectedName: string,
): ImportVoucherEdit {
  const nextBase: ImportVoucherEdit = {
    ...current,
    seller_name: role === "seller" ? selectedName : current.seller_name,
    buyer_name: role === "buyer" ? selectedName : current.buyer_name,
  };
  const activeCounterparty = counterpartyRoleLabel(current.voucher_type);
  if (
    (role === "seller" && activeCounterparty === "Seller") ||
    (role === "buyer" && activeCounterparty === "Buyer")
  ) {
    return applyPartySelection(nextBase, voucher, selectedName);
  }
  return nextBase;
}
