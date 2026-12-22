import copy
import csv
import hashlib
import io
import json
import zipfile
from datetime import date, datetime

import httpx
import pytest
from fastapi.testclient import TestClient

from rufas_config_api.api.dependencies import get_today
from rufas_config_api.config import Settings
from rufas_config_api.main import create_app
from rufas_config_api.scenarios.config import MISSING_REGION_WARNING
from rufas_config_api.scenarios.template import load_template
from rufas_config_api.scenarios.validation import validate_cross_rules, validate_schema

BASE_URL = "https://power.test"
NASA_ENDPOINT = f"{BASE_URL}/api/temporal/daily/point"
TODAY = date(2026, 12, 22)
GOIANIA_CODE = 5208707

REQUEST = {
    "form_version": "1",
    "location": {"latitude": -16.68, "longitude": -49.25},
    "simulation": {"years": 3, "start_year": None},
    "herd": {
        "lactating_cows": 300,
        "calves": 150,
        "milking_fraction_day1": 0.85,
        "parity_fractions": [0.36, 0.26, 0.18, 0.11, 0.09],
        "milkings_per_day": 2,
        "annual_milk_yield_per_cow_kg": 9000,
    },
    "feed": {"max_milk_reduction_kg": 2.0},
    "fields": [{"area_ha": 40.0}, {"area_ha": 25.0}],
}
TWO_FIELD_FILES = [
    "metadata.json",
    "config.json",
    "animal.json",
    "feed.json",
    "field_1.json",
    "field_2.json",
    "weather.csv",
    "soil.json",
    "provenance.json",
    "manifest.json",
]


class StubResolver:
    def __init__(self, code: int | None, error: Exception | None = None) -> None:
        self.code = code
        self.error = error
        self.calls = 0

    async def resolve(self, location):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.code


def make_client(soil_catalog_path, resolver=None, **settings_overrides) -> TestClient:
    settings = Settings(
        nasa_power_base_url=BASE_URL,
        nasa_timeout_seconds=5,
        soil_catalog_path=soil_catalog_path,
        database_url="sqlite:///:memory:",
        **settings_overrides,
    )
    app = create_app(settings)
    if resolver is not None:
        app.state.municipality_resolver = resolver
    app.dependency_overrides[get_today] = lambda: TODAY
    return TestClient(app)


@pytest.fixture
def client(soil_catalog_path):
    with make_client(soil_catalog_path) as test_client:
        yield test_client


