"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { describeError } from "@/lib/api/errors";

import { useSaveOcrPages, type DocumentRecord } from "./api";

const TESSERACT_SCRIPT = "https://cdn.jsdelivr.net/npm/tesseract.js@5.1.1/dist/tesseract.min.js";
const PDFJS_SCRIPT = "https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.min.js";
const PDFJS_WORKER = "https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.worker.min.js";
const IMAGE_EXTENSIONS = /\.(png|jpe?g)$/i;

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
  const scale = Math.min(3, 2400 / Math.max(image.width, image.height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.round(image.width * scale));
  canvas.height = Math.max(1, Math.round(image.height * scale));
  const context = canvas.getContext("2d");
  if (!context) throw new Error("Could not prepare the image for OCR.");
  context.drawImage(image, 0, 0, canvas.width, canvas.height);
  image.close();
  return canvas;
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
  const [progress, setProgress] = useState("");
  const [error, setError] = useState<string | null>(null);
  const save = useSaveOcrPages(companyId, document.id);
  const started = useRef(false);
  const isImage = IMAGE_EXTENSIONS.test(document.filename);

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
      for (let pageNumber = 1; pageNumber <= pageCount; pageNumber += 1) {
        activePageNumber = pageNumber;
        setProgress(`Preparing page ${pageNumber} of ${pageCount}…`);
        const canvas = pdf ? await renderPdfPage(pdf, pageNumber) : await renderImage(bytes);
        setProgress(`Reading page ${pageNumber} of ${pageCount}…`);
        const result = await worker.recognize(canvas);
        recognized.push(result.data.text.trim());
        canvas.width = 0;
        canvas.height = 0;
      }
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

  if (document.ocr_ready) return null;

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
          <Button
            type="button"
            variant="outline"
            onClick={() => {
              started.current = true;
              void recognizePages();
            }}
            disabled={busy || save.isPending}
          >
            {busy ? "Reading pages…" : "Retry invoice reading"}
          </Button>
        ) : null}
      </CardContent>
    </Card>
  );
}
