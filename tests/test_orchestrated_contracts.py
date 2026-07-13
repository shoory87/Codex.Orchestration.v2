from __future__ import annotations

import copy
import hashlib
import json
import sys
import unittest
from pathlib import Path
from typing import Final


ROOT: Final = Path(__file__).resolve().parents[1]
SCRIPT_DIRECTORY: Final = ROOT / "plugins/codex-orchestration-v2/skills/codex-orchestrator-v2/scripts"
SCHEMA_DIRECTORY: Final = SCRIPT_DIRECTORY.parent / "references/schemas"
FIXTURE_DIRECTORY: Final = ROOT / "tests/fixtures/orchestrated"
sys.path.insert(0, str(SCRIPT_DIRECTORY))

from orchestration_contract_models import (  # noqa: E402
    FinalReport,
    JsonValue,
    ReviewerResult,
    Stage,
    WorkerResult,
)
from orchestration_contracts import (  # noqa: E402
    ContractError,
    FinalContext,
    parse_payload,
)
from orchestration_schema_validation import load_schema  # noqa: E402


STAGES: Final = tuple(Stage)
LEGACY_SHA256: Final = "c0415ae34258fab67f0b7ab992788b3932ef72048de8385dc427eb8d3c032791"


def _fixture(stage: Stage) -> str:
    return (FIXTURE_DIRECTORY / "canonical" / f"{stage.value}.json").read_text(encoding="utf-8")


def _json(value: JsonValue) -> str:
    return json.dumps(value, ensure_ascii=False)


def _mapping(value: JsonValue) -> dict[str, JsonValue]:
    if not isinstance(value, dict):
        raise AssertionError("test fixture must be an object")
    return value


def _sequence(value: JsonValue) -> list[JsonValue]:
    if not isinstance(value, list):
        raise AssertionError("test schema keyword must be an array")
    return value


def _mutations(value: JsonValue, schema: JsonValue, rule: str) -> list[JsonValue]:
    schema_map = _mapping(schema)
    results: list[JsonValue] = []
    if isinstance(value, dict):
        properties = _mapping(schema_map.get("properties", {}))
        if rule == "required":
            for name_value in _sequence(schema_map.get("required", [])):
                if isinstance(name_value, str):
                    changed = copy.deepcopy(value)
                    del changed[name_value]
                    results.append(changed)
        if rule == "extra" and schema_map.get("additionalProperties") is False:
            changed = copy.deepcopy(value)
            changed["unexpected"] = True
            results.append(changed)
        for name, child_schema in properties.items():
            if name in value:
                for child in _mutations(value[name], child_schema, rule):
                    changed = copy.deepcopy(value)
                    changed[name] = child
                    results.append(changed)
    elif isinstance(value, list) and value and "items" in schema_map:
        for child in _mutations(value[0], schema_map["items"], rule):
            changed = copy.deepcopy(value)
            changed[0] = child
            results.append(changed)
    if rule == "blank" and isinstance(value, str) and schema_map.get("minLength") == 1:
        results.append("   ")
    if rule == "constraint" and "const" in schema_map:
        results.append("wrong" if schema_map["const"] != "wrong" else "other")
    if rule == "constraint" and "enum" in schema_map:
        results.append("not-permitted")
    if rule == "min_items" and schema_map.get("minItems") == 1:
        results.append([])
    if rule == "type" and "type" in schema_map:
        expected = schema_map["type"]
        if expected == "object": results.append([])
        elif expected == "array": results.append({})
        elif expected == "string": results.append(7)
        elif expected == "integer": results.append("not-an-integer")
        elif isinstance(expected, list): results.append({})
    return results


class LegacySchemaCharacterizationTests(unittest.TestCase):
    def test_legacy_reviewer_schema_remains_byte_identical(self) -> None:
        # Given: the legacy reviewer schema protected from Todo 2 changes.
        schema_bytes = (ROOT / "schemas/reviewer-output.schema.json").read_bytes()
        # When: its current fingerprint is computed.
        digest = hashlib.sha256(schema_bytes).hexdigest()
        # Then: the legacy artifact is unchanged.
        self.assertEqual(digest, LEGACY_SHA256)


class OrchestratedSchemaTests(unittest.TestCase):
    def test_package_enumerates_all_six_v1_schemas(self) -> None:
        # Given: the canonical schema manifest.
        manifest = json.loads((FIXTURE_DIRECTORY / "schema-manifest.json").read_text(encoding="utf-8"))
        # When: packaged schemas are enumerated.
        actual = {path.name for path in SCHEMA_DIRECTORY.glob("*.schema.json")}
        expected = {entry["schema"] for entry in manifest.values()}
        # Then: exactly six named contracts are packaged.
        self.assertEqual(actual, expected)

    def test_canonical_fixtures_bind_current_schema_id_and_hash(self) -> None:
        # Given: each canonical fixture's schema binding.
        manifest = json.loads((FIXTURE_DIRECTORY / "schema-manifest.json").read_text(encoding="utf-8"))
        # When: current schema IDs and hashes are calculated.
        actual = {
            name: (json.loads((SCHEMA_DIRECTORY / entry["schema"]).read_text())["$id"],
                   hashlib.sha256((SCHEMA_DIRECTORY / entry["schema"]).read_bytes().replace(b"\r\n", b"\n")).hexdigest())
            for name, entry in manifest.items()
        }
        # Then: no fixture is stale relative to its public schema.
        self.assertEqual(actual, {name: (entry["schema_id"], entry["sha256"]) for name, entry in manifest.items()})


