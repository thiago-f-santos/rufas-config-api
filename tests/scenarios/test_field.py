import copy

import pytest

from rufas_config_api.domain.query import Location
from rufas_config_api.domain.scenario import FieldSpec
from rufas_config_api.scenarios.field import build_field, minimum_daylength_hours
from rufas_config_api.scenarios.template import load_template

# Reference values from RuFaS itself (fork v1.0.6, ``RUFAS/current_day_conditions.py``):
#   min(CurrentDayConditions.determine_daylength(d, lat, 2023) for d in range(1, 366))
# ``determine_daylength`` takes the latitude in degrees. Same values for 2024 (d in 1..366).
# A 0.01 deg scan over 0..90 found at most 0.0062 h between RuFaS and the closed form.
RUFAS_MIN_DAYLENGTH = {
    -16.68: 10.998099264364324,
    -33.0: 9.804707442429423,
    0.0: 11.999971938845658,
    42.4: 8.868585382861514,
    66.0: 1.5212006359376873,
    66.4: 0.3499427992797203,
    -66.0: 1.5212006359376873,
    70.0: 0.0,
    -70.0: 0.0,
    89.9: 0.0,
}
TOLERANCE_H = 0.01

GOIANIA = Location(latitude=-16.68, longitude=-49.25)


@pytest.mark.parametrize(("latitude", "expected"), sorted(RUFAS_MIN_DAYLENGTH.items()))
def test_minimum_daylength_matches_rufas(latitude: float, expected: float) -> None:
    assert minimum_daylength_hours(latitude) == pytest.approx(expected, abs=TOLERANCE_H)


@pytest.mark.parametrize(
    "latitude",
    [
        pytest.param(66.43, id="just-past-threshold"),
        pytest.param(-66.43, id="just-past-threshold-south"),
        67.0,
        -80.0,
        pytest.param(90.0, id="north-pole"),
        pytest.param(-90.0, id="south-pole"),
    ],
)
def test_minimum_daylength_is_zero_beyond_polar_circle(latitude: float) -> None:
    assert minimum_daylength_hours(latitude) == 0.0


@pytest.mark.parametrize("latitude", [90.0000001, -90.5, 180.0, float("nan")])
def test_minimum_daylength_rejects_invalid_latitude(latitude: float) -> None:
    with pytest.raises(ValueError, match="latitude"):
        minimum_daylength_hours(latitude)


def test_minimum_daylength_is_symmetric_between_hemispheres() -> None:
    assert minimum_daylength_hours(-25.0) == pytest.approx(minimum_daylength_hours(25.0))


def test_minimum_daylength_decreases_with_latitude() -> None:
    values = [minimum_daylength_hours(lat) for lat in (0.0, 10.0, 30.0, 50.0, 65.0)]
    assert values == sorted(values, reverse=True)


@pytest.mark.parametrize("index", [0, 1])
def test_build_field_sets_location_and_area(index: int) -> None:
    template = load_template().fields[index]
    key = f"field_{index + 1}"

    result = build_field(template, FieldSpec(area_ha=12.5), GOIANIA, key)

    content = result.content
    assert content["field_size"] == 12.5  # hectares, no acre conversion
    assert content["latitude"] == -16.68
    assert content["absolute_latitude"] == 16.68
    assert content["longitude"] == -49.25
    assert content["minimum_daylength"] == pytest.approx(
        RUFAS_MIN_DAYLENGTH[-16.68], abs=TOLERANCE_H
    )


@pytest.mark.parametrize("index", [0, 1])
def test_build_field_keeps_every_other_template_key(index: int) -> None:
    template = load_template().fields[index]

    content = build_field(template, FieldSpec(area_ha=3.0), GOIANIA, f"field_{index + 1}").content

    changed = {"field_size", "latitude", "absolute_latitude", "longitude", "minimum_daylength"}
    assert set(content) == set(template) | {"latitude"}
    for name in set(template) - changed:
        assert content[name] == template[name]


def test_build_field_overwrites_target_keys_already_in_template() -> None:
    template = {
        **load_template().fields[0],
        "latitude": 10.0,
        "absolute_latitude": 10.0,
        "field_size": 99.0,
    }

    content = build_field(template, FieldSpec(area_ha=2.0), GOIANIA, "field_1").content

    assert content["latitude"] == -16.68
    assert content["absolute_latitude"] == 16.68
    assert content["field_size"] == 2.0
    assert content["crop_specification"] == template["crop_specification"]


def test_build_field_does_not_mutate_template() -> None:
    template = load_template().fields[0]
    snapshot = copy.deepcopy(template)

    result = build_field(template, FieldSpec(area_ha=3.0), GOIANIA, "field_1")
    result.content["soil_specification"] = "changed"

    assert template == snapshot


def test_build_field_northern_hemisphere_keeps_positive_latitude() -> None:
    template = load_template().fields[0]

    content = build_field(template, FieldSpec(1.0), Location(42.4, -76.5), "field_1").content

    assert content["latitude"] == 42.4
    assert content["absolute_latitude"] == 42.4


def test_build_field_mapping_has_one_entry_per_value_set() -> None:
    template = load_template().fields[1]

    result = build_field(template, FieldSpec(area_ha=7.0), GOIANIA, "field_2")

    by_target = {entry.target: entry for entry in result.mapping}
    assert set(by_target) == {
        "field_2.field_size",
        "field_2.latitude",
        "field_2.absolute_latitude",
        "field_2.longitude",
        "field_2.minimum_daylength",
    }
    assert by_target["field_2.field_size"].source == "form.fields[1].area_ha"
    assert by_target["field_2.field_size"].value == 7.0
    for name in ("latitude", "absolute_latitude", "longitude", "minimum_daylength"):
        entry = by_target[f"field_2.{name}"]
        assert entry.source == "location"
        assert entry.value == result.content[name]
    assert result.warnings == ()


@pytest.mark.parametrize("key", ["field_0", "soil_1", "field_x", "field_01"])
def test_build_field_rejects_unknown_key(key: str) -> None:
    with pytest.raises(ValueError, match="key"):
        build_field(load_template().fields[0], FieldSpec(1.0), GOIANIA, key)
