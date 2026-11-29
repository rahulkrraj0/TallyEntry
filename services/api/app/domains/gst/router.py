from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.core.dependencies import CompanyContext, get_company_upload_access
from app.domains.gst.schemas import GSTDemoXMLIn, GSTDemoXMLValidation
from app.domains.gst.xml import GSTDemoXMLError, export_demo_xml, parse_demo_xml

router = APIRouter(prefix="/companies/{company_id}/gst", tags=["GST demo tools"])


@router.post("/xml/validate", response_model=GSTDemoXMLValidation)
async def validate_demo_xml(body: GSTDemoXMLIn, ctx: CompanyContext = Depends(get_company_upload_access)):
    try:
        document = parse_demo_xml(body.xml)
    except (GSTDemoXMLError, ValueError) as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    component_totals: dict[str, Decimal] = {}
    for voucher in document.vouchers:
        for tax in voucher.tax_breakdown:
            component_totals[tax.component] = component_totals.get(tax.component, Decimal("0")) + tax.amount
    return GSTDemoXMLValidation(
        company=document.company,
        vouchers=document.vouchers,
        voucher_count=len(document.vouchers),
        sales_count=sum(v.voucher_type == "Sales" for v in document.vouchers),
        purchase_count=sum(v.voucher_type == "Purchase" for v in document.vouchers),
        sales_taxable_value=sum((v.taxable_value for v in document.vouchers if v.voucher_type == "Sales"), Decimal("0")),
        purchase_taxable_value=sum((v.taxable_value for v in document.vouchers if v.voucher_type == "Purchase"), Decimal("0")),
        taxable_value=sum((v.taxable_value for v in document.vouchers), Decimal("0")),
        tax_total=sum((t.amount for v in document.vouchers for t in v.tax_breakdown), Decimal("0")),
        tax_by_component=component_totals,
        invoice_total=sum((v.invoice_total for v in document.vouchers), Decimal("0")),
    )


@router.post("/xml/export", response_class=Response)
async def export_demo_xml_file(body: GSTDemoXMLIn, ctx: CompanyContext = Depends(get_company_upload_access)):
    try:
        document = parse_demo_xml(body.xml)
        xml = export_demo_xml(document)
    except (GSTDemoXMLError, ValueError) as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    return Response(
        content=xml,
        media_type="application/xml",
        headers={"Content-Disposition": 'attachment; filename="tallyentry-gst-demo.xml"'},
    )
