import copy
import math
from typing import Any

import pytest

from rufas_config_api.domain.scenario import HerdSpec
from rufas_config_api.scenarios.herd import (
    build_animal,
    compute_cow_num,
    compute_stalls,
    scale_factor,
)
from rufas_config_api.scenarios.template import load_template
from rufas_config_api.scenarios.types import Converted, MappingEntry

TEMPLATE_PARITY = (0.36, 0.26, 0.18, 0.11, 0.09)


def make_herd(**overrides: Any) -> HerdSpec:
    values: dict[str, Any] = {
        "lactating_cows": 84,
        "calves": 8,
        "milking_fraction": 0.8356,
        "parity_fractions": TEMPLATE_PARITY,
        "milkings_per_day": 3,
        "annual_milk_yield_per_cow_kg": None,
    }
    values.update(overrides)
    return HerdSpec(**values)


@pytest.fixture
def template_animal() -> dict[str, Any]:
    return load_template().animal


def stalls_by_combination(animal: dict[str, Any]) -> dict[str, int]:
    return {p["animal_combination"]: p["number_of_stalls"] for p in animal["pen_information"]}


def mapping_by_target(converted: Converted) -> dict[str, MappingEntry]:
    return {entry.target: entry for entry in converted.mapping}


# compute_cow_num / scale_factor


def test_cow_num_divides_lactating_by_milking_fraction() -> None:
    assert compute_cow_num(make_herd(lactating_cows=300, milking_fraction=0.75)) == 400


def test_cow_num_rounds_to_nearest_integer() -> None:
    # 84 / 0.8356 = 100.53 -> 101
    assert compute_cow_num(make_herd(lactating_cows=84, milking_fraction=0.8356)) == 101
    # 83 / 0.8356 = 99.33 -> 99
    assert compute_cow_num(make_herd(lactating_cows=83, milking_fraction=0.8356)) == 99


def test_cow_num_rounds_half_up() -> None:
    # 5 / 0.4 = 12.5 -> 13 (not banker's 12)
    assert compute_cow_num(make_herd(lactating_cows=5, milking_fraction=0.4)) == 13


def test_scale_factor_is_cow_num_over_template_cow_num() -> None:
    assert scale_factor(100) == 1.0
    assert scale_factor(500) == 5.0
    assert scale_factor(37) == pytest.approx(0.37)


# compute_stalls


def stalls(template_animal: dict[str, Any], **overrides: Any) -> dict[str, int]:
    kwargs: dict[str, Any] = {
        "k": 1.0,
        "calf_num": 8,
        "heifer1_num": 44,
        "heifer2_num": 38,
        "cow_num": 100,
        "milking_fraction": 0.8356,
    }
    kwargs.update(overrides)
    pens = template_animal["pen_information"]
    result = compute_stalls(pens, **kwargs)
    return {p["animal_combination"]: n for p, n in zip(pens, result, strict=True)}


def test_stalls_at_template_scale_equal_template(template_animal: dict[str, Any]) -> None:
    assert stalls(template_animal) == {"CALF": 15, "GROWING": 90, "CLOSE_UP": 22, "LAC_COW": 88}


def test_stalls_design_scenario_c(template_animal: dict[str, Any]) -> None:
    result = stalls(
        template_animal,
        k=5.0,
        calf_num=40,
        heifer1_num=220,
        heifer2_num=190,
        cow_num=500,
    )
    assert result == {"CALF": 75, "GROWING": 450, "CLOSE_UP": 110, "LAC_COW": 440}


def test_calf_stalls_follow_calves_above_template_capacity(
    template_animal: dict[str, Any],
) -> None:
    result = stalls(template_animal, calf_num=40)
    assert result["CALF"] == 34 == math.ceil(40 / 1.2)
    assert result["CALF"] >= 40 / 1.2


def test_growing_stalls_cover_heifers_when_scale_is_small(
    template_animal: dict[str, Any],
) -> None:
    result = stalls(template_animal, k=0.1, heifer1_num=60, heifer2_num=60)
    assert result["GROWING"] == 100  # ceil(120 / 1.2) > ceil(90 * 0.1)


