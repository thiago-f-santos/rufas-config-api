import json
import logging
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from rufas_config_api import __version__
from rufas_config_api.api import health, inputs, scenarios, soils
from rufas_config_api.config import Settings
from rufas_config_api.domain.soil import SoilProfileDomain
from rufas_config_api.errors.handlers import register_error_handlers
from rufas_config_api.providers.municipality import (
    InMemoryMunicipalityResolver,
    PostgresMunicipalityResolver,
)
from rufas_config_api.providers.municipality.seed import Municipality, load_municipalities
from rufas_config_api.providers.soil.adapters.postgres import PostgresSoilRepository
from rufas_config_api.providers.soil.adapters.sqlite_memory import SqliteMemorySoilRepository
from rufas_config_api.providers.soil.catalog import SoilCatalog
from rufas_config_api.providers.soil.service import SoilService

logger = logging.getLogger(__name__)


async def _populate_memory_repo_from_catalog(
    repo: SqliteMemorySoilRepository, catalog_path: Path
) -> None:
    if not catalog_path.is_file():
        return
    conn = sqlite3.connect(f"{catalog_path.resolve().as_uri()}?mode=ro", uri=True)
    try:
        meta_rows = dict(conn.execute("SELECT key, value FROM meta").fetchall())
        region = meta_rows.get("coverage_region", "GO_DF")
        coverage_rows = conn.execute("SELECT h3_cell FROM coverage").fetchall()
        cells = [r[0] for r in coverage_rows]
        await repo.add_coverage_cells(cells, region=region)

        profile_rows = conn.execute(
            "SELECT id, latitude, longitude, h3_cell, soil_json, provenance_json FROM profiles"
        ).fetchall()
        for pid, lat, lon, cell, s_json, prov_json in profile_rows:
            soil_data = json.loads(s_json)
            provenance = json.loads(prov_json)
            profile = SoilProfileDomain(
                id=pid,
                name=pid,
                latitude=float(lat),
                longitude=float(lon),
                h3_cell=cell,
                soil_data=soil_data,
                provenance=provenance,
            )
            await repo.save_profile(profile)
            await repo.map_cell_to_profile(cell, pid)
    finally:
        conn.close()


def _uses_sqlite(database_url: str) -> bool:
    return database_url.startswith("sqlite") or database_url == ":memory:"


def _load_municipalities(path: Path) -> list[Municipality]:
    if not path.is_file():
        logger.warning("Municipality seed %s not found; region_code will not be resolved", path)
        return []
    return load_municipalities(path)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Open soil and municipality services; keep preset state, remove what it created."""
    settings: Settings = app.state.settings
    use_sqlite = _uses_sqlite(settings.database_url)
    need_soil = getattr(app.state, "soil_service", None) is None
    need_resolver = getattr(app.state, "municipality_resolver", None) is None
    need_names = getattr(app.state, "municipality_names", None) is None
    created: list[str] = []
    soil_catalog = None
    engine = None
    repo = None

    def put(name: str, value: object) -> None:
        setattr(app.state, name, value)
        created.append(name)

    try:
        if settings.soil_catalog_path.is_file():
            soil_catalog = SoilCatalog.open(settings.soil_catalog_path)
        session_factory: async_sessionmaker[AsyncSession] | None = None
        if not use_sqlite and (need_soil or need_resolver):
            engine = create_async_engine(settings.database_url, echo=False)
            session_factory = async_sessionmaker(
                engine, expire_on_commit=False, class_=AsyncSession
            )

        if need_soil:
            if session_factory is None:
                repo = SqliteMemorySoilRepository()
                repo.init_db()
                await _populate_memory_repo_from_catalog(repo, settings.soil_catalog_path)
            else:
                repo = PostgresSoilRepository(session_factory)
            put("soil_repository", repo)
            put(
                "soil_service",
                SoilService(
                    repo,
                    max_distance_km=settings.soil_max_distance_km,
                    warning_distance_km=settings.soil_warning_distance_km,
                ),
            )

        municipalities = (
            _load_municipalities(settings.municipality_seed_path)
            if need_names or (need_resolver and session_factory is None)
            else []
        )
        if need_resolver:
            put(
                "municipality_resolver",
                InMemoryMunicipalityResolver(municipalities)
                if session_factory is None
                else PostgresMunicipalityResolver(session_factory),
            )
        if need_names:
            put("municipality_names", {m.code: m.name for m in municipalities})

        async with httpx.AsyncClient() as http_client:
            app.state.soil_catalog = soil_catalog
            app.state.http_client = http_client
            yield
    finally:
        for name in created:
            delattr(app.state, name)
        if soil_catalog is not None:
            soil_catalog.close()
        if repo is not None and hasattr(repo, "close"):
            repo.close()
        if engine is not None:
            await engine.dispose()


def create_app(settings: Settings | None = None) -> FastAPI:
    app = FastAPI(title="RuFaS Config API", version=__version__, lifespan=lifespan)
    app.state.settings = settings or Settings()
    register_error_handlers(app)
    app.include_router(health.router)
    app.include_router(inputs.router)
    app.include_router(scenarios.router)
    app.include_router(soils.router)
    return app


app = create_app()
