from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class MappingEntry:
    """How one RuFaS parameter got its value, for ``provenance.json``.

    ``source``: ``form.<field>``, ``location``, ``scale`` or ``rule``;
    ``target``: ``<metadata key>.<dotted path>``.
    """

    source: str
    target: str
    value: Any
    note: str | None = None


@dataclass(frozen=True, slots=True)
class Converted:
    """A generated RuFaS input file plus how it was built."""

    content: dict[str, Any]
    mapping: tuple[MappingEntry, ...] = ()
    warnings: tuple[str, ...] = field(default_factory=tuple)