def test_lac_cow_stalls_cover_milking_cows_when_scale_is_small(
    template_animal: dict[str, Any],
) -> None:
    result = stalls(template_animal, k=0.5, cow_num=200, milking_fraction=0.9)
    assert result["LAC_COW"] == 150  # ceil(180 / 1.2) > ceil(88 * 0.5)


def test_close_up_stalls_only_scale(template_animal: dict[str, Any]) -> None:
    assert stalls(template_animal, k=0.5)["CLOSE_UP"] == 11
    assert stalls(template_animal, k=0.51)["CLOSE_UP"] == math.ceil(22 * 0.51)


def test_stalls_ignore_float_noise_in_scaled_term(template_animal: dict[str, Any]) -> None:
    # Only noise above an integer matters for ceil:
    # 90 * 1.1 == 99.00000000000001 and 100 * 0.07 == 7.000000000000001.
    common = {"calf_num": 0, "heifer1_num": 0, "heifer2_num": 0, "cow_num": 0}
    pens = [{"animal_combination": "CLOSE_UP", "number_of_stalls": 90, "max_stocking_density": 1.2}]
    assert compute_stalls(pens, k=1.1, milking_fraction=0.8, **common) == [99]
    pens = [
        {"animal_combination": "CLOSE_UP", "number_of_stalls": 100, "max_stocking_density": 1.2}
    ]
    assert compute_stalls(pens, k=0.07, milking_fraction=0.8, **common) == [7]
    pens = [{"animal_combination": "CLOSE_UP", "number_of_stalls": 7, "max_stocking_density": 1.2}]
    assert compute_stalls(pens, k=1.0 + 1e-15, milking_fraction=0.8, **common) == [7]


def test_stalls_use_each_pen_density(template_animal: dict[str, Any]) -> None:
    pens = copy.deepcopy(template_animal["pen_information"])
    for pen in pens:
        pen["max_stocking_density"] = 1.0
    result = compute_stalls(
        pens,
        k=1.0,
        calf_num=20,
        heifer1_num=44,
        heifer2_num=38,
        cow_num=100,
        milking_fraction=0.8356,
    )
    by_combination = {p["animal_combination"]: n for p, n in zip(pens, result, strict=True)}
    assert by_combination["CALF"] == 20


def test_stalls_identify_pens_by_combination_not_index(
    template_animal: dict[str, Any],
) -> None:
    pens = list(reversed(template_animal["pen_information"]))
    result = compute_stalls(
        pens,
        k=5.0,
        calf_num=40,
        heifer1_num=220,
        heifer2_num=190,
        cow_num=500,
        milking_fraction=0.8356,
    )
    assert result == [440, 110, 450, 75]


def test_stalls_reject_unknown_combination() -> None:
    pens = [{"animal_combination": "BULL", "number_of_stalls": 10, "max_stocking_density": 1.2}]
    with pytest.raises(ValueError, match="BULL"):
        compute_stalls(
            pens,
            k=1.0,
            calf_num=8,
            heifer1_num=44,
            heifer2_num=38,
            cow_num=100,
            milking_fraction=0.8,
        )


# build_animal


def test_build_animal_near_template_scale_stays_close_to_template(
    template_animal: dict[str, Any],
) -> None:
    herd = make_herd(lactating_cows=84, milking_fraction=0.8356, calves=8)
    animal = build_animal(template_animal, herd).content
    info = animal["herd_information"]
    assert info["cow_num"] == 101
    assert info["herd_num"] == 101
    assert info["heiferI_num"] == 44
    assert info["heiferII_num"] == 38
    assert info["heiferIII_num_springers"] == 5
    assert info["replace_num"] == 505
    assert info["calf_num"] == 8
    assert info["milking_cow_fraction"] == 0.8356
    assert info["parity_fractions"] == {"1": 0.36, "2": 0.26, "3": 0.18, "4": 0.11, "5": 0.09}
    assert info["annual_milk_yield"] is None
    assert stalls_by_combination(animal) == {
        "CALF": 16,
        "GROWING": 91,
        "CLOSE_UP": 23,
        "LAC_COW": 89,
    }


