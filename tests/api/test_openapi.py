import pytest

from rufas_config_api.config import Settings
from rufas_config_api.main import create_app

ERROR_REF = "#/components/schemas/ErrorResponse"


@pytest.fixture(scope="module")
def spec() -> dict:
    return create_app(Settings(database_url="sqlite:///:memory:")).openapi()


def _responses(spec: dict, path: str, method: str) -> dict:
    return spec["paths"][path][method]["responses"]


def _schema_ref(response: dict) -> str:
    return response["content"]["application/json"]["schema"]["$ref"]


def test_error_response_schema_is_published(spec):
    assert "ErrorResponse" in spec["components"]["schemas"]
    assert "detail" in spec["components"]["schemas"]["ErrorResponse"]["properties"]


@pytest.mark.parametrize("code", ["404", "422", "500", "502", "504"])
def test_inputs_declares_error_responses(spec, code):
    response = _responses(spec, "/inputs", "get")[code]
    assert response["description"]
    assert _schema_ref(response) == ERROR_REF
    assert response["content"]["application/json"]["examples"]


def test_inputs_declares_zip_success(spec):
    assert "application/zip" in _responses(spec, "/inputs", "get")["200"]["content"]


def test_inputs_examples_match_real_error_bodies(spec):
    examples = _responses(spec, "/inputs", "get")["404"]["content"]["application/json"]["examples"]
    messages = [e["value"]["detail"]["message"] for e in examples.values()]
    assert "No soil profile within maximum search radius" in messages


def test_inputs_parameters_and_operation_are_described(spec):
    operation = spec["paths"]["/inputs"]["get"]
    assert "NASA POWER" in operation["description"]
    for parameter in operation["parameters"]:
        assert parameter.get("description"), parameter["name"]


@pytest.mark.parametrize(
    ("path", "method", "code"),
    [
        ("/soils/profiles", "post", "409"),
        ("/soils/profiles/{id}", "get", "404"),
        ("/soils/profiles/{id}", "put", "404"),
        ("/soils/profiles/{id}", "delete", "404"),
    ],
)
def test_soil_routes_declare_error_responses(spec, path, method, code):
    assert _schema_ref(_responses(spec, path, method)[code]) == ERROR_REF


def test_inputs_422_documents_fastapi_validation_list(spec):
    examples = _responses(spec, "/inputs", "get")["422"]["content"]["application/json"]["examples"]
    detail = examples["query_validation"]["value"]["detail"]
    assert isinstance(detail, list) and detail[0]["loc"] == ["query", "latitude"]


def test_inputs_description_says_manifest_covers_other_files(spec):
    assert "every other file" in spec["paths"]["/inputs"]["get"]["description"]


@pytest.mark.parametrize("code", ["404", "422", "500", "502", "504"])
def test_scenarios_declares_error_responses(spec, code):
    response = _responses(spec, "/scenarios", "post")[code]
    assert response["description"]
    assert _schema_ref(response) == ERROR_REF
    assert response["content"]["application/json"]["examples"]


def test_scenarios_declares_zip_success(spec):
    assert "application/zip" in _responses(spec, "/scenarios", "post")["200"]["content"]


def test_scenarios_422_documents_every_kind_of_rejection(spec):
    examples = _responses(spec, "/scenarios", "post")["422"]["content"]["application/json"][
        "examples"
    ]
    assert {
        "body_validation",
        "milkia_minimums",
        "scenario_validation",
        "incomplete_period",
        "out_of_coverage",
        "missing_data",
    } <= set(examples)
    issues = examples["milkia_minimums"]["value"]["detail"]["issues"]
    assert set(issues[0]) == {"file", "path", "message", "value"}


def test_scenarios_operation_is_described(spec):
    operation = spec["paths"]["/scenarios"]["post"]
    assert operation["summary"]
    for name in ("metadata.json", "animal.json", "provenance.json", "every other file"):
        assert name in operation["description"]


def test_scenarios_request_body_has_example(spec):
    body = spec["paths"]["/scenarios"]["post"]["requestBody"]
    content = body["content"]["application/json"]
    assert content["schema"]["$ref"] == "#/components/schemas/ScenarioRequest"
    example = content["examples"]["goiania"]["value"]
    assert example["feed"] == {"max_milk_reduction_kg": 2.0}
    assert body["required"] is True


def test_inputs_still_documented_after_scenarios(spec):
    assert "get" in spec["paths"]["/inputs"]
    assert "post" not in spec["paths"]["/inputs"]
