"""Farm described by the form, already validated: fractions in [0, 1], areas in hectares."""

from dataclasses import dataclass

from rufas_config_api.domain.query import Location, Period

PARITY_CLASSES = 5


@dataclass(frozen=True, slots=True)
class FieldSpec:
    area_ha: float


@dataclass(frozen=True, slots=True)
class HerdSpec:
    lactating_cows: int
    calves: int
    milking_fraction: float
    """Fraction of cows in milk on day 1 (RuFaS ``milking_cow_fraction``)."""
    parity_fractions: tuple[float, float, float, float, float]
    """Parity 1, 2, 3, 4 and 5+."""
    milkings_per_day: int
    annual_milk_yield_per_cow_kg: float | None = None
    """Per cow, as asked in the form."""


@dataclass(frozen=True, slots=True)
class FarmSpec:
    herd: HerdSpec
    fields: tuple[FieldSpec, ...]
    max_milk_reduction: float
    """kg per cow (RuFaS ``milk_reduction_maximum``)."""
    region_code: int | None = None
    """IBGE 7-digit municipality code."""


@dataclass(frozen=True, slots=True)
class ScenarioContext:
    """What a provider needs to build its files (``farm`` is ``None`` in ``GET /inputs``)."""

    location: Location
    period: Period | None = None
    farm: FarmSpec | None = None