def test_build_animal_design_scenario_c(template_animal: dict[str, Any]) -> None:
    # 418 / 0.836 = 500 cows, k = 5
    herd = make_herd(lactating_cows=418, milking_fraction=0.836, calves=40)
    animal = build_animal(template_animal, herd).content
    info = animal["herd_information"]
    assert info["cow_num"] == 500
    assert (info["heiferI_num"], info["heiferII_num"]) == (220, 190)
    assert info["heiferIII_num_springers"] == 25
    assert info["replace_num"] == 2500
    assert stalls_by_combination(animal) == {
        "CALF": 75,
        "GROWING": 450,
        "CLOSE_UP": 110,
        "LAC_COW": 440,
    }


def test_build_animal_calves_above_template_capacity(template_animal: dict[str, Any]) -> None:
    herd = make_herd(lactating_cows=80, milking_fraction=0.8, calves=40)
    animal = build_animal(template_animal, herd).content
    assert animal["herd_information"]["cow_num"] == 100
    calf_pen = next(p for p in animal["pen_information"] if p["animal_combination"] == "CALF")
    assert calf_pen["number_of_stalls"] == 34
    assert calf_pen["number_of_stalls"] >= 40 / calf_pen["max_stocking_density"]


def test_build_animal_satisfies_rufas_cross_validation(template_animal: dict[str, Any]) -> None:
    cases = [(10, 0.8, 30), (10, 1.0, 2), (84, 0.8, 8), (418, 0.8, 40), (100_000, 0.95, 2)]
    for lactating, fraction, calves in cases:
        herd = make_herd(lactating_cows=lactating, milking_fraction=fraction, calves=calves)
        animal = build_animal(template_animal, herd).content
        info = animal["herd_information"]
        for pen in animal["pen_information"]:
            d = pen["max_stocking_density"]
            if pen["animal_combination"] == "CALF":
                assert pen["number_of_stalls"] >= info["calf_num"] / d
            if pen["animal_combination"] == "GROWING":
                assert pen["number_of_stalls"] >= info["heiferI_num"] / d
                assert pen["number_of_stalls"] >= info["heiferII_num"] / d
            if pen["animal_combination"] == "LAC_COW":
                milking = info["cow_num"] * info["milking_cow_fraction"]
                assert pen["number_of_stalls"] >= milking / d


def test_build_animal_annual_milk_yield_is_farm_total(template_animal: dict[str, Any]) -> None:
    herd = make_herd(lactating_cows=300, milking_fraction=0.8, annual_milk_yield_per_cow_kg=9000)
    converted = build_animal(template_animal, herd)
    assert converted.content["herd_information"]["annual_milk_yield"] == 2_700_000
    entry = mapping_by_target(converted)["animal.herd_information.annual_milk_yield"]
    assert entry.source == "form.herd.annual_milk_yield_per_cow_kg"
    assert entry.value == 2_700_000


def test_build_animal_annual_milk_yield_none_stays_none(template_animal: dict[str, Any]) -> None:
    converted = build_animal(template_animal, make_herd(annual_milk_yield_per_cow_kg=None))
    assert converted.content["herd_information"]["annual_milk_yield"] is None


def test_build_animal_sets_form_answers(template_animal: dict[str, Any]) -> None:
    herd = make_herd(
        lactating_cows=60,
        milking_fraction=0.6,
        calves=12,
        parity_fractions=(0.4, 0.3, 0.2, 0.1, 0.0),
        milkings_per_day=2,
    )
    animal = build_animal(template_animal, herd).content
    info = animal["herd_information"]
    assert info["cow_num"] == info["herd_num"] == 100
    assert info["milking_cow_fraction"] == 0.6
    assert info["calf_num"] == 12
    assert info["parity_fractions"] == {"1": 0.4, "2": 0.3, "3": 0.2, "4": 0.1, "5": 0.0}
    assert animal["animal_config"]["management_decisions"]["cow_times_milked_per_day"] == 2


