import asyncio
import importlib.util
import io
import os
from pathlib import Path

import h3
import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from alembic import command, context
from rufas_config_api.config import Settings


def test_alembic_configuration_files_exist():
    """Verify that alembic.ini, alembic/env.py, and script.py.mako exist."""
    root_dir = Path(__file__).resolve().parents[1]
    alembic_ini = root_dir / "alembic.ini"
    env_py = root_dir / "alembic" / "env.py"
    script_mako = root_dir / "alembic" / "script.py.mako"

    assert alembic_ini.is_file(), "alembic.ini must exist in project root"
    assert env_py.is_file(), "alembic/env.py must exist"
    assert script_mako.is_file(), "alembic/script.py.mako must exist"

    # Verify alembic.ini points to alembic directory
    config = Config(str(alembic_ini))
    assert config.get_main_option("script_location") == "alembic"


def test_alembic_env_get_url_resolution(monkeypatch):
    """Verify get_url honors config.get_main_option('sqlalchemy.url') before Settings()."""
    root_dir = Path(__file__).resolve().parents[1]
    env_py = root_dir / "alembic" / "env.py"

    spec = importlib.util.spec_from_file_location("env_test_module", env_py)
    assert spec is not None and spec.loader is not None
    env_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(env_module)

    # 1. When config has sqlalchemy.url set, it takes precedence
    cfg_with_url = Config()
    cfg_with_url.set_main_option("sqlalchemy.url", "postgresql+asyncpg://custom:5432/custom_db")
    monkeypatch.setattr(context, "config", cfg_with_url, raising=False)
    monkeypatch.setattr(env_module, "config", cfg_with_url)
    assert env_module.get_url() == "postgresql+asyncpg://custom:5432/custom_db"

    # 2. When config has no sqlalchemy.url, falls back to Settings().database_url
    cfg_empty = Config()
    monkeypatch.setattr(context, "config", cfg_empty, raising=False)
    monkeypatch.setattr(env_module, "config", cfg_empty)
    assert env_module.get_url() == Settings().database_url

    # 3. When loading alembic.ini with DATABASE_URL set in env, it honors DATABASE_URL
    custom_env_url = "postgresql+asyncpg://remote_user:remote_pw@db_host:5432/rufas_prod"
    monkeypatch.setenv("DATABASE_URL", custom_env_url)
    alembic_ini = root_dir / "alembic.ini"
    cfg_ini = Config(str(alembic_ini))
    monkeypatch.setattr(context, "config", cfg_ini, raising=False)
    monkeypatch.setattr(env_module, "config", cfg_ini)
    assert env_module.get_url() == custom_env_url


def test_migration_revision_chain():
    """Verify revision chain ('0001' -> '0002' -> '0003') and down_revision continuity."""
    root_dir = Path(__file__).resolve().parents[1]
    alembic_ini = root_dir / "alembic.ini"
    config = Config(str(alembic_ini))
    script_dir = ScriptDirectory.from_config(config)

    heads = script_dir.get_heads()
    assert heads == ["0003"], f"Expected single head '0003', got {heads}"

    rev_0003 = script_dir.get_revision("0003")
    assert rev_0003 is not None
    assert rev_0003.down_revision == "0002"

    rev_0002 = script_dir.get_revision("0002")
    assert rev_0002 is not None
    assert rev_0002.revision == "0002"
    assert rev_0002.down_revision == "0001"

    rev_0001 = script_dir.get_revision("0001")
    assert rev_0001 is not None
    assert rev_0001.revision == "0001"
    assert rev_0001.down_revision is None

    # Walk from head down to base
    chain = [rev.revision for rev in script_dir.walk_revisions(base="base", head="0003")]
    assert chain == ["0003", "0002", "0001"], f"Unexpected revision chain: {chain}"


def test_v0_coverage_seed_parser():
    """Verify the seed parser can read and parse the v0 coverage file."""
    root_dir = Path(__file__).resolve().parents[1]
    alembic_ini = root_dir / "alembic.ini"
    config = Config(str(alembic_ini))
    script_dir = ScriptDirectory.from_config(config)

    rev_0002 = script_dir.get_revision("0002")
    assert rev_0002 is not None
    module = rev_0002.module
    assert hasattr(module, "load_v0_coverage"), "0002 migration must export load_v0_coverage"

    coverage_rows = module.load_v0_coverage()
    assert len(coverage_rows) == 9075
    for row in coverage_rows:
        assert "h3_cell" in row
        assert "region" in row
        assert row["region"] == "GO+DF"
        assert len(row["h3_cell"]) == 15
        assert h3.is_valid_cell(row["h3_cell"])


