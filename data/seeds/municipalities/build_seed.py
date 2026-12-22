"""Rebuild the IBGE 2022 municipality seed for GO (52) and DF (53).

Usage (from the project root, needs network access):

    uv run --frozen python data/seeds/municipalities/build_seed.py

Downloads the municipal boundaries (IBGE malhas API v3, periodo=2022,
qualidade=intermediaria) and the municipality names (IBGE localidades API v1),
merges them into ``go_df_2022.geojson`` (every geometry normalised to
MultiPolygon, properties ``code``/``name``/``uf``) and rewrites
``provenance.json``. Standard library only.
"""

import hashlib
import json
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
SEED_FILE = HERE / "go_df_2022.geojson"
PROVENANCE_FILE = HERE / "provenance.json"

PERIOD = "2022"
QUALITY = "intermediaria"
STATES = {"52": "GO", "53": "DF"}
MALHA_URL = (
    "https://servicodados.ibge.gov.br/api/v3/malhas/estados/{uf}"
    "?formato=application/vnd.geo%2Bjson&intrarregiao=municipio"
    f"&qualidade={QUALITY}&periodo={PERIOD}"
)
NAMES_URL = "https://servicodados.ibge.gov.br/api/v1/localidades/estados/{uf}/municipios"


def _get_json(url: str) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": "rufas-config-api-seed"})
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.load(response)


def _as_multipolygon(geometry: dict[str, Any]) -> list[Any]:
    if geometry["type"] == "Polygon":
        return [geometry["coordinates"]]
    if geometry["type"] == "MultiPolygon":
        return list(geometry["coordinates"])
    raise ValueError(f"Unexpected geometry type: {geometry['type']}")


def build() -> None:
    features: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []
    for uf_code, uf in STATES.items():
        malha_url = MALHA_URL.format(uf=uf_code)
        names_url = NAMES_URL.format(uf=uf_code)
        malha = _get_json(malha_url)
        names = {int(item["id"]): item["nome"] for item in _get_json(names_url)}
        for feature in malha["features"]:
            code = int(feature["properties"]["codarea"])
            features.append(
                {
                    "type": "Feature",
                    "properties": {"code": code, "name": names[code], "uf": uf},
                    "geometry": {
                        "type": "MultiPolygon",
                        "coordinates": _as_multipolygon(feature["geometry"]),
                    },
                }
            )
        sources.append(
            {
                "uf": uf,
                "uf_code": int(uf_code),
                "boundaries_url": malha_url,
                "names_url": names_url,
                "feature_count": len(malha["features"]),
            }
        )

    features.sort(key=lambda f: f["properties"]["code"])
    collection = {"type": "FeatureCollection", "features": features}
    SEED_FILE.write_text(
        json.dumps(collection, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    provenance = {
        "dataset": "IBGE Malha Municipal 2022 (municipal boundaries), GO + DF",
        "publisher": "Instituto Brasileiro de Geografia e Estatistica (IBGE)",
        "attribution": (
            "Source: IBGE, Malha Municipal 2022 and API de Localidades "
            "(public data, free use with source credit)"
        ),
        "period": int(PERIOD),
        "quality": QUALITY,
        "crs": (
            "served in SIRGAS 2000 (EPSG:4674) lon/lat degrees; "
            "stored as EPSG:4326 (sub-metre difference)"
        ),
        "retrieved_at": datetime.now(UTC).date().isoformat(),
        "file": SEED_FILE.name,
        "file_size_bytes": SEED_FILE.stat().st_size,
        "sha256": hashlib.sha256(SEED_FILE.read_bytes()).hexdigest(),
        "feature_count": len(features),
        "names_vintage": (
            "boundaries are the 2022 mesh; names come from the localidades API, which has "
            "no period parameter, so they are current as of retrieved_at"
        ),
        "properties": {
            "code": "IBGE 7-digit municipality code (codarea)",
            "name": "municipality name from the localidades API",
            "uf": "2-letter state abbreviation",
        },
        "transformations": [
            "Polygon geometries wrapped as MultiPolygon",
            "features sorted by code; coordinates kept as served (4 decimals)",
        ],
        "sources": sources,
        "build_script": Path(__file__).name,
    }
    PROVENANCE_FILE.write_text(
        json.dumps(provenance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    build()
