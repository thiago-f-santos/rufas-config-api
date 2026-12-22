import json
import os
import random
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import insert, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from rufas_config_api.config import Settings
from rufas_config_api.domain.query import Location
from rufas_config_api.providers.municipality import (
    InMemoryMunicipalityResolver,
    MunicipalityResolver,
    PostgresMunicipalityResolver,
)
from rufas_config_api.providers.municipality.adapters.postgres import geom_from_geojson
from rufas_config_api.providers.municipality.models import Base, MunicipalityModel
from rufas_config_api.providers.municipality.seed import (
    DEFAULT_SEED_PATH,
    feature_rows,
    load_municipalities,
)

# ============================================================================
# Unit tests (no database)
# ============================================================================


def test_model_schema() -> None:
    table = MunicipalityModel.__table__
    assert table.name == "municipalities"
    assert table.columns["code"].primary_key is True
    assert table.columns["name"].nullable is False
    assert table.columns["uf"].nullable is False
    geom_type = table.columns["geom"].type
    assert geom_type.geometry_type == "MULTIPOLYGON"
    assert geom_type.srid == 4326
    # Same index names as migration 0003, so create_all and the migration agree.
    assert {index.name for index in table.indexes} == {
        "idx_municipalities_uf",
        "idx_municipalities_geom",
    }


def test_conforms_to_protocol() -> None:
    resolver = PostgresMunicipalityResolver(MagicMock(spec=async_sessionmaker))
    assert isinstance(resolver, MunicipalityResolver)


def test_resolve_statement_compilation() -> None:
    stmt = PostgresMunicipalityResolver.build_resolve_statement(Location(-16.6869, -49.2648))
    compiled = stmt.compile(dialect=postgresql.dialect())
    sql = str(compiled)

    assert "ST_Covers(municipalities.geom" in sql
    # No ORDER BY/LIMIT: they could steer the planner to the primary key instead of the
    # GiST index; the (at most few) matches are reduced to the lowest code in Python.
    assert "ORDER BY" not in sql
    assert "LIMIT" not in sql
    # Point is built as (longitude, latitude), SRID 4326.
    assert (
        "ST_SetSRID(ST_MakePoint(%(ST_MakePoint_1)s, %(ST_MakePoint_2)s), %(ST_SetSRID_1)s" in sql
    )
    assert compiled.params["ST_MakePoint_1"] == -49.2648
    assert compiled.params["ST_MakePoint_2"] == -16.6869
    assert compiled.params["ST_SetSRID_1"] == 4326


async def test_resolve_with_mocked_session() -> None:
    session = AsyncMock(spec=AsyncSession)
    factory = MagicMock()
    factory.return_value.__aenter__.return_value = session
    result = MagicMock()
    session.execute.return_value = result
    resolver = PostgresMunicipalityResolver(factory)

    result.scalars.return_value.all.return_value = [5208707]
    assert await resolver.resolve(Location(-16.6869, -49.2648)) == 5208707

    # Shared border: lowest code wins.
    result.scalars.return_value.all.return_value = [5300108, 5208004]
    assert await resolver.resolve(Location(-15.5, -47.4)) == 5208004

    result.scalars.return_value.all.return_value = []
    assert await resolver.resolve(Location(-12.97, -38.50)) is None


def test_geom_from_geojson_compilation() -> None:
    sql = str(geom_from_geojson('{"type":"MultiPolygon"}').compile(dialect=postgresql.dialect()))
    assert "ST_Multi(ST_SetSRID(ST_GeomFromGeoJSON(" in sql


def test_feature_rows_serialise_geometry() -> None:
    rows = feature_rows(DEFAULT_SEED_PATH)
    assert len(rows) == 247
    goiania = next(row for row in rows if row["code"] == 5208707)
    assert goiania["name"] == "Goiânia"
    assert goiania["uf"] == "GO"
    assert '"type":"MultiPolygon"' in goiania["geojson"]


# ============================================================================
# Integration tests (need PostgreSQL/PostGIS; skipped otherwise)
# ============================================================================


TEST_SCHEMA = "test_municipality_resolver"


@pytest.fixture
async def pg_engine() -> AsyncIterator[AsyncEngine]:
    """Engine whose tables live in a throwaway schema.

    ``search_path`` puts ``TEST_SCHEMA`` first, so ``create_all`` and the resolver's
    unqualified ``municipalities`` never touch the table created by migration 0003.
    """
    database_url = os.environ.get("DATABASE_URL", Settings().database_url)
    try:
        engine = create_async_engine(
            database_url,
            echo=False,
            connect_args={"server_settings": {"search_path": f"{TEST_SCHEMA},public"}},
        )
        async with engine.begin() as conn:
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS postgis SCHEMA public;"))
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {TEST_SCHEMA} CASCADE;"))
            await conn.execute(text(f"CREATE SCHEMA {TEST_SCHEMA};"))
            # Explicit schema: create_all would otherwise see public.municipalities (from
            # migration 0003) through search_path and skip creating the test table.
            test_conn = await conn.execution_options(schema_translate_map={None: TEST_SCHEMA})
            await test_conn.run_sync(Base.metadata.create_all)
    except Exception as exc:
        pytest.skip(f"PostgreSQL/PostGIS not available: {exc}")

    yield engine

    try:
        async with engine.begin() as conn:
            await conn.execute(text(f"DROP SCHEMA IF EXISTS {TEST_SCHEMA} CASCADE;"))
        await engine.dispose()
    except Exception:
        pass