def test_build_animal_head_counts_are_integers(template_animal: dict[str, Any]) -> None:
    herd = make_herd(lactating_cows=137, milking_fraction=0.83, calves=11)
    animal = build_animal(template_animal, herd).content
    info = animal["herd_information"]
    for key in (
        "calf_num",
        "heiferI_num",
        "heiferII_num",
        "heiferIII_num_springers",
        "cow_num",
        "replace_num",
        "herd_num",
    ):
        assert type(info[key]) is int, key
    for pen in animal["pen_information"]:
        assert type(pen["number_of_stalls"]) is int


def test_build_animal_scaled_counts_respect_rufas_minimums(
    template_animal: dict[str, Any],
) -> None:
    # 8 / 0.8 = 10 cows, k = 0.1: heiferIII round(0.5) and replace round(50) hit the floor.
    herd = make_herd(lactating_cows=8, milking_fraction=0.8, calves=2)
    converted = build_animal(template_animal, herd)
    info = converted.content["herd_information"]
    assert info["heiferI_num"] == 4
    assert info["heiferII_num"] == 4
    assert info["heiferIII_num_springers"] == 2
    assert info["replace_num"] == 50
    assert len(converted.warnings) == 1
    assert "heiferIII_num_springers" in converted.warnings[0]
    note = mapping_by_target(converted)["animal.herd_information.heiferIII_num_springers"].note
    assert note is not None
    assert "raised to the RuFaS minimum" in note


def test_build_animal_scaled_counts_round_half_up(template_animal: dict[str, Any]) -> None:
    # 72 / 0.8 = 90 cows, k = 0.9: heiferIII 5 * 0.9 = 4.5 -> 5 (banker's would give 4).
    herd = make_herd(lactating_cows=72, milking_fraction=0.8)
    converted = build_animal(template_animal, herd)
    info = converted.content["herd_information"]
    assert info["cow_num"] == 90
    assert info["heiferIII_num_springers"] == 5
    assert info["heiferI_num"] == 40  # 39.6
    assert info["heiferII_num"] == 34  # 34.2
    assert info["replace_num"] == 450
    assert converted.warnings == ()


def test_build_animal_does_not_mutate_template(template_animal: dict[str, Any]) -> None:
    before = copy.deepcopy(template_animal)
    build_animal(template_animal, make_herd(lactating_cows=418, milking_fraction=0.836, calves=40))
    assert template_animal == before


def test_build_animal_keeps_other_template_values(template_animal: dict[str, Any]) -> None:
    animal = build_animal(template_animal, make_herd()).content
    assert animal["herd_information"]["breed"] == "HO"
    assert animal["ration"] == template_animal["ration"]
    assert animal["animal_config"]["management_decisions"]["milk_fat_percent"] == 4
    for built, original in zip(
        animal["pen_information"], template_animal["pen_information"], strict=True
    ):
        assert {k: v for k, v in built.items() if k != "number_of_stalls"} == {
            k: v for k, v in original.items() if k != "number_of_stalls"
        }


def test_build_animal_maps_every_changed_value(template_animal: dict[str, Any]) -> None:
    herd = make_herd(
        lactating_cows=418,
        milking_fraction=0.836,
        calves=40,
        milkings_per_day=2,
        parity_fractions=(0.4, 0.3, 0.2, 0.1, 0.0),
        annual_milk_yield_per_cow_kg=9000,
    )
    converted = build_animal(template_animal, herd)
    mapping = mapping_by_target(converted)
    animal = converted.content

    def diff(new: Any, old: Any, path: str) -> list[str]:
        if isinstance(new, dict):
            return [p for key in new for p in diff(new[key], old[key], f"{path}.{key}")]
        if isinstance(new, list):
            return [
                p
                for i, (n, o) in enumerate(zip(new, old, strict=True))
                for p in diff(n, o, f"{path}.{i}")
            ]
        return [] if new == old else [path]

    changed = diff(animal, template_animal, "animal")
    assert changed
    for path in changed:
        assert path in mapping, path
        value = animal
        for part in path.split(".")[1:]:
            value = value[int(part)] if isinstance(value, list) else value[part]
        assert mapping[path].value == value


