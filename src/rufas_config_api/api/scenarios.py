import asyncio
import json
from collections.abc import Sequence
from typing import Annotated, Any

from fastapi import APIRouter, Body, Response

from rufas_config_api import __version__
from rufas_config_api.api.dependencies import (
    MunicipalityNamesDep,
    MunicipalityResolverDep,
    PackageBuilderDep,
    RegistryDep,
    ScenarioTemplateDep,
    SettingsDep,
    TodayDep,
)
from rufas_config_api.api.schemas.errors import SCENARIOS_RESPONSES
from rufas_config_api.api.schemas.scenario import ScenarioRequest
from rufas_config_api.domain import PackageFile, ProviderResult, ScenarioContext
from rufas_config_api.errors import ScenarioValidationError
from rufas_config_api.providers.base import InputProvider
from rufas_config_api.scenarios.assembly import (
    build_provenance,
    build_scenario_files,
    check_form_minimums,
    choose_period,
    resolve_region,
    scenario_id,
    validate_scenario,
)
from rufas_config_api.scenarios.metadata import assemble_metadata

ZIP_MEDIA_TYPE = "application/zip"
SCENARIO_PROVIDER = "scenario"
METADATA_FILE = "metadata.json"
SCENARIO_PROVIDERS = ("weather", "soil")
MILKIA_MINIMUMS_MESSAGE = "Form answers below the MILKIA minimums"

router = APIRouter(tags=["scenarios"])

SCENARIOS_DESCRIPTION = """
Builds a complete RuFaS scenario (freestall template, RuFaS v1.0.6) from the answers of \
the MILKIA form.

**Package contents** (extract into `input/scenarios/<id>/` at the root of the RuFaS \
repository, then run RuFaS with `input/scenarios/<id>/metadata.json`):

| File | Source |
|---|---|
| `metadata.json` | Freestall metadata; generated files point to `input/scenarios/<id>/`, \
every other entry keeps its RuFaS path (`input/data/...`) |
| `config.json` | Template config with the simulation dates (same days as `weather.csv`), \
`country` `BRA`, IBGE `region_code` and `FIPS_county_code` null |
| `animal.json` | Herd answers, heifers scaled by `k = cow_num / 100` and stalls rescaled |
| `feed.json` | Template feed with `milk_reduction_maximum` (kg per cow) |
| `field_1.json`, `field_2.json` | One per form field: area (ha) and coordinates; \
`field_2.json` only with two fields |
| `feed_storages.json` | Only with one field: template feed storages without those of field 2 |
| `weather.csv` | NASA POWER daily data for the simulation period (as in `GET /inputs`) |
| `soil.json` | Curated soil catalog profile (as in `GET /inputs`); used by every field |
| `provenance.json` | Request, period choice, region, every mapped value, warnings, \
RuFaS release and fork commit, weather and soil details |
| `manifest.json` | SHA-256 and size of every other file in the package |

**Period:** `simulation.years` complete calendar years from `simulation.start_year`, or, \
when it is omitted, the last complete years available in NASA POWER (today minus \
`NASA_POWER_LAG_DAYS`).

**Region:** the `region_code` sent wins; otherwise the IBGE municipality containing the \
location. When unknown, `region_code` is omitted and a warning is recorded.

**`<id>`:** first 16 hex characters of the SHA-256 of the request (canonical JSON), the \
template fork commit, the region code, the period and the API version. The same request \
on the same period with the same API version gives the same id and the same generated \
files (only timestamps in `provenance.json` and `manifest.json` change; `weather.csv` and \
`soil.json` follow the upstream data, which is not hashed).

**Errors:** body validation errors (FastAPI list) and a period that is not made of \
complete years are reported first; answers below the MILKIA minimums and RuFaS schema or \
cross-validation problems in the generated files are then listed together in one 422.
"""

REQUEST_EXAMPLE: dict[str, Any] = {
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


def _json_bytes(content: Any) -> bytes:
    return (json.dumps(content, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()


async def _build_inputs(
    providers: Sequence[InputProvider], context: ScenarioContext
) -> list[ProviderResult]:
    """Run the providers concurrently; re-raise the first error for the HTTP handlers."""
    try:
        async with asyncio.TaskGroup() as group:
            tasks = [group.create_task(provider.build(context)) for provider in providers]
    except ExceptionGroup as errors:
        raise errors.exceptions[0] from errors
    return [task.result() for task in tasks]


@router.post(
    "/scenarios",
    summary="Generate a complete RuFaS scenario from the MILKIA form",
    description=SCENARIOS_DESCRIPTION,
    response_class=Response,
    responses={
        200: {"content": {ZIP_MEDIA_TYPE: {}}, "description": "Zip with the RuFaS scenario"},
        **SCENARIOS_RESPONSES,
    },
)
async def post_scenarios(
    body: Annotated[
        ScenarioRequest,
        Body(
            openapi_examples={
                "goiania": {
                    "summary": "Goiânia, 300 lactating cows, two fields, last 3 years",
                    "value": REQUEST_EXAMPLE,
                }
            }
        ),
    ],
    settings: SettingsDep,
    today: TodayDep,
    registry: RegistryDep,
    package_builder: PackageBuilderDep,
    resolver: MunicipalityResolverDep,
    names: MunicipalityNamesDep,
    template: ScenarioTemplateDep,
) -> Response:
    # MILKIA minimums and RuFaS checks on the generated files go together in one 422.
    form_issues = check_form_minimums(
        body.to_farm_spec().herd,
        min_lactating_cows=settings.scenario_min_lactating_cows,
        min_milking_fraction=settings.scenario_min_milking_fraction,
    )
    choice = choose_period(
        body.simulation.years,
        body.simulation.start_year,
        today=today,
        lag_days=settings.nasa_power_lag_days,
    )
    location = body.to_location()
    region = await resolve_region(body.region_code, location, resolver, names)
    farm = body.to_farm_spec(region.code)

    built = build_scenario_files(template, farm, location, choice.period, region)
    issues = [*form_issues, *validate_scenario(built.files, template)]
    if issues:
        raise ScenarioValidationError(
            issues, message=MILKIA_MINIMUMS_MESSAGE if form_issues else None
        )

    context = ScenarioContext(location, choice.period, farm)
    results = await _build_inputs(registry.resolve(SCENARIO_PROVIDERS), context)

    request_json = body.model_dump(mode="json")
    scenario = scenario_id(
        request_json,
        fork_commit=template.source["fork_commit"],
        region_code=region.code,
        period=choice.period,
        generator_version=__version__,
    )
    assembled = assemble_metadata(
        template.metadata, template.fields, scenario_id=scenario, field_count=len(farm.fields)
    )
    provenance = build_provenance(
        template=template,
        form_version=body.form_version,
        scenario=scenario,
        request=request_json,
        choice=choice,
        location=location,
        region=region,
        built=built,
        assembled=assembled,
        providers={result.provider: result.provenance for result in results},
    )

    files = [PackageFile(METADATA_FILE, _json_bytes(assembled.content), SCENARIO_PROVIDER)]
    files += [
        PackageFile(assembled.generated[key], _json_bytes(content), SCENARIO_PROVIDER)
        for key, content in built.files.items()
    ]
    files += [file for result in results for file in result.files]
    archive = package_builder.build_files(files, provenance)
    return Response(
        content=archive,
        media_type=ZIP_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="rufas_scenario_{scenario}.zip"'},
    )