async def _insert(engine: AsyncEngine, rows: list[dict[str, Any]]) -> None:
    async with engine.begin() as conn:
        for row in rows:
            await conn.execute(
                insert(MunicipalityModel).values(
                    code=row["code"],
                    name=row["name"],
                    uf=row["uf"],
                    geom=geom_from_geojson(row["geojson"]),
                )
            )


@pytest.fixture
async def pg_session_factory(pg_engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    await _insert(pg_engine, feature_rows(DEFAULT_SEED_PATH))
    return async_sessionmaker(pg_engine, expire_on_commit=False, class_=AsyncSession)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("latitude", "longitude", "expected"),
    [
        pytest.param(-16.6869, -49.2648, 5208707, id="goiania"),
        pytest.param(-15.7939, -47.8828, 5300108, id="brasilia"),
        pytest.param(-16.36, -49.49, 5210000, id="inhumas"),
        pytest.param(-12.97, -38.50, None, id="salvador-ba"),
        pytest.param(-20.0, -30.0, None, id="atlantic-ocean"),
    ],
)
async def test_postgres_resolve_real_seed(
    pg_session_factory: async_sessionmaker[AsyncSession],
    latitude: float,
    longitude: float,
    expected: int | None,
) -> None:
    resolver = PostgresMunicipalityResolver(pg_session_factory)
    assert await resolver.resolve(Location(latitude, longitude)) == expected


@pytest.mark.integration
async def test_postgres_seed_geometries_are_valid(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with pg_session_factory() as session:
        invalid = await session.scalar(
            text("SELECT count(*) FROM municipalities WHERE NOT ST_IsValid(geom)")
        )
        total = await session.scalar(text("SELECT count(*) FROM municipalities"))
    assert (total, invalid) == (247, 0)


def _square_row(code: int, x0: float, x1: float) -> dict[str, Any]:
    ring = [[x0, 0.0], [x1, 0.0], [x1, 1.0], [x0, 1.0], [x0, 0.0]]
    return {
        "code": code,
        "name": str(code),
        "uf": "XX",
        "geojson": json.dumps({"type": "Polygon", "coordinates": [ring]}),
    }


@pytest.mark.integration
async def test_postgres_shared_boundary_resolves_to_lowest_code(pg_engine: AsyncEngine) -> None:
    await _insert(pg_engine, [_square_row(2222222, 1.0, 2.0), _square_row(1111111, 0.0, 1.0)])
    resolver = PostgresMunicipalityResolver(async_sessionmaker(pg_engine, class_=AsyncSession))

    assert await resolver.resolve(Location(latitude=0.5, longitude=1.0)) == 1111111
    assert await resolver.resolve(Location(latitude=0.5, longitude=1.5)) == 2222222
    assert await resolver.resolve(Location(latitude=0.5, longitude=2.5)) is None


def _random_points(count: int) -> list[Location]:
    rnd = random.Random(20261222)
    return [Location(rnd.uniform(-19.6, -12.3), rnd.uniform(-53.3, -45.9)) for _ in range(count)]


@pytest.mark.integration
async def test_postgres_and_memory_resolvers_agree(
    pg_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    municipalities = load_municipalities(DEFAULT_SEED_PATH)
    memory = InMemoryMunicipalityResolver(municipalities)
    postgres = PostgresMunicipalityResolver(pg_session_factory)

    # Interior/exterior random points and real vertices (shared vertices hit 2+
    # municipalities): identical answers, including the lowest-code tie-break.
    exact = _random_points(400)
    exact += [
        Location(m.geometry.polygons[0][0][0][1], m.geometry.polygons[0][0][0][0])
        for m in municipalities
    ]
    disagreements = []
    for location in exact:
        expected, actual = await memory.resolve(location), await postgres.resolve(location)
        if expected != actual:
            disagreements.append((location, expected, actual))
    assert disagreements == []

    # Edge midpoints are computed in floating point and land ~1e-15 degrees off the
    # edge: the in-memory test (absolute tolerance 1e-12) may see both neighbours while
    # PostGIS's exact predicate sees one (or none, on the outer GO/DF border). Both are
    # right at that scale, so PostGIS must answer None or one of the municipalities the
    # in-memory geometry says covers the point, and resolve the vast majority.
    resolved = 0
    for m in municipalities:
        outer = m.geometry.polygons[0][0]
        (x1, y1), (x2, y2) = outer[len(outer) // 2], outer[len(outer) // 2 + 1]
        location = Location(latitude=(y1 + y2) / 2, longitude=(x1 + x2) / 2)
        candidates = {
            c.code
            for c in municipalities
            if c.geometry.covers(location.longitude, location.latitude)
        }
        assert m.code in candidates
        actual = await postgres.resolve(location)
        assert actual is None or actual in candidates
        resolved += actual is not None
    assert resolved >= 0.9 * len(municipalities)
