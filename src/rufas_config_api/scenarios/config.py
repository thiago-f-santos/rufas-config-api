"""Period and region -> RuFaS ``config`` file."""

import copy
from collections.abc import Mapping
from datetime import date
from typing import Any

from rufas_config_api.domain.query import Period
from rufas_config_api.scenarios.types import Converted, MappingEntry

COUNTRY = "BRA"
MISSING_REGION_WARNING = (
    "config.region_code omitted: municipality unknown, so the lactation curve region "
    "adjustment stays neutral and EEE purchased-feed emissions are omitted (no regional "
    "emissions data; FIPS_county_code is null)."
)
LACTATION_YEAR_RANGE = (2006, 2016)
"""Years with annual lactation-curve adjustments in RuFaS."""
GENETICS_LAST_YEAR = 2024
"""Last year of the RuFaS genetics tables; later births are logged as errors."""


def to_rufas_date(day: date) -> str:
    """RuFaS ``"YYYY:DDD"``: 2023-01-01 -> ``"2023:1"``."""
    return f"{day.year}:{day.timetuple().tm_yday}"


def build_config(
    template_config: Mapping[str, Any], period: Period, region_code: int | None
) -> Converted:
    """Full ``config`` file: dates of the weather period, ``country`` and IBGE region."""
    content = copy.deepcopy(dict(template_config))
    mapping: list[MappingEntry] = []
    warnings: list[str] = []

    def put(name: str, source: str, value: Any, note: str | None = None) -> None:
        content[name] = value
        mapping.append(MappingEntry(source, f"config.{name}", value, note))

    put("start_date", "rule", to_rufas_date(period.start), "First day of the weather period.")
    put("end_date", "rule", to_rufas_date(period.end), "Last day of the weather period.")
    put("country", "rule", COUNTRY)
    if region_code is None:
        content.pop("region_code", None)
        warnings.append(MISSING_REGION_WARNING)
    else:
        put("region_code", "form.region_code", region_code, "IBGE 7-digit municipality code.")
    put("FIPS_county_code", "rule", None, "US county code; null outside the USA.")
    first, last = LACTATION_YEAR_RANGE
    end_year = period.end.year
    if not first <= end_year <= last:
        bounded = min(last, max(first, end_year))
        warnings.append(
            f"Lactation curve year adjustments exist only for {first}-{last}; the simulation "
            f"ends in {end_year}, so RuFaS uses the {bounded} adjustments."
        )
    if end_year > GENETICS_LAST_YEAR:
        warnings.append(
            f"RuFaS genetics data ends in {GENETICS_LAST_YEAR} (net merit 2024-08, top semen "
            f"2024-12); calves born after that are logged by RuFaS as errors ('Animal "
            "birthdate out of range for animal genetics data') and use the last month "
            "available. The run completes; end the period in "
            f"{GENETICS_LAST_YEAR} for a run with 0 errors."
        )
    return Converted(content=content, mapping=tuple(mapping), warnings=tuple(warnings))
