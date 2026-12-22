import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse

from app.core.dependencies import CompanyContext, get_company_access, get_company_upload_access
from app.domains.documents import schemas as s
from app.domains.documents import service
from app.domains.documents.storage import UPLOAD_KINDS
from app.domains.shared.reads import connector_read

# get_company_access, not get_company_context: stored files, lists and downloads only touch our own database and must keep working
# while the connector is offline. Anything that reads Tally (check_tally, posting, creating an export) fails with 503 on its own.
router = APIRouter(prefix="/companies/{company_id}", tags=["Documents"])

_KINDS = "|".join((*UPLOAD_KINDS, "export"))


@router.get("/documents", response_model=s.DocumentPage, description=f"All documents. kind = {_KINDS} (PDF Uploads = pdf, Invoice Scanner = invoice, XML Import = xml, Excel Import = excel, Export History = export).")
async def list_documents(
    kind: str | None = Query(None, pattern=f"^({_KINDS})$"), search: str | None = Query(None, max_length=200),
    extension: str | None = Query(None, pattern="^(csv|xls|xlsx)$", description="Filter Excel-kind files by their file extension"),
    limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), ctx: CompanyContext = Depends(get_company_access),
):
    if extension and kind != "excel":
        raise HTTPException(status_code=422, detail="The extension filter is only available for Excel/CSV documents.")
    return await service.list_documents(ctx, kind=kind, extension=extension, search=search, limit=limit, offset=offset)


@router.post("/documents", response_model=s.DocumentOut, status_code=status.HTTP_201_CREATED, description="Upload a file. `kind` is inferred from the extension when omitted. Invoice files accept PDF, image, XLS/XLSX, and CSV formats.")
async def upload_document(
    file: UploadFile = File(...), kind: str | None = Form(None), note: str | None = Form(None, max_length=1000),
    ctx: CompanyContext = Depends(get_company_upload_access),
):
    return await service.upload(ctx, file, kind, note)


@router.get("/documents/{document_id}", response_model=s.DocumentOut)
async def get_document(document_id: uuid.UUID, ctx: CompanyContext = Depends(get_company_access)):
    return service._out(await service.get_document(ctx, document_id))


@router.get("/documents/{document_id}/download")
async def download_document(document_id: uuid.UUID, ctx: CompanyContext = Depends(get_company_access)):
    doc = await service.get_document(ctx, document_id)
    # Always an attachment, never rendered by the browser, and not content-sniffed.
    return FileResponse(service.file_path(doc), media_type=doc.content_type, filename=doc.filename, headers={"X-Content-Type-Options": "nosniff"})


@router.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(document_id: uuid.UUID, ctx: CompanyContext = Depends(get_company_access)):
    await service.delete_document(ctx, document_id)


@router.patch("/documents/{document_id}", response_model=s.DocumentOut)
async def update_document(
    document_id: uuid.UUID,
    body: s.DocumentUpdate,
    ctx: CompanyContext = Depends(get_company_access),
):
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No document metadata fields were provided")
    return await service.update_document(ctx, document_id, changes)


@router.put("/documents/{document_id}/import/ocr", response_model=s.DocumentOut,
            description="Save page-by-page OCR text after the user reviews and edits it in the browser.")
async def save_ocr_pages(
    document_id: uuid.UUID,
    body: s.OCRPageTextRequest,
    ctx: CompanyContext = Depends(get_company_access),
):
    return await service.save_ocr_pages(ctx, document_id, body.pages)


@router.get("/documents/{document_id}/import/preview", response_model=s.ImportPreview,
            description="Parse XML, Excel/CSV, GST 2A/2B B2B invoice workbooks, or text-based PDF invoices into voucher drafts. GST return imports create Purchase drafts from B2B invoice sheets; notes and amended invoices are excluded.")
async def preview_import(
    document_id: uuid.UUID,
    voucher_type: str | None = Query(None, max_length=255),
    check_tally: bool = False,
    target_company_id: uuid.UUID | None = None,
    source_company_gstin: str | None = Query(None, max_length=32),
    sales_party_ledger: str | None = Query(None, max_length=255),
    template_id: uuid.UUID | None = Query(None),
    ctx: CompanyContext = Depends(get_company_access),
):
    if check_tally:
        return await connector_read(service.preview_import(
            ctx, document_id, voucher_type, True, target_company_id, source_company_gstin, sales_party_ledger, template_id
        ))
    return await service.preview_import(
        ctx, document_id, voucher_type, False, target_company_id, source_company_gstin, sales_party_ledger, template_id
    )


@router.post("/documents/{document_id}/import/preview", response_model=s.ImportPreview,
             description="Preview imported vouchers after applying user-reviewed field edits.")
async def preview_import_edits(
    document_id: uuid.UUID,
    body: s.ImportPreviewRequest,
    ctx: CompanyContext = Depends(get_company_access),
):
    if body.check_tally:
        return await connector_read(service.preview_import(
            ctx, document_id, body.voucher_type, True, body.target_company_id, body.source_company_gstin,
            body.sales_party_ledger, body.template_id, body.vouchers, body.ledger_mappings,
            body.stock_item_mappings, body.unit_mappings, body.voucher_type_mappings,
        ))
    return await service.preview_import(
        ctx, document_id, body.voucher_type, False, body.target_company_id, body.source_company_gstin,
        body.sales_party_ledger, body.template_id, body.vouchers, body.ledger_mappings,
        body.stock_item_mappings, body.unit_mappings, body.voucher_type_mappings,
    )


@router.post("/documents/{document_id}/import/post", response_model=s.ImportPostResult,
             description="Post valid imported vouchers to Tally. For PDF invoices, voucher_type may explicitly select Sales or Purchase. Re-posting is safe: vouchers already posted (or in doubt) are never sent again.")
async def post_import(document_id: uuid.UUID, body: s.ImportPostRequest, ctx: CompanyContext = Depends(get_company_access)):
    return await connector_read(service.post_import(ctx, document_id, body))


@router.post("/exports", response_model=s.DocumentOut, status_code=status.HTTP_201_CREATED, description="Generate a CSV export of a report. It is kept in the document list (kind=export).")
async def create_export(body: s.ExportRequest, ctx: CompanyContext = Depends(get_company_access)):
    return await connector_read(service.create_export(ctx, body))


@router.get("/exports", response_model=s.DocumentPage, description="Export history (newest first). Download through /documents/{id}/download.")
async def export_history(limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0), ctx: CompanyContext = Depends(get_company_access)):
    return await service.list_documents(ctx, kind="export", extension=None, search=None, limit=limit, offset=offset)
