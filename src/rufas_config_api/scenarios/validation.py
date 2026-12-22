"""RuFaS v1.0.6 input checks (``DataValidator`` and ``CrossValidator``) on generated files.

Both functions return every issue found; an empty list means valid.
"""

import math
import re
from collections.abc import Callable, Mapping
from typing import Any, Final

from rufas_config_api.errors.scenario_errors import ValidationIssue

type _Path = tuple[str | int, ...]

_MISSING: Final[Any] = object()
_TOP_LEVEL_SKIPPED_KEY = "data_collection_app_compatible"
_OBJECT_SCHEMA_KEYWORDS = frozenset({"type", "description", "default"})
_FIXABLE_TYPES = frozenset({"string", "number", "bool"})
"""Types whose invalid values RuFaS replaces by the schema default."""


def validate_schema(
    files: Mapping[str, Mapping[str, Any]],
    metadata: Mapping[str, Any],
    properties: Mapping[str, Any],
) -> list[ValidationIssue]:
    """Check every generated file (keyed by metadata key) against the RuFaS schema.

    Stricter than RuFaS on purpose: an invalid value RuFaS would replace by the default,
    or a nested key it would delete, is still reported, because RuFaS would run with
    different data. A missing key with a default or ``nullable`` passes, as in RuFaS.
    """
    issues: list[ValidationIssue] = []
    declared = metadata.get("files")
    if not isinstance(declared, Mapping):
        return [ValidationIssue("", "", "invalid RuFaS metadata: no 'files' object")]
    for key, content in files.items():
        entry = declared.get(key)
        if not isinstance(entry, Mapping):
            issues.append(ValidationIssue(key, "", "file is not declared in the metadata"))
            continue
        section_name = entry.get("properties")
        section = properties.get(section_name) if isinstance(section_name, str) else None
        if not isinstance(section, Mapping):
            message = f"invalid RuFaS metadata: properties section {section_name!r} not found"
            issues.append(ValidationIssue(key, "", message))
            continue
        if not isinstance(content, Mapping):
            message = f"file content is not an object but {type(content).__name__}"
            issues.append(ValidationIssue(key, "", message, content))
            continue
        for name, schema in section.items():
            if name == _TOP_LEVEL_SKIPPED_KEY:
                continue
            _check(schema, content.get(name, _MISSING), (name,), key, issues)
    return issues


def _check(schema: Any, value: Any, path: _Path, file: str, issues: list[ValidationIssue]) -> None:
    def report(message: str, reported: Any = value) -> None:
        issues.append(ValidationIssue(file, _dotted(path), message, reported))

    present = None if value is _MISSING else value
    if not isinstance(schema, Mapping) or "type" not in schema:
        report("invalid RuFaS schema: no 'type'", present)
        return
    data_type = schema["type"]
    if not isinstance(data_type, str) or data_type not in _KNOWN_TYPES:
        report(f"invalid RuFaS schema: unsupported type {data_type!r}", present)
        return

    nullable = bool(schema.get("nullable", False)) and data_type != "object"
    if value is _MISSING:
        if nullable or (data_type in _FIXABLE_TYPES and "default" in schema):
            return
        report("required value is missing", None)
        return
    if nullable and value is None:
        return

    try:
        if data_type == "array":
            problem = _check_array(schema, value, path, file, issues)
        elif data_type == "object":
            problem = _check_object(schema, value, path, file, issues)
        else:
            problem = _SCALAR_CHECKERS[data_type](schema, value)
    except (TypeError, ValueError, re.error) as error:
        report(f"invalid RuFaS schema: {error}")
        return
    if problem is not None:
        report(problem + _fix_note(schema, data_type))


def _fix_note(schema: Mapping[str, Any], data_type: str) -> str:
    if data_type in _FIXABLE_TYPES and "default" in schema:
        default = schema["default"]
        return f" (RuFaS would replace it with the default {default!r}, logging only a warning)"
    return " (RuFaS rejects it)"


def _check_number(schema: Mapping[str, Any], value: Any) -> str | None:
    if type(value) is not int and type(value) is not float:
        return f"value is not a number (type {type(value).__name__})"
    if type(value) is float and not math.isfinite(value):
        return "value is not a finite number"
    minimum = schema.get("minimum")
    if minimum is not None and not minimum <= value:
        return f"value is less than the minimum {minimum}"
    maximum = schema.get("maximum")
    if maximum is not None and not value <= maximum:
        return f"value is greater than the maximum {maximum}"
    return None


def _check_string(schema: Mapping[str, Any], value: Any) -> str | None:
    if type(value) is not str:
        return f"value is not a string (type {type(value).__name__})"
    pattern = schema.get("pattern")
    if pattern is not None and not re.match(pattern, value):
        return f"value does not match the pattern {pattern!r}"
    return _length_problem(schema, len(value))


