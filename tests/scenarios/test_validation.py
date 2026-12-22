import copy
from typing import Any

import pytest

from rufas_config_api.errors.scenario_errors import ValidationIssue
from rufas_config_api.scenarios.template import load_template
from rufas_config_api.scenarios.validation import validate_cross_rules, validate_schema

type Files = dict[str, dict[str, Any]]


@pytest.fixture
def template_files() -> Files:
    t = load_template()
    return {
        "config": t.config,
        "animal": t.animal,
        "feed": t.feed,
        "field_1": t.fields[0],
        "field_2": t.fields[1],
    }


@pytest.fixture
def metadata() -> dict[str, Any]:
    return load_template().metadata


@pytest.fixture
def properties() -> dict[str, Any]:
    return load_template().properties


def _paths(issues: list[ValidationIssue]) -> set[tuple[str, str]]:
    return {(i.file, i.path) for i in issues}


# --- baseline ---------------------------------------------------------------


def test_untouched_template_passesvalidate_schema(template_files, metadata, properties):
    assert validate_schema(template_files, metadata, properties) == []


def test_untouched_template_passes_cross_rules(template_files, metadata):
    assert validate_cross_rules(template_files, metadata) == []


def test_untouched_template_passes_cross_rules_on_pool_view(template_files, metadata, properties):
    assert validate_cross_rules(template_files, metadata, properties) == []


def test_validation_does_not_mutate_inputs(template_files, metadata, properties):
    template_files["animal"]["herd_information"]["extra"] = 1
    template_files["field_1"]["field_size"] = -1.0
    template_files["animal"]["herd_information"]["calf_num"] = 40
    del template_files["animal"]["pen_information"][0]["number_of_stalls"]
    before = copy.deepcopy((template_files, metadata, properties))
    validate_schema(template_files, metadata, properties)
    validate_cross_rules(template_files, metadata)  # the calf rule uses ``save_as``
    validate_cross_rules(template_files, metadata, properties)
    assert (template_files, metadata, properties) == before


# --- schema: required cases ---------------------------------------------------


def test_negative_field_size_is_reported(template_files, metadata, properties):
    template_files["field_1"]["field_size"] = -2.5
    issues = validate_schema(template_files, metadata, properties)
    assert len(issues) == 1
    issue = issues[0]
    assert (issue.file, issue.path, issue.value) == ("field_1", "field_size", -2.5)
    assert "minimum" in issue.message


def test_times_milked_below_minimum_is_reported(template_files, metadata, properties):
    decisions = template_files["animal"]["animal_config"]["management_decisions"]
    decisions["cow_times_milked_per_day"] = -1
    issues = validate_schema(template_files, metadata, properties)
    assert _paths(issues) == {
        ("animal", "animal_config.management_decisions.cow_times_milked_per_day")
    }
    assert "minimum" in issues[0].message


def test_bad_start_date_format_is_reported(template_files, metadata, properties):
    template_files["config"]["start_date"] = "2013-01-01"
    issues = validate_schema(template_files, metadata, properties)
    assert _paths(issues) == {("config", "start_date")}
    assert "pattern" in issues[0].message
    assert issues[0].value == "2013-01-01"


def test_milk_reduction_maximum_above_maximum_is_reported(template_files, metadata, properties):
    template_files["feed"]["milk_reduction_maximum"] = 60
    issues = validate_schema(template_files, metadata, properties)
    assert _paths(issues) == {("feed", "milk_reduction_maximum")}
    assert "maximum" in issues[0].message


def test_null_fips_county_code_is_accepted(template_files, metadata, properties):
    template_files["config"]["FIPS_county_code"] = None
    assert validate_schema(template_files, metadata, properties) == []


def test_all_problems_are_reported_together(template_files, metadata, properties):
    template_files["field_1"]["field_size"] = -1.0
    template_files["field_2"]["field_size"] = "big"
    template_files["config"]["start_date"] = "yesterday"
    template_files["feed"]["milk_reduction_maximum"] = 51
    decisions = template_files["animal"]["animal_config"]["management_decisions"]
    decisions["cow_times_milked_per_day"] = -3
    template_files["animal"]["pen_information"][2]["max_stocking_density"] = 0.1
    issues = validate_schema(template_files, metadata, properties)
    assert _paths(issues) == {
        ("field_1", "field_size"),
        ("field_2", "field_size"),
        ("config", "start_date"),
        ("feed", "milk_reduction_maximum"),
        ("animal", "animal_config.management_decisions.cow_times_milked_per_day"),
        ("animal", "pen_information.2.max_stocking_density"),
    }