def test_build_animal_mapping_sources(template_animal: dict[str, Any]) -> None:
    herd = make_herd(lactating_cows=418, milking_fraction=0.836, calves=40)
    mapping = mapping_by_target(build_animal(template_animal, herd))
    assert mapping["animal.herd_information.cow_num"].source == "form.herd.lactating_cows"
    assert mapping["animal.herd_information.calf_num"].source == "form.herd.calves"
    assert (
        mapping["animal.herd_information.milking_cow_fraction"].source
        == "form.herd.milking_fraction_day1"
    )
    assert (
        mapping["animal.herd_information.parity_fractions.1"].source == "form.herd.parity_fractions"
    )
    assert (
        mapping["animal.animal_config.management_decisions.cow_times_milked_per_day"].source
        == "form.herd.milkings_per_day"
    )
    assert mapping["animal.herd_information.heiferI_num"].source == "scale"
    assert mapping["animal.herd_information.replace_num"].source == "scale"
    assert mapping["animal.pen_information.0.number_of_stalls"].source == "rule"
    assert mapping["animal.pen_information.3.number_of_stalls"].value == 440


def test_stalls_animals_term_is_not_noise_rounded() -> None:
    # 21 / 1.4 == 15.000000000000002: RuFaS compares stalls >= 21 / 1.4, so 15 fails.
    pens = [{"animal_combination": "CALF", "number_of_stalls": 1, "max_stocking_density": 1.4}]
    result = compute_stalls(
        pens,
        k=1.0,
        calf_num=21,
        heifer1_num=0,
        heifer2_num=0,
        cow_num=0,
        milking_fraction=0.8,
    )
    assert result[0] >= 21 / 1.4


def test_build_animal_replace_num_raised_to_minimum(template_animal: dict[str, Any]) -> None:
    # 9 cows, k = 0.09: replace_num round(45) = 45 < 50.
    herd = make_herd(lactating_cows=9, milking_fraction=1.0, calves=2)
    converted = build_animal(template_animal, herd)
    assert converted.content["herd_information"]["replace_num"] == 50
    assert any("replace_num" in w for w in converted.warnings)
    note = mapping_by_target(converted)["animal.herd_information.replace_num"].note
    assert note is not None
    assert "raised to the RuFaS minimum" in note


def test_build_animal_scaled_counts_ignore_float_noise(template_animal: dict[str, Any]) -> None:
    # 115 cows, k = 1.15: 500 * 1.15 == 574.9999999999999 -> 575; 5 * 1.15 = 5.75 -> 6.
    herd = make_herd(lactating_cows=115, milking_fraction=1.0)
    info = build_animal(template_animal, herd).content["herd_information"]
    assert info["replace_num"] == 575
    assert info["heiferIII_num_springers"] == 6


def test_build_animal_stall_note_shows_animal_count(template_animal: dict[str, Any]) -> None:
    herd = make_herd(lactating_cows=80, milking_fraction=0.8, calves=40)
    mapping = mapping_by_target(build_animal(template_animal, herd))
    assert "ceil(40 / 1.2)" in (mapping["animal.pen_information.0.number_of_stalls"].note or "")


# --- parity normalization (integration fix: RuFaS needs an exact float sum) ----------

import random  # noqa: E402

from rufas_config_api.scenarios.herd import normalize_parity_fractions  # noqa: E402


def _rufas_sum(values: tuple[float, ...]) -> float:
    """RuFaS ``Aggregator.sum`` is the built-in ``sum`` (compensated since Python 3.12)."""
    return sum(values)


def test_normalize_parity_fixes_decimals_that_rufas_rejects() -> None:
    raw = (0.58, 0.01, 0.03, 0.35, 0.03)
    assert _rufas_sum(raw) != 1.0
    normalized = normalize_parity_fractions(raw)
    assert _rufas_sum(normalized) == 1.0
    assert normalized == pytest.approx(raw, abs=1e-12)


def test_normalize_parity_rescales_sum_within_form_tolerance() -> None:
    normalized = normalize_parity_fractions((0.36, 0.26, 0.18, 0.11, 0.095))
    assert _rufas_sum(normalized) == 1.0
    assert all(v >= 0 for v in normalized)
    assert normalized[0] == pytest.approx(0.36 / 1.005, abs=1e-12)


def test_normalize_parity_keeps_zero_classes_non_negative() -> None:
    normalized = normalize_parity_fractions((1.0, 0.0, 0.0, 0.0, 0.0))
    assert normalized == (1.0, 0.0, 0.0, 0.0, 0.0)


