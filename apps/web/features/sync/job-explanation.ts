export function explainJobError(error: string | null): { title: string; guidance: string } {
  const value = error ?? "";
  if (value.includes("VOUCHER_UPDATE_DISABLED_UNVERIFIED")) {
    return {
      title: "Voucher editing is temporarily disabled",
      guidance:
        "No update was sent to Tally. Voucher edits are blocked until the TallyPrime Alter request is verified, to prevent creating more duplicates.",
    };
  }
  if (value.includes("TALLY_UPDATE_CREATED_DUPLICATE")) {
    return {
      title: "Tally created a duplicate during this voucher edit",
      guidance:
        "Tally created a new voucher instead of altering the existing one. TallyEntry did not delete anything. Check the original and new vouchers in Tally, decide what to do with any duplicate there, and do not retry this operation.",
    };
  }
  if (value.includes("VOUCHER_UPDATE_BLOCKED_AFTER_DUPLICATE")) {
    return {
      title: "This voucher edit was blocked for safety",
      guidance:
        "A previous update for this voucher created a duplicate, so the Bridge blocked this update without sending it to Tally. Review the earlier operation and the vouchers in Tally before making another edit.",
    };
  }
  if (value.includes("VOUCHER_UPDATE_BLOCKED")) {
    return {
      title: "This voucher edit was blocked",
      guidance:
        "The Bridge refused to send an update because it could not prove the edit was safe. Review the voucher in Tally before trying again.",
    };
  }
  return {
    title: "Operation outcome needs review",
    guidance:
      "The connector could not prove whether this operation was applied. Check the result directly in Tally before marking it successful or failed. Resolving the status only updates TallyEntry's job history; it does not change anything in Tally.",
  };
}
