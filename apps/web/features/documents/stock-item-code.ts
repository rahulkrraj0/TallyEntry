export function stockItemCodeFromInvoice(item: {
  product_code?: string | null;
  hsn_code?: string | null;
}): string {
  return item.product_code?.trim() || item.hsn_code?.trim() || "";
}
