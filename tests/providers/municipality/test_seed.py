import hashlib
import json
from pathlib import Path

import pytest

from rufas_config_api.providers.municipality.seed import (
    DEFAULT_SEED_PATH,
    load_municipalities,
)

PROVENANCE_PATH = DEFAULT_SEED_PATH.with_name("provenance.json")


def test_default_seed_has_every_go_and_df_municipality() -> None:
    municipalities = load_municipalities(DEFAULT_SEED_PATH)
    by_uf: dict[str, set[int]] = {}
    for m in municipalities:
        by_uf.setdefault(m.uf, set()).add(m.code)
    assert len(by_uf["GO"]) == 246
    assert by_uf["DF"] == {5300108}
    assert len(municipalities) == 247
    assert all(m.code // 100_000 == 52 for m in municipalities if m.uf == "GO")
    assert all(1_000_000 <= m.code <= 9_999_999 for m in municipalities)
    assert all(m.name for m in municipalities)


def test_provenance_matches_seed_file() -> None:
    provenance = json.loads(PROVENANCE_PATH.read_text(encoding="utf-8"))
    assert provenance["file"] == DEFAULT_SEED_PATH.name
    assert provenance["feature_count"] == 247
    assert provenance["period"] == 2022
    assert provenance["file_size_bytes"] == DEFAULT_SEED_PATH.stat().st_size
    assert provenance["sha256"] == hashlib.sha256(DEFAULT_SEED_PATH.read_bytes()).hexdigest()
    assert "IBGE" in provenance["attribution"]
    assert "retrieved_at" in provenance["names_vintage"]
    assert {s["uf"] for s in provenance["sources"]} == {"GO", "DF"}
    assert all("servicodados.ibge.gov.br" in s["boundaries_url"] for s in provenance["sources"])


def test_loader_accepts_polygon_and_multipolygon(tmp_path: Path) -> None:
    ring = [[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]
    collection = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"code": 1111111, "name": "A", "uf": "XX"},
                "geometry": {"type": "Polygon", "coordinates": [ring]},
            },
            {
                "type": "Feature",
                "properties": {"code": 2222222, "name": "B", "uf": "XX"},
                "geometry": {"type": "MultiPolygon", "coordinates": [[ring], [ring]]},
            },
        ],
    }
    path = tmp_path / "seed.geojson"
    path.write_text(json.dumps(collection), encoding="utf-8")

    first, second = load_municipalities(path)

    assert (first.code, first.name, first.uf) == (1111111, "A", "XX")
    assert first.geometry.covers(0.5, 0.5)
    assert second.code == 2222222
    assert second.geometry.covers(0.5, 0.5)


def test_loader_rejects_non_polygon_geometry(tmp_path: Path) -> None:
    collection = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"code": 1111111, "name": "A", "uf": "XX"},
                "geometry": {"type": "Point", "coordinates": [0, 0]},
            }
        ],
    }
    path = tmp_path / "seed.geojson"
    path.write_text(json.dumps(collection), encoding="utf-8")

    with pytest.raises(ValueError, match="Point"):
        load_municipalities(path)


def test_default_seed_path_does_not_depend_on_working_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.chdir(tmp_path)
    assert DEFAULT_SEED_PATH.is_absolute()
    assert len(load_municipalities()) == 247
