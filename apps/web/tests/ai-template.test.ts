import assert from "node:assert/strict";
import { describe, it } from "node:test";

import {
  buildAiTemplatePrompt,
  parseAiTemplateResponse,
  type TemplateField,
} from "../features/import-templates/ai-template.ts";
import type { InspectedTemplate } from "../features/import-templates/api.ts";

const SPREADSHEET_FIELDS: TemplateField[] = [
  { key: "date", label: "Voucher date", required: true },
  { key: "number", label: "Invoice / voucher number" },
  { key: "ledger", label: "Ledger name", required: true },
  { key: "debit", label: "Debit amount", required: true },
  { key: "credit", label: "Credit amount", required: true },
  { key: "narration", label: "Narration" },
];

const PDF_FIELDS: TemplateField[] = [
  { key: "date", label: "Date label", required: true },
  { key: "number", label: "Invoice number label" },
  { key: "debit_ledger", label: "Debit ledger label", required: true },
  { key: "debit_amount", label: "Debit amount label", required: true },
  { key: "credit_ledger", label: "Credit ledger label", required: true },
  { key: "credit_amount", label: "Credit amount label", required: true },
];

const SPREADSHEET_SAMPLE: InspectedTemplate = {
  file_format: "spreadsheet",
  columns: ["Posting Day", "Entry Kind", "Bill Ref", "Account Name", "Money Out", "Money In", "Details"],
  sample_rows: [
    ["Posting Day", "Entry Kind", "Bill Ref", "Account Name", "Money Out", "Money In", "Details"],
    ["05-11-2026", "Journal", "JV-10", "Rent", "1250.00", "", "November rent"],
  ],
  text_lines: [],
};

const PDF_SAMPLE: InspectedTemplate = {
  file_format: "pdf",
  columns: [],
  sample_rows: [],
  text_lines: [
    "Voucher Type: Purchase",
    "Invoice Date: 12-11-2026",
    "Invoice No: INV-42",
    "Supplier: ABC Traders",
    "Purchase Account: 1000.00",
    "Payable Amount: 1000.00",
  ],
};

