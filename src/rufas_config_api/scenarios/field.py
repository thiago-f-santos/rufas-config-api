"""Field answers and location -> RuFaS ``field_N`` files."""

import copy
import math
import re
from collections.abc import Mapping
from typing import Any

from rufas_config_api.domain.query import Location
from rufas_config_api.domain.scenario import FieldSpec
from rufas_config_api.scenarios.types import Converted, MappingEntry

EARTH_ANGULAR_VELOCITY = 0.2618
"""rad/h, as in RuFaS (not exactly pi/12)."""
MAX_SOLAR_DECLINATION = math.asin(0.4)

_FIELD_KEY = re.compile(r"field_([1-9][0-9]*)")


def minimum_daylength_hours(latitude: float) -> float:
    """Shortest day of the year (h), with RuFaS's SWAT equations; 0 h at polar latitudes."""
    if not -90.0 <= latitude <= 90.0:
        raise ValueError(f"latitude must be in [-90, 90], got {latitude!r}")
    product = math.tan(math.radians(abs(latitude))) * math.tan(MAX_SOLAR_DECLINATION)
    if product >= 1.0:
        return 0.0
    return 2.0 * math.acos(product) / EARTH_ANGULAR_VELOCITY


def build_field(
    template_field: Mapping[str, Any], spec: FieldSpec, location: Location, key: str
) -> Converted:
    """Full ``field_N`` file: area in hectares (no acre conversion) and location."""
    match = _FIELD_KEY.fullmatch(key)
    if match is None:
        raise ValueError(f"key must be 'field_N' with N >= 1, got {key!r}")
    index = int(match.group(1)) - 1

    values: dict[str, tuple[str, Any, str | None]] = {
        "field_size": (f"form.fields[{index}].area_ha", spec.area_ha, "Hectares, as RuFaS."),
        "latitude": ("location", location.latitude, None),
        "absolute_latitude": ("location", abs(location.latitude), None),
        "longitude": ("location", location.longitude, None),
        "minimum_daylength": (
            "location",
            minimum_daylength_hours(location.latitude),
            "Shortest day (h), RuFaS SWAT daylength equations.",
        ),
    }
    content = copy.deepcopy(dict(template_field))
    mapping: list[MappingEntry] = []
    for name, (source, value, note) in values.items():
        content[name] = value
        mapping.append(MappingEntry(source, f"{key}.{name}", value, note))
    return Converted(content=content, mapping=tuple(mapping))