# --- schema: RuFaS type semantics -------------------------------------------


def test_bool_is_not_a_number(template_files, metadata, properties):
    template_files["animal"]["herd_information"]["calf_num"] = True
    issues = validate_schema(template_files, metadata, properties)
    assert _paths(issues) == {("animal", "herd_information.calf_num")}
    assert "not a number" in issues[0].message


def test_number_is_not_a_bool(template_files, metadata, properties):
    template_files["config"]["simulate_animals"] = 1
    issues = validate_schema(template_files, metadata, properties)
    assert _paths(issues) == {("config", "simulate_animals")}


def test_number_is_not_a_string(template_files, metadata, properties):
    template_files["animal"]["herd_information"]["breed"] = 1
    issues = validate_schema(template_files, metadata, properties)
    assert _paths(issues) == {("animal", "herd_information.breed")}


def test_pattern_uses_match_anchored_at_start_only():
    # RuFaS uses ``re.match``: anchored at the start, not at the end (like ``start_date``).
    properties = {"p": {"s": {"type": "string", "pattern": "ab"}}}
    metadata = {"files": {"f": {"properties": "p"}}}
    assert validate_schema({"f": {"s": "abX"}}, metadata, properties) == []
    assert _paths(validate_schema({"f": {"s": "Xab"}}, metadata, properties)) == {("f", "s")}


def test_issue_message_says_whether_rufas_would_fix_or_reject(template_files, metadata, properties):
    template_files["config"]["start_date"] = "x"  # has a default: RuFaS swaps in 2009:1
    template_files["field_1"]["field_size"] = -1.0  # no default: RuFaS rejects
    template_files["animal"]["herd_information"]["breed"] = None  # null, not nullable
    issues = {i.path: i.message for i in validate_schema(template_files, metadata, properties)}
    assert "replace it with the default '2009:1'" in issues["start_date"]
    assert "RuFaS rejects it" in issues["field_size"]
    assert "replace it with the default 'HO'" in issues["herd_information.breed"]


def test_missing_nullable_key_is_accepted(template_files, metadata, properties):
    del template_files["config"]["FIPS_county_code"]
    assert validate_schema(template_files, metadata, properties) == []


def test_array_element_object_with_missing_required_key(template_files, metadata, properties):
    del template_files["animal"]["pen_information"][1]["id"]
    issues = validate_schema(template_files, metadata, properties)
    assert _paths(issues) == {("animal", "pen_information.1.id")}


def test_null_where_not_nullable_is_reported(template_files, metadata, properties):
    template_files["field_1"]["field_size"] = None
    issues = validate_schema(template_files, metadata, properties)
    assert _paths(issues) == {("field_1", "field_size")}


def test_non_object_where_object_expected(template_files, metadata, properties):
    template_files["animal"]["herd_information"] = [1, 2]
    issues = validate_schema(template_files, metadata, properties)
    assert _paths(issues) == {("animal", "herd_information")}


def test_non_list_where_array_expected(template_files, metadata, properties):
    template_files["animal"]["pen_information"] = {"0": {}}
    issues = validate_schema(template_files, metadata, properties)
    assert _paths(issues) == {("animal", "pen_information")}


def test_nested_array_element_problems_are_all_reported(template_files, metadata, properties):
    pens = template_files["animal"]["pen_information"]
    pens[0]["animal_combination"] = "CALVES"
    pens[3]["number_of_stalls"] = -1
    issues = validate_schema(template_files, metadata, properties)
    assert _paths(issues) == {
        ("animal", "pen_information.0.animal_combination"),
        ("animal", "pen_information.3.number_of_stalls"),
    }


def test_missing_key_with_default_is_accepted(template_files, metadata, properties):
    # RuFaS fills a missing key with its schema default; the template relies on this.
    del template_files["animal"]["herd_information"]["calf_num"]
    assert validate_schema(template_files, metadata, properties) == []


def test_missing_key_without_default_is_reported(template_files, metadata, properties):
    del template_files["field_1"]["field_size"]
    issues = validate_schema(template_files, metadata, properties)
    assert _paths(issues) == {("field_1", "field_size")}
    assert "missing" in issues[0].message


