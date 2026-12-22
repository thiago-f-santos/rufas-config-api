"""Steps of ``POST /scenarios``: minimums, period, region, files, validation, id, provenance."""

import hashlib
import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Any, Literal

from sqlalchemy.exc import SQLAlchemyError

from rufas_config_api.domain.query import Location, Period
from rufas_config_api.domain.scenario import FarmSpec, HerdSpec
from rufas_config_api.errors import InvalidPeriodError, ValidationIssue
from rufas_config_api.providers.municipality import MunicipalityResolver
from rufas_config_api.scenarios.config import build_config
from rufas_config_api.scenarios.feed import build_feed
from rufas_config_api.scenarios.field import build_field
from rufas_config_api.scenarios.herd import build_animal, compute_cow_num, scale_factor
from rufas_config_api.scenarios.metadata import (
    FEED_STORAGE_INSTANCES_KEY,
    FEED_STORAGE_SOURCES,
    AssembledMetadata,
    build_feed_storage_instances,
    field_keys,
)
from rufas_config_api.scenarios.template import ScenarioTemplate
from rufas_config_api.scenarios.types import Converted, MappingEntry
from rufas_config_api.scenarios.validation import validate_cross_rules, validate_schema

logger = logging.getLogger(__name__)

SCENARIO_ID_LENGTH = 16
FORM_FILE = "form"

type PeriodChoiceHow = Literal["start_year", "last_complete_years"]
type RegionSource = Literal["form", "location", "none"]

KNOWN_LIMITATIONS = (
    "EEE: purchased-feed emissions may be omitted; RuFaS has regional tables only for the "
    "USA and the Minas Gerais pilot and, for other Brazilian regions, omits them with a "
    "warning.",
    "Crop rotations and schedules come from the US template (planting calendar of the "
    "US Midwest), outside the form mapping.",
    "Ration, feed library (US Midwest), manure management, EEE data and genetics come from "
    "the freestall template unchanged.",
)


def check_form_minimums(
    herd: HerdSpec, *, min_lactating_cows: int, min_milking_fraction: float
) -> list[ValidationIssue]:
    """MILKIA minimums (provisional) the herd answers violate."""
    issues: list[ValidationIssue] = []
    if herd.lactating_cows < min_lactating_cows:
        issues.append(
            ValidationIssue(
                FORM_FILE,
                "herd.lactating_cows",
                f"must be >= {min_lactating_cows} (MILKIA minimum)",
                herd.lactating_cows,
            )
        )
    if herd.milking_fraction < min_milking_fraction:
        issues.append(
            ValidationIssue(
                FORM_FILE,
                "herd.milking_fraction_day1",
                f"must be >= {min_milking_fraction} (MILKIA minimum)",
                herd.milking_fraction,
            )
        )
    return issues


@dataclass(frozen=True, slots=True)
class PeriodChoice:
    period: Period
    how: PeriodChoiceHow
    requested: Mapping[str, int | None]

    @property
    def reason(self) -> str:
        years = self.period.end.year - self.period.start.year + 1
        if self.how == "start_year":
            return f"start_year given: {years} complete year(s) from {self.period.start.year}"
        return (
            f"start_year omitted: the last {years} complete calendar year(s) available in "
            "NASA POWER (today minus NASA_POWER_LAG_DAYS)"
        )


def choose_period(
    years: int, start_year: int | None, *, today: date, lag_days: int
) -> PeriodChoice:
    """Complete calendar years: from ``start_year``, or the last ``years`` available."""
    requested: dict[str, int | None] = {"years": years, "start_year": start_year}
    if start_year is None:
        latest = today - timedelta(days=lag_days)
        end_year = latest.year if latest >= date(latest.year, 12, 31) else latest.year - 1
        period = Period.from_years(end_year - years + 1, end_year, today=today, lag_days=lag_days)
        return PeriodChoice(period, "last_complete_years", requested)
    end_year = start_year + years - 1
    if end_year >= today.year:
        latest = today - timedelta(days=lag_days)
        raise InvalidPeriodError(
            "The simulation period must cover complete years; start_year + years - 1 = "
            f"{end_year} is not complete yet (latest available day is {latest.isoformat()})"
        )
    period = Period.from_years(start_year, end_year, today=today, lag_days=lag_days)
    if period.truncated:
        raise InvalidPeriodError(
            "The simulation period must cover complete years; "
            f"{period.requested_end.year} is not complete yet "
            f"(latest available day is {period.end.isoformat()})"
        )
    return PeriodChoice(period, "start_year", requested)


