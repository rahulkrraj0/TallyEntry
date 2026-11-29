/** Central query keys so invalidation never depends on string typos. */
export const queryKeys = {
  session: ["session"] as const,
  connectors: ["connectors"] as const,
  companies: ["companies"] as const,
  jobs: ["jobs"] as const,
  job: (id: string) => ["jobs", id] as const,
  ledgers: (companyId: string) => ["companies", companyId, "ledgers"] as const,
  ledgerGroups: (companyId: string) => ["companies", companyId, "ledger-groups"] as const,
  bankImports: (companyId: string) => ["companies", companyId, "bank-imports"] as const,
  bankImport: (companyId: string, importId: string) => ["companies", companyId, "bank-imports", importId] as const,
  dashboardReports: (companyId: string, from: string, to: string) =>
    ["companies", companyId, "dashboard-reports", from, to] as const,
  vouchers: (companyId: string) => ["companies", companyId, "vouchers"] as const,
  voucherDetail: (companyId: string, guid: string) => ["companies", companyId, "vouchers", guid] as const,
  bankStatementBanks: ["bank-statement-banks"] as const,
};