def test_v0_profiles_seed_parser():
    """Verify the seed parser can read and parse all 16 v0 soil profiles."""
    root_dir = Path(__file__).resolve().parents[1]
    alembic_ini = root_dir / "alembic.ini"
    config = Config(str(alembic_ini))
    script_dir = ScriptDirectory.from_config(config)

    rev_0002 = script_dir.get_revision("0002")
    assert rev_0002 is not None
    module = rev_0002.module
    assert hasattr(module, "load_v0_profiles"), "0002 migration must export load_v0_profiles"

    profiles = module.load_v0_profiles()
    assert len(profiles) == 16

    coverage_cells = {row["h3_cell"] for row in module.load_v0_coverage()}
    seen_ids = set()
    seen_cells = set()

    for p in profiles:
        assert p.get("id")
        assert p.get("name")
        assert "latitude" in p
        assert "longitude" in p
        assert "h3_cell" in p
        assert "soil_data" in p
        assert "provenance" in p

        assert p["id"] not in seen_ids, f"Duplicate profile id: {p['id']}"
        seen_ids.add(p["id"])

        assert p["h3_cell"] not in seen_cells, f"Duplicate h3_cell: {p['h3_cell']}"
        seen_cells.add(p["h3_cell"])

        assert h3.is_valid_cell(p["h3_cell"])
        assert p["h3_cell"] in coverage_cells, f"Profile {p['id']} cell not in coverage"

        # Check soil layers structure
        soil_data = p["soil_data"]
        assert "soil_layers" in soil_data
        assert len(soil_data["soil_layers"]) == 4

        # Check provenance location matches profile coordinates
        prov_loc = p["provenance"]["location"]
        assert prov_loc["latitude"] == pytest.approx(p["latitude"])
        assert prov_loc["longitude"] == pytest.approx(p["longitude"])


def test_municipality_seed_parser():
    """Verify 0003 parses the IBGE 2022 GO+DF municipality seed."""
    root_dir = Path(__file__).resolve().parents[1]
    config = Config(str(root_dir / "alembic.ini"))
    rev_0003 = ScriptDirectory.from_config(config).get_revision("0003")
    assert rev_0003 is not None
    rows = rev_0003.module.load_municipality_rows()
    assert len(rows) == 247
    assert {row["uf"] for row in rows} == {"GO", "DF"}
    assert len({row["code"] for row in rows}) == 247
    assert all(row["geojson"].startswith('{"type":"MultiPolygon"') for row in rows)


def test_migration_offline_sql_generation():
    """Verify Alembic offline SQL emission for 0001 and 0002 revisions."""
    root_dir = Path(__file__).resolve().parents[1]
    alembic_ini = root_dir / "alembic.ini"

    buf = io.StringIO()
    config = Config(str(alembic_ini), stdout=buf)
    config.output_buffer = buf
    command.upgrade(config, "head", sql=True)
    sql_text = buf.getvalue()

    # Verify 0001 operations in generated SQL
    assert "CREATE EXTENSION IF NOT EXISTS postgis;" in sql_text
    assert "CREATE TABLE soil_coverage" in sql_text
    assert "CREATE TABLE soil_profiles" in sql_text
    assert "CREATE TABLE soil_cell_mappings" in sql_text
    assert "idx_soil_coverage_region" in sql_text
    assert "idx_soil_profiles_h3_cell" in sql_text
    assert "idx_soil_profiles_location" in sql_text
    assert "gist" in sql_text.lower()
    assert "idx_soil_cell_mappings_profile_id" in sql_text

    # Verify 0002 operations in generated SQL
    assert "INSERT INTO soil_coverage" in sql_text
    assert "INSERT INTO soil_profiles" in sql_text
    assert "INSERT INTO soil_cell_mappings" in sql_text
    assert "ST_SetSRID" in sql_text
    assert "ST_MakePoint" in sql_text

    # Verify 0003 operations in generated SQL
    assert "CREATE TABLE municipalities" in sql_text
    assert "geometry(MULTIPOLYGON,4326)" in sql_text
    assert "idx_municipalities_geom" in sql_text
    assert sql_text.count("INSERT INTO municipalities") == 247
    assert "ST_GeomFromGeoJSON" in sql_text


async def _check_postgres_alive(url: str) -> None:
    engine = create_async_engine(url, echo=False)
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1;"))
    await engine.dispose()


@pytest.mark.integration
def test_live_migration_execution():
    """Verify running real migrations against a live Postgres database."""
    settings = Settings()
    database_url = os.environ.get("DATABASE_URL", settings.database_url)
    try:
        asyncio.run(_check_postgres_alive(database_url))
    except Exception as exc:
        pytest.skip(f"PostgreSQL/PostGIS not available: {exc}")

    root_dir = Path(__file__).resolve().parents[1]
    alembic_ini = root_dir / "alembic.ini"
    config = Config(str(alembic_ini))
    config.set_main_option("sqlalchemy.url", database_url)

    # Test upgrade head and downgrade base
    command.upgrade(config, "head")
    command.downgrade(config, "base")


def test_alembic_target_metadata_covers_soil_and_municipality_tables():
    """Autogenerate must know every table, or it proposes dropping the missing ones."""
    env_py = Path(__file__).resolve().parents[1] / "alembic" / "env.py"
    spec = importlib.util.spec_from_file_location("env_metadata_module", env_py)
    assert spec is not None and spec.loader is not None
    env_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(env_module)

    tables = {name for metadata in env_module.target_metadata for name in metadata.tables}
    assert {"municipalities", "soil_profiles"} <= tables
