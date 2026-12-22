import copy

import pytest

from rufas_config_api.scenarios.feed import build_feed
from rufas_config_api.scenarios.template import load_template

# RuFaS reads milk_reduction_maximum as kg of milk per cow (schema 0 to 50), not a fraction.


@pytest.mark.parametrize("value", [0.0, 0.5, 2.5, 50.0])
def test_build_feed_sets_milk_reduction_maximum(value: float) -> None:
    template = load_template().feed

    result = build_feed(template, value)

    assert result.content["milk_reduction_maximum"] == value
    assert result.warnings == ()


def test_build_feed_keeps_every_other_template_key() -> None:
    template = load_template().feed

    content = build_feed(template, 2.5).content

    assert set(content) == set(template)
    for name in set(template) - {"milk_reduction_maximum"}:
        assert content[name] == template[name]


def test_build_feed_does_not_mutate_template() -> None:
    template = load_template().feed
    snapshot = copy.deepcopy(template)

    result = build_feed(template, 2.5)
    result.content["purchased_feeds"].clear()

    assert template == snapshot


def test_build_feed_mapping() -> None:
    result = build_feed(load_template().feed, 0.75)

    assert len(result.mapping) == 1
    entry = result.mapping[0]
    assert entry.source == "form.feed.max_milk_reduction_kg"
    assert entry.target == "feed.milk_reduction_maximum"
    assert entry.value == 0.75
    assert entry.note is not None
    assert "kg" in entry.note


def test_build_feed_value_within_rufas_bounds() -> None:
    bounds = load_template().properties["feed_properties"]["milk_reduction_maximum"]

    content = build_feed(load_template().feed, 50.0).content

    assert bounds["minimum"] <= content["milk_reduction_maximum"] <= bounds["maximum"]