def test_missing_object_is_reported(template_files, metadata, properties):
    del template_files["animal"]["herd_information"]
    issues = validate_schema(template_files, metadata, properties)
    assert _paths(issues) == {("animal", "herd_information")}


def test_nested_extraneous_key_is_reported(template_files, metadata, properties):
    # RuFaS deletes it with a warning (silent data change for us).
    template_files["animal"]["herd_information"]["cows"] = 10
    issues = validate_schema(template_files, metadata, properties)
    assert _paths(issues) == {("animal", "herd_information.cows")}
    assert issues[0].value == 10


def test_top_level_extraneous_key_is_ignored(template_files, metadata, properties):
    # RuFaS only copies schema keys into its pool and logs nothing for the rest
    # (the template config carries ``random_seed`` and ``set_seed``).
    template_files["config"]["whatever"] = 1
    assert validate_schema(template_files, metadata, properties) == []


def test_top_level_file_not_an_object(template_files, metadata, properties):
    template_files["feed"] = []  # type: ignore[assignment]
    issues = validate_schema(template_files, metadata, properties)
    assert _paths(issues) == {("feed", "")}


def test_file_not_in_metadata_is_reported(template_files, metadata, properties):
    template_files["field_9"] = {}
    issues = validate_schema(template_files, metadata, properties)
    assert _paths(issues) == {("field_9", "")}


def test_array_length_bounds():
    properties = {
        "p": {
            "xs": {
                "type": "array",
                "minimum_length": 2,
                "maximum_length": 3,
                "properties": {"type": "number"},
            },
            "s": {"type": "string", "minimum_length": 2, "maximum_length": 3},
        }
    }
    metadata = {"files": {"f": {"properties": "p"}}}
    short = validate_schema({"f": {"xs": [1], "s": "a"}}, metadata, properties)
    assert _paths(short) == {("f", "xs"), ("f", "s")}
    long = validate_schema({"f": {"xs": [1, 2, 3, 4], "s": "abcd"}}, metadata, properties)
    assert _paths(long) == {("f", "xs"), ("f", "s")}
    ok = validate_schema({"f": {"xs": [1, 2], "s": "ab"}}, metadata, properties)
    assert ok == []


def test_array_of_simple_elements():
    properties = {"p": {"xs": {"type": "array", "properties": {"type": "number", "minimum": 0}}}}
    metadata = {"files": {"f": {"properties": "p"}}}
    issues = validate_schema({"f": {"xs": [1, -1, "a"]}}, metadata, properties)
    assert _paths(issues) == {("f", "xs.1"), ("f", "xs.2")}


def test_nullable_array_accepts_none():
    properties = {
        "p": {"xs": {"type": "array", "nullable": True, "properties": {"type": "number"}}}
    }
    metadata = {"files": {"f": {"properties": "p"}}}
    assert validate_schema({"f": {"xs": None}}, metadata, properties) == []


# --- cross-validation ---------------------------------------------------------


def test_calf_num_above_calf_stalls_fails(template_files, metadata):
    template_files["animal"]["herd_information"]["calf_num"] = 40
    issues = validate_cross_rules(template_files, metadata)
    assert len(issues) == 1
    assert issues[0].file == "animal"
    assert issues[0].path == "Number of stalls in calf pen"
    assert issues[0].value["number_of_calves"] == 40
    assert issues[0].value["pen_stall_num"] == 15


def test_calf_num_at_stall_capacity_passes(template_files, metadata):
    # 18 calves / 1.2 = 15 stalls exactly.
    template_files["animal"]["herd_information"]["calf_num"] = 18
    assert validate_cross_rules(template_files, metadata) == []


def test_heifer_i_above_growing_stalls_fails(template_files, metadata):
    template_files["animal"]["herd_information"]["heiferI_num"] = 120
    issues = validate_cross_rules(template_files, metadata)
    assert [(i.file, i.path) for i in issues] == [("animal", "Number of stalls in growing pens")]


def test_heifer_ii_above_growing_stalls_fails(template_files, metadata):
    # Only the second rule of the block fails; RuFaS (eager termination, the default
    # run mode) still fails the block.
    template_files["animal"]["herd_information"]["heiferII_num"] = 120
    issues = validate_cross_rules(template_files, metadata)
    assert [i.path for i in issues] == ["Number of stalls in growing pens"]


