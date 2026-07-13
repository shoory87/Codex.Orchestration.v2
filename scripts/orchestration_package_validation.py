from __future__ import annotations

import hashlib
import json
import re
import tomllib
from pathlib import Path
from typing import Final, TypeAlias

if __package__:
    from scripts.orchestration_package_runtime import validate_runtime
else:
    from orchestration_package_runtime import validate_runtime


JsonValue: TypeAlias = None | bool | int | float | str | list["JsonValue"] | dict[str, "JsonValue"]


RUNTIME_MODULES: Final = (
    "orchestration_config",
    "orchestration_contract_models",
    "orchestration_contracts",
    "orchestration_controller",
    "orchestration_controller_types",
    "orchestration_engine",
    "orchestration_executable",
    "orchestration_legacy",
    "orchestration_legacy_contracts",
    "orchestration_legacy_powershell",
    "orchestration_legacy_python",
    "orchestration_process",
    "orchestration_prompts",
    "orchestration_provenance",
    "orchestration_rollout",
    "orchestration_run_directory",
    "orchestration_schema_validation",
    "orchestration_session",
    "orchestration_session_types",
    "orchestration_supervised",
    "orchestration_supervised_types",
    "run_orchestration",
)
SCHEMAS: Final = (
    "final-report-v1.schema.json",
    "implementation-plan-v1.schema.json",
    "initial-plan-v1.schema.json",
    "reviewer-result-v1.schema.json",
    "runner-research-v1.schema.json",
    "worker-result-v1.schema.json",
)
ROLES: Final = ("deep-reasoner", "worker", "runner", "reviewer")
ROLE_FIELDS: Final = {"model", "reasoning_effort", "sandbox", "developer_instructions"}
MANIFEST_KEYS: Final = {
    "name", "version", "description", "author", "repository", "license", "keywords", "skills", "interface"
}
PUBLIC_PLUGIN_NAME: Final = "codex-orchestration-v2"
PUBLIC_SKILL_NAME: Final = "codex-orchestrator-v2"
PUBLIC_VERSION: Final = "0.2.0"
INTERFACE_KEYS: Final = {
    "displayName", "shortDescription", "longDescription", "developerName", "category", "capabilities", "defaultPrompt"
}
SEMVER: Final = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)"
    r"(?:\.(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*))*)?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$"
)
PACKAGE_SKILL_MARKERS: Final = (
    "name: codex-orchestrator-v2",
    "runner",
    "worker,reviewer",
    "deep-reasoner,worker,reviewer",
    "workspace-write",
    "read-only",
    "references/default-roles.toml",
)
def _plugin(root: Path) -> Path:
    return root / "plugins" / PUBLIC_PLUGIN_NAME


def _load_json(path: Path, code: str, errors: list[str]) -> dict[str, JsonValue] | None:
    if not path.is_file():
        errors.append(f"{code}.missing: {path.as_posix()}")
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        errors.append(f"{code}.invalid_json: {path.as_posix()}: {exc}")
        return None
    if not isinstance(value, dict):
        errors.append(f"{code}.invalid_shape: expected object in {path.as_posix()}")
        return None
    return value


def validate_manifest(root: Path) -> list[str]:
    errors: list[str] = []
    manifest = _load_json(_plugin(root) / ".codex-plugin" / "plugin.json", "manifest", errors)
    if manifest is None:
        return errors
    missing = MANIFEST_KEYS.difference(manifest)
    if missing:
        errors.append(f"manifest.required: missing {sorted(missing)!r}")
    unexpected = set(manifest).difference(MANIFEST_KEYS)
    if unexpected:
        errors.append(f"manifest.metadata: unexpected keys {sorted(unexpected)!r}")
    version = manifest.get("version")
    if not isinstance(version, str) or SEMVER.fullmatch(version) is None:
        errors.append(f"manifest.version: expected semantic version, got {version!r}")
    elif version != PUBLIC_VERSION:
        errors.append(f"manifest.version: expected {PUBLIC_VERSION!r}, got {version!r}")
    if manifest.get("name") != PUBLIC_PLUGIN_NAME:
        errors.append(f"manifest.identity: expected {PUBLIC_PLUGIN_NAME!r}, got {manifest.get('name')!r}")
    for field in ("name", "description", "repository", "license", "skills"):
        value = manifest.get(field)
        if not isinstance(value, str) or not value.strip():
            errors.append(f"manifest.metadata: {field} must be nonblank text")
    author = manifest.get("author")
    if not isinstance(author, dict) or set(author) != {"name", "url"} or not all(
        isinstance(value, str) and value.strip() for value in author.values()
    ):
        errors.append("manifest.metadata: author must contain nonblank name and url")
    keywords = manifest.get("keywords")
    if not isinstance(keywords, list) or not keywords or not all(
        isinstance(value, str) and value.strip() for value in keywords
    ):
        errors.append("manifest.metadata: keywords must be nonblank text values")
    interface = manifest.get("interface")
    if not isinstance(interface, dict) or set(interface) != INTERFACE_KEYS:
        errors.append("manifest.metadata: interface keys are invalid")
    elif not all(
        isinstance(interface.get(field), str) and bool(str(interface[field]).strip())
        for field in INTERFACE_KEYS.difference({"capabilities"})
    ):
        errors.append("manifest.metadata: interface text must be nonblank")
    elif not isinstance(interface.get("capabilities"), list) or not interface["capabilities"] or not all(
        isinstance(value, str) and value.strip() for value in interface["capabilities"]
    ):
        errors.append("manifest.metadata: interface capabilities must be a nonempty array")
    return errors


