from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from rufas_config_api.errors.base import RufasConfigError


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    """One problem found in a generated scenario.

    ``file`` is the metadata key (``config``, ``animal``, ``feed``,
    ``field_1``...), ``path`` the dotted path inside that file
    (``herd_information.calf_num``) or a cross-validation rule description.
    """

    file: str
    path: str
    message: str
    value: Any = None


class ScenarioValidationError(RufasConfigError):
    """The generated scenario would be rejected or misbehave in RuFaS (HTTP 422).

    Also raised for form answers below the MILKIA minimums, with its own ``message``.
    """

    def __init__(self, issues: Sequence[ValidationIssue], message: str | None = None) -> None:
        self.issues = list(issues)
        self.message = (
            message
            if message is not None
            else f"Generated scenario has {len(self.issues)} validation issue(s)"
        )
        super().__init__(self.message)