def test_parity_sum_not_one_fails(template_files, metadata):
    template_files["animal"]["herd_information"]["parity_fractions"]["1"] = 0.26
    issues = validate_cross_rules(template_files, metadata)
    assert [(i.file, i.path) for i in issues] == [
        ("animal", "Sum of three parity fractions must equal 1.0")
    ]


def test_parity_sum_uses_exact_float_equality(template_files, metadata):
    # Sums to 0.9999999999999999 in float; RuFaS v1.0.6 rejects it too (checked).
    template_files["animal"]["herd_information"]["parity_fractions"] = {
        "1": 0.58,
        "2": 0.01,
        "3": 0.03,
        "4": 0.35,
        "5": 0.03,
    }
    issues = validate_cross_rules(template_files, metadata)
    assert [i.path for i in issues] == ["Sum of three parity fractions must equal 1.0"]


def test_all_failing_blocks_are_reported(template_files, metadata):
    herd = template_files["animal"]["herd_information"]
    herd["calf_num"] = 40
    herd["heiferI_num"] = 200
    herd["parity_fractions"]["5"] = 0.0
    issues = validate_cross_rules(template_files, metadata)
    assert [i.path for i in issues] == [
        "Number of stalls in calf pen",
        "Number of stalls in growing pens",
        "Sum of three parity fractions must equal 1.0",
    ]


def test_apply_when_false_skips_block(template_files, metadata):
    pens = template_files["animal"]["pen_information"]
    pens[0]["animal_combination"] = "LAC_COW"
    template_files["animal"]["herd_information"]["calf_num"] = 400
    assert validate_cross_rules(template_files, metadata) == []


def test_missing_variable_fails_block_without_properties(template_files, metadata):
    del template_files["animal"]["herd_information"]["parity_fractions"]["5"]
    issues = validate_cross_rules(template_files, metadata)
    assert [i.path for i in issues] == ["Sum of three parity fractions must equal 1.0"]
    assert "'p5' has no value" in issues[0].message


def test_pool_view_fills_defaults_like_rufas(template_files, metadata, properties):
    # RuFaS fills calf_num = 8 (15 >= 8 / 1.2) and stalls = 1000: the rule passes.
    del template_files["animal"]["herd_information"]["calf_num"]
    del template_files["animal"]["pen_information"][1]["number_of_stalls"]
    assert validate_cross_rules(template_files, metadata, properties) == []
    # parity "5" defaults to 0.9 in the schema: the sum becomes 1.81 and the rule fails.
    del template_files["animal"]["herd_information"]["parity_fractions"]["5"]
    issues = validate_cross_rules(template_files, metadata, properties)
    assert [i.path for i in issues] == ["Sum of three parity fractions must equal 1.0"]
    assert "rule not satisfied" in issues[0].message


def test_pool_view_replaces_fixable_invalid_values(template_files, metadata, properties):
    # The schema check reports it; the rules then run on RuFaS's default (8 calves).
    template_files["animal"]["herd_information"]["calf_num"] = "40"
    assert validate_cross_rules(template_files, metadata, properties) == []
    assert len(validate_cross_rules(template_files, metadata)) == 1


def test_pool_view_drops_keys_outside_schema(metadata, properties):
    md = _single_rule_metadata(
        {
            "left_hand": {"ordered_variables": ["seed"]},
            "right_hand": {"ordered_variables": ["seed"]},
            "relationship": "equal",
        },
        variables={"seed": "config.random_seed"},
    )
    md["files"] = metadata["files"]
    files = {"config": load_template().config}
    assert validate_cross_rules(files, md) == []
    issues = validate_cross_rules(files, md, properties)
    assert "'seed' has no value" in issues[0].message


def test_missing_array_index_fails_block(template_files, metadata):
    template_files["animal"]["pen_information"] = template_files["animal"]["pen_information"][:1]
    issues = validate_cross_rules(template_files, metadata)
    assert [i.path for i in issues] == ["Number of stalls in growing pens"]


def _single_rule_metadata(rule: dict[str, Any], **target: Any) -> dict[str, Any]:
    return {
        "cross-validation": [
            {
                "description": "r",
                "target_and_save": {
                    "variables": target.get("variables", {}),
                    "constants": target.get("constants", {}),
                },
                "rules": [rule],
            }
        ]
    }


