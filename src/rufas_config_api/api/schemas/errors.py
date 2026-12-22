"""OpenAPI documentation of the error responses produced by the API.

The bodies documented here mirror what ``errors/handlers.py`` and the routes return;
this module only describes them and does not change runtime behaviour.
"""

from typing import Any

from pydantic import BaseModel, Field


class ErrorResponse(BaseModel):
    detail: str | dict[str, Any] | list[dict[str, Any]] = Field(
        description=(
            "Error detail: a message, an object with `message` and context fields, "
            "or the list of validation errors produced by FastAPI."
        )
    )


def error_response(description: str, examples: dict[str, Any]) -> dict[str, Any]:
    """Builds an OpenAPI `responses` entry backed by ErrorResponse with named examples."""
    return {
        "model": ErrorResponse,
        "description": description,
        "content": {
            "application/json": {
                "examples": {
                    name: {"summary": summary, "value": {"detail": detail}}
                    for name, (summary, detail) in examples.items()
                }
            }
        },
    }


INPUTS_RESPONSES: dict[int | str, dict[str, Any]] = {
    404: error_response(
        "No soil profile within `SOIL_MAX_DISTANCE_KM` of a covered location.",
        {
            "no_profile_in_range": (
                "Covered location without a profile in range",
                {
                    "message": "No soil profile within maximum search radius",
                    "latitude": -14.09,
                    "longitude": -46.37,
                    "max_distance_km": 300.0,
                },
            )
        },
    ),
    422: error_response(
        "Invalid request: query validation, missing years for weather, invalid period, "
        "unknown provider, location outside soil coverage, or days without NASA POWER data.",
        {
            "query_validation": (
                "Query parameter out of range (FastAPI validation)",
                [
                    {
                        "type": "less_than_equal",
                        "loc": ["query", "latitude"],
                        "msg": "Input should be less than or equal to 90",
                        "input": "100",
                        "ctx": {"le": 90.0},
                    }
                ],
            ),
            "out_of_coverage": (
                "Location outside the soil catalog coverage",
                {
                    "message": "Location is outside the soil catalog coverage (GO+DF)",
                    "latitude": -12.97,
                    "longitude": -38.5,
                    "coverage": "GO+DF",
                },
            ),
            "missing_years": (
                "Weather requested without start_year/end_year",
                "start_year and end_year are required when weather provider is included",
            ),
            "invalid_period": ("start_year before 1981", "start_year must be >= 1981"),
            "unknown_provider": (
                "Unknown provider in include",
                {"unknown": ["foo"], "available": ["weather", "soil"]},
            ),
            "missing_data": (
                "NASA POWER returned fill values",
                {
                    "message": "Upstream has no data for 1 day(s) in the requested period",
                    "missing": [{"date": "2023-01-01", "variables": ["T2M"]}],
                },
            ),
        },
    ),
    500: error_response(
        "Unexpected domain error while generating the package.",
        {"internal": ("Unexpected error", "Internal error while generating inputs")},
    ),
    502: error_response(
        "NASA POWER is unreachable or returned an error status or an invalid body.",
        {
            "upstream_error": (
                "NASA POWER returned an error status",
                {"message": "NASA POWER responded with HTTP 500", "upstream_status": 500},
            )
        },
    ),
    504: error_response(
        "NASA POWER did not answer within `NASA_TIMEOUT_SECONDS`.",
        {
            "upstream_timeout": (
                "NASA POWER timeout",
                {
                    "message": "NASA POWER did not respond within 60.0 seconds",
                    "timeout_seconds": 60.0,
                },
            )
        },
    ),
}

PROFILE_NOT_FOUND: dict[int | str, dict[str, Any]] = {
    404: error_response(
        "Soil profile not found.",
        {"not_found": ("Unknown profile id", "Soil profile 'go_lv_argilosa_99' not found")},
    )
}

PROFILE_CONFLICT: dict[int | str, dict[str, Any]] = {
    409: error_response(
        "A soil profile with this id already exists.",
        {
            "duplicate_id": (
                "Duplicate id",
                "Soil profile with id 'go_lv_argilosa_01' already exists",
            )
        },
    )
}


def _inputs_examples(code: int, *names: str) -> dict[str, Any]:
    examples = INPUTS_RESPONSES[code]["content"]["application/json"]["examples"]
    return {name: examples[name] for name in names}


_SCENARIO_422 = error_response(
    "Invalid request: body validation (FastAPI list: unknown `form_version`, extra field, "
    "parity fractions not summing to 1 within 0.01, `start_year` before 1984, fewer than 6 "
    "cows...), answers below the MILKIA minimums, a period that is not made of complete "
    "years, a generated scenario that RuFaS would reject (schema bounds or cross-validation), "
    "location outside the soil coverage, or days without NASA POWER data.",
    {
        "body_validation": (
            "Body validation (FastAPI)",
            [
                {
                    "type": "value_error",
                    "loc": ["body", "herd"],
                    "msg": "Value error, parity_fractions must sum to 1.0 (got 0.9500)",
                    "input": {
                        "lactating_cows": 300,
                        "calves": 150,
                        "milking_fraction_day1": 0.85,
                        "parity_fractions": [0.5, 0.2, 0.1, 0.1, 0.05],
                        "milkings_per_day": 2,
                        "annual_milk_yield_per_cow_kg": 9000,
                    },
                    "ctx": {"error": {}},
                }
            ],
        ),
        "milkia_minimums": (
            "Answers below the MILKIA minimums (all violations listed)",
            {
                "message": "Form answers below the MILKIA minimums",
                "issues": [
                    {
                        "file": "form",
                        "path": "herd.lactating_cows",
                        "message": "must be >= 60 (MILKIA minimum)",
                        "value": 50,
                    },
                    {
                        "file": "form",
                        "path": "herd.milking_fraction_day1",
                        "message": "must be >= 0.3 (MILKIA minimum)",
                        "value": 0.2,
                    },
                ],
            },
        ),
        "scenario_validation": (
            "Generated scenario rejected by the RuFaS checks",
            {
                "message": "Generated scenario has 1 validation issue(s)",
                "issues": [
                    {
                        "file": "animal",
                        "path": "Number of stalls in calf pen",
                        "message": (
                            "rule not satisfied: sum(pen_stall_num) = [15] "
                            "greater_or_equal_to division(number_of_calves, "
                            "pen_stocking_density) = [25.0]"
                        ),
                        "value": {
                            "number_of_calves": 30,
                            "pen_animal_type": "CALF",
                            "pen_stall_num": 15,
                            "pen_stocking_density": 1.2,
                        },
                    }
                ],
            },
        ),
        "incomplete_period": (
            "start_year whose last year is not complete yet",
            "The simulation period must cover complete years; start_year + years - 1 = 2026 "
            "is not complete yet (latest available day is 2026-12-15)",
        ),
        **_inputs_examples(422, "out_of_coverage", "missing_data"),
    },
)

SCENARIOS_RESPONSES: dict[int | str, dict[str, Any]] = {
    404: INPUTS_RESPONSES[404],
    422: _SCENARIO_422,
    500: INPUTS_RESPONSES[500],
    502: INPUTS_RESPONSES[502],
    504: INPUTS_RESPONSES[504],
}
