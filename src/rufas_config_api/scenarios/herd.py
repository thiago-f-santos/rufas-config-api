"""Herd answers -> RuFaS ``animal`` file: herd size, scaling by ``k`` and stalls."""

import copy
import math
from collections.abc import Mapping
from typing import Any

from rufas_config_api.domain.scenario import HerdSpec
from rufas_config_api.scenarios.template import TEMPLATE_COW_NUM
from rufas_config_api.scenarios.types import Converted, MappingEntry

_FLOAT_NOISE_DIGITS = 9
"""Rounding before ``ceil``/``round`` so float noise (``90 * 1.1 == 99.00000000000001``)
does not add a head or a stall."""

SCALED_HEAD_COUNTS: tuple[tuple[str, int], ...] = (
    ("heiferI_num", 2),
    ("heiferII_num", 2),
    ("heiferIII_num_springers", 2),
    ("replace_num", 50),
)
"""Counts scaled by ``k``, with their RuFaS schema minimum."""


STEADY_MILKING_FRACTION = 305 / 365
"""Fraction in milk (305-day lactation, 60 dry days) that RuFaS herds drift towards."""
STEADY_MILKING_FRACTION_RANGE = (0.70, 0.95)


def _round_half_up(x: float) -> int:
    return math.floor(round(x, _FLOAT_NOISE_DIGITS) + 0.5)


def _ceil(x: float) -> int:
    return math.ceil(round(x, _FLOAT_NOISE_DIGITS))


_PARITY_DECIMALS = 12
_PARITY_MAX_NUDGES = 64


def normalize_parity_fractions(fractions: tuple[float, ...]) -> tuple[float, ...]:
    """Rescale so that ``sum()`` is exactly 1.0.

    RuFaS compares the sum with 1.0 without tolerance, so even 0.58/0.01/0.03/0.35/0.03
    (sum 0.9999999999999999) fails. The float residual goes to the largest class.
    """
    total = math.fsum(fractions)
    if not total > 0:
        raise ValueError("parity fractions must have a positive sum")
    values = [round(f / total, _PARITY_DECIMALS) for f in fractions]
    largest = max(range(len(values)), key=values.__getitem__)
    values[largest] = 1.0 - math.fsum(v for i, v in enumerate(values) if i != largest)
    for _ in range(_PARITY_MAX_NUDGES):
        current = sum(values)
        if current == 1.0:
            return tuple(values)
        values[largest] = math.nextafter(values[largest], -math.inf if current > 1 else math.inf)
    raise ValueError(f"could not normalize parity fractions {fractions!r} to an exact sum of 1")


def compute_cow_num(herd: HerdSpec) -> int:
    """``round(lactating_cows / milking_fraction)``, half up."""
    return _round_half_up(herd.lactating_cows / herd.milking_fraction)


def scale_factor(cow_num: int) -> float:
    """``k = cow_num / TEMPLATE_COW_NUM``."""
    return cow_num / TEMPLATE_COW_NUM


def _animals_by_combination(
    *, calf_num: int, heifer1_num: int, heifer2_num: int, cow_num: int, milking_fraction: float
) -> dict[str, float | None]:
    """Animals each pen must hold (RuFaS cross-validation); ``None`` = no rule."""
    return {
        "CALF": calf_num,
        "GROWING": heifer1_num + heifer2_num,
        "CLOSE_UP": None,
        "LAC_COW": cow_num * milking_fraction,
    }


SURGE_FEMALE_CALF_SHARE = 0.5
"""Calves kept per calving (RuFaS: 53% males with conventional semen, rounded up)."""


def _surge_animals(
    *,
    k: float,
    calf_num: int,
    cow_num: int,
    milking_fraction: float,
    template_calf_num: float | None,
    template_milking_fraction: float | None,
) -> dict[str, float]:
    """Animals above the template proportions, which overstock pens in the first months.

    Extra calves move to the growing pen; extra dry cows fill the close-up pen and calve
    together, filling the calf pen and then the growing pen.
    """
    extra_calves = 0.0
    if template_calf_num is not None:
        extra_calves = max(0.0, calf_num - template_calf_num * k)
    extra_dry = 0.0
    if template_milking_fraction is not None:
        extra_dry = max(0.0, cow_num * (template_milking_fraction - milking_fraction))
    born = SURGE_FEMALE_CALF_SHARE * extra_dry
    return {"CALF": born, "GROWING": extra_calves + born, "CLOSE_UP": extra_dry, "LAC_COW": 0.0}


def compute_stalls(
    pens: list[Mapping[str, Any]],
    *,
    k: float,
    calf_num: int,
    heifer1_num: int,
    heifer2_num: int,
    cow_num: int,
    milking_fraction: float,
    template_calf_num: float | None = None,
    template_milking_fraction: float | None = None,
) -> list[int]:
    """``number_of_stalls`` for each pen, in order (``T`` = template stalls, ``d`` = density).

    ``max(ceil(T*k + surge / d), ceil(animals / d))``: the first term keeps the template
    slack plus the surge (``_surge_animals``), the second meets RuFaS cross-validation.
    """
    animals = _animals_by_combination(
        calf_num=calf_num,
        heifer1_num=heifer1_num,
        heifer2_num=heifer2_num,
        cow_num=cow_num,
        milking_fraction=milking_fraction,
    )
    surge = _surge_animals(
        k=k,
        calf_num=calf_num,
        cow_num=cow_num,
        milking_fraction=milking_fraction,
        template_calf_num=template_calf_num,
        template_milking_fraction=template_milking_fraction,
    )
    result: list[int] = []
    for pen in pens:
        combination = pen["animal_combination"]
        if combination not in animals:
            raise ValueError(f"unknown animal_combination: {combination!r}")
        density = pen["max_stocking_density"]
        stalls = _ceil(pen["number_of_stalls"] * k + surge[combination] / density)
        count = animals[combination]
        if count is not None:
            # No noise rounding here: must match RuFaS's own float comparison.
            stalls = max(stalls, math.ceil(count / pen["max_stocking_density"]))
        result.append(stalls)
    return result