def test_group_and_individual_over_list_variable():
    # A list-valued variable: ``group`` aggregates it, ``individual`` keeps it element-wise.
    rule = {
        "left_hand": {"operation": "sum", "apply_to": "group", "ordered_variables": ["xs"]},
        "right_hand": {"ordered_variables": ["total"]},
        "relationship": "equal",
    }
    md = _single_rule_metadata(rule, variables={"xs": "f.xs"}, constants={"total": 6})
    assert validate_cross_rules({"f": {"xs": [1, 2, 3]}}, md) == []
    assert len(validate_cross_rules({"f": {"xs": [1, 2, 4]}}, md)) == 1

    rule_ind = {
        "left_hand": {"operation": "sum", "apply_to": "individual", "ordered_variables": ["xs"]},
        "right_hand": {"apply_to": "individual", "ordered_variables": ["ys"]},
        "relationship": "equal",
    }
    md2 = _single_rule_metadata(rule_ind, variables={"xs": "f.xs", "ys": "f.ys"})
    assert validate_cross_rules({"f": {"xs": [1, 2], "ys": [1, 2]}}, md2) == []


def test_dict_variable_uses_values():
    rule = {
        "left_hand": {"operation": "sum", "apply_to": "group", "ordered_variables": ["d"]},
        "right_hand": {"ordered_variables": ["one"]},
        "relationship": "equal",
    }
    md = _single_rule_metadata(rule, variables={"d": "f.d"}, constants={"one": 1.0})
    assert validate_cross_rules({"f": {"d": {"a": 0.5, "b": 0.5}}}, md) == []


def test_complex_variable_without_apply_to_fails():
    rule = {
        "left_hand": {"operation": "sum", "ordered_variables": ["xs"]},
        "right_hand": {"ordered_variables": ["total"]},
        "relationship": "equal",
    }
    md = _single_rule_metadata(rule, variables={"xs": "f.xs"}, constants={"total": 3})
    issues = validate_cross_rules({"f": {"xs": [1, 2]}}, md)
    assert len(issues) == 1
    assert "needs apply_to" in issues[0].message
    md["cross-validation"][0]["rules"][0]["left_hand"]["apply_to"] = "each"
    assert "needs apply_to" in validate_cross_rules({"f": {"xs": [1, 2]}}, md)[0].message


def test_save_as_alias_is_reusable_in_later_rule():
    first = {
        "left_hand": {"operation": "sum", "ordered_variables": ["a", "b"], "save_as": "s"},
        "right_hand": {"ordered_variables": ["zero"]},
        "relationship": "greater",
    }
    second = {
        "left_hand": {"apply_to": "individual", "ordered_variables": ["s"]},
        "right_hand": {"ordered_variables": ["five"]},
        "relationship": "equal",
    }
    md = _single_rule_metadata(first, variables={"a": "f.a", "b": "f.b"})
    md["cross-validation"][0]["rules"].append(second)
    md["cross-validation"][0]["target_and_save"]["constants"] = {"zero": 0, "five": 5}
    # ``s`` is saved as the list ``[5]``, so reusing it needs ``apply_to`` (RuFaS rule
    # for list-valued variables); ``individual`` keeps it as ``[5]``.
    assert validate_cross_rules({"f": {"a": 2, "b": 3}}, md) == []
    assert len(validate_cross_rules({"f": {"a": 2, "b": 4}}, md)) == 1


@pytest.mark.parametrize(
    ("operation", "values", "relationship", "expected", "ok"),
    [
        ("difference", [5, 2], "equal", 3, True),
        ("product", [2, 3], "equal", 6, True),
        ("average", [2, 4], "equal", 3, True),
        ("division", [6, 0], "is_null", None, True),
        ("sum", [1, 1], "not_equal", 2, False),
        ("sum", [1, 1], "greater", 1, True),
    ],
)
def test_operations_and_relationships(operation, values, relationship, expected, ok):
    rule = {
        "left_hand": {"operation": operation, "ordered_variables": ["a", "b"]},
        "right_hand": {"ordered_variables": ["e"]},
        "relationship": relationship,
    }
    md = _single_rule_metadata(rule, variables={"a": "f.a", "b": "f.b"}, constants={"e": expected})
    issues = validate_cross_rules({"f": {"a": values[0], "b": values[1]}}, md)
    assert (issues == []) is ok
    if not ok:
        assert "rule not satisfied" in issues[0].message