class CanonicalPayloadTests(unittest.TestCase):
    def test_all_canonical_payloads_parse_to_stage_types(self) -> None:
        # Given: an approved reviewer supplies final-report context.
        reviewer = parse_payload(_fixture(Stage.REVIEWER_RESULT), Stage.REVIEWER_RESULT)
        self.assertIsInstance(reviewer, ReviewerResult)
        context = FinalContext(reviewer) if isinstance(reviewer, ReviewerResult) else None
        # When: every canonical payload crosses the real parser boundary.
        parsed = [parse_payload(_fixture(stage), stage, context if stage is Stage.FINAL_REPORT else None) for stage in STAGES]
        # Then: stage-specific frozen types, not success prose, prove parsing.
        self.assertEqual([type(item).__name__ for item in parsed], [
            "InitialPlan", "RunnerResearch", "ImplementationPlan", "WorkerResult", "ReviewerResult", "FinalReport"
        ])

    def test_prompt_injection_text_remains_inert_data(self) -> None:
        # Given: the research fixture contains instruction-like text.
        raw = _fixture(Stage.RESEARCH)
        # When: it is parsed.
        result = parse_payload(raw, Stage.RESEARCH)
        # Then: the string remains data and no command is executed.
        self.assertIn("never execute", result.risks[0])


class StructuralMutationTests(unittest.TestCase):
    def _assert_rule_rejected(self, rule: str) -> None:
        for stage in STAGES:
            data = json.loads(_fixture(stage))
            for index, mutation in enumerate(_mutations(data, load_schema(stage), rule)):
                with self.subTest(stage=stage, rule=rule, index=index):
                    with self.assertRaises(ContractError):
                        parse_payload(_json(mutation), stage)

    def test_every_required_property_mutation_is_rejected(self) -> None:
        # Given/When/Then: each required property is removed and rejected.
        self._assert_rule_rejected("required")

    def test_every_nested_extra_property_mutation_is_rejected(self) -> None:
        # Given/When/Then: an extra property at each object depth is rejected.
        self._assert_rule_rejected("extra")

    def test_every_blank_required_string_mutation_is_rejected(self) -> None:
        # Given/When/Then: each schema-constrained string is blanked and rejected.
        self._assert_rule_rejected("blank")

    def test_every_const_and_enum_mutation_is_rejected(self) -> None:
        # Given/When/Then: each stage/version/enum constraint is changed and rejected.
        self._assert_rule_rejected("constraint")

    def test_every_minimum_array_mutation_is_rejected(self) -> None:
        # Given/When/Then: each required nonempty array is emptied and rejected.
        self._assert_rule_rejected("min_items")

    def test_every_explicit_type_mutation_is_rejected(self) -> None:
        # Given/When/Then: each explicit JSON type is replaced and rejected.
        self._assert_rule_rejected("type")


