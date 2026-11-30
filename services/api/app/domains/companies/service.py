import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.companies.models import TallyCompany
from app.domains.companies.schemas import CompanyUpdate, DiscoveredCompany, GST_STATES
from app.domains.connectors.models import Connector
from app.websocket.dispatcher import execute_connector_command
from app.websocket.manager import manager
from app.websocket.protocol import ACTION_COMPANY_DISCOVER


class DiscoveryResponseError(Exception):
    """The connector's discovery response did not have the expected shape."""


async def get_only_active_connector(session: AsyncSession, organization_id: uuid.UUID) -> Connector | None:
    connectors = (
        await session.execute(
            select(Connector)
            .where(Connector.organization_id == organization_id, Connector.revoked_at.is_(None))
            .limit(2)
        )
    ).scalars().all()
    return connectors[0] if len(connectors) == 1 else None


async def discover_companies(session: AsyncSession, connector: Connector) -> list[TallyCompany]:
    """Ask the connector for its Tally companies and upsert them by Tally GUID."""
    response = await execute_connector_command(
        str(connector.id), "", ACTION_COMPANY_DISCOVER, {}
    )

    # Assumes payload.companies. Adjust ConnectorAdapter.from_connector to
    # normalize the real .NET response into this shape.
    try:
        discovered = [DiscoveredCompany.model_validate(c) for c in response["payload"]["companies"]]
    except (KeyError, TypeError, ValueError) as exc:
        raise DiscoveryResponseError(f"unexpected discovery response: {exc}") from exc

    now = datetime.now(timezone.utc)
    existing = {
        c.tally_guid: c
        for c in (
            await session.execute(
                select(TallyCompany).where(TallyCompany.organization_id == connector.organization_id)
            )
        ).scalars()
    }

    results: list[TallyCompany] = []
    for item in discovered:
        company = existing.get(item.tally_guid)
        if company is None:
            company = TallyCompany(
                organization_id=connector.organization_id,
                connector_id=connector.id,
                tally_guid=item.tally_guid,
                name=item.name,
            )
            session.add(company)
        company.connector_id = connector.id
        company.name = item.name
        company.tally_version = item.tally_version
        company.financial_year_start = item.financial_year_start
        company.financial_year_end = item.financial_year_end
        company.last_discovered_at = now
        results.append(company)

    await session.commit()
    return results


async def list_companies(session: AsyncSession, organization_id: uuid.UUID) -> list[TallyCompany]:
    result = await session.execute(
        select(TallyCompany).where(TallyCompany.organization_id == organization_id).order_by(TallyCompany.name)
    )
    companies = list(result.scalars())
    sole_connector = await get_only_active_connector(session, organization_id)
    if sole_connector is not None:
        reassigned = False
        for company in companies:
            if company.connector_id != sole_connector.id:
                company.connector_id = sole_connector.id
                reassigned = True
        if reassigned:
            await session.commit()

    connector_ids = {company.connector_id for company in companies}
    if not connector_ids:
        return []

    connectors = (
        await session.execute(select(Connector).where(Connector.id.in_(connector_ids)))
    ).scalars()
    open_by_connector: dict[uuid.UUID, set[str]] = {}
    for connector in connectors:
        info = connector.device_info
        if not manager.is_online(str(connector.id)) or not isinstance(info, dict):
            continue
        active = info.get("active_companies")
        if isinstance(active, list):
            open_by_connector[connector.id] = {
                item["company_guid"]
                for item in active
                if isinstance(item, dict) and isinstance(item.get("company_guid"), str)
            }

    return [
        company
        for company in companies
        if company.connector_id not in open_by_connector
        or company.tally_guid in open_by_connector[company.connector_id]
    ]


async def get_company(session: AsyncSession, company_id: uuid.UUID, organization_id: uuid.UUID) -> TallyCompany | None:
    result = await session.execute(
        select(TallyCompany).where(
            TallyCompany.id == company_id,
            TallyCompany.organization_id == organization_id,
        )
    )
    return result.scalar_one_or_none()


async def delete_company(session: AsyncSession, company_id: uuid.UUID, organization_id: uuid.UUID) -> bool:
    company = await get_company(session, company_id, organization_id)
    if not company:
        return False
    await session.delete(company)
    await session.commit()
    return True


async def update_company_label(
    session: AsyncSession, company_id: uuid.UUID, organization_id: uuid.UUID, body: CompanyUpdate
) -> TallyCompany | None:
    company = await get_company(session, company_id, organization_id)
    if company is None:
        return None
    fields = body.model_fields_set
    if "display_name" in fields:
        company.display_name = (body.display_name or "").strip() or None
    for field in ("gstin", "gst_state", "gst_registration_type"):
        if field in fields:
            setattr(company, field, getattr(body, field))
    if company.gstin:
        if not company.gst_state:
            raise ValueError("Company state is required when a GSTIN is set")
        if GST_STATES.get(company.gstin[:2]) != company.gst_state:
            raise ValueError("GSTIN state code does not match the selected company state")
    if company.gst_registration_type in {"Regular", "Composition", "SEZ"} and not company.gstin:
        raise ValueError("GSTIN is required for this registration type")
    await session.commit()
    await session.refresh(company)
    return company
