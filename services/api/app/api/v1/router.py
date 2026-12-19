from fastapi import APIRouter

from app.domains.ai_assistant.router import admin_router as ai_admin_router
from app.domains.ai_assistant.router import company_router as ai_company_router
from app.domains.ai_assistant.router import router as ai_router
from app.domains.audit.router import router as audit_router
from app.domains.auth.router import router as auth_router
from app.domains.billing.router import admin_router as billing_admin_router
from app.domains.billing.router import router as billing_router
from app.domains.bank_imports.router import router as bank_import_router
from app.domains.companies.router import router as company_router
from app.domains.connectors.router import router as connector_router
from app.domains.documents.router import router as document_router
from app.domains.database_admin.router import admin_router as database_admin_router
from app.domains.gst.router import router as gst_router
from app.domains.inventory.router import router as inventory_router
from app.domains.import_templates import router as import_templates_router
from app.domains.import_templates import admin_router as import_templates_admin_router
from app.domains.jobs.router import router as job_router
from app.domains.unsupported_files.router import admin_router as unsupported_files_admin_router
from app.domains.masters.router import router as masters_router
from app.domains.organizations.router import router as org_router
from app.domains.reports.router import router as report_router
from app.domains.vouchers.router import router as voucher_router

router = APIRouter()
router.include_router(auth_router)
router.include_router(billing_router)
router.include_router(billing_admin_router)
router.include_router(database_admin_router)
router.include_router(audit_router)
router.include_router(org_router)
router.include_router(connector_router)
router.include_router(company_router)
router.include_router(bank_import_router)
router.include_router(masters_router)
router.include_router(voucher_router)
router.include_router(inventory_router)
router.include_router(report_router)
router.include_router(gst_router)
router.include_router(document_router)
router.include_router(import_templates_router)
router.include_router(import_templates_admin_router)
router.include_router(unsupported_files_admin_router)
router.include_router(ai_router)
router.include_router(ai_company_router)
router.include_router(ai_admin_router)
router.include_router(job_router)
