/**
 * Format a decimal STRING with Indian digit grouping (12,34,567.50) without converting to a float,
 * so no accounting amount is ever rounded for display. Non-numeric input is returned unchanged.
 */
export function formatAmount(value: string | null | undefined): string {
  if (value == null || value === "") return "—";
  const match = /^([-+]?)(\d+)(?:\.(\d+))?$/.exec(value.trim());
  if (!match) return value;
  const [, sign = "", intPart = "0", frac = ""] = match;
  const last3 = intPart.slice(-3);
  const rest = intPart.slice(0, -3);
  const grouped = rest ? `${rest.replace(/\B(?=(\d{2})+(?!\d))/g, ",")},${last3}` : last3;
  const fraction = (frac + "00").slice(0, Math.max(2, frac.length));
  return `${sign === "+" ? "" : sign}${grouped}.${fraction}`;
}
