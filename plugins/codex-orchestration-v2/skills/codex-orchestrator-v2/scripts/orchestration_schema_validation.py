from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Final, assert_never

from orchestration_contract_models import JsonPath, JsonValue, Stage


SCHEMA_DIRECTORY: Final = Path(__file__).resolve().parent.parent / "references" / "schemas"
SCHEMA_FILENAMES: Final = {
    Stage.INITIAL_PLAN: "initial-plan-v1.schema.json",
    Stage.RESEARCH: "runner-research-v1.schema.json",
    Stage.IMPLEMENTATION_PLAN: "implementation-plan-v1.schema.json",
    Stage.WORKER_RESULT: "worker-result-v1.schema.json",
    Stage.REVIEWER_RESULT: "reviewer-result-v1.schema.json",
    Stage.FINAL_REPORT: "final-report-v1.schema.json",
}


@dataclass(frozen=True, slots=True)
class ContractError(Exception):
    code: str
    path: JsonPath
    detail: str

    def __str__(self) -> str:
        return f"{self.code} at {self.path}: {self.detail}"


def _pairs_hook(pairs: list[tuple[str, JsonValue]]) -> dict[str, JsonValue]:
    result: dict[str, JsonValue] = {}
    for key, value in pairs:
        if key in result:
            raise ContractError("duplicate_key", JsonPath(f"$.{key}"), "key occurs more than once")
        result[key] = value
    return result


def decode_json(raw: str | bytes) -> JsonValue:
    match raw:
        case bytes() as encoded:
            try:
                text = encoded.decode("utf-8")
            except UnicodeDecodeError as error:
                raise ContractError("invalid_utf8", JsonPath("$"), str(error)) from None
        case str() as text:
            pass
        case unreachable:
            assert_never(unreachable)
    try:
        return json.loads(text, object_pairs_hook=_pairs_hook)
    except json.JSONDecodeError as error:
        raise ContractError("invalid_json", JsonPath("$"), error.msg) from None


def load_schema(stage: Stage) -> JsonValue:
    path = SCHEMA_DIRECTORY / SCHEMA_FILENAMES[stage]
    with path.open("r", encoding="utf-8") as stream:
        return json.load(stream, object_pairs_hook=_pairs_hook)


def validate_schema(value: JsonValue, schema: JsonValue, path: JsonPath = JsonPath("$")) -> None:
    schema_map = _mapping(schema, path)
    expected_type = schema_map.get("type")
    if expected_type is not None and not _matches_type(value, expected_type):
        raise ContractError("type", path, f"expected {expected_type!r}")
    if "const" in schema_map and value != schema_map["const"]:
        raise ContractError("const", path, f"expected {schema_map['const']!r}")
    enum = schema_map.get("enum")
    if enum is not None and value not in _sequence(enum, path):
        raise ContractError("enum", path, "value is not permitted")
    match value:
        case str() as text:
            minimum = schema_map.get("minLength")
            if isinstance(minimum, int) and len(text.strip()) < minimum:
                raise ContractError("blank", path, "string must be nonblank")
        case list() as items:
            _validate_array(items, schema_map, path)
        case dict() as mapping:
            _validate_object(mapping, schema_map, path)
        case None | bool() | int() | float():
            return
        case unreachable:
            assert_never(unreachable)


def _validate_array(items: list[JsonValue], schema: dict[str, JsonValue], path: JsonPath) -> None:
    minimum = schema.get("minItems")
    if isinstance(minimum, int) and len(items) < minimum:
        raise ContractError("min_items", path, f"requires at least {minimum} item(s)")
    item_schema = schema.get("items")
    if item_schema is not None:
        for index, item in enumerate(items):
            validate_schema(item, item_schema, JsonPath(f"{path}[{index}]"))


def _validate_object(
    mapping: dict[str, JsonValue], schema: dict[str, JsonValue], path: JsonPath
) -> None:
    required_value = schema.get("required", [])
    required = _sequence(required_value, path)
    for name_value in required:
        name = _string(name_value, path)
        if name not in mapping:
            raise ContractError("required", JsonPath(f"{path}.{name}"), "property is required")
    properties_value = schema.get("properties", {})
    properties = _mapping(properties_value, path)
    if schema.get("additionalProperties") is False:
        for name in mapping:
            if name not in properties:
                raise ContractError("extra_property", JsonPath(f"{path}.{name}"), "property is not allowed")
    for name, child_schema in properties.items():
        if name in mapping:
            validate_schema(mapping[name], child_schema, JsonPath(f"{path}.{name}"))


def _matches_type(value: JsonValue, expected: JsonValue) -> bool:
    if isinstance(expected, str):
        return _matches_named_type(value, expected)
    if isinstance(expected, list):
        return any(_matches_named_type(value, _string(name, JsonPath("$.type"))) for name in expected)
    return False


def _matches_named_type(value: JsonValue, type_name: str) -> bool:
    if type_name == "object":
        return isinstance(value, dict)
    if type_name == "array":
        return isinstance(value, list)
    if type_name == "string":
        return isinstance(value, str)
    if type_name == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if type_name == "null":
        return value is None
    return False


def _mapping(value: JsonValue, path: JsonPath) -> dict[str, JsonValue]:
    if isinstance(value, dict):
        return value
    raise ContractError("schema_definition", path, "expected schema object")


def _sequence(value: JsonValue, path: JsonPath) -> list[JsonValue]:
    if isinstance(value, list):
        return value
    raise ContractError("schema_definition", path, "expected schema array")


def _string(value: JsonValue, path: JsonPath) -> str:
    if isinstance(value, str):
        return value
    raise ContractError("schema_definition", path, "expected schema string")
