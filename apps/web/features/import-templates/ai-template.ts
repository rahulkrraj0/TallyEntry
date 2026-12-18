import type { InspectedTemplate, TemplateKind } from "./api";

export type TemplateField = {
  key: string;
  label: string;
  required?: boolean;
};

export type ParsedAiTemplate = {
  suggestedName: string;
  mapping: Record<string, string>;
  unknownKeys: string[];
  unmatchedColumns: Array<{ field: string; value: string }>;
  duplicateColumns: string[];
  unmatchedPdfLabels: Array<{ field: string; value: string }>;
  missingRequired: string[];
};

/** Build a self-contained prompt that any AI chat (ChatGPT, Gemini, Claude) can answer with template JSON. */
export function buildAiTemplatePrompt({
  kind,
  inspected,
  fields,
}: {
  kind: TemplateKind;
  inspected: InspectedTemplate;
  fields: TemplateField[];
}): string {
  const kindLabel = kind === "bank_statement" ? "bank statement" : "invoice";
  const fieldLines = fields
    .map((field) => `- "${field.key}": ${field.label} (${field.required ? "required" : "optional"})`)
    .join("\n");

  const formatRules =
    inspected.file_format === "pdf"
      ? [
          "Format: PDF / OCR text lines.",
          "Rules:",
          '- For GST invoices (with Subtotal / Taxes / Total), map "date", "party_name", "invoice_total", plus "taxable_amount", "cgst_amount", "sgst_amount", "igst_amount", "round_off", "number", "narration" where present (do NOT mix with debit_ledger/credit_ledger).',
          '- For simple 2-line vouchers (no GST breakdown), map "date", "debit_ledger", "debit_amount", "credit_ledger", "credit_amount".',
          '- A mapping value can be ANY prefix label right before a value on a line (at the start OR middle of the line, e.g. "Invoice Date", "Gross Total", "Add IGST", "Invoice Total").',
          '- If a party/supplier/customer name has NO prefix label before it, prefix it with "=" (e.g. "=ABC TRADERS PVT LTD") or "@after:<header line above it>".',
          "- Do NOT return extracted dates, numbers, or amounts—return only the label (or =Name / @after:Header).",
          "- Omit optional fields that do not exist in the invoice.",
        ]
      : [
          "Format: Spreadsheet (CSV / Excel).",
          "Rules:",
          '- Every value in "mapping" MUST be one of the exact column header strings from the "columns" list below.',
          "- Never map the same column header to more than one field.",
          "- Omit optional fields that do not have a matching column.",
        ];

  const sampleSection =
    inspected.file_format === "pdf"
      ? [
          "Detected text lines:",
          ...inspected.text_lines.slice(0, 110).map((line, index) => `${index + 1}. ${line}`),
        ].join("\n")
      : [
          `Columns: ${JSON.stringify(inspected.columns)}`,
          `Sample rows: ${JSON.stringify(inspected.sample_rows.slice(0, 5))}`,
        ].join("\n");

  return [
    `Create a TallyEntry ${kindLabel} import template mapping for the sample below.`,
    "",
    "Allowed mapping keys:",
    fieldLines,
    "",
    ...formatRules,
    "",
    sampleSection,
    "",
    "Return ONLY valid JSON (no explanation or markdown outside the JSON) in this exact shape:",
    "{",
    '  "name": "Short descriptive format name",',
    '  "mapping": {',
    '    "<field_key>": "<exact column name or PDF line-start label>"',
    "  }",
    "}",
  ].join("\n");
}

