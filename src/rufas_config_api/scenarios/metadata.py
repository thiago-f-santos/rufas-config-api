"""Scenario ``metadata.json``.

Generated files point to ``input/scenarios/<id>/``, where the client extracts the zip;
the other entries keep their RuFaS paths. With one field, ``field_2``, the entries only it
uses and its feed storages are removed.
"""

import copy
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from rufas_config_api.scenarios.types import Converted, MappingEntry

SCENARIOS_DIR = "input/scenarios"
FIELD_KEYS = ("field_1", "field_2")
FEED_STORAGE_INSTANCES_KEY = "feed_storage_instances"
FEED_STORAGES_FILE = "feed_storages.json"

BASE_GENERATED: tuple[tuple[str, str], ...] = (
    ("config", "config.json"),
    ("animal", "animal.json"),
    ("feed", "feed.json"),
    ("weather", "weather.csv"),
)
SOIL_FILE = "soil.json"

FIELD_REFERENCE_KEYS = (
    "soil_specification",
    "crop_specification",
    "fertilizer_management_specification",
    "manure_management_specification",
    "tillage_management_specification",
)

TEMPLATE_FEED_STORAGE_INSTANCES: tuple[str, ...] = (
    "corn_silage_storage_1",
    "alfalfa_silage_storage_1",
    "corn_grain_storage_2",
    "alfalfa_hay_storage_2",
)
TEMPLATE_FEED_STORAGE_FIELDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("corn_silage_storage_1", ("field_1",)),
    ("alfalfa_silage_storage_1", ("field_1",)),
    ("corn_grain_storage_2", ("field_2",)),
    ("alfalfa_hay_storage_2", ("field_2",)),
)
FEED_STORAGE_SOURCES: dict[str, str] = {
    FEED_STORAGE_INSTANCES_KEY: "input/data/feed_management/example_freestall_feed_storages.json",
    "feed_storage_configurations": "input/data/feed_management/example_feed_storage_configs.json",
}
"""RuFaS files the two constants above are copied from."""


@dataclass(frozen=True, slots=True)
class AssembledMetadata:
    content: dict[str, Any]
    generated: dict[str, str]
    """Metadata key -> file name in the zip."""
    removed_keys: tuple[str, ...]

    @property
    def generated_paths(self) -> dict[str, str]:
        """Metadata key -> path in ``metadata.json``, for the generated entries."""
        files = self.content["files"]
        return {key: files[key]["path"] for key in self.generated}


def scenario_dir(scenario_id: str) -> str:
    return f"{SCENARIOS_DIR}/{scenario_id}"


def field_keys(field_count: int) -> tuple[str, ...]:
    if not 1 <= field_count <= len(FIELD_KEYS):
        raise ValueError(f"field_count must be 1 or {len(FIELD_KEYS)}, got {field_count}")
    return FIELD_KEYS[:field_count]


def _references(field: Mapping[str, Any]) -> set[str]:
    return {field[key] for key in FIELD_REFERENCE_KEYS if isinstance(field.get(key), str)}


def assemble_metadata(
    template_metadata: Mapping[str, Any],
    template_fields: Sequence[Mapping[str, Any]],
    *,
    scenario_id: str,
    field_count: int,
) -> AssembledMetadata:
    """The scenario ``metadata.json``; ``cross-validation`` and ``runtime_metadata``
    are kept unchanged. Does not mutate its inputs."""
    kept = field_keys(field_count)
    metadata = copy.deepcopy(dict(template_metadata))
    files: dict[str, Any] = metadata["files"]

    used = set().union(*(_references(f) for f in template_fields[:field_count]))
    removed: list[str] = []
    for key, template_field in zip(
        FIELD_KEYS[field_count:], template_fields[field_count:], strict=True
    ):
        for name in [key, *sorted(_references(template_field) - used)]:
            if name in files:
                del files[name]
                removed.append(name)

    generated = dict(BASE_GENERATED)
    for key, template_field in zip(kept, template_fields, strict=False):
        generated[key] = f"{key}.json"
        generated[template_field["soil_specification"]] = SOIL_FILE
    if field_count < len(FIELD_KEYS):
        generated[FEED_STORAGE_INSTANCES_KEY] = FEED_STORAGES_FILE

    base = scenario_dir(scenario_id)
    for key, name in generated.items():
        files[key]["path"] = f"{base}/{name}"
    return AssembledMetadata(content=metadata, generated=generated, removed_keys=tuple(removed))


def build_feed_storage_instances(kept_fields: Sequence[str]) -> Converted:
    """The freestall feed storages without those filled only by fields not in the scenario."""
    fields = dict(TEMPLATE_FEED_STORAGE_FIELDS)
    kept = [
        name
        for name in TEMPLATE_FEED_STORAGE_INSTANCES
        if any(field in kept_fields for field in fields[name])
    ]
    dropped = [name for name in TEMPLATE_FEED_STORAGE_INSTANCES if name not in kept]
    entry = MappingEntry(
        source="rule",
        target=f"{FEED_STORAGE_INSTANCES_KEY}.feed_storages",
        value=kept,
        note=(
            "Template feed storages without those filled only by absent fields: "
            + (", ".join(dropped) or "none")
        ),
    )
    return Converted(content={"feed_storages": kept}, mapping=(entry,))
