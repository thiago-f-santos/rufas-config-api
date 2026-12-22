"""Load the IBGE municipality seed (GeoJSON FeatureCollection) into memory."""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rufas_config_api.providers.municipality.geometry import MultiPolygon, Polygon

# Relative to this file, so it does not depend on the working directory.
DEFAULT_SEED_PATH = (
    Path(__file__).resolve().parents[4] / "data" / "seeds" / "municipalities" / "go_df_2022.geojson"
)


@dataclass(frozen=True, slots=True)
class Municipality:
    code: int
    name: str
    uf: str
    geometry: MultiPolygon


def _polygons(geometry: dict[str, Any]) -> list[Polygon]:
    kind = geometry.get("type")
    if kind == "Polygon":
        return [geometry["coordinates"]]
    if kind == "MultiPolygon":
        return list(geometry["coordinates"])
    raise ValueError(f"Unsupported municipality geometry type: {kind}")


def load_municipalities(path: Path = DEFAULT_SEED_PATH) -> list[Municipality]:
    collection = json.loads(path.read_text(encoding="utf-8"))
    municipalities: list[Municipality] = []
    for feature in collection["features"]:
        properties = feature["properties"]
        municipalities.append(
            Municipality(
                code=int(properties["code"]),
                name=str(properties["name"]),
                uf=str(properties["uf"]),
                geometry=MultiPolygon(_polygons(feature["geometry"])),
            )
        )
    return municipalities


def feature_rows(path: Path = DEFAULT_SEED_PATH) -> list[dict[str, Any]]:
    """Seed features as table rows, geometry kept as a compact GeoJSON string."""
    collection = json.loads(path.read_text(encoding="utf-8"))
    return [
        {
            "code": int(feature["properties"]["code"]),
            "name": str(feature["properties"]["name"]),
            "uf": str(feature["properties"]["uf"]),
            "geojson": json.dumps(feature["geometry"], separators=(",", ":")),
        }
        for feature in collection["features"]
    ]
