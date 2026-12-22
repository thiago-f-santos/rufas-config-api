from typing import Any

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.sql import Select

from rufas_config_api.domain.query import Location
from rufas_config_api.providers.municipality.models import MunicipalityModel

SRID = 4326


def geom_from_geojson(geojson: str) -> ColumnElement[Any]:
    """SQL expression turning a GeoJSON (Multi)Polygon into ``MULTIPOLYGON`` SRID 4326."""
    return func.ST_Multi(func.ST_SetSRID(func.ST_GeomFromGeoJSON(geojson), SRID))


class PostgresMunicipalityResolver:
    """``ST_Covers`` lookup; on a shared border the lowest code wins (as in memory)."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    @staticmethod
    def build_resolve_statement(location: Location) -> Select[tuple[int]]:
        # No ORDER BY ... LIMIT 1, which can make the planner skip the GiST index.
        point = func.ST_SetSRID(func.ST_MakePoint(location.longitude, location.latitude), SRID)
        return select(MunicipalityModel.code).where(func.ST_Covers(MunicipalityModel.geom, point))

    async def resolve(self, location: Location) -> int | None:
        stmt = self.build_resolve_statement(location)
        async with self._session_factory() as session:
            result = await session.execute(stmt)
            return min(result.scalars().all(), default=None)