def test_unknown_operation_or_relationship_fails():
    bad_op = {
        "left_hand": {"operation": "median", "ordered_variables": ["a"]},
        "right_hand": {"ordered_variables": ["a"]},
        "relationship": "equal",
    }
    bad_rel = {
        "left_hand": {"ordered_variables": ["a"]},
        "right_hand": {"ordered_variables": ["a"]},
        "relationship": "about",
    }
    for rule, expected in ((bad_op, "unknown operation"), (bad_rel, "invalid relationship")):
        md = _single_rule_metadata(rule, variables={"a": "f.a"})
        issues = validate_cross_rules({"f": {"a": 1}}, md)
        assert len(issues) == 1
        assert expected in issues[0].message


def test_incomparable_values_fail_instead_of_raising():
    rule = {
        "left_hand": {"ordered_variables": ["a"]},
        "right_hand": {"operation": "division", "ordered_variables": ["a", "zero"]},
        "relationship": "greater_or_equal_to",
    }
    md = _single_rule_metadata(rule, variables={"a": "f.a"}, constants={"zero": 0})
    issues = validate_cross_rules({"f": {"a": 1}}, md)
    assert len(issues) == 1
    assert "cannot evaluate" in issues[0].message


def test_no_cross_validation_section():
    assert validate_cross_rules({"f": {}}, {}) == []


def test_huge_number_fails_instead_of_raising(template_files, metadata):
    template_files["animal"]["herd_information"]["parity_fractions"]["1"] = 10**400
    issues = validate_cross_rules(template_files, metadata)
    assert [i.path for i in issues] == ["Sum of three parity fractions must equal 1.0"]
    assert "cannot apply sum" in issues[0].message


def test_more_than_one_list_variable_fails():
    rule = {
        "left_hand": {"apply_to": "group", "ordered_variables": ["xs", "ys"]},
        "right_hand": {"ordered_variables": ["xs"], "apply_to": "group"},
        "relationship": "equal",
    }
    md = _single_rule_metadata(rule, variables={"xs": "f.xs", "ys": "f.ys"})
    issues = validate_cross_rules({"f": {"xs": [1], "ys": [2]}}, md)
    assert "only one list or dict" in issues[0].message


@pytest.mark.parametrize(
    ("type_name", "ok"), [("integer", True), ("string", False), ("colour", False), (3, False)]
)
def test_is_of_type(type_name, ok):
    rule = {
        "left_hand": {"ordered_variables": ["a"]},
        "right_hand": {"ordered_variables": ["t"]},
        "relationship": "is_of_type",
    }
    md = _single_rule_metadata(rule, variables={"a": "f.a"}, constants={"t": type_name})
    assert (validate_cross_rules({"f": {"a": 1}}, md) == []) is ok


def test_regex_never_succeeds_like_upstream():
    rule = {
        "left_hand": {"ordered_variables": ["a"]},
        "right_hand": {"ordered_variables": ["p"]},
        "relationship": "regex",
    }
    md = _single_rule_metadata(rule, variables={"a": "f.a"}, constants={"p": "a.*"})
    issues = validate_cross_rules({"f": {"a": "abc"}}, md)
    assert "cannot evaluate" in issues[0].message


def test_standard_deviation():
    rule = {
        "left_hand": {"operation": "standard_deviation", "ordered_variables": ["a", "b"]},
        "right_hand": {"ordered_variables": ["one"]},
        "relationship": "equal",
    }
    md = _single_rule_metadata(rule, variables={"a": "f.a", "b": "f.b"}, constants={"one": 1.0})
    assert validate_cross_rules({"f": {"a": 1, "b": 3}}, md) == []


def test_error_inside_apply_when_fails_block():
    md = _single_rule_metadata(
        {
            "left_hand": {"ordered_variables": ["a"]},
            "right_hand": {"ordered_variables": ["a"]},
            "relationship": "equal",
        },
        variables={"a": "f.a"},
    )
    md["cross-validation"][0]["apply_when"] = [
        {
            "left_hand": {"ordered_variables": ["missing"]},
            "right_hand": {"ordered_variables": ["a"]},
            "relationship": "equal",
        }
    ]
    issues = validate_cross_rules({"f": {"a": 1}}, md)
    assert "'missing' has no value" in issues[0].message


