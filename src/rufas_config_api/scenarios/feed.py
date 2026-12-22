"""Ration answer -> RuFaS ``feed`` file."""

import copy
from collections.abc import Mapping
from typing import Any

from rufas_config_api.scenarios.types import Converted, MappingEntry

MILK_REDUCTION_NOTE = "kg of milk per cow (RuFaS schema 0 to 50), not a fraction."


def build_feed(template_feed: Mapping[str, Any], max_milk_reduction: float) -> Converted:
    content = copy.deepcopy(dict(template_feed))
    content["milk_reduction_maximum"] = max_milk_reduction
    entry = MappingEntry(
        source="form.feed.max_milk_reduction_kg",
        target="feed.milk_reduction_maximum",
        value=max_milk_reduction,
        note=MILK_REDUCTION_NOTE,
    )
    return Converted(content=content, mapping=(entry,))
