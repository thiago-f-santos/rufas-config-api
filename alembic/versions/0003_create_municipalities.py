"""Create and seed IBGE 2022 municipalities (GO + DF) with PostGIS boundaries.

Resolves a coordinate to the IBGE 7-digit municipality code (``region_code``)
for ``POST /scenarios`` (design 2026-12-22, sections 2.2, 3.3 and 5.7 item 5).

``alembic/env.py`` lists both the soil and the municipality model metadata as
``target_metadata``, so autogenerate does not propose dropping ``municipalities``.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-22
"""

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import geoalchemy2
import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SEED_FILE = Path("data") / "seeds" / "municipalities" / "go_df_2022.geojson"


def get_municipality_seed_path() -> Path:
    """Locate the municipality seed (project root first, then working directory)."""
    base = Path(__file__).resolve().parents[2] / SEED_FILE
    if base.exists():
        return base
    cwd_base = Path.cwd() / SEED_FILE
    if cwd_base.exists():
        return cwd_base
    raise FileNotFoundError(f"Municipality seed not found at {base} or {cwd_base}")


def load_municipality_rows(seed_path: Path | None = None) -> list[dict[str, Any]]:
    """Parse the GeoJSON seed into rows with the geometry as a compact GeoJSON string.

    Intentionally duplicates ``providers.municipality.seed.feature_rows``: migrations stay
    self-contained (like 0002) so later application changes cannot alter this revision.
    """
    if seed_path is None:
        seed_path = get_municipality_seed_path()
    with open(seed_path, encoding="utf-8") as f:
        collection = json.load(f)
    return [
        {
            "code": int(feature["properties"]["code"]),
            "name": str(feature["properties"]["name"]),
            "uf": str(feature["properties"]["uf"]),
            "geojson": json.dumps(feature["geometry"], separators=(",", ":")),
        }
        for feature in collection["features"]
    ]


def upgrade() -> None:
    op.create_table(
        "municipalities",
        sa.Column("code", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("uf", sa.String(length=2), nullable=False),
        sa.Column(
            "geom",
            geoalchemy2.Geometry(geometry_type="MULTIPOLYGON", srid=4326, spatial_index=False),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("code"),
    )
    op.create_index("idx_municipalities_uf", "municipalities", ["uf"])
    op.create_index(
        "idx_municipalities_geom",
        "municipalities",
        ["geom"],
        postgresql_using="gist",
    )

    table = sa.table(
        "municipalities",
        sa.column("code", sa.Integer),
        sa.column("name", sa.String),
        sa.column("uf", sa.String),
        sa.column("geom", geoalchemy2.Geometry),
    )
    for row in load_municipality_rows():
        geom = sa.func.ST_Multi(
            sa.func.ST_SetSRID(sa.func.ST_GeomFromGeoJSON(row["geojson"]), 4326)
        )
        op.execute(
            sa.insert(table).values(code=row["code"], name=row["name"], uf=row["uf"], geom=geom)
        )


def downgrade() -> None:
    op.drop_index("idx_municipalities_geom", table_name="municipalities", postgresql_using="gist")
    op.drop_index("idx_municipalities_uf", table_name="municipalities")
    op.drop_table("municipalities")