def _block(**fields: Any) -> dict[str, Any]:
    return {"cross-validation": [{"description": "d", **fields}]}


_CONST_A = {"constants": {"a": 1}}


@pytest.mark.parametrize(
    "metadata",
    [
        {"cross-validation": {"a": 1}},
        {"cross-validation": ["block"]},
        _block(target_and_save=[]),
        _block(target_and_save={"oops": {}}),
        _block(target_and_save={"constants": []}),
        _block(target_and_save={"variables": {"a": 1}}),
        _block(rules="x"),
        _block(rules=[1]),
        _block(rules=[{"relationship": "equal"}]),
        _block(
            target_and_save=_CONST_A,
            rules=[
                {
                    "left_hand": {"ordered_variables": "a"},
                    "right_hand": {"ordered_variables": ["a"]},
                    "relationship": "equal",
                }
            ],
        ),
        _block(
            target_and_save=_CONST_A,
            rules=[
                {
                    "left_hand": {"ordered_variables": ["a"], "operation": ["x"]},
                    "right_hand": {"ordered_variables": ["a"]},
                    "relationship": "equal",
                }
            ],
        ),
        _block(
            target_and_save=_CONST_A,
            rules=[
                {
                    "left_hand": {"ordered_variables": ["a"]},
                    "right_hand": [1],
                    "relationship": "equal",
                }
            ],
        ),
        _block(
            target_and_save=_CONST_A,
            rules=[
                {
                    "left_hand": {"ordered_variables": []},
                    "right_hand": {"ordered_variables": ["a"]},
                    "relationship": "equal",
                }
            ],
        ),
        _block(
            target_and_save=_CONST_A,
            apply_when=[
                {
                    "left_hand": {"ordered_variables": [1]},
                    "right_hand": {"ordered_variables": ["a"]},
                    "relationship": "is_null",
                }
            ],
        ),
        _block(
            target_and_save=_CONST_A,
            rules=[
                {
                    "left_hand": {"ordered_variables": ["a"], "save_as": ["x"]},
                    "right_hand": {"ordered_variables": ["a"]},
                    "relationship": "equal",
                }
            ],
        ),
    ],
)
def test_malformed_cross_validation_reports_instead_of_raising(metadata):
    assert len(validate_cross_rules({"f": {}}, metadata)) == 1


@pytest.mark.parametrize(
    ("schema", "value", "expected"),
    [
        ({"description": "no type"}, "abc", "no 'type'"),
        ({"type": "integer"}, 1, "unsupported type"),
        ({"type": ["number"]}, 1, "unsupported type"),
        ({"type": "string", "pattern": "("}, "abc", "invalid RuFaS schema"),
        ({"type": "string", "pattern": 3}, "abc", "invalid RuFaS schema"),
        ({"type": "number", "minimum": "0"}, 1, "invalid RuFaS schema"),
        ({"type": "string", "minimum_length": "1"}, "abc", "invalid RuFaS schema"),
        ({"type": "array"}, [1, 2, 3], "no element 'properties'"),
    ],
)
def test_malformed_schema_reports_instead_of_raising(schema, value, expected):
    metadata = {"files": {"f": {"properties": "p"}}}
    issues = validate_schema({"f": {"x": value}}, metadata, {"p": {"x": schema}})
    assert len(issues) == 1
    assert issues[0].path == "x"
    assert expected in issues[0].message


def test_malformed_metadata_reports_instead_of_raising():
    assert len(validate_schema({"f": {}}, {"files": None}, {})) == 1
    issues = validate_schema({"f": {}}, {"files": {"f": {"properties": "nope"}}}, {})
    assert "properties section 'nope' not found" in issues[0].message


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), float("nan")])
def test_non_finite_number_is_reported(value):
    from rufas_config_api.scenarios.template import load_template
    from rufas_config_api.scenarios.validation import validate_schema

    t = load_template()
    files = {
        "config": t.config,
        "animal": t.animal,
        "feed": t.feed,
        "field_1": t.fields[0],
        "field_2": t.fields[1],
    }
    files["animal"]["herd_information"]["annual_milk_yield"] = value
    issues = validate_schema(files, t.metadata, t.properties)
    assert any("finite" in i.message for i in issues)
