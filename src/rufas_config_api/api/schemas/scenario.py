"""Request body of ``POST /scenarios``: the contract with the MILKIA form (version 1)."""

from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from rufas_config_api.domain import Location
from rufas_config_api.domain.scenario import PARITY_CLASSES, FarmSpec, FieldSpec, HerdSpec

PARITY_SUM_TOLERANCE = 0.01
MAX_FIELDS = 2
MAX_SIMULATION_YEARS = 10
RUFAS_MIN_COW_NUM = 6
MAX_HEAD_COUNT = 20_000
"""Absurd herds would only fail later, out of memory, inside RuFaS."""
MAX_ANNUAL_MILK_YIELD_PER_COW_KG = 30_000.0
MAX_FIELD_AREA_HA = 100_000.0
FIRST_SCENARIO_YEAR = 1984
"""NASA POWER solar radiation has gaps before 1984."""


class _Strict(BaseModel):
    # JSON accepts Infinity/NaN, which would pass the bounds and break the generated files.
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class LocationIn(_Strict):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class SimulationIn(_Strict):
    years: int = Field(
        ge=1, le=MAX_SIMULATION_YEARS, strict=True, description="Number of simulated years."
    )
    start_year: int | None = Field(
        default=None,
        ge=FIRST_SCENARIO_YEAR,
        strict=True,
        description="First simulated year. Omitted: the last `years` complete years.",
    )


class HerdIn(_Strict):
    lactating_cows: int = Field(ge=1, le=MAX_HEAD_COUNT, strict=True)
    calves: int = Field(
        ge=2, le=MAX_HEAD_COUNT, strict=True, description="RuFaS `calf_num` minimum is 2."
    )
    milking_fraction_day1: float = Field(
        gt=0, le=1, description="Fraction (not %) of cows in milk on day 1."
    )
    parity_fractions: list[float] = Field(
        min_length=PARITY_CLASSES,
        max_length=PARITY_CLASSES,
        description="Fractions of milking cows in parity 1, 2, 3, 4 and 5+; sum = 1.",
    )
    milkings_per_day: int = Field(ge=1, le=3, strict=True)
    annual_milk_yield_per_cow_kg: float | None = Field(
        default=None,
        gt=0,
        le=MAX_ANNUAL_MILK_YIELD_PER_COW_KG,
        description="Per cow, as asked in the form; converted to farm total.",
    )

    @model_validator(mode="after")
    def check_parity(self) -> Self:
        if any(not 0 <= f <= 1 for f in self.parity_fractions):
            raise ValueError("parity_fractions must be in [0, 1]")
        total = sum(self.parity_fractions)
        if abs(total - 1.0) > PARITY_SUM_TOLERANCE:
            raise ValueError(f"parity_fractions must sum to 1.0 (got {total:.4f})")
        cows = round(self.lactating_cows / self.milking_fraction_day1)
        if cows < RUFAS_MIN_COW_NUM:
            raise ValueError(
                f"lactating_cows / milking_fraction_day1 gives {cows} cows; "
                f"RuFaS requires cow_num >= {RUFAS_MIN_COW_NUM}"
            )
        return self


class FeedIn(_Strict):
    max_milk_reduction_kg: float = Field(
        ge=0,
        le=50,
        description=(
            "Accepted milk reduction in kg per cow (RuFaS `milk_reduction_maximum`, 0 to 50; "
            "RuFaS reduces milk in 0.25 kg steps when the ration cannot meet requirements)."
        ),
    )


class FieldIn(_Strict):
    area_ha: float = Field(
        gt=0, le=MAX_FIELD_AREA_HA, description="Hectares (RuFaS `field_size` unit)."
    )


class ScenarioRequest(_Strict):
    form_version: Literal["1"]
    location: LocationIn
    simulation: SimulationIn
    herd: HerdIn
    feed: FeedIn
    fields: list[FieldIn] = Field(min_length=1, max_length=MAX_FIELDS)
    region_code: int | None = Field(
        default=None,
        ge=1_000_000,
        le=9_999_999,
        strict=True,
        description="IBGE 7-digit municipality code; resolved from the location when omitted.",
    )

    def to_location(self) -> Location:
        return Location(self.location.latitude, self.location.longitude)

    def to_farm_spec(self, region_code: int | None = None) -> FarmSpec:
        h = self.herd
        return FarmSpec(
            herd=HerdSpec(
                lactating_cows=h.lactating_cows,
                calves=h.calves,
                milking_fraction=h.milking_fraction_day1,
                parity_fractions=tuple(h.parity_fractions),  # type: ignore[arg-type]
                milkings_per_day=h.milkings_per_day,
                annual_milk_yield_per_cow_kg=h.annual_milk_yield_per_cow_kg,
            ),
            fields=tuple(FieldSpec(f.area_ha) for f in self.fields),
            max_milk_reduction=self.feed.max_milk_reduction_kg,
            region_code=region_code if region_code is not None else self.region_code,
        )
