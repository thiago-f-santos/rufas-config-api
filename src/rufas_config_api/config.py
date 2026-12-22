from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings

from rufas_config_api.providers.municipality.seed import DEFAULT_SEED_PATH


class Settings(BaseSettings):
    nasa_power_base_url: str = "https://power.larc.nasa.gov"
    nasa_timeout_seconds: float = Field(default=60.0, gt=0)
    nasa_power_lag_days: int = Field(default=7, ge=0)
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/rufas_config"
    soil_max_distance_km: float = Field(default=300.0, gt=0)
    soil_warning_distance_km: float = Field(default=50.0, gt=0)
    soil_catalog_path: Path = Path("data/soil/soil_catalog.sqlite")
    soil_max_rings: int = Field(default=80, ge=1)
    municipality_seed_path: Path = DEFAULT_SEED_PATH
    # MILKIA form minimums (provisional)
    scenario_min_lactating_cows: int = Field(default=60, ge=1)
    scenario_min_milking_fraction: float = Field(default=0.30, ge=0, le=1)
