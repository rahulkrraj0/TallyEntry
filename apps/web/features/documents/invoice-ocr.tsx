"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { useAiOcrDocument } from "@/features/ai-assistant/api";
import { describeError } from "@/lib/api/errors";

import { useSaveOcrPages, type DocumentRecord } from "./api";

const TESSERACT_SCRIPT = "https://cdn.jsdelivr.net/npm/tesseract.js@5.1.1/dist/tesseract.min.js";
const PDFJS_SCRIPT = "https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.min.js";
const PDFJS_WORKER = "https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.worker.min.js";
const IMAGE_EXTENSIONS = /\.(png|jpe?g|webp)$/i;
const MAX_AI_OCR_PAGES = 20;

type PdfPage = {
  getViewport: (options: { scale: number }) => { width: number; height: number };
  render: (options: { canvasContext: CanvasRenderingContext2D; viewport: { width: number; height: number } }) => {
    promise: Promise<void>;
  };
};

type PdfDocument = {
  numPages: number;
  getPage: (pageNumber: number) => Promise<PdfPage>;
  destroy?: () => Promise<void>;
};

type TesseractWorker = {
  setParameters: (parameters: { tessedit_pageseg_mode: string; preserve_interword_spaces: string }) => Promise<void>;
  recognize: (image: HTMLCanvasElement) => Promise<{ data: { text: string; confidence: number } }>;
  terminate: () => Promise<unknown>;
};

type OcrGlobals = Window & {
  pdfjsLib?: {
    GlobalWorkerOptions: { workerSrc: string };
    getDocument: (options: { data: Uint8Array }) => { promise: Promise<PdfDocument> };
  };
  Tesseract?: {
    createWorker: (
      language: string,
      oem: number,
      options: { logger: (message: { status?: string; progress?: number }) => void },
    ) => Promise<TesseractWorker>;
  };
};

function loadScript(src: string): Promise<void> {
  return new Promise((resolve, reject) => {
    const existing = document.querySelector<HTMLScriptElement>(`script[data-ocr-src="${src}"]`);
    if (existing?.dataset.loaded === "true") {
      resolve();
      return;
    }

    const script = existing ?? document.createElement("script");
    const onLoad = () => {
      script.dataset.loaded = "true";
      resolve();
    };
    const onError = () => reject(new Error("Could not load the OCR engine. Check your internet connection and try again."));
    script.addEventListener("load", onLoad, { once: true });
    script.addEventListener("error", onError, { once: true });
    if (!existing) {
      script.src = src;
      script.async = true;
      script.dataset.ocrSrc = src;
      document.head.appendChild(script);
    }
  });
}

function enhanceContrastForOcr(canvas: HTMLCanvasElement): void {
  const context = canvas.getContext("2d");
  if (!context) return;
  const { width, height } = canvas;
  const imageData = context.getImageData(0, 0, width, height);
  const data = imageData.data;
  const block = 32;
  const gw = Math.max(1, Math.ceil(width / block));
  const gh = Math.max(1, Math.ceil(height / block));
  const grid = new Float32Array(gw * gh);
  const lum = new Float32Array(width * height);

  for (let y = 0; y < height; y += 1) {
    const gy = (y / block) | 0;
    for (let x = 0; x < width; x += 1) {
      const idx = y * width + x;
      const p = idx * 4;
      const r = data[p] ?? 255;
      const g = data[p + 1] ?? 255;
      const b = data[p + 2] ?? 255;
      const l = 0.299 * r + 0.587 * g + 0.114 * b;
      lum[idx] = l;
      const gIdx = gy * gw + ((x / block) | 0);
      if (l > (grid[gIdx] ?? 0)) grid[gIdx] = l;
    }
  }

  for (let y = 0; y < height; y += 1) {
    const gy = (y / block) | 0;
    for (let x = 0; x < width; x += 1) {
      const idx = y * width + x;
      const gx = (x / block) | 0;
      let bg = grid[gy * gw + gx] ?? 255;
      if (gx > 0) bg = Math.max(bg, grid[gy * gw + gx - 1] ?? 0);
      if (gx + 1 < gw) bg = Math.max(bg, grid[gy * gw + gx + 1] ?? 0);
      if (gy > 0) bg = Math.max(bg, grid[(gy - 1) * gw + gx] ?? 0);
      if (gy + 1 < gh) bg = Math.max(bg, grid[(gy + 1) * gw + gx] ?? 0);
      const ratio = (lum[idx] ?? 255) / Math.max(60, bg);
      const stretched = ratio >= 0.93 ? 255 : ratio <= 0.35 ? 0 : Math.round(((ratio - 0.35) / 0.58) * 255);
      const p = idx * 4;
      data[p] = stretched;
      data[p + 1] = stretched;
      data[p + 2] = stretched;
    }
  }
  context.putImageData(imageData, 0, 0);
}

