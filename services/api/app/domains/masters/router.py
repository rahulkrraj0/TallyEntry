from fastapi import APIRouter

from app.domains.masters.catalog.router import router as catalog_router
from app.domains.masters.ledgers.router import router as ledger_router

router = APIRouter()
router.include_router(ledger_router)
router.include_router(catalog_router)
