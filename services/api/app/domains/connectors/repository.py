import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.connectors.models import Connector


class ConnectorRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get(self, connector_id: uuid.UUID) -> Connector | None:
        return await self.session.get(Connector, connector_id)

    async def get_by_token_hash(self, token_hash: str) -> Connector | None:
        result = await self.session.execute(select(Connector).where(Connector.token_hash == token_hash))
        return result.scalar_one_or_none()

    async def list_for_org(self, organization_id: uuid.UUID) -> list[Connector]:
        result = await self.session.execute(
            select(Connector).where(Connector.organization_id == organization_id).order_by(Connector.created_at)
        )
        return list(result.scalars())

    async def add(self, connector: Connector) -> Connector:
        self.session.add(connector)
        await self.session.commit()
        return connector

    async def touch(self, connector: Connector, device_info: dict | None = None) -> None:
        connector.last_seen_at = datetime.now(timezone.utc)
        if device_info is not None:
            connector.device_info = device_info
        await self.session.commit()