def build_animal(template_animal: Mapping[str, Any], herd: HerdSpec) -> Converted:
    """Full ``animal`` file with the herd answers, scaling and stalls; one entry per change."""
    animal: dict[str, Any] = copy.deepcopy(dict(template_animal))
    mapping: list[MappingEntry] = []
    warnings: list[str] = []

    def put(path: str, value: Any, source: str, note: str | None = None) -> None:
        *parents, key = path.split(".")
        node: Any = animal
        for part in parents:
            node = node[int(part)] if isinstance(node, list) else node[part]
        node[key] = value
        mapping.append(MappingEntry(source, f"animal.{path}", value, note))

    cow_num = compute_cow_num(herd)
    k = scale_factor(cow_num)
    cow_note = f"round({herd.lactating_cows} / {herd.milking_fraction})"
    put("herd_information.cow_num", cow_num, "form.herd.lactating_cows", cow_note)
    put("herd_information.herd_num", cow_num, "form.herd.lactating_cows", "equal to cow_num")
    put(
        "herd_information.milking_cow_fraction",
        herd.milking_fraction,
        "form.herd.milking_fraction_day1",
    )
    put("herd_information.calf_num", herd.calves, "form.herd.calves")

    animal["herd_information"]["parity_fractions"] = {}
    for i, fraction in enumerate(normalize_parity_fractions(herd.parity_fractions), start=1):
        put(f"herd_information.parity_fractions.{i}", fraction, "form.herd.parity_fractions")

    per_cow = herd.annual_milk_yield_per_cow_kg
    if per_cow is None:
        put(
            "herd_information.annual_milk_yield",
            None,
            "form.herd.annual_milk_yield_per_cow_kg",
            "not informed",
        )
    else:
        # Farm total; RuFaS divides by cow_num * milking_cow_fraction to get per_cow back.
        milking_cows = cow_num * herd.milking_fraction
        put(
            "herd_information.annual_milk_yield",
            per_cow * milking_cows,
            "form.herd.annual_milk_yield_per_cow_kg",
            f"farm total: {per_cow} kg/cow x cow_num {cow_num} x milking fraction "
            f"{herd.milking_fraction} (RuFaS divides by the same product)",
        )

    low, high = STEADY_MILKING_FRACTION_RANGE
    if not low <= herd.milking_fraction <= high:
        warnings.append(
            f"milking_fraction_day1 {herd.milking_fraction} is far from the herd's steady "
            f"state (about {STEADY_MILKING_FRACTION:g} in milk): RuFaS keeps cow_num "
            f"{cow_num} and moves towards that state, so the mean number of lactating cows "
            f"will be about {round(cow_num * STEADY_MILKING_FRACTION)}, not "
            f"{herd.lactating_cows}."
        )

    put(
        "animal_config.management_decisions.cow_times_milked_per_day",
        herd.milkings_per_day,
        "form.herd.milkings_per_day",
    )

    for key, minimum in SCALED_HEAD_COUNTS:
        template_value = template_animal["herd_information"][key]
        scaled = _round_half_up(template_value * k)
        note = f"round({template_value} x k), k = {k}"
        if scaled < minimum:
            warnings.append(
                f"herd_information.{key}: {note} = {scaled} is below the RuFaS minimum "
                f"{minimum}; using {minimum}"
            )
            scaled = minimum
            note += f", raised to the RuFaS minimum {minimum}"
        put(f"herd_information.{key}", scaled, "scale", note)

    info = animal["herd_information"]
    pens = animal["pen_information"]
    counts: dict[str, Any] = {
        "calf_num": info["calf_num"],
        "heifer1_num": info["heiferI_num"],
        "heifer2_num": info["heiferII_num"],
        "cow_num": cow_num,
        "milking_fraction": herd.milking_fraction,
    }
    template_info = template_animal["herd_information"]
    template_values = {
        "template_calf_num": template_info["calf_num"],
        "template_milking_fraction": template_info["milking_cow_fraction"],
    }
    animals = _animals_by_combination(**counts)
    surge = _surge_animals(
        k=k,
        calf_num=counts["calf_num"],
        cow_num=cow_num,
        milking_fraction=herd.milking_fraction,
        **template_values,
    )
    stalls = compute_stalls(pens, k=k, **counts, **template_values)
    for i, (pen, number) in enumerate(zip(pens, stalls, strict=True)):
        combination = pen["animal_combination"]
        rule = f"ceil({pen['number_of_stalls']} x k"
        if surge[combination] > 0:
            rule += f" + {surge[combination]:g} / {pen['max_stocking_density']}"
        rule += ")"
        count = animals[combination]
        if count is not None:
            rule = f"max({rule}, ceil({count:g} / {pen['max_stocking_density']}))"
        note = f"{combination}: {rule}, k = {k}"
        put(f"pen_information.{i}.number_of_stalls", number, "rule", note)

    return Converted(content=animal, mapping=tuple(mapping), warnings=tuple(warnings))
