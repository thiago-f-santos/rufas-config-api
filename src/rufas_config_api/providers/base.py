from typing import Protocol

from rufas_config_api.domain import ProviderResult, ScenarioContext


class InputProvider(Protocol):
    name: str

    async def build(self, context: ScenarioContext) -> ProviderResult: ...
