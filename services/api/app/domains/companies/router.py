import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.core.dependencies import get_current_user, require_admin
from app.core.security import CurrentUser
from app.domains.companies import service
from app.domains.companies.schemas import CompanyConnectorUpdate, CompanyResponse, CompanyUpdate
from app.domains.connectors.models import Connector
from app.websocket.dispatcher import ConnectorCommandFailed
from app.websocket.manager import CommandUncertain, ConnectorOffline

router = APIRouter(tags=["Companies"])


@router.get("/companies", response_model=list[CompanyResponse])
async def list_companies(
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    return await service.list_companies(session, uuid.UUID(user.organization_id))


@router.get("/companies/{company_id}", response_model=CompanyResponse)
async def get_company(
    company_id: uuid.UUID,
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    company = await service.get_company(session, company_id, uuid.UUID(user.organization_id))
    if not company:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Company not found")
    return company


@router.delete("/companies/{company_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_company(
    company_id: uuid.UUID,
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    deleted = await service.delete_company(session, company_id, uuid.UUID(user.organization_id))
    if not deleted:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Company not found")


@router.patch("/companies/{company_id}", response_model=CompanyResponse)
async def update_company(
    company_id: uuid.UUID,
    body: CompanyUpdate,
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    try:
        company = await service.update_company_label(session, company_id, uuid.UUID(user.organization_id), body)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc)) from exc
    if not company:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Company not found")
    return company


@router.patch("/companies/{company_id}/connector", response_model=CompanyResponse)
async def assign_company_connector(
    company_id: uuid.UUID,
    body: CompanyConnectorUpdate,
    user: CurrentUser = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    company = await service.get_company(session, company_id, uuid.UUID(user.organization_id))
    if company is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Company not found")

    connector = await session.get(Connector, body.connector_id)
    if connector is None or connector.organization_id != uuid.UUID(user.organization_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Connector not found")
    if connector.revoked_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Connector has been revoked")

    company.connector_id = connector.id
    await session.commit()
    await session.refresh(company)
    return company



@router.post("/connectors/{connector_id}/companies/discover", response_model=list[CompanyResponse])
async def discover_companies(
    connector_id: uuid.UUID,
    user: CurrentUser = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    connector = await session.get(Connector, connector_id)
    # 404 (not 403) so other organizations' connectors are not revealed.
    if connector is None or str(connector.organization_id) != user.organization_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Connector not found")
    if connector.revoked_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Connector has been revoked")

    try:
        return await service.discover_companies(session, connector)
    except ConnectorOffline:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Connector is offline")
    except CommandUncertain as exc:
        raise HTTPException(status.HTTP_504_GATEWAY_TIMEOUT, f"Connector did not respond: {exc.reason}")
    except ConnectorCommandFailed as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, exc.message)
    except service.DiscoveryResponseError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc))
