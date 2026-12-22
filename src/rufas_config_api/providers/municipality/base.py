"""Location -> IBGE municipality code."""

from typing import Protocol, runtime_checkable

from rufas_config_api.domain.query import Location


@runtime_checkable
class MunicipalityResolver(Protocol):
    async def resolve(self, location: Location) -> int | None:
        """IBGE 7-digit code of the municipality containing ``location``, or ``None``."""
        ...
