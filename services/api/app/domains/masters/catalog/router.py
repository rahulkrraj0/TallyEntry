"""GET list / GET one / POST create / PATCH update / DELETE for Catalog Masters."""

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from app.core.dependencies import CompanyContext, get_company_context
from app.domains.masters.catalog import service
from app.domains.masters.catalog.schemas import MasterCreate, MasterUpdate, Page
from app.domains.shared.mutations import MutationResult, mutation_response

router = APIRouter(prefix="/companies")

_TAGS = {
    "groups": "Groups",
    "stock-groups": "Stock Groups",
    "stock-categories": "Stock Categories",
    "stock-items": "Stock Items",
    "units": "Units",
    "godowns": "Godowns",
    "cost-centres": "Cost Centres",
    "cost-categories": "Cost Categories",
    "voucher-types": "Voucher Types",
}


def _register(segment: str) -> None:
    _, _, model = service.CATALOG[segment]

    async def list_endpoint(
        search: str | None = Query(None, max_length=200, description="Case-insensitive name contains"),
        parent: str | None = Query(None, max_length=255, description="Exact parent name"),
        limit: int = Query(200, ge=1, le=1000),
        offset: int = Query(0, ge=0),
        ctx: CompanyContext = Depends(get_company_context),
    ):
        return await service.list_page(ctx, segment, search=search, parent=parent, limit=limit, offset=offset)

    async def get_endpoint(name: str, ctx: CompanyContext = Depends(get_company_context)):
        return await service.get_one(ctx, segment, name)

    name_clean = segment.replace("-", "_")
    list_endpoint.__name__ = f"list_{name_clean}"
    get_endpoint.__name__ = f"get_{name_clean}"
    router.add_api_route(f"/{{company_id}}/{segment}", list_endpoint, methods=["GET"], response_model=Page[model], tags=[_TAGS[segment]])
    # {name:path} so a master whose name contains "/" (e.g. "Branch / Divisions") can still be fetched.
    router.add_api_route(f"/{{company_id}}/{segment}/{{name:path}}", get_endpoint, methods=["GET"], response_model=model, tags=[_TAGS[segment]])

    if segment in service.SEGMENT_ACTIONS or segment in service.CREATE_ONLY_SEGMENT_ACTIONS:
        async def create_endpoint(data: MasterCreate, response: Response, ctx: CompanyContext = Depends(get_company_context)):
            job = await service.create_master(ctx, segment, data.model_dump(mode="json"))
            return mutation_response(job, response)

        create_endpoint.__name__ = f"create_{name_clean}"
        router.add_api_route(f"/{{company_id}}/{segment}", create_endpoint, methods=["POST"], response_model=MutationResult, tags=[_TAGS[segment]])

        if segment in service.SEGMENT_ACTIONS:
            async def update_endpoint(name: str, data: MasterUpdate, response: Response, ctx: CompanyContext = Depends(get_company_context)):
                changes = data.model_dump(mode="json", exclude_unset=True)
                if not changes:
                    raise HTTPException(status.HTTP_400_BAD_REQUEST, "No fields to update")
                job = await service.update_master(ctx, segment, name, changes)
                return mutation_response(job, response)

            async def delete_endpoint(name: str, response: Response, ctx: CompanyContext = Depends(get_company_context)):
                job = await service.delete_master(ctx, segment, name)
                return mutation_response(job, response)

            update_endpoint.__name__ = f"update_{name_clean}"
            delete_endpoint.__name__ = f"delete_{name_clean}"
            router.add_api_route(f"/{{company_id}}/{segment}/{{name:path}}", update_endpoint, methods=["PATCH"], response_model=MutationResult, tags=[_TAGS[segment]])
            router.add_api_route(f"/{{company_id}}/{segment}/{{name:path}}", delete_endpoint, methods=["DELETE"], response_model=MutationResult, tags=[_TAGS[segment]])


for _segment in service.CATALOG:
    _register(_segment)
