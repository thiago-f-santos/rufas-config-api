from datetime import date

import pytest
from sqlalchemy.exc import OperationalError, ProgrammingError

from rufas_config_api.domain import Location, Period
from rufas_config_api.domain.scenario import FarmSpec, FieldSpec, HerdSpec
from rufas_config_api.errors import InvalidPeriodError
from rufas_config_api.scenarios.assembly import (
    ResolvedRegion,
    build_scenario_files,
    check_form_minimums,
    choose_period,
    resolve_region,
    scenario_id,
    validate_scenario,
)
from rufas_config_api.scenarios.config import MISSING_REGION_WARNING
from rufas_config_api.scenarios.template import load_template

GOIANIA = Location(-16.68, -49.25)
GOIANIA_CODE = 5208707
PERIOD = Period(date(2023, 1, 1), date(2025, 12, 31), date(2025, 12, 31))


def make_farm(fields: tuple[float, ...] = (40.0, 25.0), **herd) -> FarmSpec:
    values = {
        "lactating_cows": 300,
        "calves": 150,
        "milking_fraction": 0.85,
        "parity_fractions": (0.36, 0.26, 0.18, 0.11, 0.09),
        "milkings_per_day": 2,
        "annual_milk_yield_per_cow_kg": 9000.0,
    }
    values.update(herd)
    return FarmSpec(
        herd=HerdSpec(**values),
        fields=tuple(FieldSpec(a) for a in fields),
        max_milk_reduction=2.0,
    )


# --- period -------------------------------------------------------------------


def test_period_defaults_to_last_complete_years():
    choice = choose_period(3, None, today=date(2026, 12, 22), lag_days=7)
    assert choice.period == Period(date(2023, 1, 1), date(2025, 12, 31), date(2025, 12, 31))
    assert choice.how == "last_complete_years"
    assert choice.requested == {"years": 3, "start_year": None}


def test_period_includes_previous_year_once_complete_with_lag():
    choice = choose_period(1, None, today=date(2027, 1, 8), lag_days=7)
    assert choice.period.start == date(2026, 1, 1)
    assert choice.period.end == date(2026, 12, 31)


def test_period_shifts_back_when_last_year_incomplete_with_lag():
    choice = choose_period(1, None, today=date(2027, 1, 3), lag_days=7)
    assert choice.period.start == date(2025, 1, 1)
    assert not choice.period.truncated


def test_period_from_start_year():
    choice = choose_period(3, 2020, today=date(2026, 12, 22), lag_days=7)
    assert choice.period == Period(date(2020, 1, 1), date(2022, 12, 31), date(2022, 12, 31))
    assert choice.how == "start_year"


def test_period_from_start_year_must_be_complete():
    with pytest.raises(InvalidPeriodError, match="complete years"):
        choose_period(3, 2024, today=date(2026, 12, 22), lag_days=7)


@pytest.mark.parametrize(("years", "start_year"), [(3, 2026), (3, 2025), (1, 2026), (2, 2030)])
def test_period_ending_this_year_or_later_says_complete_years(years, start_year):
    with pytest.raises(InvalidPeriodError, match="complete years") as error:
        choose_period(years, start_year, today=date(2026, 12, 22), lag_days=7)
    assert "start_year + years - 1" in error.value.message


def test_period_last_year_complete_on_first_days_of_next_year():
    # today 2027-01-03, lag 7: 2026 is not available yet even though the year is over.
    with pytest.raises(InvalidPeriodError, match="complete years"):
        choose_period(1, 2026, today=date(2027, 1, 3), lag_days=7)
    choice = choose_period(1, 2026, today=date(2027, 1, 8), lag_days=7)
    assert choice.period.end == date(2026, 12, 31)


# --- MILKIA minimums -------------------------------------------------------------


def test_minimums_pass():
    herd = make_farm().herd
    assert check_form_minimums(herd, min_lactating_cows=60, min_milking_fraction=0.3) == []


def test_minimums_list_every_violation():
    herd = make_farm(lactating_cows=50, milking_fraction=0.2).herd
    issues = check_form_minimums(herd, min_lactating_cows=60, min_milking_fraction=0.3)
    assert [(i.file, i.path, i.value) for i in issues] == [
        ("form", "herd.lactating_cows", 50),
        ("form", "herd.milking_fraction_day1", 0.2),
    ]
    assert "60" in issues[0].message and "0.3" in issues[1].message


# --- scenario id ----------------------------------------------------------------


def test_scenario_id_is_stable_and_sensitive():
    def make(request, **overrides):
        kwargs = {
            "fork_commit": "abc",
            "region_code": 1,
            "period": PERIOD,
            "generator_version": "0.1.0",
        }
        kwargs.update(overrides)
        return scenario_id(request, **kwargs)

    request = {"b": 1, "a": [1, 2]}
    first = make(request)
    assert first == make({"a": [1, 2], "b": 1})
    assert len(first) == 16 and int(first, 16) >= 0
    assert first != make(request, fork_commit="abd")
    assert first != make(request, region_code=None)
    assert first != make(request, generator_version="0.2.0")
    other = Period(date(2022, 1, 1), date(2024, 12, 31), date(2024, 12, 31))
    assert first != make(request, period=other)


def test_scenario_id_rejects_non_finite_numbers():
    with pytest.raises(ValueError):
        scenario_id(
            {"a": float("inf")},
            fork_commit="abc",
            region_code=None,
            period=PERIOD,
            generator_version="0.1.0",
        )


# --- region -----------------------------------------------------------------------


class StubResolver:
    def __init__(self, code=None, error: Exception | None = None):
        self.code = code
        self.error = error
        self.calls = 0

    async def resolve(self, location):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.code


