import json
from pathlib import Path

import pytest

from rufas_config_api.domain.query import Location
from rufas_config_api.providers.municipality import (
    InMemoryMunicipalityResolver,
    MunicipalityResolver,
)
from rufas_config_api.providers.municipality.seed import load_municipalities

GOIANIA = 5208707
BRASILIA = 5300108
INHUMAS = 5210000  # verified in the IBGE 2022 seed (name "Inhumas", UF GO)


@pytest.fixture(scope="module")
def resolver() -> InMemoryMunicipalityResolver:
    return InMemoryMunicipalityResolver.from_geojson()


def test_conforms_to_protocol(resolver: InMemoryMunicipalityResolver) -> None:
    assert isinstance(resolver, MunicipalityResolver)
    assert resolver.count == 247


@pytest.mark.parametrize(
    ("latitude", "longitude", "expected"),
    [
        pytest.param(-16.6869, -49.2648, GOIANIA, id="goiania"),
        pytest.param(-15.7939, -47.8828, BRASILIA, id="brasilia"),
        pytest.param(-16.36, -49.49, INHUMAS, id="inhumas"),
        pytest.param(-12.97, -38.50, None, id="salvador-ba"),
        pytest.param(-20.0, -30.0, None, id="atlantic-ocean"),
    ],
)
async def test_resolve_real_seed(
    resolver: InMemoryMunicipalityResolver,
    latitude: float,
    longitude: float,
    expected: int | None,
) -> None:
    assert await resolver.resolve(Location(latitude, longitude)) == expected


async def test_inhumas_code_matches_seed_name() -> None:
    names = {m.code: m.name for m in load_municipalities()}
    assert names[INHUMAS] == "Inhumas"
    assert names[GOIANIA] == "Goiânia"
    assert names[BRASILIA] == "Brasília"


def _write(tmp_path: Path, features: list[dict[str, object]]) -> Path:
    path = tmp_path / "seed.geojson"
    path.write_text(json.dumps({"type": "FeatureCollection", "features": features}))
    return path


def _square(code: int, x0: float, x1: float) -> dict[str, object]:
    ring = [[x0, 0.0], [x1, 0.0], [x1, 1.0], [x0, 1.0], [x0, 0.0]]
    return {
        "type": "Feature",
        "properties": {"code": code, "name": str(code), "uf": "XX"},
        "geometry": {"type": "Polygon", "coordinates": [ring]},
    }


async def test_shared_boundary_resolves_to_lowest_code(tmp_path: Path) -> None:
    # Same tie-break as the PostGIS resolver (ORDER BY code LIMIT 1).
    path = _write(tmp_path, [_square(2222222, 1.0, 2.0), _square(1111111, 0.0, 1.0)])
    resolver = InMemoryMunicipalityResolver.from_geojson(path)

    assert await resolver.resolve(Location(latitude=0.5, longitude=1.0)) == 1111111
    assert await resolver.resolve(Location(latitude=0.5, longitude=1.5)) == 2222222
    assert await resolver.resolve(Location(latitude=0.5, longitude=2.5)) is None
