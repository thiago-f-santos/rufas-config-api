"""Freestall template pinned to RuFaS v1.0.6; each call returns fresh copies."""

import copy
import json
from dataclasses import dataclass
from functools import cache
from importlib import resources
from typing import Any

TEMPLATE_PACKAGE = "rufas_config_api.scenarios.template_data"
TEMPLATE_COW_NUM = 100
"""``herd_information.cow_num`` in the template; the base of ``k``."""


@dataclass(frozen=True, slots=True)
class ScenarioTemplate:
    config: dict[str, Any]
    animal: dict[str, Any]
    feed: dict[str, Any]
    fields: tuple[dict[str, Any], ...]
    metadata: dict[str, Any]
    properties: dict[str, Any]
    source: dict[str, Any]


@cache
def _read(name: str) -> dict[str, Any]:
    return json.loads(resources.files(TEMPLATE_PACKAGE).joinpath(name).read_text("utf-8"))


def load_template() -> ScenarioTemplate:
    source = _read("source.json")
    files = source["files"]

    def get(key: str) -> dict[str, Any]:
        return copy.deepcopy(_read(files[key]["local"]))

    return ScenarioTemplate(
        config=get("config"),
        animal=get("animal"),
        feed=get("feed"),
        fields=(get("field_1"), get("field_2")),
        metadata=get("metadata"),
        properties=get("properties"),
        source=copy.deepcopy(source),
    )