@dataclass(frozen=True, slots=True)
class ResolvedRegion:
    code: int | None
    name: str | None
    source: RegionSource
    warning: str | None = field(default=None, compare=False)


async def _location_mismatch(
    form_code: int, location: Location, resolver: MunicipalityResolver, names: Mapping[int, str]
) -> str | None:
    """Warning when the client's code is not the municipality of ``location``."""
    try:
        code = await resolver.resolve(location)
    except SQLAlchemyError, OSError:
        return None
    if code is None or code == form_code:
        return None
    where = f"{code} ({names.get(code, 'unknown name')})"
    scope = "a different state (UF)" if str(code)[:2] != str(form_code)[:2] else "the same UF"
    return (
        f"region_code {form_code} (from the request) differs from the municipality of the "
        f"location, {where}, in {scope}; kept as sent."
    )


async def resolve_region(
    form_code: int | None,
    location: Location,
    resolver: MunicipalityResolver,
    names: Mapping[int, str],
) -> ResolvedRegion:
    """IBGE code: the client's wins; otherwise the municipality of ``location``.

    A database failure counts as "not resolved" (with a warning): RuFaS runs without it.
    """
    if form_code is not None:
        name = names.get(form_code)
        warnings: list[str] = []
        if name is None:
            warnings.append(
                f"region_code {form_code} (from the request) is not in the municipality "
                "table; kept as sent, municipality name unknown."
            )
        mismatch = await _location_mismatch(form_code, location, resolver, names)
        if mismatch is not None:
            warnings.append(mismatch)
        return ResolvedRegion(form_code, name, "form", " ".join(warnings) or None)
    try:
        code = await resolver.resolve(location)
    except (SQLAlchemyError, OSError) as error:
        logger.warning("Municipality lookup failed; region_code omitted", exc_info=error)
        return ResolvedRegion(
            None,
            None,
            "none",
            f"Municipality lookup failed ({type(error).__name__}); region_code omitted.",
        )
    if code is None:
        return ResolvedRegion(None, None, "none")
    return ResolvedRegion(code, names.get(code), "location")


@dataclass(frozen=True, slots=True)
class ScenarioFiles:
    files: dict[str, dict[str, Any]]
    """Generated JSON files by metadata key."""
    mapping: tuple[MappingEntry, ...]
    warnings: tuple[str, ...]
    cow_num: int
    k: float
    stalls: list[dict[str, Any]]


def _region_entry(entry: MappingEntry, region: ResolvedRegion) -> MappingEntry:
    if entry.target != "config.region_code" or region.source != "location":
        return entry
    name = region.name or "unknown name"
    return replace(
        entry, source="location", note=f"IBGE code of {name}, resolved from the location."
    )