@pytest.fixture
def nasa(respx_mock, nasa_payload):
    def respond(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        start = datetime.strptime(params["start"], "%Y%m%d").date()
        end = datetime.strptime(params["end"], "%Y%m%d").date()
        return httpx.Response(200, json=nasa_payload(start, end))

    return respx_mock.get(NASA_ENDPOINT).mock(side_effect=respond)


def read_zip(response) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def as_json(files: dict[str, bytes], name: str):
    return json.loads(files[name])


def request_with(**changes):
    body = copy.deepcopy(REQUEST)
    for dotted, value in changes.items():
        *parents, key = dotted.split("__")
        node = body
        for part in parents:
            node = node[part]
        node[key] = value
    return body


def post(client, body=None):
    return client.post("/scenarios", json=REQUEST if body is None else body)


# --- end to end -----------------------------------------------------------------


def test_returns_complete_scenario_zip(client, nasa):
    response = post(client)

    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/zip"
    files = read_zip(response)
    assert list(files) == TWO_FIELD_FILES
    provenance = as_json(files, "provenance.json")
    scenario = provenance["scenario_id"]
    assert len(scenario) == 16
    assert (
        response.headers["content-disposition"]
        == f'attachment; filename="rufas_scenario_{scenario}.zip"'
    )
    assert nasa.call_count == 1


def test_manifest_hashes_match(client, nasa):
    files = read_zip(post(client))
    manifest = as_json(files, "manifest.json")
    assert [e["path"] for e in manifest["files"]] == TWO_FIELD_FILES[:-1]
    for entry in manifest["files"]:
        assert entry["sha256"] == hashlib.sha256(files[entry["path"]]).hexdigest()
        assert entry["bytes"] == len(files[entry["path"]])


def test_metadata_paths(client, nasa):
    files = read_zip(post(client))
    scenario = as_json(files, "provenance.json")["scenario_id"]
    base = f"input/scenarios/{scenario}"
    metadata = as_json(files, "metadata.json")
    template = load_template().metadata
    paths = {key: entry.get("path") for key, entry in metadata["files"].items()}
    expected_generated = {
        "config": f"{base}/config.json",
        "animal": f"{base}/animal.json",
        "feed": f"{base}/feed.json",
        "field_1": f"{base}/field_1.json",
        "field_2": f"{base}/field_2.json",
        "weather": f"{base}/weather.csv",
        "soil_1": f"{base}/soil.json",
        "soil_2": f"{base}/soil.json",
    }
    for key, path in expected_generated.items():
        assert paths[key] == path
        assert path.removeprefix(f"{base}/") in files  # metadata points to a packaged file
    for key, entry in metadata["files"].items():
        if key not in expected_generated:
            assert entry == template["files"][key]
    assert metadata["cross-validation"] == template["cross-validation"]
    assert metadata["runtime_metadata"] == template["runtime_metadata"]


def _weather_days(files) -> tuple[str, str]:
    rows = list(csv.DictReader(io.StringIO(files["weather.csv"].decode())))
    return f"{rows[0]['year']}:{rows[0]['jday']}", f"{rows[-1]['year']}:{rows[-1]['jday']}"


def test_config_is_brazilian_and_matches_weather(client, nasa):
    files = read_zip(post(client))
    config = as_json(files, "config.json")
    assert config["country"] == "BRA"
    assert config["region_code"] == GOIANIA_CODE
    assert config["FIPS_county_code"] is None
    assert (config["start_date"], config["end_date"]) == ("2023:1", "2025:365")
    assert _weather_days(files) == (config["start_date"], config["end_date"])
    rows = files["weather.csv"].decode().splitlines()[1:]
    assert len(rows) == 365 + 366 + 365
    assert any(row.startswith("2024,366,") for row in rows)


def test_animal_matches_form(client, nasa):
    files = read_zip(post(client))
    animal = as_json(files, "animal.json")
    info = animal["herd_information"]
    assert info["cow_num"] == round(300 / 0.85) == info["herd_num"]
    assert info["calf_num"] == 150
    assert info["annual_milk_yield"] == pytest.approx(9000 * 353 * 0.85)  # cow_num x f
    assert animal["animal_config"]["management_decisions"]["cow_times_milked_per_day"] == 2
    pens = animal["pen_information"]
    assert [p["animal_combination"] for p in pens] == ["CALF", "GROWING", "CLOSE_UP", "LAC_COW"]
    density = [p["max_stocking_density"] for p in pens]
    assert pens[0]["number_of_stalls"] >= 150 / density[0]
    assert pens[3]["number_of_stalls"] >= info["cow_num"] * 0.85 / density[3]
    provenance = as_json(files, "provenance.json")
    stalls = [s["number_of_stalls"] for s in provenance["herd_scaling"]["stalls"]]
    assert stalls == [p["number_of_stalls"] for p in pens]
    assert provenance["herd_scaling"]["cow_num"] == info["cow_num"]


def test_fields_and_feed_match_form(client, nasa):
    files = read_zip(post(client))
    field_1, field_2 = as_json(files, "field_1.json"), as_json(files, "field_2.json")
    assert (field_1["field_size"], field_2["field_size"]) == (40.0, 25.0)
    assert field_1["latitude"] == -16.68 and field_1["absolute_latitude"] == 16.68
    assert field_2["soil_specification"] == "soil_2"
    assert as_json(files, "feed.json")["milk_reduction_maximum"] == 2.0


def test_generated_files_pass_rufas_validation(client, nasa):
    files = read_zip(post(client))
    metadata = as_json(files, "metadata.json")
    properties = load_template().properties
    generated = {
        key: as_json(files, f"{key}.json")
        for key in ("config", "animal", "feed", "field_1", "field_2")
    }
    assert validate_schema(generated, metadata, properties) == []
    assert validate_cross_rules(generated, metadata, properties) == []


def test_provenance_records_mapping_warnings_and_providers(client, nasa):
    provenance = as_json(read_zip(post(client)), "provenance.json")
    assert provenance["service"]["name"] == "rufas-config-api"
    assert provenance["generated_at"]
    assert provenance["form_version"] == "1"
    rufas = provenance["rufas"]
    assert rufas["release"] == "v1.0.6"
    assert rufas["template"] == "freestall"
    assert rufas["fork_commit"] and rufas["upstream_commit"] and rufas["fork_repository"]
    assert provenance["request"]["herd"]["lactating_cows"] == 300
    assert provenance["period"]["how"] == "last_complete_years"
    assert provenance["period"]["effective"] == {"start": "2023-01-01", "end": "2025-12-31"}
    assert provenance["period"]["requested"] == {"years": 3, "start_year": None}
    assert provenance["location"] == {"latitude": -16.68, "longitude": -49.25}
    assert provenance["region"]["code"] == GOIANIA_CODE
    assert provenance["region"]["name"] == "Goiânia"
    assert provenance["region"]["source"] == "location"
    assert provenance["herd_scaling"]["k"] == pytest.approx(3.53)
    targets = {m["target"]: m for m in provenance["mapping"]}
    assert targets["animal.herd_information.annual_milk_yield"]["value"] == pytest.approx(
        9000 * 353 * 0.85
    )
    assert targets["config.region_code"]["source"] == "location"
    assert targets["feed.milk_reduction_maximum"]["source"] == "form.feed.max_milk_reduction_kg"
    assert any("Lactation curve" in w for w in provenance["warnings"])
    assert set(provenance["providers"]) == {"weather", "soil"}
    assert provenance["providers"]["soil"]["profile_id"] == "go_test_a"


def test_start_year_selects_years(client, nasa):
    response = post(client, request_with(simulation__start_year=2020, simulation__years=2))
    assert response.status_code == 200, response.text
    files = read_zip(response)
    config = as_json(files, "config.json")
    assert (config["start_date"], config["end_date"]) == ("2020:1", "2021:365")
    assert as_json(files, "provenance.json")["period"]["how"] == "start_year"


# --- region -----------------------------------------------------------------------


def test_client_region_code_wins(soil_catalog_path, nasa):
    resolver = StubResolver(GOIANIA_CODE)
    with make_client(soil_catalog_path, resolver) as client:
        response = post(client, request_with(region_code=5300108))
    assert response.status_code == 200, response.text
    files = read_zip(response)
    assert as_json(files, "config.json")["region_code"] == 5300108
    provenance = as_json(files, "provenance.json")
    assert provenance["region"] == {"code": 5300108, "name": "Brasília", "source": "form"}
    targets = {m["target"]: m for m in provenance["mapping"]}
    assert targets["config.region_code"]["source"] == "form.region_code"
    assert any("differs from the municipality of the location" in w for w in provenance["warnings"])


def test_unresolved_region_is_omitted_with_warning(soil_catalog_path, nasa):
    with make_client(soil_catalog_path, StubResolver(None)) as client:
        response = post(client)
    assert response.status_code == 200, response.text
    files = read_zip(response)
    assert "region_code" not in as_json(files, "config.json")
    provenance = as_json(files, "provenance.json")
    assert provenance["region"] == {"code": None, "name": None, "source": "none"}
    assert MISSING_REGION_WARNING in provenance["warnings"]


def test_unknown_client_region_code_is_kept_with_warning(client, nasa):
    response = post(client, request_with(region_code=1234567))
    assert response.status_code == 200, response.text
    files = read_zip(response)
    assert as_json(files, "config.json")["region_code"] == 1234567
    provenance = as_json(files, "provenance.json")
    assert provenance["region"] == {"code": 1234567, "name": None, "source": "form"}
    assert any("1234567" in w for w in provenance["warnings"])


def test_failing_resolver_degrades_to_warning(soil_catalog_path, nasa):
    from sqlalchemy.exc import ProgrammingError

    error = ProgrammingError("SELECT", {}, Exception("relation does not exist"))
    with make_client(soil_catalog_path, StubResolver(None, error)) as client:
        response = post(client)
    assert response.status_code == 200, response.text
    files = read_zip(response)
    assert "region_code" not in as_json(files, "config.json")
    warnings = as_json(files, "provenance.json")["warnings"]
    assert any("ProgrammingError" in w for w in warnings)
    assert MISSING_REGION_WARNING in warnings


def test_soil_provider_warning_reaches_top_level_warnings(soil_catalog_path, nasa):
    # (-16.36, -49.49) has no exact profile; the nearest is tens of km away, beyond 1 km.
    body = request_with(location={"latitude": -16.36, "longitude": -49.49})
    with make_client(soil_catalog_path, soil_warning_distance_km=1.0) as client:
        response = post(client, body)
    assert response.status_code == 200, response.text
    provenance = as_json(read_zip(response), "provenance.json")
    soil_warning = provenance["providers"]["soil"]["warning"]
    assert soil_warning
    assert f"soil: {soil_warning}" in provenance["warnings"]


# --- one field --------------------------------------------------------------------


def test_one_field_scenario(client, nasa):
    response = post(client, request_with(fields=[{"area_ha": 40.0}]))
    assert response.status_code == 200, response.text
    files = read_zip(response)
    assert "field_2.json" not in files
    assert "feed_storages.json" in files
    metadata = as_json(files, "metadata.json")
    scenario = as_json(files, "provenance.json")["scenario_id"]
    keys = set(metadata["files"])
    assert keys.isdisjoint(
        {"field_2", "soil_2", "CornGrain-AlfHay", "fertilizer_schedule_2", "manure_schedule_2"}
    )
    assert "tillage_schedule_2" not in keys
    storage = metadata["files"]["feed_storage_instances"]
    assert storage["path"] == f"input/scenarios/{scenario}/feed_storages.json"
    assert as_json(files, "feed_storages.json") == {
        "feed_storages": ["corn_silage_storage_1", "alfalfa_silage_storage_1"]
    }
    properties = load_template().properties
    generated = {key: as_json(files, f"{key}.json") for key in ("config", "animal", "feed")}
    generated["field_1"] = as_json(files, "field_1.json")
    generated["feed_storage_instances"] = as_json(files, "feed_storages.json")
    assert validate_schema(generated, metadata, properties) == []
    assert validate_cross_rules(generated, metadata, properties) == []
    manifest = as_json(files, "manifest.json")
    assert {e["path"] for e in manifest["files"]} == set(files) - {"manifest.json"}


# --- determinism ------------------------------------------------------------------


def test_same_request_gives_same_id_and_files(client, nasa):
    first, second = read_zip(post(client)), read_zip(post(client))
    assert first.keys() == second.keys()
    for name in first:
        if name not in {"provenance.json", "manifest.json"}:
            assert first[name] == second[name], name
    p1, p2 = as_json(first, "provenance.json"), as_json(second, "provenance.json")
    assert p1["scenario_id"] == p2["scenario_id"]
    for p in (p1, p2):
        del p["generated_at"]
        del p["providers"]["weather"]["retrieved_at"]
    assert p1 == p2


def test_id_ignores_json_spelling_of_the_same_request(client, nasa):
    first = as_json(read_zip(post(client)), "provenance.json")["scenario_id"]
    body = request_with(fields=[{"area_ha": 40}, {"area_ha": 25}])
    del body["simulation"]["start_year"]
    reordered = dict(reversed(list(body.items())))
    second = as_json(read_zip(post(client, reordered)), "provenance.json")["scenario_id"]
    assert first == second


def test_different_request_gives_different_id(client, nasa):
    first = as_json(read_zip(post(client)), "provenance.json")["scenario_id"]
    other = request_with(herd__calves=151)
    second = as_json(read_zip(post(client, other)), "provenance.json")["scenario_id"]
    assert first != second


# --- errors -----------------------------------------------------------------------


def test_below_milkia_minimums_lists_all_violations(client, nasa):
    body = request_with(herd__lactating_cows=50, herd__milking_fraction_day1=0.2)
    response = post(client, body)
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert "MILKIA" in detail["message"]
    assert [(i["file"], i["path"], i["value"]) for i in detail["issues"]] == [
        ("form", "herd.lactating_cows", 50),
        ("form", "herd.milking_fraction_day1", 0.2),
    ]
    assert nasa.call_count == 0


@pytest.mark.parametrize(
    ("changes", "fragment"),
    [
        ({"herd__parity_fractions": [0.5, 0.2, 0.1, 0.1, 0.05]}, "sum to 1.0"),
        ({"form_version": "2"}, "form_version"),
        ({"simulation__start_year": 1983}, "start_year"),
        ({"herd__lactating_cows": 5, "herd__milking_fraction_day1": 1.0}, "cow_num >= 6"),
        ({"fields": []}, "fields"),
        ({"herd__milkings_per_day": 4}, "milkings_per_day"),
        ({"herd__milkings_per_day": True}, "milkings_per_day"),
        ({"simulation__years": True}, "years"),
        ({"herd__lactating_cows": 10**400}, "lactating_cows"),
        ({"herd__lactating_cows": 20_001}, "lactating_cows"),
        ({"herd__calves": 10**30}, "calves"),
        ({"herd__annual_milk_yield_per_cow_kg": 1e306}, "annual_milk_yield_per_cow_kg"),
        ({"fields": [{"area_ha": 1e300}]}, "area_ha"),
    ],
)
def test_invalid_form_is_rejected(client, nasa, changes, fragment):
    response = post(client, request_with(**changes))
    assert response.status_code == 422
    assert fragment in response.text
    assert nasa.call_count == 0


@pytest.mark.parametrize("field", ['"area_ha": Infinity', '"area_ha": NaN'])
def test_non_finite_numbers_are_rejected(client, nasa, field):
    body = json.dumps(REQUEST).replace('"area_ha": 40.0', field)
    response = client.post("/scenarios", content=body, headers={"content-type": "application/json"})
    assert response.status_code == 422
    assert nasa.call_count == 0


def test_minimums_and_generated_issues_are_reported_together(client, nasa, monkeypatch):
    from rufas_config_api.api import scenarios as route
    from rufas_config_api.errors import ValidationIssue

    monkeypatch.setattr(
        route, "validate_scenario", lambda files, template: [ValidationIssue("animal", "x", "bad")]
    )
    response = post(client, request_with(herd__lactating_cows=50))
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["message"] == route.MILKIA_MINIMUMS_MESSAGE
    assert [(i["file"], i["path"]) for i in detail["issues"]] == [
        ("form", "herd.lactating_cows"),
        ("animal", "x"),
    ]


def test_future_start_year_period_is_rejected(client, nasa):
    response = post(client, request_with(simulation__start_year=2025, simulation__years=3))
    assert response.status_code == 422
    assert "start_year + years - 1 = 2027" in response.json()["detail"]


def test_extra_field_is_rejected(client, nasa):
    body = request_with()
    body["herd"]["heifers"] = 10
    response = post(client, body)
    assert response.status_code == 422
    assert response.json()["detail"][0]["type"] == "extra_forbidden"


def test_incomplete_start_year_period_is_rejected(client, nasa):
    response = post(client, request_with(simulation__start_year=2024))
    assert response.status_code == 422
    assert "complete years" in response.json()["detail"]
    assert nasa.call_count == 0


def test_generated_scenario_validation_failure_is_422(client, nasa, monkeypatch):
    from rufas_config_api.api import scenarios as route
    from rufas_config_api.errors import ValidationIssue

    monkeypatch.setattr(
        route,
        "validate_scenario",
        lambda files, template: [ValidationIssue("animal", "x", "bad", 1)],
    )
    response = post(client)
    assert response.status_code == 422
    assert response.json()["detail"]["issues"] == [
        {"file": "animal", "path": "x", "message": "bad", "value": 1}
    ]


def test_soil_outside_coverage_is_422(client, nasa):
    body = request_with(location={"latitude": -12.97, "longitude": -38.5})
    response = post(client, body)
    assert response.status_code == 422
    assert "soil catalog coverage" in response.json()["detail"]["message"]


def test_nasa_failure_is_502(client, respx_mock):
    respx_mock.get(NASA_ENDPOINT).mock(return_value=httpx.Response(500))
    response = post(client)
    assert response.status_code == 502


def test_nasa_timeout_is_504(client, respx_mock):
    respx_mock.get(NASA_ENDPOINT).mock(side_effect=httpx.ReadTimeout("slow"))
    response = post(client)
    assert response.status_code == 504


# --- wiring -----------------------------------------------------------------------


def test_lifespan_loads_in_memory_resolver_and_names(soil_catalog_path):
    from rufas_config_api.providers.municipality import InMemoryMunicipalityResolver

    with make_client(soil_catalog_path) as client:
        resolver = client.app.state.municipality_resolver
        assert isinstance(resolver, InMemoryMunicipalityResolver)
        assert resolver.count > 0
        assert client.app.state.municipality_names[GOIANIA_CODE] == "Goiânia"


def test_lifespan_keeps_preset_resolver(soil_catalog_path):
    stub = StubResolver(None)
    with make_client(soil_catalog_path, stub) as client:
        assert client.app.state.municipality_resolver is stub


def test_lifespan_without_seed_resolves_nothing(soil_catalog_path, tmp_path):
    settings = Settings(
        soil_catalog_path=soil_catalog_path,
        database_url="sqlite:///:memory:",
        municipality_seed_path=tmp_path / "missing.geojson",
    )
    with TestClient(create_app(settings)) as client:
        assert client.app.state.municipality_resolver.count == 0
        assert client.app.state.municipality_names == {}


def test_request_example_is_the_tested_request():
    from rufas_config_api.api.scenarios import REQUEST_EXAMPLE

    assert REQUEST_EXAMPLE == REQUEST


def test_lifespan_can_restart_the_same_app(soil_catalog_path, nasa):
    client = make_client(soil_catalog_path)
    for _ in range(2):
        with client:
            assert post(client).status_code == 200
    assert not hasattr(client.app.state, "municipality_resolver")


class FakeEngine:
    def __init__(self) -> None:
        self.disposed = False

    async def dispose(self) -> None:
        self.disposed = True


def test_lifespan_postgres_resolver_reuses_engine_and_disposes_it(soil_catalog_path, monkeypatch):
    from rufas_config_api import main
    from rufas_config_api.providers.municipality import PostgresMunicipalityResolver

    engines: list[FakeEngine] = []

    def fake_engine(url, **kwargs):
        engines.append(FakeEngine())
        return engines[-1]

    monkeypatch.setattr(main, "create_async_engine", fake_engine)
    monkeypatch.setattr(main, "async_sessionmaker", lambda engine, **kwargs: ("factory", engine))
    settings = Settings(
        soil_catalog_path=soil_catalog_path, database_url="postgresql+asyncpg://x/y"
    )
    app = create_app(settings)
    app.state.soil_service = object()  # only the resolver needs PostgreSQL
    with TestClient(app):
        resolver = app.state.municipality_resolver
        assert isinstance(resolver, PostgresMunicipalityResolver)
        assert resolver._session_factory == ("factory", engines[0])
        assert app.state.municipality_names[GOIANIA_CODE] == "Goiânia"
    assert len(engines) == 1 and engines[0].disposed


def test_lifespan_creates_no_engine_when_everything_is_preset(soil_catalog_path, monkeypatch):
    from rufas_config_api import main

    def fail(*args, **kwargs):
        raise AssertionError("engine must not be created")

    monkeypatch.setattr(main, "create_async_engine", fail)
    settings = Settings(
        soil_catalog_path=soil_catalog_path, database_url="postgresql+asyncpg://x/y"
    )
    app = create_app(settings)
    app.state.soil_service = object()
    app.state.municipality_resolver = StubResolver(None)
    app.state.municipality_names = {}
    with TestClient(app):
        pass
    assert app.state.municipality_names == {}  # presets are kept after shutdown


def test_soil_out_of_range_maps_to_404_through_task_group(soil_catalog_path, nasa, monkeypatch):
    from rufas_config_api.errors.request_errors import NoProfileInRangeError
    from rufas_config_api.providers.soil.service import SoilService

    async def no_profile(self, location):
        raise NoProfileInRangeError(location.latitude, location.longitude, 300.0)

    monkeypatch.setattr(SoilService, "resolve_soil", no_profile)
    with make_client(soil_catalog_path) as client:
        response = post(client, REQUEST)
    assert response.status_code == 404
    assert response.json()["detail"]["message"] == "No soil profile within maximum search radius"