async function renderPdfPage(pdf: PdfDocument, pageNumber: number): Promise<HTMLCanvasElement> {
  const page = await pdf.getPage(pageNumber);
  const base = page.getViewport({ scale: 1 });
  const scale = Math.min(3, 2400 / Math.max(base.width, base.height));
  const viewport = page.getViewport({ scale });
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(viewport.width);
  canvas.height = Math.round(viewport.height);
  const context = canvas.getContext("2d");
  if (!context) throw new Error(`Could not prepare PDF page ${pageNumber} for OCR.`);
  await page.render({ canvasContext: context, viewport }).promise;
  return canvas;
}

async function renderImage(bytes: ArrayBuffer): Promise<HTMLCanvasElement> {
  const image = await createImageBitmap(new Blob([bytes]));
  const scale = Math.min(4, 3200 / Math.max(image.width, image.height));
  const pad = 24;
  const drawWidth = Math.max(1, Math.round(image.width * scale));
  const drawHeight = Math.max(1, Math.round(image.height * scale));
  const canvas = document.createElement("canvas");
  canvas.width = drawWidth + pad * 2;
  canvas.height = drawHeight + pad * 2;
  const context = canvas.getContext("2d");
  if (!context) throw new Error("Could not prepare the image for OCR.");
  context.fillStyle = "#ffffff";
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.drawImage(image, pad, pad, drawWidth, drawHeight);
  image.close();
  enhanceContrastForOcr(canvas);
  return canvas;
}

async function compressCanvasForAi(canvas: HTMLCanvasElement, maxEdge = 1280, quality = 0.7): Promise<string> {
  const scale = Math.min(1, maxEdge / Math.max(canvas.width, canvas.height));
  const out = document.createElement("canvas");
  out.width = Math.max(1, Math.round(canvas.width * scale));
  out.height = Math.max(1, Math.round(canvas.height * scale));
  const ctx = out.getContext("2d");
  if (!ctx) throw new Error("Could not prepare compressed image for AI OCR.");
  ctx.filter = "grayscale(100%) contrast(115%)";
  ctx.fillStyle = "#ffffff";
  ctx.fillRect(0, 0, out.width, out.height);
  ctx.drawImage(canvas, 0, 0, out.width, out.height);
  const url = out.toDataURL("image/jpeg", quality);
  out.width = 0;
  out.height = 0;
  return url;
}