def test_normalize_parity_random_inputs_always_sum_exactly_one() -> None:
    rng = random.Random(42)
    for _ in range(5000):
        raw = [rng.random() for _ in range(5)]
        total = sum(raw)
        values = tuple(round(v / total, rng.choice([2, 3, 6, 15])) for v in raw)
        normalized = normalize_parity_fractions(values)
        assert _rufas_sum(normalized) == 1.0
        assert all(v >= 0 for v in normalized)


def test_normalize_parity_rejects_zero_sum() -> None:
    with pytest.raises(ValueError):
        normalize_parity_fractions((0.0, 0.0, 0.0, 0.0, 0.0))


# --- surge terms (end-to-end runs, 22/12/2026: overstock with extra calves / dry cows) ---


def _built_stalls(template_animal: dict[str, Any], **herd: Any) -> dict[str, int]:
    content = build_animal(template_animal, make_herd(**herd)).content
    return {p["animal_combination"]: p["number_of_stalls"] for p in content["pen_information"]}


def test_template_proportions_add_no_surge(template_animal: dict[str, Any]) -> None:
    result = stalls(template_animal, template_calf_num=8, template_milking_fraction=0.8356)
    assert result == {"CALF": 15, "GROWING": 90, "CLOSE_UP": 22, "LAC_COW": 88}


def test_extra_calves_add_growing_stalls(template_animal: dict[str, Any]) -> None:
    # Scenario 1 of the runs: 300 lactating / 0.85 -> 353 cows, 150 calves; the growing pen
    # peaked at 445 animals against a capacity of 381 (318 stalls).
    result = _built_stalls(template_animal, lactating_cows=300, milking_fraction=0.85, calves=150)
    extra_calves = 150 - 8 * 3.53
    assert result["GROWING"] == math.ceil(90 * 3.53 + extra_calves / 1.2)
    assert math.floor(result["GROWING"] * 1.2) >= 445


def test_extra_dry_cows_add_close_up_calf_and_growing_stalls(
    template_animal: dict[str, Any],
) -> None:
    # Scenario 5: 60 / 0.30 -> 200 cows, 140 dry on day 0; close-up held 145 (capacity 52),
    # calf pen up to 82 (36), growing pen up to 243 (216).
    result = _built_stalls(template_animal, lactating_cows=60, milking_fraction=0.30, calves=20)
    extra_dry = 200 * (0.8356 - 0.30)
    assert result["CLOSE_UP"] == math.ceil(22 * 2 + extra_dry / 1.2)
    assert math.floor(result["CLOSE_UP"] * 1.2) >= 145
    assert math.floor(result["CALF"] * 1.2) >= 82
    assert math.floor(result["GROWING"] * 1.2) >= 243


def test_stall_note_shows_surge_term(template_animal: dict[str, Any]) -> None:
    herd = make_herd(lactating_cows=60, milking_fraction=0.30, calves=20)
    mapping = mapping_by_target(build_animal(template_animal, herd))
    assert "/ 1.2" in mapping["animal.pen_information.2.number_of_stalls"].note


@pytest.mark.parametrize(("fraction", "warned"), [(0.30, True), (0.85, False), (0.98, True)])
def test_far_from_steady_milking_fraction_warns(
    template_animal: dict[str, Any], fraction: float, warned: bool
) -> None:
    converted = build_animal(
        template_animal, make_herd(lactating_cows=60, milking_fraction=fraction)
    )
    assert any("steady state" in w for w in converted.warnings) is warned


def test_annual_milk_yield_gives_back_per_cow_value(template_animal: dict[str, Any]) -> None:
    herd = make_herd(lactating_cows=300, milking_fraction=0.85, annual_milk_yield_per_cow_kg=9000)
    info = build_animal(template_animal, herd).content["herd_information"]
    # RuFaS: per-cow target = annual_milk_yield / (cow_num * milking_cow_fraction)
    assert info["annual_milk_yield"] / (info["cow_num"] * info["milking_cow_fraction"]) == (
        pytest.approx(9000, rel=1e-12)
    )
