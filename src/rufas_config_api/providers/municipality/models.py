from geoalchemy2 import Geometry, WKBElement
from sqlalchemy import Index, Integer, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Separate from the soil ``Base`` so soil test fixtures never touch this table."""


class MunicipalityModel(Base):
    """IBGE municipality boundary (created and seeded by migration 0003)."""

    __tablename__ = "municipalities"
    __table_args__ = (Index("idx_municipalities_uf", "uf"),)

    code: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    uf: Mapped[str] = mapped_column(String(2), nullable=False)
    geom: Mapped[WKBElement] = mapped_column(
        Geometry(geometry_type="MULTIPOLYGON", srid=4326, spatial_index=True), nullable=False
    )