def _check_bool(_schema: Mapping[str, Any], value: Any) -> str | None:
    if type(value) is not bool:
        return f"value is not a bool (type {type(value).__name__})"
    return None


def _check_array(
    schema: Mapping[str, Any],
    value: Any,
    path: _Path,
    file: str,
    issues: list[ValidationIssue],
) -> str | None:
    if not isinstance(value, list):
        return f"value is not an array (type {type(value).__name__})"
    if (problem := _length_problem(schema, len(value))) is not None:
        return problem
    element_schema = schema.get("properties")
    if not isinstance(element_schema, Mapping):
        raise ValueError("array has no element 'properties'")
    for index, element in enumerate(value):
        _check(element_schema, element, (*path, index), file, issues)
    return None


def _check_object(
    schema: Mapping[str, Any],
    value: Any,
    path: _Path,
    file: str,
    issues: list[ValidationIssue],
) -> str | None:
    if not isinstance(value, Mapping):
        return f"value is not an object (type {type(value).__name__})"
    for key, child in schema.items():
        if key in _OBJECT_SCHEMA_KEYWORDS:
            continue
        _check(child, value.get(key, _MISSING), (*path, key), file, issues)
    for key, extra in value.items():
        if key not in schema:
            message = (
                "key is not in the RuFaS schema (RuFaS would delete it, logging only a warning)"
            )
            issues.append(ValidationIssue(file, _dotted((*path, key)), message, extra))
    return None


def _length_problem(schema: Mapping[str, Any], length: int) -> str | None:
    minimum = schema.get("minimum_length")
    if minimum is not None and length < minimum:
        return f"length {length} is less than the minimum length {minimum}"
    maximum = schema.get("maximum_length")
    if maximum is not None and length > maximum:
        return f"length {length} is greater than the maximum length {maximum}"
    return None


_SCALAR_CHECKERS: dict[str, Callable[[Mapping[str, Any], Any], str | None]] = {
    "number": _check_number,
    "string": _check_string,
    "bool": _check_bool,
}
_KNOWN_TYPES = frozenset({*_SCALAR_CHECKERS, "array", "object"})


def _dotted(path: _Path) -> str:
    return ".".join(str(part) for part in path)


class _RuleError(Exception):
    """A condition RuFaS cannot evaluate (with eager termination, its default, it raises)."""


def _division(data: list[Any]) -> Any:
    if len(data) < 2:
        return None
    result = data[0]
    for number in data[1:]:
        if number == 0:
            return None
        result /= number
    return result


def _difference(data: list[Any]) -> Any:
    if len(data) < 2:
        return None
    result = data[0]
    for number in data[1:]:
        result -= number
    return result


def _average(data: list[Any]) -> Any:
    return sum(data) / len(data) if data else 0


def _standard_deviation(data: list[Any]) -> Any:
    if not data:
        return 0.0
    mean = _average(data)
    return (sum((x - mean) ** 2 for x in data) / len(data)) ** 0.5


def _product(data: list[Any]) -> Any:
    result = 1.0
    for number in data:
        result *= number
    return result


_AGGREGATORS: dict[str, Callable[[list[Any]], Any]] = {
    "average": _average,
    "division": _division,
    "product": _product,
    "standard_deviation": _standard_deviation,
    "sum": sum,
    "difference": _difference,
    "no_op": lambda data: data if data else None,
}

_TYPE_CHECKS: dict[str, Callable[[Any], bool]] = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "float": lambda v: isinstance(v, float),
    "boolean": lambda v: isinstance(v, bool),
    "number": lambda v: isinstance(v, int | float) and not isinstance(v, bool),
}


def _is_of_type(left: Any, right: Any) -> bool:
    if not isinstance(right[0], str):
        raise _RuleError("is_of_type needs a type name string")
    check = _TYPE_CHECKS.get(right[0].strip().lower())
    if check is None:
        raise _RuleError(f"unsupported type {right[0]!r} in is_of_type")
    return all(check(v) for v in left)


_RELATIONSHIPS: dict[str, Callable[[Any, Any], bool]] = {
    "equal": lambda left, right: bool(left == right),
    "greater": lambda left, right: bool(left > right),
    "greater_or_equal_to": lambda left, right: bool(left > right) or bool(left == right),
    "not_equal": lambda left, right: not bool(left == right),
    "is_of_type": _is_of_type,
    "is_null": lambda left, _right: all(v is None for v in left),
    # Upstream passes the evaluated lists straight to ``re.fullmatch``, so ``regex`` can
    # never succeed; the resulting TypeError fails the block here too.
    "regex": lambda left, right: re.fullmatch(right, left) is not None,
}


