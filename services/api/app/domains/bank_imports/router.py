import uuid

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.core.dependencies import (
    CompanyContext,
    get_company_access,
    get_company_context,
    get_company_upload_access,
    get_current_user,
    require_admin,
)
from app.core.security import CurrentUser
from app.domains.bank_imports import engine, service
from app.domains.bank_imports.schemas import (
    BankInfo,
    BankLedgerCreateResult,
    AutoLedgerAssignments,
    BulkReview,
    ImportDetail,
    ImportPatch,
    ImportSummary,
    LedgerRuleCreate,
    LedgerRuleOut,
    PostRequest,
    PostResponse,
    TransactionPatch,
)

router = APIRouter(tags=["Bank imports"])
BASE = "/companies/{company_id}/bank-imports"


@router.get("/bank-imports/banks", response_model=list[BankInfo])
async def list_supported_banks(_: CurrentUser = Depends(get_current_user)):
    if not engine.is_available():
        raise service.BankImportError(503, "The bank statement engine is not installed.")
    return [BankInfo(**b) for b in engine.supported_banks()]


@router.post(BASE, response_model=ImportSummary, status_code=status.HTTP_202_ACCEPTED)
async def upload_statement(
    file: UploadFile = File(...),
    bank_key: str | None = Form(default=None),
    pdf_password: str | None = Form(default=None),
    template_id: uuid.UUID | None = Form(default=None),
    ctx: CompanyContext = Depends(get_company_upload_access),
):
    """Upload a statement. Extraction runs in the background; poll the import until status is READY or FAILED."""
    imp = await service.start_import(ctx.session, ctx, file, bank_key, pdf_password, template_id)
    return ImportSummary.model_validate(imp)


@router.get(BASE, response_model=list[ImportSummary])
async def list_imports(ctx: CompanyContext = Depends(get_company_access)):
    return await service.list_imports(ctx.session, ctx)


@router.get(BASE + "/ledger-rules", response_model=list[LedgerRuleOut])
async def list_ledger_rules(ctx: CompanyContext = Depends(get_company_access)):
    return await service.list_ledger_rules(ctx.session, ctx)


@router.delete(BASE + "/ledger-rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_ledger_rule(rule_id: uuid.UUID, ctx: CompanyContext = Depends(get_company_access)):
    await service.delete_ledger_rule(ctx.session, ctx, rule_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(BASE + "/{import_id}", response_model=ImportDetail)
async def get_import(import_id: uuid.UUID, ctx: CompanyContext = Depends(get_company_access)):
    return await service.import_detail(ctx.session, ctx, import_id)


@router.post(BASE + "/{import_id}/ledger-rules", response_model=ImportDetail)
async def save_ledger_rule(
    import_id: uuid.UUID, data: LedgerRuleCreate, ctx: CompanyContext = Depends(get_company_access)
):
    return await service.save_ledger_rule(
        ctx.session, ctx, import_id, keyword=data.keyword, ledger_name=data.ledger_name
    )


@router.patch(BASE + "/{import_id}", response_model=ImportDetail)
async def patch_import(import_id: uuid.UUID, data: ImportPatch, ctx: CompanyContext = Depends(get_company_access)):
    if data.bank_ledger_name:
        await service.set_bank_ledger(ctx.session, ctx, import_id, data.bank_ledger_name)
    if data.bank_account_number:
        await service.set_bank_account_number(ctx.session, ctx, import_id, data.bank_account_number)
    return await service.import_detail(ctx.session, ctx, import_id)


@router.post(BASE + "/{import_id}/create-bank-ledger", response_model=BankLedgerCreateResult)
async def create_bank_ledger(import_id: uuid.UUID, ctx: CompanyContext = Depends(get_company_context)):
    return await service.create_bank_ledger(ctx.session, ctx, import_id)


@router.patch(BASE + "/{import_id}/transactions/{transaction_id}", response_model=ImportDetail)
async def patch_transaction(
    import_id: uuid.UUID, transaction_id: uuid.UUID, data: TransactionPatch, ctx: CompanyContext = Depends(get_company_access)
):
    await service.update_transactions(
        ctx.session, ctx, import_id, [transaction_id],
        txn_date=data.date, narration=data.narration, ledger_name=data.ledger_name, review_status=data.review_status,
    )
    return await service.import_detail(ctx.session, ctx, import_id)


@router.post(BASE + "/{import_id}/transactions/bulk", response_model=ImportDetail)
async def bulk_review(import_id: uuid.UUID, data: BulkReview, ctx: CompanyContext = Depends(get_company_access)):
    await service.update_transactions(
        ctx.session, ctx, import_id, data.transaction_ids, ledger_name=data.ledger_name, review_status=data.review_status
    )
    return await service.import_detail(ctx.session, ctx, import_id)


@router.post(BASE + "/{import_id}/transactions/auto-assign-ledgers", status_code=status.HTTP_204_NO_CONTENT)
async def auto_assign_ledgers(
    import_id: uuid.UUID,
    data: AutoLedgerAssignments,
    ctx: CompanyContext = Depends(get_company_access),
):
    await service.auto_assign_ledgers(
        ctx.session,
        ctx,
        import_id,
        [(assignment.transaction_id, assignment.ledger_name) for assignment in data.assignments],
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(BASE + "/{import_id}/post", response_model=PostResponse, status_code=status.HTTP_202_ACCEPTED)
async def post_import(
    import_id: uuid.UUID,
    data: PostRequest,
    ctx: CompanyContext = Depends(get_company_context),  # posting needs the connector online
):
    """Create Payment/Receipt vouchers in Tally for every approved, not-yet-posted row. Admin or member with access."""
    job_ids, skipped_duplicates = await service.post_import(
        ctx.session, ctx, import_id,
        auto_number=data.auto_number,
        acknowledge_balance_issues=data.acknowledge_balance_issues,
    )
    if job_ids:
        message = f"{len(job_ids)} voucher(s) are being posted in statement order."
    else:
        message = "No new vouchers to post."
    if skipped_duplicates:
        message += f" Skipped {skipped_duplicates} transaction(s) already posted from another statement."
    return PostResponse(
        import_id=import_id,
        queued=len(job_ids),
        skipped_duplicates=skipped_duplicates,
        job_ids=job_ids,
        message=message,
    )


@router.delete(BASE + "/{import_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_import(import_id: uuid.UUID, ctx: CompanyContext = Depends(get_company_access)):
    await service.delete_import(ctx.session, ctx, import_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
