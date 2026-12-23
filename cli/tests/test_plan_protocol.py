import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from modelable.planner.protocol import (
    PLAN_SCHEMA,
    PLAN_V1_SCHEMA,
    PlanProtocolError,
    load_plan,
    migrate_plan,
    serialize_plan,
    validate_plan,
)

FIXTURE = Path(__file__).parent / "fixtures" / "plan_v0" / "billing.BillingCustomer.v1.plan.json"
V1_SCHEMA = Path(__file__).parents[1] / "src" / "modelable" / "schemas" / "plan-v1.schema.json"
SOURCE_ROOT = Path(__file__).parents[1] / "src" / "modelable"


def test_migrate_v0_plan_to_v1_records_source_schema() -> None:
    v0 = load_plan(FIXTURE)

    v1 = migrate_plan(v0, PLAN_V1_SCHEMA)

    assert v1["$schema"] == PLAN_V1_SCHEMA
    assert v1["planner_metadata"] == {
        "modelable_schema": "1.0",
        "migrated_from": "modelable.plan/v0",
    }
    assert all("#" in ref for field in v1["fields"] for ref in field["lineage"])
    assert validate_plan(v1) == v1
    assert serialize_plan(v1) == serialize_plan(migrate_plan(v0, PLAN_V1_SCHEMA))


def test_validate_plan_dispatches_v1_and_rejects_unknown_schema() -> None:
    v1 = migrate_plan(load_plan(FIXTURE), PLAN_V1_SCHEMA)

    assert validate_plan(v1)["$schema"] == PLAN_V1_SCHEMA

    unknown = dict(v1)
    unknown["$schema"] = "modelable.plan/v2"
    with pytest.raises(PlanProtocolError, match="unsupported plan schema"):
        validate_plan(unknown)


def test_validate_v1_rejects_legacy_dotted_lineage() -> None:
    v1 = migrate_plan(load_plan(FIXTURE), PLAN_V1_SCHEMA)
    v1["fields"][0]["lineage"] = ["customer.Customer@1.customerId"]

    with pytest.raises(PlanProtocolError, match="canonical semantic path"):
        validate_plan(v1)


def test_migrate_v0_accepts_already_canonical_lineage() -> None:
    v0 = load_plan(FIXTURE)
    v0["fields"][0]["lineage"] = ["customer.Customer@1#customerId"]

    v1 = migrate_plan(v0, PLAN_V1_SCHEMA)

    assert v1["fields"][0]["lineage"] == ["customer.Customer@1#customerId"]


def test_migrate_plan_rejects_unsupported_direction() -> None:
    with pytest.raises(PlanProtocolError, match="unsupported plan migration"):
        migrate_plan(load_plan(FIXTURE), "modelable.plan/v2")

    v1 = migrate_plan(load_plan(FIXTURE), PLAN_V1_SCHEMA)
    with pytest.raises(PlanProtocolError, match="unsupported plan migration"):
        migrate_plan(v1, PLAN_SCHEMA)


def test_target_representations_round_trips_through_validate_and_serialize() -> None:
    """A plan carrying C07/C13 target representations must not be silently dropped (C14, D8)."""
    v1 = migrate_plan(load_plan(FIXTURE), PLAN_V1_SCHEMA)
    v1["target_representations"] = [
        {"target": "json", "mapping_selection": "Legacy", "fingerprint": "a" * 64},
        {"target": "protobuf", "mapping_selection": None, "fingerprint": "b" * 64},
    ]

    validated = validate_plan(v1)

    assert validated["target_representations"] == v1["target_representations"]
    assert json.loads(serialize_plan(v1))["target_representations"] == v1["target_representations"]


def test_target_representations_rejects_duplicate_targets() -> None:
    v1 = migrate_plan(load_plan(FIXTURE), PLAN_V1_SCHEMA)
    v1["target_representations"] = [
        {"target": "json", "mapping_selection": None, "fingerprint": "a" * 64},
        {"target": "json", "mapping_selection": "Legacy", "fingerprint": "b" * 64},
    ]

    with pytest.raises(PlanProtocolError, match="duplicate target"):
        validate_plan(v1)


def test_target_representations_rejects_a_malformed_entry() -> None:
    v1 = migrate_plan(load_plan(FIXTURE), PLAN_V1_SCHEMA)
    v1["target_representations"] = [{"target": "json", "mapping_selection": None}]

    with pytest.raises(PlanProtocolError, match="fingerprint"):
        validate_plan(v1)


def test_existing_v1_fixture_without_target_representations_still_validates() -> None:
    """Adding the optional field must never make an existing v1 fixture invalid (C14, D8)."""
    v1 = migrate_plan(load_plan(FIXTURE), PLAN_V1_SCHEMA)

    assert "target_representations" not in v1
    assert validate_plan(v1) == v1


def test_checked_in_v1_schema_accepts_a_plan_with_target_representations() -> None:
    schema = json.loads(V1_SCHEMA.read_text(encoding="utf-8"))
    plan = migrate_plan(load_plan(FIXTURE), PLAN_V1_SCHEMA)
    plan["target_representations"] = [{"target": "json", "mapping_selection": "Legacy", "fingerprint": "a" * 64}]

    errors = list(Draft202012Validator(schema).iter_errors(plan))

    assert errors == []


def test_checked_in_v1_schema_accepts_migrated_plan() -> None:
    schema = json.loads(V1_SCHEMA.read_text(encoding="utf-8"))
    plan = migrate_plan(load_plan(FIXTURE), PLAN_V1_SCHEMA)

    errors = list(Draft202012Validator(schema).iter_errors(plan))

    assert errors == []
    assert schema["$id"] == PLAN_V1_SCHEMA


def test_plan_protocol_loads_without_parser_or_validation_imports() -> None:
    script = """
import importlib.abc
import sys


class ForbiddenImport(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "modelable.parser" or fullname.startswith("modelable.parser."):
            raise AssertionError(f"parser import: {fullname}")
        if fullname == "modelable.validation" or fullname.startswith("modelable.validation."):
            raise AssertionError(f"validation import: {fullname}")
        return None


sys.meta_path.insert(0, ForbiddenImport())
from modelable.planner.protocol import load_plan

load_plan(__import__("pathlib").Path(sys.argv[1]))
"""

    result = subprocess.run(
        [sys.executable, "-c", script, str(FIXTURE)],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr


def test_plan_consumers_do_not_import_parser_or_validation_modules() -> None:
    consumers = [*sorted(SOURCE_ROOT.glob("emitters/*_plan.py")), SOURCE_ROOT / "conversion_plan.py"]
    forbidden_import = re.compile(r"^(?:from|import) modelable\\.(?:parser|validation)(?:\\.|\\s|$)")

    offenders = {
        str(path.relative_to(SOURCE_ROOT)): [
            line for line in path.read_text(encoding="utf-8").splitlines() if forbidden_import.match(line)
        ]
        for path in consumers
    }

    assert all(not lines for lines in offenders.values()), offenders