def validate_cross_rules(
    files: Mapping[str, Mapping[str, Any]],
    metadata: Mapping[str, Any],
    properties: Mapping[str, Any] | None = None,
) -> list[ValidationIssue]:
    """Evaluate ``metadata["cross-validation"]`` as RuFaS does (stops each block at its
    first false rule; ``equal`` is exact float equality).

    Pass ``properties`` to evaluate on the data after RuFaS fills defaults, as RuFaS
    does. One issue per failing block, with the block description as ``path``.
    """
    if properties is not None:
        files = _pool_view(files, metadata, properties)
    issues: list[ValidationIssue] = []
    blocks = metadata.get("cross-validation", [])
    if not isinstance(blocks, list):
        message = "invalid RuFaS metadata: 'cross-validation' is not a list"
        return [ValidationIssue("", "cross-validation", message)]
    pool: dict[str, Any] = {}
    for block in blocks:
        if not isinstance(block, Mapping):
            message = "invalid RuFaS metadata: cross-validation block is not an object"
            issues.append(ValidationIssue("", "cross-validation", message, block))
            continue
        description = str(block.get("description", "unnamed block"))
        variables: Mapping[str, Any] = {}
        resolved: dict[str, Any] = {}
        try:
            target = _mapping(block.get("target_and_save", {}), "target_and_save")
            variables = _mapping(_or_empty(target.get("variables")), "variables")
            resolved = {alias: _resolve(files, address) for alias, address in variables.items()}
            _store_targets(target, resolved, pool)
            failure = _evaluate_block(block, pool)
        except _RuleError as error:
            failure = str(error)
        if failure is not None:
            sources = {str(address).split(".", 1)[0] for address in variables.values()}
            issues.append(
                ValidationIssue(",".join(sorted(sources)), description, failure, resolved)
            )
    return issues


def _pool_view(
    files: Mapping[str, Mapping[str, Any]],
    metadata: Mapping[str, Any],
    properties: Mapping[str, Any],
) -> dict[str, Any]:
    """The data as RuFaS stores it after filling defaults (inputs untouched)."""
    declared = metadata.get("files")
    view: dict[str, Any] = {}
    for key, content in files.items():
        entry = declared.get(key) if isinstance(declared, Mapping) else None
        name = entry.get("properties") if isinstance(entry, Mapping) else None
        section = properties.get(name) if isinstance(name, str) else None
        if not isinstance(section, Mapping) or not isinstance(content, Mapping):
            view[key] = content
            continue
        pooled: dict[str, Any] = {}
        for prop, schema in section.items():
            if prop == _TOP_LEVEL_SKIPPED_KEY:
                continue
            value = _pooled_value(schema, content.get(prop, _MISSING))
            if value is not _MISSING:
                pooled[prop] = value
        view[key] = pooled
    return view


def _pooled_value(schema: Any, value: Any) -> Any:
    """``value`` after RuFaS fixes it (``_MISSING`` stays missing)."""
    if not isinstance(schema, Mapping):
        return value
    data_type = schema.get("type")
    nullable = bool(schema.get("nullable", False)) and data_type != "object"
    if value is _MISSING:
        if not nullable and data_type in _FIXABLE_TYPES and "default" in schema:
            return schema["default"]
        return _MISSING
    if nullable and value is None:
        return value
    if isinstance(data_type, str) and data_type in _SCALAR_CHECKERS:
        try:
            problem = _SCALAR_CHECKERS[data_type](schema, value)
        except TypeError, ValueError, re.error:
            return value
        return schema["default"] if problem is not None and "default" in schema else value
    if data_type == "array" and isinstance(value, list):
        element_schema = schema.get("properties")
        return [_pooled_value(element_schema, element) for element in value]
    if data_type == "object" and isinstance(value, Mapping):
        pooled: dict[str, Any] = {}
        for key, child in schema.items():
            if key in _OBJECT_SCHEMA_KEYWORDS:
                continue
            fixed = _pooled_value(child, value.get(key, _MISSING))
            if fixed is not _MISSING:
                pooled[key] = fixed
        return pooled
    return value


def _or_empty(value: Any) -> Any:
    return {} if value is None else value


