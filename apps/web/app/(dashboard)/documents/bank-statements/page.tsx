import type { Metadata } from "next";

import { BankStatementsView } from "@/features/bank-imports/bank-statements-view";

export const metadata: Metadata = { title: "Bank statements" };

export default function BankStatementsPage() {
  return <BankStatementsView />;
}