function extractFirstJsonObject(rawText: string): string {
  const trimmed = rawText.trim();
  const fenced = trimmed.match(/```(?:json)?\s*([\s\S]*?)\s*```/i);
  const candidate = fenced?.[1]?.trim() ?? trimmed;
  const start = candidate.indexOf("{");
  if (start === -1) {
    throw new Error("Paste a valid JSON object from your AI response.");
  }

  let depth = 0;
  let inString = false;
  let escaped = false;
  for (let index = start; index < candidate.length; index += 1) {
    const ch = candidate[index];
    if (inString) {
      if (escaped) {
        escaped = false;
      } else if (ch === "\\") {
        escaped = true;
      } else if (ch === '"') {
        inString = false;
      }
      continue;
    }
    if (ch === '"') {
      inString = true;
    } else if (ch === "{") {
      depth += 1;
    } else if (ch === "}") {
      depth -= 1;
      if (depth === 0) {
        return candidate.slice(start, index + 1);
      }
    }
  }
  throw new Error("The pasted JSON appears incomplete. Make sure the full `{ ... }` block was copied.");
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function pdfLabelMatchesLines(label: string, textLines: string[]): boolean {
  const trimmed = label.trim();
  if (!trimmed) return false;
  if (trimmed.startsWith("=")) return trimmed.slice(1).trim().length > 0;
  if (trimmed.toLowerCase().startsWith("@after:")) {
    const header = trimmed.slice(7).trim().toLowerCase();
    return Boolean(header) && textLines.some((line, index) => index < textLines.length - 1 && line.toLowerCase().includes(header));
  }
  const normalized = trimmed.replace(/[:#-\s]+$/, "");
  if (!normalized) return false;
  const pattern = new RegExp(`(?:^|\\s)${escapeRegExp(normalized)}(?:\\s*[:#-]\\s*|\\s+)(.+)$`, "i");
  return textLines.some((line) => {
    const match = pattern.exec(line);
    return Boolean(match?.[1]?.trim());
  });
}

/** Parse and validate JSON returned by any external AI into TallyEntry template fields. */
export function parseAiTemplateResponse(
  rawText: string,
  {
    inspected,
    fields,
  }: {
    inspected: InspectedTemplate;
    fields: TemplateField[];
  },
): ParsedAiTemplate {
  if (!rawText.trim()) {
    throw new Error("Paste the JSON response from ChatGPT, Gemini, or another AI first.");
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(extractFirstJsonObject(rawText));
  } catch (error) {
    if (error instanceof SyntaxError) {
      throw new Error("Could not parse JSON. Copy only the JSON block from the AI response and try again.");
    }
    throw error;
  }

  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    throw new Error("Expected a JSON object containing template field mappings.");
  }

  const record = parsed as Record<string, unknown>;
  const rawMapping =
    record.mapping && typeof record.mapping === "object" && !Array.isArray(record.mapping)
      ? (record.mapping as Record<string, unknown>)
      : record;
  const suggestedName = typeof record.name === "string" ? record.name.trim().slice(0, 100) : "";

  const fieldByKey = new Map(fields.map((field) => [field.key, field]));
  const columnLookup = new Map<string, string>();
  for (const column of inspected.columns) {
    const trimmed = column.trim();
    if (trimmed && !columnLookup.has(trimmed.toLowerCase())) {
      columnLookup.set(trimmed.toLowerCase(), column);
    }
  }

  const mapping: Record<string, string> = {};
  const unknownKeys: string[] = [];
  const unmatchedColumns: Array<{ field: string; value: string }> = [];
  const duplicateColumns: string[] = [];
  const unmatchedPdfLabels: Array<{ field: string; value: string }> = [];
  const usedColumns = new Set<string>();

  for (const [key, rawValue] of Object.entries(rawMapping)) {
    if (rawMapping === record && key === "name") continue;
    const field = fieldByKey.get(key);
    if (!field) {
      unknownKeys.push(key);
      continue;
    }
    if (typeof rawValue !== "string") continue;
    const value = rawValue.trim().slice(0, 160);
    if (!value) continue;

    if (inspected.file_format === "spreadsheet") {
      const exactColumn = inspected.columns.includes(value)
        ? value
        : columnLookup.get(value.toLowerCase());
      if (!exactColumn) {
        unmatchedColumns.push({ field: field.label, value });
        continue;
      }
      const normalizedKey = exactColumn.trim().toLowerCase();
      if (usedColumns.has(normalizedKey)) {
        duplicateColumns.push(exactColumn);
        continue;
      }
      usedColumns.add(normalizedKey);
      mapping[key] = exactColumn;
    } else {
      mapping[key] = value;
      if (inspected.text_lines.length > 0 && !pdfLabelMatchesLines(value, inspected.text_lines)) {
        unmatchedPdfLabels.push({ field: field.label, value });
      }
    }
  }

  if (Object.keys(mapping).length === 0) {
    if (unmatchedColumns.length > 0) {
      throw new Error(
        `None of the AI's column names matched this file's headers (${unmatchedColumns.map((item) => item.value).join(", ")}).`,
      );
    }
    throw new Error("No recognized template fields were found in the pasted JSON.");
  }

  const missingRequired = fields
    .filter((field) => field.required && !mapping[field.key]?.trim())
    .map((field) => field.label);

  return {
    suggestedName,
    mapping,
    unknownKeys,
    unmatchedColumns,
    duplicateColumns,
    unmatchedPdfLabels,
    missingRequired,
  };
}