def _mapping(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise _RuleError(f"invalid cross-validation rule: {name} is not an object")
    return value


def _resolve(files: Mapping[str, Any], address: Any) -> Any:
    """``InputManager.get_data``: walk the dotted address; ``None`` if it does not exist."""
    if not isinstance(address, str):
        raise _RuleError(f"invalid cross-validation rule: address {address!r} is not a string")
    data: Any = files
    for key in address.split("."):
        if isinstance(data, list):
            try:
                index = int(key)
            except ValueError:
                return None
            if not 0 <= index < len(data):
                return None
            data = data[index]
        elif isinstance(data, Mapping) and key in data:
            data = data[key]
        else:
            return None
    return data


def _store_targets(
    target: Mapping[str, Any], resolved: Mapping[str, Any], pool: dict[str, Any]
) -> None:
    unknown = [section for section in target if section not in ("variables", "constants")]
    if unknown:
        raise _RuleError(f"unsupported target_and_save section(s) {unknown}")
    pool.update(resolved)
    pool.update(_mapping(_or_empty(target.get("constants")), "constants"))


def _clauses(block: Mapping[str, Any], name: str) -> list[Mapping[str, Any]]:
    clauses = block.get(name, [])
    if not isinstance(clauses, list):
        raise _RuleError(f"invalid cross-validation rule: {name} is not a list")
    return [_mapping(clause, name) for clause in clauses]


def _evaluate_block(block: Mapping[str, Any], pool: dict[str, Any]) -> str | None:
    for clause in _clauses(block, "apply_when"):
        holds, _ = _evaluate_condition(clause, pool)
        if not holds:
            return None
    for rule in _clauses(block, "rules"):
        holds, explanation = _evaluate_condition(rule, pool)
        if not holds:
            return f"rule not satisfied: {explanation}"
    return None


def _evaluate_condition(clause: Mapping[str, Any], pool: dict[str, Any]) -> tuple[bool, str]:
    relationship = clause.get("relationship")
    if not isinstance(relationship, str) or relationship not in _RELATIONSHIPS:
        raise _RuleError(f"invalid relationship {relationship!r}")
    left_hand, right_hand = clause.get("left_hand"), clause.get("right_hand")
    if not left_hand or not right_hand:
        raise _RuleError("condition clause needs left_hand and right_hand")
    left_hand = _mapping(left_hand, "left_hand")
    right_hand = _mapping(right_hand, "right_hand")
    left = _evaluate_expression(left_hand, pool, relationship)
    right = _evaluate_expression(right_hand, pool, relationship)
    explanation = (
        f"{_describe(left_hand)} = {left!r} {relationship} {_describe(right_hand)} = {right!r}"
    )
    try:
        holds = _RELATIONSHIPS[relationship](left, right)
    except (TypeError, ValueError, ArithmeticError, IndexError, re.error) as error:
        raise _RuleError(f"cannot evaluate {explanation}: {error}") from error
    return holds, explanation


def _evaluate_expression(
    expression: Mapping[str, Any], pool: dict[str, Any], relationship: str
) -> list[Any]:
    operation = expression.get("operation", "no_op")
    aggregate = _AGGREGATORS.get(operation) if isinstance(operation, str) else None
    if aggregate is None:
        raise _RuleError(f"unknown operation {operation!r}")
    aliases = _aliases(expression)
    values = []
    for alias in aliases:
        value = pool.get(alias)
        if value is None and relationship != "is_null":
            raise _RuleError(f"variable {alias!r} has no value")
        values.append(value)

    try:
        if any(isinstance(value, list | Mapping) for value in values):
            if len(values) > 1:
                raise _RuleError("only one list or dict variable is allowed per expression")
            apply_to = expression.get("apply_to")
            if apply_to not in ("individual", "group"):
                raise _RuleError(f"list/dict variable needs apply_to, got {apply_to!r}")
            items = list(values[0]) if isinstance(values[0], list) else list(values[0].values())
            result = items if apply_to == "individual" else [aggregate(items)]
        else:
            result = values if operation == "no_op" else [aggregate(values)]
    except (TypeError, ValueError, ArithmeticError) as error:
        raise _RuleError(f"cannot apply {operation} to {values!r}: {error}") from error

    if "save_as" in expression:
        save_as = expression["save_as"]
        if not isinstance(save_as, str):
            raise _RuleError(f"invalid cross-validation rule: save_as {save_as!r}")
        pool[save_as] = result
    return result


def _aliases(expression: Mapping[str, Any]) -> list[str]:
    aliases = expression.get("ordered_variables")
    if not aliases:
        raise _RuleError("ordered_variables is empty or missing")
    if not isinstance(aliases, list) or not all(isinstance(a, str) for a in aliases):
        raise _RuleError(f"ordered_variables must be a list of names, got {aliases!r}")
    return aliases


def _describe(expression: Mapping[str, Any]) -> str:
    names = expression.get("ordered_variables")
    shown = ", ".join(names) if isinstance(names, list) else repr(names)
    return f"{expression.get('operation', 'no_op')}({shown})"
