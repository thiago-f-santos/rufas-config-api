import json
import os
from pathlib import Path

import pytest

from rufas_config_api.scenarios.metadata import (
    FEED_STORAGE_INSTANCES_KEY,
    TEMPLATE_FEED_STORAGE_FIELDS,
    TEMPLATE_FEED_STORAGE_INSTANCES,
    assemble_metadata,
    build_feed_storage_instances,
    scenario_dir,
)
from rufas_config_api.scenarios.template import load_template
from rufas_config_api.scenarios.validation import validate_schema

SCENARIO_ID = "0123456789abcdef"
BASE = f"input/scenarios/{SCENARIO_ID}"
RUFAS_REPO = Path(os.environ.get("RUFAS_REPO", "/home/eduardo/projects/RuFaS"))
"""RuFaS fork checkout; set ``RUFAS_REPO`` to run the comparisons on other machines."""
FIELD_2_ONLY = {
    "field_2",
    "soil_2",
    "CornGrain-AlfHay",
    "fertilizer_schedule_2",
    "manure_schedule_2",
    "tillage_schedule_2",
}


def _assemble(field_count: int):
    t = load_template()
    return t, assemble_metadata(
        t.metadata, t.fields, scenario_id=SCENARIO_ID, field_count=field_count
    )


def test_scenario_dir():
    assert scenario_dir(SCENARIO_ID) == BASE


def test_two_fields_generated_paths():
    _, result = _assemble(2)
    files = result.content["files"]
    assert files["config"]["path"] == f"{BASE}/config.json"
    assert files["animal"]["path"] == f"{BASE}/animal.json"
    assert files["feed"]["path"] == f"{BASE}/feed.json"
    assert files["field_1"]["path"] == f"{BASE}/field_1.json"
    assert files["field_2"]["path"] == f"{BASE}/field_2.json"
    assert files["weather"]["path"] == f"{BASE}/weather.csv"
    assert files["soil_1"]["path"] == f"{BASE}/soil.json"
    assert files["soil_2"]["path"] == f"{BASE}/soil.json"
    assert result.removed_keys == ()
    assert result.generated == {
        "config": "config.json",
        "animal": "animal.json",
        "feed": "feed.json",
        "field_1": "field_1.json",
        "field_2": "field_2.json",
        "weather": "weather.csv",
        "soil_1": "soil.json",
        "soil_2": "soil.json",
    }


def test_two_fields_other_entries_keep_template_paths():
    t, result = _assemble(2)
    for key, entry in result.content["files"].items():
        if key in result.generated:
            continue
        assert entry == t.metadata["files"][key], key
    assert set(result.content["files"]) == set(t.metadata["files"])
    assert result.content["cross-validation"] == t.metadata["cross-validation"]
    assert result.content["runtime_metadata"] == t.metadata["runtime_metadata"]


def test_does_not_mutate_template_metadata():
    t = load_template()
    before = json.dumps(t.metadata, sort_keys=True)
    assemble_metadata(t.metadata, t.fields, scenario_id=SCENARIO_ID, field_count=1)
    assert json.dumps(t.metadata, sort_keys=True) == before


def test_one_field_removes_field_2_entries():
    _, result = _assemble(1)
    files = result.content["files"]
    assert FIELD_2_ONLY.isdisjoint(files)
    assert set(result.removed_keys) == FIELD_2_ONLY
    # field_1's own schedules stay, even when they point to the same RuFaS file.
    for key in ("soil_1", "Corn-Alf-Silage", "fertilizer_schedule_1", "manure_schedule_1"):
        assert key in files
    assert "field_2" not in result.generated
    assert "soil_2" not in result.generated


def test_one_field_points_feed_storages_to_generated_file():
    _, result = _assemble(1)
    entry = result.content["files"][FEED_STORAGE_INSTANCES_KEY]
    assert entry["path"] == f"{BASE}/feed_storages.json"
    assert result.generated[FEED_STORAGE_INSTANCES_KEY] == "feed_storages.json"


def test_two_fields_keep_template_feed_storages():
    t, result = _assemble(2)
    key = FEED_STORAGE_INSTANCES_KEY
    assert result.content["files"][key] == t.metadata["files"][key]


@pytest.mark.parametrize("count", [0, 3])
def test_invalid_field_count(count):
    t = load_template()
    with pytest.raises(ValueError, match="field_count"):
        assemble_metadata(t.metadata, t.fields, scenario_id=SCENARIO_ID, field_count=count)


def test_feed_storages_for_one_field_drops_field_2_storages():
    converted = build_feed_storage_instances(("field_1",))
    assert converted.content == {
        "feed_storages": ["corn_silage_storage_1", "alfalfa_silage_storage_1"]
    }
    assert converted.mapping[0].target == "feed_storage_instances.feed_storages"
    assert converted.mapping[0].source == "rule"
    assert "corn_grain_storage_2" in converted.mapping[0].note


def test_feed_storages_file_passes_schema():
    t = load_template()
    converted = build_feed_storage_instances(("field_1",))
    issues = validate_schema(
        {FEED_STORAGE_INSTANCES_KEY: converted.content}, t.metadata, t.properties
    )
    assert issues == []


@pytest.mark.skipif(not RUFAS_REPO.is_dir(), reason="RuFaS repository not available")
def test_pinned_feed_storages_match_rufas_repo():
    data = RUFAS_REPO / "input" / "data" / "feed_management"
    instances = json.loads((data / "example_freestall_feed_storages.json").read_text())
    configs = json.loads((data / "example_feed_storage_configs.json").read_text())
    fields = {c["name"]: tuple(c["field_names"]) for group in configs.values() for c in group}
    assert list(TEMPLATE_FEED_STORAGE_INSTANCES) == instances["feed_storages"]
    assert {name: fields[name] for name in instances["feed_storages"]} == dict(
        TEMPLATE_FEED_STORAGE_FIELDS
    )