describe("AI template prompt and parser", () => {
  it("builds a clear spreadsheet prompt with columns and sample rows", () => {
    const prompt = buildAiTemplatePrompt({
      kind: "invoice",
      inspected: SPREADSHEET_SAMPLE,
      fields: SPREADSHEET_FIELDS,
    });
    assert.match(prompt, /Spreadsheet \(CSV \/ Excel\)/);
    assert.match(prompt, /Posting Day/);
    assert.match(prompt, /"debit": Debit amount \(required\)/);
    assert.match(prompt, /"mapping": \{/);
  });

  it("builds a PDF prompt supporting mid-line labels, literals, and GST fields", () => {
    const prompt = buildAiTemplatePrompt({
      kind: "invoice",
      inspected: PDF_SAMPLE,
      fields: PDF_FIELDS,
    });
    assert.match(prompt, /PDF \/ OCR text lines/);
    assert.match(prompt, /start OR middle of the line/);
    assert.match(prompt, /Invoice Date: 12-11-2026/);
  });

  it("parses fenced JSON with prose and normalizes spreadsheet column casing", () => {
    const response = [
      "Here is the template you can import into TallyEntry:",
      "```json",
      JSON.stringify({
        name: "Supplier CSV Layout",
        mapping: {
          date: "posting day",
          type: "Entry Kind",
          number: "Bill Ref",
          ledger: "Account Name",
          debit: "Money Out",
          credit: "Money In",
          narration: "Details",
          extra_key: "Ignored",
        },
      }),
      "```",
      "Let me know if you need adjustments!",
    ].join("\n");

    const parsed = parseAiTemplateResponse(response, {
      inspected: SPREADSHEET_SAMPLE,
      fields: SPREADSHEET_FIELDS,
    });
    assert.equal(parsed.suggestedName, "Supplier CSV Layout");
    assert.equal(parsed.mapping.date, "Posting Day");
    assert.equal(parsed.mapping.debit, "Money Out");
    assert.equal(parsed.mapping.type, undefined);
    assert.deepEqual(parsed.unknownKeys, ["type", "extra_key"]);
    assert.deepEqual(parsed.unmatchedColumns, []);
    assert.deepEqual(parsed.duplicateColumns, []);
    assert.deepEqual(parsed.missingRequired, []);
  });

  it("skips unmatched and duplicate spreadsheet columns while reporting missing required fields", () => {
    const response = JSON.stringify({
      date: "Posting Day",
      ledger: "Nonexistent Column",
      debit: "Posting Day",
      credit: "Money In",
    });

    const parsed = parseAiTemplateResponse(response, {
      inspected: SPREADSHEET_SAMPLE,
      fields: SPREADSHEET_FIELDS,
    });
    assert.deepEqual(parsed.mapping, {
      date: "Posting Day",
      credit: "Money In",
    });
    assert.deepEqual(parsed.unmatchedColumns, [{ field: "Ledger name", value: "Nonexistent Column" }]);
    assert.deepEqual(parsed.duplicateColumns, ["Posting Day"]);
    assert.deepEqual(parsed.missingRequired, ["Ledger name", "Debit amount"]);
  });

  it("validates PDF labels against detected lines", () => {
    const response = JSON.stringify({
      name: "ABC Traders PDF",
      mapping: {
        date: "Invoice Date:",
        number: "Invoice No",
        debit_ledger: "Purchase Account",
        debit_amount: "Purchase Account",
        credit_ledger: "=ABC Traders",
        credit_amount: "Not Present Label",
      },
    });

    const parsed = parseAiTemplateResponse(response, {
      inspected: PDF_SAMPLE,
      fields: PDF_FIELDS,
    });
    assert.equal(parsed.mapping.date, "Invoice Date:");
    assert.equal(parsed.mapping.credit_ledger, "=ABC Traders");
    assert.deepEqual(parsed.unmatchedPdfLabels, [{ field: "Credit amount label", value: "Not Present Label" }]);
  });

  it("matches mid-line GST labels without false warnings", () => {
    const gstFields: TemplateField[] = [
      { key: "date", label: "Date label", required: true },
      { key: "party_name", label: "Party / Vendor name" },
      { key: "taxable_amount", label: "Taxable / Gross total label" },
      { key: "igst_amount", label: "IGST amount label" },
      { key: "round_off", label: "Round off label" },
      { key: "invoice_total", label: "Invoice grand total label" },
    ];
    const gstSample: InspectedTemplate = {
      file_format: "pdf",
      columns: [],
      sample_rows: [],
      text_lines: [
        "Invoice Date :02/11/26 Date & Time of Supply : PO No.: , Date:",
        "Invoice Value (in Words) Gross Total 58224.00",
        "Add IGST 2911.20",
        "Add/ Less Round off 0.20",
        "Amount (in words):Sixty One Thousand One Hundred Thirty Five only Invoice Total 61135.00",
        "Tax Description FOOTWEAR (KLICK) INDIA PVT. LTD.",
      ],
    };
    const response = JSON.stringify({
      name: "Footwear GST Invoice",
      mapping: {
        date: "Invoice Date",
        party_name: "Tax Description",
        taxable_amount: "Gross Total",
        igst_amount: "Add IGST",
        round_off: "Add/ Less Round off",
        invoice_total: "Invoice Total",
      },
    });
    const parsed = parseAiTemplateResponse(response, { inspected: gstSample, fields: gstFields });
    assert.deepEqual(parsed.unmatchedPdfLabels, []);
    assert.equal(parsed.mapping.invoice_total, "Invoice Total");
  });

  it("rejects empty or invalid JSON responses with a clear error", () => {
    assert.throws(
      () => parseAiTemplateResponse("No JSON here", { inspected: SPREADSHEET_SAMPLE, fields: SPREADSHEET_FIELDS }),
      /valid JSON object/,
    );
    assert.throws(
      () => parseAiTemplateResponse("{broken json", { inspected: SPREADSHEET_SAMPLE, fields: SPREADSHEET_FIELDS }),
      /incomplete|parse JSON/,
    );
  });
});