async def test_region_from_form_wins():
    resolver = StubResolver(GOIANIA_CODE)
    names = {5300108: "Brasília", GOIANIA_CODE: "Goiânia"}
    region = await resolve_region(5300108, GOIANIA, resolver, names)
    assert (region.code, region.name, region.source) == (5300108, "Brasília", "form")
    assert region.warning is not None
    assert f"{GOIANIA_CODE} (Goiânia), in a different state (UF)" in region.warning


async def test_form_region_matching_location_has_no_warning():
    resolver = StubResolver(GOIANIA_CODE)
    region = await resolve_region(GOIANIA_CODE, GOIANIA, resolver, {GOIANIA_CODE: "Goiânia"})
    assert region == ResolvedRegion(GOIANIA_CODE, "Goiânia", "form")


async def test_form_region_same_uf_other_municipality_warns():
    region = await resolve_region(
        5210000, GOIANIA, StubResolver(GOIANIA_CODE), {5210000: "Inhumas"}
    )
    assert region.code == 5210000
    assert "in the same UF" in (region.warning or "")


async def test_form_region_kept_when_lookup_fails():
    from sqlalchemy.exc import OperationalError

    resolver = StubResolver(None, OperationalError("x", {}, Exception("down")))
    region = await resolve_region(5300108, GOIANIA, resolver, {5300108: "Brasília"})
    assert region == ResolvedRegion(5300108, "Brasília", "form")


async def test_unknown_form_region_is_kept_with_warning():
    region = await resolve_region(1234567, GOIANIA, StubResolver(GOIANIA_CODE), {})
    assert (region.code, region.name, region.source) == (1234567, None, "form")
    assert region.warning and "1234567" in region.warning


@pytest.mark.parametrize("error", [ConnectionRefusedError("down"), OperationalError("x", {}, None)])
async def test_region_database_down_is_unresolved_with_warning(error):
    region = await resolve_region(None, GOIANIA, StubResolver(error=error), {})
    assert region.code is None and region.source == "none"
    assert type(error).__name__ in region.warning


async def test_region_from_location():
    region = await resolve_region(None, GOIANIA, StubResolver(GOIANIA_CODE), {GOIANIA_CODE: "G"})
    assert region == ResolvedRegion(GOIANIA_CODE, "G", "location")


async def test_region_unresolved():
    region = await resolve_region(None, GOIANIA, StubResolver(None), {})
    assert region == ResolvedRegion(None, None, "none")


async def test_region_missing_table_is_unresolved_with_warning():
    error = ProgrammingError("SELECT", {}, Exception('relation "municipalities" does not exist'))
    region = await resolve_region(None, GOIANIA, StubResolver(error=error), {})
    assert region.code is None and region.source == "none"
    assert region.warning and "municipality lookup failed" in region.warning.lower()


# --- files ------------------------------------------------------------------------


def test_build_scenario_files_two_fields():
    t = load_template()
    region = ResolvedRegion(GOIANIA_CODE, "Goiânia", "location")
    built = build_scenario_files(t, make_farm(), GOIANIA, PERIOD, region)
    assert list(built.files) == ["config", "animal", "feed", "field_1", "field_2"]
    assert built.files["config"]["region_code"] == GOIANIA_CODE
    assert built.files["config"]["country"] == "BRA"
    assert built.files["field_2"]["field_size"] == 25.0
    entry = next(m for m in built.mapping if m.target == "config.region_code")
    assert entry.source == "location"
    assert "Goiânia" in entry.note
    assert built.cow_num == 353
    assert built.k == pytest.approx(3.53)
    assert [s["number_of_stalls"] for s in built.stalls] == [
        p["number_of_stalls"] for p in built.files["animal"]["pen_information"]
    ]
    assert validate_scenario(built.files, t) == []


def test_build_scenario_files_form_region_keeps_form_source():
    t = load_template()
    built = build_scenario_files(
        t, make_farm(), GOIANIA, PERIOD, ResolvedRegion(5300108, None, "form")
    )
    entry = next(m for m in built.mapping if m.target == "config.region_code")
    assert entry.source == "form.region_code"


def test_build_scenario_files_without_region_warns():
    t = load_template()
    built = build_scenario_files(
        t, make_farm(), GOIANIA, PERIOD, ResolvedRegion(None, None, "none")
    )
    assert "region_code" not in built.files["config"]
    assert MISSING_REGION_WARNING in built.warnings


def test_build_scenario_files_one_field():
    t = load_template()
    built = build_scenario_files(
        t,
        make_farm(fields=(40.0,)),
        GOIANIA,
        PERIOD,
        ResolvedRegion(GOIANIA_CODE, None, "location"),
    )
    assert list(built.files) == ["config", "animal", "feed", "field_1", "feed_storage_instances"]
    assert built.files["feed_storage_instances"] == {
        "feed_storages": ["corn_silage_storage_1", "alfalfa_silage_storage_1"]
    }
    assert validate_scenario(built.files, t) == []


def test_build_scenario_files_collects_herd_warnings():
    t = load_template()
    farm = make_farm(lactating_cows=6, calves=2, milking_fraction=1.0)
    built = build_scenario_files(t, farm, GOIANIA, PERIOD, ResolvedRegion(1, None, "form"))
    assert any("heiferIII_num_springers" in w for w in built.warnings)
    assert any("Lactation curve" in w for w in built.warnings)


def test_validate_scenario_reports_schema_and_cross_issues():
    t = load_template()
    built = build_scenario_files(t, make_farm(), GOIANIA, PERIOD, ResolvedRegion(1, None, "form"))
    built.files["field_1"]["field_size"] = -1
    built.files["animal"]["pen_information"][0]["number_of_stalls"] = 1
    issues = validate_scenario(built.files, t)
    assert {i.file for i in issues} >= {"field_1", "animal"}
