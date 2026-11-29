export const SUBSCRIPTION_UPI_ID = "rahulkrraj0@axl";

export const SUBSCRIPTION_UPI_URI = `upi://pay?${new URLSearchParams({
  pa: SUBSCRIPTION_UPI_ID,
  cu: "INR",
  am: "1100.00",
}).toString()}`;
