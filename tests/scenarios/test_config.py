import copy
import re
from datetime import date

import pytest

from rufas_config_api.domain.query import Period
from rufas_config_api.scenarios.config import (
    MISSING_REGION_WARNING,
    build_config,
    to_rufas_date,
)
from rufas_config_api.scenarios.template import load_template

GOIANIA_IBGE = 5208707
PERIOD = Period(start=date(2023, 1, 1), end=date(2025, 12, 31), requested_end=date(2025, 12, 31))


def _date_pattern() -> re.Pattern[str]:
    return re.compile(load_template().properties["config_properties"]["start_date"]["pattern"])


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (date(2023, 1, 1), "2023:1"),
        (date(2023, 1, 9), "2023:9"),
        (date(2023, 1, 10), "2023:10"),
        (date(2023, 4, 10), "2023:100"),
        (date(2023, 12, 31), "2023:365"),
        (date(2024, 2, 29), "2024:60"),
        (date(2024, 3, 1), "2024:61"),
        (date(2024, 12, 31), "2024:366"),
        (date(2000, 12, 31), "2000:366"),
        (date(1984, 1, 1), "1984:1"),
    ],
)
def test_to_rufas_date(day: date, expected: str) -> None:
    result = to_rufas_date(day)

    assert result == expected
    assert _date_pattern().match(result)


def test_build_config_sets_period_and_region() -> None:
    template = load_template().config

    result = build_config(template, PERIOD, GOIANIA_IBGE)

    content = result.content
    assert content["start_date"] == "2023:1"
    assert content["end_date"] == "2025:365"
    assert content["country"] == "BRA"
    assert content["region_code"] == GOIANIA_IBGE
    assert content["FIPS_county_code"] is None
    assert MISSING_REGION_WARNING not in result.warnings


def test_build_config_uses_period_end_not_requested_end() -> None:
    truncated = Period(date(2026, 1, 1), date(2026, 12, 20), requested_end=date(2026, 12, 31))

    content = build_config(load_template().config, truncated, GOIANIA_IBGE).content

    assert content["end_date"] == "2026:354"


def test_build_config_leap_year_end() -> None:
    period = Period(date(2022, 1, 1), date(2024, 12, 31), date(2024, 12, 31))

    content = build_config(load_template().config, period, GOIANIA_IBGE).content

    assert content["end_date"] == "2024:366"


def test_build_config_without_region_omits_it_and_warns() -> None:
    result = build_config(load_template().config, PERIOD, None)

    assert "region_code" not in result.content
    assert result.content["country"] == "BRA"
    assert result.content["FIPS_county_code"] is None
    assert MISSING_REGION_WARNING in result.warnings
    assert "omitted" in MISSING_REGION_WARNING
    assert all(entry.target != "config.region_code" for entry in result.mapping)


def test_build_config_keeps_template_settings() -> None:
    template = load_template().config

    content = build_config(template, PERIOD, GOIANIA_IBGE).content

    for name in (
        "random_seed",
        "set_seed",
        "simulate_animals",
        "nutrient_standard",
        "include_detailed_values",
    ):
        assert content[name] == template[name]
    assert set(content) == set(template) | {"country", "region_code"}


def test_build_config_does_not_mutate_template() -> None:
    template = load_template().config
    snapshot = copy.deepcopy(template)

    build_config(template, PERIOD, GOIANIA_IBGE)
    build_config(template, PERIOD, None)

    assert template == snapshot


def test_build_config_mapping_has_one_entry_per_value_set() -> None:
    result = build_config(load_template().config, PERIOD, GOIANIA_IBGE)

    by_target = {entry.target: entry for entry in result.mapping}
    assert set(by_target) == {
        "config.start_date",
        "config.end_date",
        "config.country",
        "config.region_code",
        "config.FIPS_county_code",
    }
    assert len(result.mapping) == len(by_target)
    assert by_target["config.start_date"].value == "2023:1"
    assert by_target["config.start_date"].source == "rule"
    assert by_target["config.end_date"].value == "2025:365"
    assert by_target["config.region_code"].source == "form.region_code"
    assert by_target["config.region_code"].value == GOIANIA_IBGE
    assert by_target["config.country"].value == "BRA"
    assert by_target["config.FIPS_county_code"].value is None


def test_build_config_without_region_removes_existing_template_key() -> None:
    template = {**load_template().config, "region_code": 123}

    result = build_config(template, PERIOD, None)

    assert "region_code" not in result.content
    assert MISSING_REGION_WARNING in result.warnings
    assert template["region_code"] == 123


@pytest.mark.parametrize("end_year", [2005, 2017, 2025])
def test_build_config_warns_when_lactation_year_adjustment_is_unavailable(end_year: int) -> None:
    period = Period(date(end_year, 1, 1), date(end_year, 12, 31), date(end_year, 12, 31))

    result = build_config(load_template().config, period, GOIANIA_IBGE)

    lactation = [w for w in result.warnings if w.startswith("Lactation curve")]
    assert len(lactation) == 1
    assert str(end_year) in lactation[0]
    assert "2006" in lactation[0]
    assert "2016" in lactation[0]


@pytest.mark.parametrize(("end_year", "warned"), [(2024, False), (2025, True)])
def test_build_config_warns_after_genetics_data(end_year: int, warned: bool) -> None:
    period = Period(date(end_year, 1, 1), date(end_year, 12, 31), date(end_year, 12, 31))
    result = build_config(load_template().config, period, GOIANIA_IBGE)
    assert any("genetics data ends in 2024" in w for w in result.warnings) is warned


@pytest.mark.parametrize("end_year", [2006, 2010, 2016])
def test_build_config_no_year_warning_inside_adjustment_range(end_year: int) -> None:
    period = Period(date(end_year, 1, 1), date(end_year, 12, 31), date(end_year, 12, 31))

    assert build_config(load_template().config, period, GOIANIA_IBGE).warnings == ()