def build_scenario_files(
    template: ScenarioTemplate,
    farm: FarmSpec,
    location: Location,
    period: Period,
    region: ResolvedRegion,
) -> ScenarioFiles:
    """Every generated JSON file of the scenario, with mapping and warnings."""
    keys = field_keys(len(farm.fields))
    config = build_config(template.config, period, region.code)
    config = replace(config, mapping=tuple(_region_entry(m, region) for m in config.mapping))
    converted: dict[str, Converted] = {
        "config": config,
        "animal": build_animal(template.animal, farm.herd),
        "feed": build_feed(template.feed, farm.max_milk_reduction),
    }
    for key, spec, template_field in zip(keys, farm.fields, template.fields, strict=False):
        converted[key] = build_field(template_field, spec, location, key)
    if len(keys) < len(template.fields):
        converted[FEED_STORAGE_INSTANCES_KEY] = build_feed_storage_instances(keys)

    warnings = [w for c in converted.values() for w in c.warnings]
    if region.warning:
        warnings.append(region.warning)
    cow_num = compute_cow_num(farm.herd)
    animal = converted["animal"].content
    stalls = [
        {
            "index": i,
            "pen_name": pen.get("pen_name"),
            "animal_combination": pen["animal_combination"],
            "template": template.animal["pen_information"][i]["number_of_stalls"],
            "number_of_stalls": pen["number_of_stalls"],
        }
        for i, pen in enumerate(animal["pen_information"])
    ]
    return ScenarioFiles(
        files={key: c.content for key, c in converted.items()},
        mapping=tuple(m for c in converted.values() for m in c.mapping),
        warnings=tuple(warnings),
        cow_num=cow_num,
        k=scale_factor(cow_num),
        stalls=stalls,
    )


def validate_scenario(
    files: Mapping[str, Mapping[str, Any]], template: ScenarioTemplate
) -> list[ValidationIssue]:
    """RuFaS schema bounds and cross-validation rules on the generated files."""
    return [
        *validate_schema(files, template.metadata, template.properties),
        *validate_cross_rules(files, template.metadata, template.properties),
    ]


def _period_json(period: Period) -> dict[str, str]:
    return {"start": period.start.isoformat(), "end": period.end.isoformat()}


def scenario_id(
    request: Mapping[str, Any],
    *,
    fork_commit: str,
    region_code: int | None,
    period: Period,
    generator_version: str,
) -> str:
    """SHA-256 prefix of the canonical request, template commit, region, period and version."""
    document = {
        "request": request,
        "fork_commit": fork_commit,
        "generator_version": generator_version,
        "region_code": region_code,
        "period": _period_json(period),
    }
    canonical = json.dumps(
        document, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    return hashlib.sha256(canonical.encode()).hexdigest()[:SCENARIO_ID_LENGTH]


def build_provenance(
    *,
    template: ScenarioTemplate,
    form_version: str,
    scenario: str,
    request: Mapping[str, Any],
    choice: PeriodChoice,
    location: Location,
    region: ResolvedRegion,
    built: ScenarioFiles,
    assembled: AssembledMetadata,
    providers: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """Body of ``provenance.json`` (``PackageBuilder`` adds ``generated_at`` and ``service``)."""
    source = template.source
    period = choice.period
    template_files = {k: v["rufas_path"] for k, v in source["files"].items()}
    if FEED_STORAGE_INSTANCES_KEY in assembled.generated:
        template_files.update(FEED_STORAGE_SOURCES)
    provider_warnings = [
        f"{name}: {block['warning']}" for name, block in providers.items() if block.get("warning")
    ]
    return {
        "scenario_id": scenario,
        "form_version": form_version,
        "rufas": {
            "release": source["rufas_release"],
            "upstream_commit": source["rufas_upstream_commit"],
            "fork_repository": source["fork_repository"],
            "fork_commit": source["fork_commit"],
            "template": source["template"],
            "template_files": template_files,
        },
        "request": dict(request),
        "period": {
            "requested": choice.requested,
            "effective": _period_json(period),
            "years": period.end.year - period.start.year + 1,
            "how": choice.how,
            "reason": choice.reason,
        },
        "location": {"latitude": location.latitude, "longitude": location.longitude},
        "region": {"code": region.code, "name": region.name, "source": region.source},
        "herd_scaling": {"cow_num": built.cow_num, "k": built.k, "stalls": built.stalls},
        "metadata": {
            "generated_paths": assembled.generated_paths,
            "removed_keys": list(assembled.removed_keys),
        },
        "mapping": [
            {"source": m.source, "target": m.target, "value": m.value, "note": m.note}
            for m in built.mapping
        ],
        "warnings": [*built.warnings, *provider_warnings],
        "known_limitations": list(KNOWN_LIMITATIONS),
        "providers": {name: dict(block) for name, block in providers.items()},
    }