export function InvoiceOcr({
  companyId,
  document,
  onSaved,
}: {
  companyId: string;
  document: DocumentRecord;
  onSaved: (document: DocumentRecord) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [aiBusy, setAiBusy] = useState(false);
  const [progress, setProgress] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [ocrConfidence, setOcrConfidence] = useState<number | null>(null);
  const save = useSaveOcrPages(companyId, document.id);
  const aiOcr = useAiOcrDocument(companyId, document.id);
  const started = useRef(false);
  const isImage = IMAGE_EXTENSIONS.test(document.filename);

  const runAiOcr = useCallback(async () => {
    setAiBusy(true);
    setError(null);
    let pdf: PdfDocument | null = null;
    try {
      setProgress("Loading file for AI OCR…");
      const source = await fetch(
        `/api/v1/companies/${companyId}/documents/${document.id}/download`,
        { credentials: "include" },
      );
      if (!source.ok) throw new Error(`Could not read the invoice file (${source.status}).`);
      const bytes = await source.arrayBuffer();
      let totalCredits = 0;
      let cachedPages = 0;
      let anyHandwritten = false;
      let pdfTotalPages = 1;
      let processedPages = 1;

      if (isImage) {
        const image = await createImageBitmap(new Blob([bytes]));
        const canvas = window.document.createElement("canvas");
        canvas.width = image.width;
        canvas.height = image.height;
        const ctx = canvas.getContext("2d");
        if (!ctx) throw new Error("Could not prepare image for AI OCR.");
        ctx.drawImage(image, 0, 0);
        image.close();
        const compressed = await compressCanvasForAi(canvas);
        canvas.width = 0;
        canvas.height = 0;
        setProgress("Reading image with AI…");
        const result = await aiOcr.mutateAsync({ images: [compressed], max_pages: MAX_AI_OCR_PAGES, page_offset: 0, append: false });
        totalCredits += result.usage.credits_charged;
        if (result.usage.cached) cachedPages += 1;
        if (result.is_handwritten) anyHandwritten = true;
      } else {
        const globals = window as OcrGlobals;
        await loadScript(PDFJS_SCRIPT);
        if (!globals.pdfjsLib) throw new Error("The PDF page reader did not load.");
        globals.pdfjsLib.GlobalWorkerOptions.workerSrc = PDFJS_WORKER;
        pdf = await globals.pdfjsLib.getDocument({ data: new Uint8Array(bytes) }).promise;
        pdfTotalPages = pdf.numPages;
        processedPages = Math.min(pdfTotalPages, MAX_AI_OCR_PAGES);
        // Send 1 page per HTTP call to avoid Cloudflare timeouts on large multi-invoice PDFs & preserve partial progress.
        for (let pageNumber = 1; pageNumber <= processedPages; pageNumber += 1) {
          setProgress(`Reading page ${pageNumber} of ${processedPages} with AI…`);
          const canvas = await renderPdfPage(pdf, pageNumber);
          const compressed = await compressCanvasForAi(canvas);
          canvas.width = 0;
          canvas.height = 0;
          const result = await aiOcr.mutateAsync({
            images: [compressed],
            max_pages: MAX_AI_OCR_PAGES,
            page_offset: pageNumber - 1,
            append: pageNumber > 1,
          });
          totalCredits += result.usage.credits_charged;
          if (result.usage.cached) cachedPages += 1;
          if (result.is_handwritten) anyHandwritten = true;
        }
      }
      const truncatedNote =
        pdfTotalPages > MAX_AI_OCR_PAGES
          ? ` (first ${MAX_AI_OCR_PAGES} of ${pdfTotalPages} pages — split PDF for remaining pages)`
          : "";
      const costNote =
        cachedPages === processedPages
          ? "all cached · 0 credits"
          : totalCredits > 0
            ? `${totalCredits} credits total${cachedPages ? ` · ${cachedPages} cached` : ""}`
            : `0 credits${cachedPages ? ` · ${cachedPages} cached` : ""}`;
      setProgress(
        `AI OCR complete: ${processedPages} page${processedPages === 1 ? "" : "s"}${anyHandwritten ? " · handwritten detected" : ""} (${costNote})${truncatedNote}.`,
      );
      onSaved({ ...document, ocr_ready: true });
    } catch (reason) {
      setError(describeError(reason));
      setProgress("");
    } finally {
      if (pdf?.destroy) await pdf.destroy();
      setAiBusy(false);
    }
  }, [aiOcr, companyId, document, isImage, onSaved]);

  const recognizePages = useCallback(async () => {
    setBusy(true);
    setError(null);
    let worker: TesseractWorker | null = null;
    let pdf: PdfDocument | null = null;
    try {
      const source = await fetch(
        `/api/v1/companies/${companyId}/documents/${document.id}/download`,
        { credentials: "include" },
      );
      if (!source.ok) throw new Error(`Could not read the invoice file (${source.status}).`);
      const bytes = await source.arrayBuffer();
      const globals = window as OcrGlobals;
      await Promise.all([loadScript(TESSERACT_SCRIPT), ...(isImage ? [] : [loadScript(PDFJS_SCRIPT)])]);

      let pageCount = 1;
      if (!isImage) {
        if (!globals.pdfjsLib) throw new Error("The PDF page reader did not load. Refresh and try again.");
        globals.pdfjsLib.GlobalWorkerOptions.workerSrc = PDFJS_WORKER;
        pdf = await globals.pdfjsLib.getDocument({ data: new Uint8Array(bytes) }).promise;
        pageCount = pdf.numPages;
        if (pageCount > 100) throw new Error("This PDF has more than 100 pages. Split it into smaller files.");
      }
      if (!globals.Tesseract) throw new Error("The OCR engine did not load. Refresh and try again.");

      let activePageNumber = 1;
      worker = await globals.Tesseract.createWorker("eng", 1, {
        logger: (message) => {
          if (message.status === "recognizing text" && message.progress !== undefined) {
            setProgress(`Reading page ${activePageNumber} of ${pageCount} · ${Math.round(message.progress * 100)}%`);
          }
        },
      });
      await worker.setParameters({ tessedit_pageseg_mode: "6", preserve_interword_spaces: "1" });

      const recognized: string[] = [];
      let confidenceSum = 0;
      for (let pageNumber = 1; pageNumber <= pageCount; pageNumber += 1) {
        activePageNumber = pageNumber;
        setProgress(`Preparing page ${pageNumber} of ${pageCount}…`);
        const canvas = pdf ? await renderPdfPage(pdf, pageNumber) : await renderImage(bytes);
        setProgress(`Reading page ${pageNumber} of ${pageCount}…`);
        const result = await worker.recognize(canvas);
        recognized.push(result.data.text.trim());
        confidenceSum += Number.isFinite(result.data.confidence) ? result.data.confidence : 0;
        canvas.width = 0;
        canvas.height = 0;
      }
      setOcrConfidence(pageCount > 0 ? Math.round(confidenceSum / pageCount) : null);
      setProgress("Finishing invoice preview…");
      const savedDocument = await save.mutateAsync(recognized);
      setProgress("Invoice preview is ready. Review and edit the extracted fields below.");
      onSaved(savedDocument);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "OCR failed. Please try again.");
      setProgress("");
    } finally {
      try {
        if (worker) await worker.terminate();
        if (pdf?.destroy) await pdf.destroy();
      } finally {
        setBusy(false);
      }
    }
  }, [companyId, document.id, isImage, onSaved, save.mutateAsync]);

  useEffect(() => {
    if (document.ocr_ready || started.current) return;
    started.current = true;
    void recognizePages();
  }, [document.ocr_ready, recognizePages]);

  if (document.ocr_ready) {
    const isLowConfidence = ocrConfidence !== null && ocrConfidence < 65;
    return (
      <div className={`flex flex-wrap items-center justify-between gap-2 rounded-md border px-3 py-2 text-xs ${isLowConfidence ? "border-warning/50 bg-warning/10" : "bg-muted/20"}`}>
        <span className="text-muted-foreground">
          {progress && aiBusy
            ? progress
            : isLowConfidence
              ? `Low OCR confidence (${ocrConfidence}%). This looks scanned or handwritten — AI OCR can transcribe up to ${MAX_AI_OCR_PAGES} pages accurately.`
              : `Handwritten or multi-invoice scanned PDF? Read up to ${MAX_AI_OCR_PAGES} pages with Vision AI (compressed grayscale JPEG).`}
        </span>
        <div className="flex flex-wrap items-center gap-2">
          <Button type="button" size="sm" variant={isLowConfidence ? "default" : "outline"} disabled={aiBusy || aiOcr.isPending} onClick={() => void runAiOcr()}>
            {aiBusy || aiOcr.isPending ? "Reading with AI…" : "Read handwritten with AI"}
          </Button>
          {error ? (
            <span role="alert" className="text-destructive">
              {error} <a href="/settings/ai" className="underline">AI settings</a>
            </span>
          ) : null}
        </div>
      </div>
    );
  }

  return (
    <Card role="status">
      <CardHeader>
        <CardTitle>Preparing invoice preview</CardTitle>
        <CardDescription>Scanned pages are being read automatically. The editable invoice preview will appear below when ready.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        {progress ? <p className="text-sm text-muted-foreground">{progress}</p> : null}
        {error ? <p role="alert" className="text-sm text-destructive">{error}</p> : null}
        {save.isError && !error ? <p role="alert" className="text-sm text-destructive">{describeError(save.error)}</p> : null}
        {error ? (
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => {
                started.current = true;
                void recognizePages();
              }}
              disabled={busy || aiBusy || save.isPending}
            >
              {busy ? "Reading pages…" : "Retry invoice reading"}
            </Button>
            <Button
              type="button"
              onClick={() => void runAiOcr()}
              disabled={busy || aiBusy || aiOcr.isPending}
            >
              {aiBusy ? "Reading with AI…" : "Read handwritten with AI"}
            </Button>
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}