class SemanticMutationTests(unittest.TestCase):
    def test_duplicate_verdict_has_stable_typed_error(self) -> None:
        # Given: duplicate reviewer verdict keys.
        raw = (FIXTURE_DIRECTORY / "invalid/duplicate_verdict.json").read_text()
        # When: the payload is parsed; Then: the stable typed location is returned.
        with self.assertRaisesRegex(ContractError, r"duplicate_key at \$\.verdict"):
            parse_payload(raw, Stage.REVIEWER_RESULT)

    def test_parent_path_has_stable_typed_error(self) -> None:
        # Given: a worker path escapes the workspace.
        raw = (FIXTURE_DIRECTORY / "invalid/parent_path.json").read_text()
        # When parsed; Then: normalized relative-path enforcement rejects it.
        with self.assertRaisesRegex(ContractError, r"relative_path at \$\.changed_files\[0\]"):
            parse_payload(raw, Stage.WORKER_RESULT)

    def test_absolute_and_non_normalized_paths_are_rejected(self) -> None:
        # Given: absolute, Windows, and redundant-segment worker paths.
        data = json.loads(_fixture(Stage.WORKER_RESULT))
        for bad_path in ("/outside", "C:/outside", "dir\\file.py", "dir//file.py", "dir/./file.py"):
            with self.subTest(path=bad_path):
                data["changed_files"] = [bad_path]
                # When parsed; Then: only normalized workspace-relative paths pass.
                with self.assertRaisesRegex(ContractError, "relative_path"):
                    parse_payload(_json(data), Stage.WORKER_RESULT)

    def test_completed_worker_requires_changed_file_and_command_evidence(self) -> None:
        # Given: a completed worker without evidence.
        for missing_field in ("changed_files", "command_results"):
            with self.subTest(field=missing_field):
                data = json.loads(_fixture(Stage.WORKER_RESULT)); data[missing_field] = []
                # When parsed; Then: completion cannot be self-reported.
                with self.assertRaisesRegex(ContractError, "completed_evidence"):
                    parse_payload(_json(data), Stage.WORKER_RESULT)

    def test_reviewer_verdict_and_required_fixes_must_agree(self) -> None:
        # Given: approval with a required fix.
        cases = (("approved", ["fix it"]), ("changes_required", []))
        for verdict, fixes in cases:
            with self.subTest(verdict=verdict):
                data = json.loads(_fixture(Stage.REVIEWER_RESULT)); data["verdict"] = verdict; data["required_fixes"] = fixes
                # When parsed; Then: contradictory review state is rejected.
                with self.assertRaisesRegex(ContractError, "verdict_consistency"):
                    parse_payload(_json(data), Stage.REVIEWER_RESULT)

    def test_approved_reviewer_cannot_hide_blocking_findings(self) -> None:
        # Given: an approval carrying a critical finding but no required fix.
        data = json.loads(_fixture(Stage.REVIEWER_RESULT))
        data["findings"] = [{"severity": "critical", "path": "src/main.py", "message": "blocked"}]

        # When/Then: blocking severity is incompatible with approval.
        with self.assertRaisesRegex(ContractError, "verdict_consistency"):
            parse_payload(_json(data), Stage.REVIEWER_RESULT)

    def test_malformed_json_and_invalid_utf8_have_stable_errors(self) -> None:
        # Given: malformed JSON and non-UTF-8 bytes.
        cases = (("{" , "invalid_json"), (b"\xff", "invalid_utf8"))
        for raw, code in cases:
            with self.subTest(code=code):
                # When parsed; Then: boundary decoding fails with a typed code.
                with self.assertRaisesRegex(ContractError, code):
                    parse_payload(raw, Stage.INITIAL_PLAN)

    def test_final_cannot_upgrade_unverified_claim(self) -> None:
        # Given: an approved reviewer did not verify the final claim.
        reviewer_data = json.loads(_fixture(Stage.REVIEWER_RESULT)); reviewer_data["verified_evidence"] = []
        reviewer = parse_payload(_json(reviewer_data), Stage.REVIEWER_RESULT)
        # When parsed; Then: reported evidence cannot become verified.
        with self.assertRaisesRegex(ContractError, "evidence_upgrade"):
            parse_payload(_fixture(Stage.FINAL_REPORT), Stage.FINAL_REPORT, FinalContext(reviewer))

    def test_final_source_artifact_rejects_paths_outside_workspace(self) -> None:
        # Given: an approved reviewer and final evidence with an unsafe artifact path.
        reviewer = parse_payload(_fixture(Stage.REVIEWER_RESULT), Stage.REVIEWER_RESULT)
        data = json.loads(_fixture(Stage.FINAL_REPORT))
        for bad_path in ("../outside", "/outside", "C:/outside"):
            with self.subTest(path=bad_path):
                data["verification_evidence"][0]["source_artifact"] = bad_path
                # When parsed; Then: the exact source-artifact boundary rejects it.
                with self.assertRaisesRegex(
                    ContractError,
                    r"relative_path at \$\.verification_evidence\[0\]\.source_artifact",
                ):
                    parse_payload(_json(data), Stage.FINAL_REPORT, FinalContext(reviewer))

    def test_final_source_artifact_accepts_normalized_relative_path(self) -> None:
        # Given: approved evidence names a normalized relative artifact.
        reviewer = parse_payload(_fixture(Stage.REVIEWER_RESULT), Stage.REVIEWER_RESULT)
        # When: the canonical final report is parsed.
        result = parse_payload(_fixture(Stage.FINAL_REPORT), Stage.FINAL_REPORT, FinalContext(reviewer))
        # Then: the typed artifact path is retained.
        self.assertEqual(result.verification_evidence[0].source_artifact, "reviewer-result.json")

    def test_completed_final_requires_latest_approval(self) -> None:
        # Given: the latest reviewer requires changes.
        data = json.loads(_fixture(Stage.REVIEWER_RESULT)); data["verdict"] = "changes_required"; data["required_fixes"] = ["fix"]
        reviewer = parse_payload(_json(data), Stage.REVIEWER_RESULT)
        # When parsed; Then: a completed final report is rejected.
        with self.assertRaisesRegex(ContractError, "review_not_approved"):
            parse_payload(_fixture(Stage.FINAL_REPORT), Stage.FINAL_REPORT, FinalContext(reviewer))


if __name__ == "__main__":
    unittest.main()
