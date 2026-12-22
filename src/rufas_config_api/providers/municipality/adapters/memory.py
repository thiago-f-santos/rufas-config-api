from pathlib import Path
from typing import Self

from rufas_config_api.domain.query import Location
from rufas_config_api.providers.municipality.seed import (
    DEFAULT_SEED_PATH,
    Municipality,
    load_municipalities,
)


class InMemoryMunicipalityResolver:
    """In-memory lookup (no PostGIS); same rules as ``PostgresMunicipalityResolver``."""

    def __init__(self, municipalities: list[Municipality]) -> None:
        self._municipalities = sorted(municipalities, key=lambda m: m.code)

    @classmethod
    def from_geojson(cls, path: Path = DEFAULT_SEED_PATH) -> Self:
        return cls(load_municipalities(path))

    @property
    def count(self) -> int:
        """Number of municipalities loaded."""
        return len(self._municipalities)

    async def resolve(self, location: Location) -> int | None:
        for municipality in self._municipalities:
            if municipality.geometry.covers(location.longitude, location.latitude):
                return municipality.code
        return None
