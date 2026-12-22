from rufas_config_api.providers.municipality.adapters.memory import InMemoryMunicipalityResolver
from rufas_config_api.providers.municipality.adapters.postgres import PostgresMunicipalityResolver
from rufas_config_api.providers.municipality.base import MunicipalityResolver

__all__ = [
    "InMemoryMunicipalityResolver",
    "MunicipalityResolver",
    "PostgresMunicipalityResolver",
]