def _validate_assets(root: Path) -> list[str]:
    errors: list[str] = []
    skill = _plugin(root) / "skills" / PUBLIC_SKILL_NAME
    scripts = skill / "scripts"
    actual_modules = {path.stem for path in scripts.glob("*.py")}
    for name in sorted(set(RUNTIME_MODULES).difference(actual_modules)):
        errors.append(f"package.module.missing: {name}.py")
    for name in sorted(actual_modules.difference(RUNTIME_MODULES)):
        errors.append(f"package.module.unexpected: {name}.py")
    schema_directory = skill / "references" / "schemas"
    actual_schemas = {path.name for path in schema_directory.glob("*.schema.json")}
    for name in sorted(set(SCHEMAS).difference(actual_schemas)):
        errors.append(f"package.schema.missing: {name}")
    for name in sorted(actual_schemas.difference(SCHEMAS)):
        errors.append(f"package.schema.unexpected: {name}")
    for name in sorted(actual_schemas.intersection(SCHEMAS)):
        _load_json(schema_directory / name, "package.schema", errors)
    for excluded in ("hooks.json", "AGENTS.md", "AGENTS.override.md"):
        if any(_plugin(root).rglob(excluded)):
            errors.append(f"package.excluded: {excluded}")
    skill_path = skill / "SKILL.md"
    if not skill_path.is_file():
        errors.append(f"package.skill.missing: {skill_path.as_posix()}")
    else:
        text = skill_path.read_text(encoding="utf-8")
        for marker in PACKAGE_SKILL_MARKERS:
            if marker not in text:
                errors.append(f"package.skill.marker: {marker}")
    return errors


def _validate_roles(root: Path) -> list[str]:
    errors: list[str] = []
    defaults_path = _plugin(root) / f"skills/{PUBLIC_SKILL_NAME}/references/default-roles.toml"
    try:
        with defaults_path.open("rb") as stream:
            defaults = tomllib.load(stream)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        return [f"package.roles.invalid_toml: {exc}"]
    roles = defaults.get("roles")
    if not isinstance(roles, dict) or set(roles) != set(ROLES):
        return ["package.roles.keys: expected exactly four canonical roles"]
    for name in ROLES:
        packaged = roles.get(name)
        if not isinstance(packaged, dict) or set(packaged) != ROLE_FIELDS:
            errors.append(f"package.roles.keys: {name} fields are invalid")
            continue
        instruction = packaged.get("developer_instructions")
        if not isinstance(instruction, str) or not instruction.strip():
            errors.append(f"package.roles.instruction_blank: {name}")
        native_path = root / ".codex" / "agents" / f"{name}.toml"
        try:
            with native_path.open("rb") as stream:
                native = tomllib.load(stream)
        except (OSError, tomllib.TOMLDecodeError) as exc:
            errors.append(f"package.roles.native_invalid: {name}: {exc}")
            continue
        packaged_tuple = (packaged.get("model"), packaged.get("reasoning_effort"), packaged.get("sandbox"))
        native_tuple = (native.get("model"), native.get("model_reasoning_effort"), native.get("sandbox_mode"))
        if packaged_tuple != native_tuple:
            errors.append(f"package.roles.tuple_mismatch: {name}: {packaged_tuple!r} != {native_tuple!r}")
    return errors


def _canonical_schema_hash(schema_bytes: bytes) -> str:
    """Hash schema bytes after normalizing Windows line endings to LF."""
    return hashlib.sha256(schema_bytes.replace(b"\r\n", b"\n")).hexdigest()


def _validate_fixture_manifest(root: Path) -> list[str]:
    errors: list[str] = []
    fixture_root = root / "tests" / "fixtures" / "orchestrated"
    manifest = _load_json(fixture_root / "schema-manifest.json", "package.fixture_manifest", errors)
    if manifest is None:
        return errors
    schema_root = _plugin(root) / f"skills/{PUBLIC_SKILL_NAME}/references/schemas"
    expected_stages = {name.removesuffix("-v1.schema.json").replace("-", "_") for name in SCHEMAS}
    expected_stages.remove("runner_research")
    expected_stages.add("research")
    if set(manifest) != expected_stages:
        errors.append("package.fixture_manifest.keys: expected exactly six canonical stages")
    for stage, entry in manifest.items():
        if not isinstance(entry, dict):
            errors.append(f"package.fixture_manifest.invalid_shape: {stage}")
            continue
        schema_name = entry.get("schema")
        fixture_name = entry.get("fixture")
        if not isinstance(schema_name, str) or not isinstance(fixture_name, str):
            errors.append(f"package.fixture_manifest.invalid_shape: {stage}")
            continue
        schema_path = schema_root / schema_name
        fixture_path = fixture_root / fixture_name
        if not fixture_path.is_file():
            errors.append(f"package.fixture.missing: {fixture_name}")
        if schema_path.is_file() and entry.get("sha256") != _canonical_schema_hash(schema_path.read_bytes()):
            errors.append(f"package.fixture_manifest.schema_hash: {stage}")
        schema = _load_json(schema_path, "package.schema", errors) if schema_path.is_file() else None
        if schema is not None and entry.get("schema_id") != schema.get("$id"):
            errors.append(f"package.fixture_manifest.schema_id: {stage}")
    return errors


def validate_package(root: Path) -> list[str]:
    """Validate installable package assets and execute copied-runtime boundaries."""
    errors = validate_manifest(root)
    errors.extend(_validate_assets(root))
    errors.extend(_validate_roles(root))
    errors.extend(_validate_fixture_manifest(root))
    if not errors:
        errors.extend(validate_runtime(root, _plugin(root), RUNTIME_MODULES))
    return errors
