import asyncio
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response

from rufas_config_api.api.dependencies import (
    PackageBuilderDep,
    RegistryDep,
    SettingsDep,
    TodayDep,
)
from rufas_config_api.api.schemas.errors import INPUTS_RESPONSES
from rufas_config_api.domain import Location, Period, ScenarioContext

ZIP_MEDIA_TYPE = "application/zip"

router = APIRouter(tags=["inputs"])

INPUTS_DESCRIPTION = """
Builds a zip package with RuFaS input files for a location.

**Package contents** (one file per selected provider, plus metadata):

| File | Provider | Source |
|---|---|---|
| `weather.csv` | `weather` | NASA POWER daily point API \
(`/api/temporal/daily/point`, `community=AG`, \
parameters `PRECTOTCORR`, `T2M_MAX`, `T2M_MIN`, `T2M`, `ALLSKY_SFC_SW_DWN`) \
converted to the RuFaS columns \
`year, jday, precip, high, low, avg, Hday, irrigation` (`irrigation` = 0) |
| `soil.json` | `soil` | Curated soil catalog (PostGIS): exact H3 cell (resolution 6) match, \
otherwise nearest profile within `SOIL_MAX_DISTANCE_KM` |
| `manifest.json` | - | SHA-256 and size of every other file in the package |
| `provenance.json` | - | Request, exact upstream query, API versions and soil match details |

**Period:** `start_year`-01-01 to `end_year`-12-31, truncated to today minus \
`NASA_POWER_LAG_DAYS` when the range includes the current year.
"""


@router.get(
    "/inputs",
    summary="Generate RuFaS input package",
    description=INPUTS_DESCRIPTION,
    response_class=Response,
    responses={
        200: {"content": {ZIP_MEDIA_TYPE: {}}, "description": "Zip with RuFaS inputs"},
        **INPUTS_RESPONSES,
    },
)
async def get_inputs(
    latitude: Annotated[float, Query(ge=-90, le=90, description="Latitude in decimal degrees.")],
    longitude: Annotated[
        float, Query(ge=-180, le=180, description="Longitude in decimal degrees.")
    ],
    settings: SettingsDep,
    today: TodayDep,
    registry: RegistryDep,
    package_builder: PackageBuilderDep,
    start_year: Annotated[
        int | None,
        Query(description="First year (inclusive), >= 1981. Required when `weather` is included."),
    ] = None,
    end_year: Annotated[
        int | None,
        Query(
            description=(
                "Last year (inclusive), >= start_year and <= current year. "
                "Required when `weather` is included."
            )
        ),
    ] = None,
    include: Annotated[
        list[str] | None,
        Query(
            description=(
                "Providers to include (`weather`, `soil`); repeat the parameter to "
                "select several. Omit to include every provider."
            )
        ),
    ] = None,
) -> Response:
    location = Location(latitude, longitude)
    providers = registry.resolve(include or [])
    provider_names = {p.name for p in providers}

    if ("weather" in provider_names or not include) and (start_year is None or end_year is None):
        raise HTTPException(
            status_code=422,
            detail="start_year and end_year are required when weather provider is included",
        )

    if start_year is not None and end_year is not None:
        period = Period.from_years(
            start_year, end_year, today=today, lag_days=settings.nasa_power_lag_days
        )
        filename = f"rufas_inputs_{latitude}_{longitude}_{start_year}_{end_year}.zip"
    else:
        period = None
        filename = f"rufas_inputs_{latitude}_{longitude}.zip"

    context = ScenarioContext(location, period, farm=None)
    results = await asyncio.gather(*(provider.build(context) for provider in providers))
    archive = package_builder.build(results, location, period)
    return Response(
        content=archive,
        media_type=ZIP_MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
