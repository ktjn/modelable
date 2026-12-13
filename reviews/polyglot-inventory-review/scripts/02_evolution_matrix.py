from __future__ import annotations

import dataclasses
import json
import shutil
import subprocess
from pathlib import Path

from modelable.compat.checker import (
    analyze_impact,
    check_api_version_compatibility,
    check_model_version_compatibility,
    check_projection_version_compatibility,
)
from modelable.compiler.workspace import load_workspace
from modelable.registry.resolver import find_dependents

BASE_DIR = Path(
    r"C:\Users\ktjn\.gemini\antigravity-cli\brain\9e944e3a-69a4-4d54-8dd2-a421e7290713\scratch\inventory-eval"
)
TMP_EVO = BASE_DIR / "tmp" / "evo"
RESULTS_PATH = BASE_DIR / "results" / "02_evolution_matrix.json"
MODELABLE_EXE = r"C:\git\modelable\cli\.venv\Scripts\modelable.exe"


def _to_dict(obj: object) -> object:
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return dataclasses.asdict(obj)
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    return str(obj)


def _cli(args: list[str]) -> dict[str, object]:
    proc = subprocess.run(
        [MODELABLE_EXE, *args],
        capture_output=True,
        text=True,
        timeout=60,
    )
    return {"rc": proc.returncode, "stdout": proc.stdout.strip(), "stderr": proc.stderr.strip()}


def _write_case(name: str, files: dict[str, str]) -> Path:
    d = TMP_EVO / name
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        p = d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content.strip() + "\n", encoding="utf-8")
    return d


def _run_model_pair(case_name: str, v1_body: str, v2_body: str, change_kind: str = "additive", extra_v2: str = "") -> dict[str, object]:
    mdl_text = f"""
domain inv {{
  owner: "inv-team"
  semantic Status @ 1 (additive): enum(open, closed)
  semantic Status @ 2 (additive): enum(open, closed, archived)
  semantic Code @ 1 (additive): string

  entity Target @ 1 (additive) {{
    @key id: uuid
    code: string
  }}
  entity Target @ 2 (breaking) {{
    @key id: uuid
    code: int
  }}

  entity Item @ 1 (additive) {{
{v1_body}
  }}

  entity Item @ 2 ({change_kind}) {{
{v2_body}
  }}
{extra_v2}
}}
"""
    ws_dir = _write_case(case_name, {"inv.mdl": mdl_text})
    ws = load_workspace(ws_dir)
    report = check_model_version_compatibility(ws.mdl, "inv", "Item", 1, 2)
    diff_cli = _cli(["diff", "inv.Item@1", "inv.Item@2", "--path", str(ws_dir)])
    validate_cli = _cli(["validate", str(ws_dir)])
    return {
        "case": case_name,
        "workspace_errors": [str(e) for e in ws.errors],
        "workspace_warnings": [str(w) for w in ws.warnings],
        "compat_status": report.status,
        "changes": [_to_dict(c) for c in report.changes],
        "validate_rc": validate_cli["rc"],
        "diff_cli": diff_cli,
    }


def _run_v1_v2_dirs(case_name: str, v1_mdl: str, v2_mdl: str, targets: list[str], policy_yaml: str | None = None) -> dict[str, object]:
    d1 = _write_case(f"{case_name}_v1", {"inv.mdl": v1_mdl})
    d2 = _write_case(f"{case_name}_v2", {"inv.mdl": v2_mdl})
    extra: list[str] = []
    if policy_yaml is not None:
        pol = d2 / "policy.yaml"
        pol.write_text(policy_yaml.strip() + "\n", encoding="utf-8")
        extra = ["--policy", str(pol)]
    target_results: dict[str, object] = {}
    for tgt in targets:
        target_results[tgt] = _cli(["validate-compat", "--from", str(d1), "--to", str(d2), "--target", tgt, "--format", "json", *extra])
    return {"case": case_name, "targets": target_results}


def main() -> None:
    if TMP_EVO.exists():
        shutil.rmtree(TMP_EVO)
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    results: dict[str, object] = {}

    # 1. Add optional, add required no default, add required WITH default
    results["1a_add_optional"] = _run_model_pair(
        "1a_add_optional",
        "    @key id: uuid\n    qty: decimal(10, 2)",
        "    @key id: uuid\n    qty: decimal(10, 2)\n    note?: string",
        "additive",
    )
    results["1b_add_required_no_default"] = _run_model_pair(
        "1b_add_required_no_default",
        "    @key id: uuid\n    qty: decimal(10, 2)",
        "    @key id: uuid\n    qty: decimal(10, 2)\n    note: string",
        "breaking",
    )
    results["1c_add_required_with_default"] = _run_model_pair(
        "1c_add_required_with_default",
        "    @key id: uuid\n    qty: decimal(10, 2)",
        '    @key id: uuid\n    qty: decimal(10, 2)\n    note: string = "none"',
        "additive",
    )

    # 2. Remove field (with & without protobuf reservation)
    results["2_remove_field_proto"] = _run_v1_v2_dirs(
        "2_remove_field_proto",
        'domain inv {\n  owner: "t"\n  entity Item @ 1 (additive) {\n    @key id: uuid\n    a: string\n    b: string\n  }\n}',
        'domain inv {\n  owner: "t"\n  entity Item @ 1 (additive) {\n    @key id: uuid\n    a: string\n    b: string\n  }\n  entity Item @ 2 (breaking) {\n    @key id: uuid\n    a: string\n    reserved protobuf {\n      numbers: [3]\n      names: ["b"]\n    }\n  }\n}',
        ["protobuf", "json-schema", "avro"],
    )

    # 3. Rename field (evolves vs deprecated replacedBy vs unannotated)
    d3 = _write_case(
        "3_rename_evolves",
        {
            "inv.mdl": """
domain inv {
  owner: "t"
  entity Item @ 1 (additive) {
    @key id: uuid
    oldName: string
  }
  entity Item @ 2 (breaking) evolves @ 1 {
    rename oldName -> newName
  }
}
"""
        },
    )
    ws3 = load_workspace(d3)
    rep3 = check_model_version_compatibility(ws3.mdl, "inv", "Item", 1, 2)
    results["3a_rename_evolves"] = {"status": rep3.status, "changes": [_to_dict(c) for c in rep3.changes]}
    results["3b_rename_unannotated"] = _run_model_pair(
        "3b_rename_unannotated",
        "    @key id: uuid\n    oldName: string",
        "    @key id: uuid\n    newName: string",
        "breaking",
    )

    # 4. Move entity between domains + 11. Split/Merge via modelable.migration.json
    d4 = _write_case(
        "4_move_split_merge",
        {
            "a.mdl": 'domain legacy {\n  owner: "t"\n  entity Stock @ 1 (additive) {\n    @key id: uuid\n    qty: int\n  }\n}',
            "b.mdl": 'domain inventory {\n  owner: "t"\n  entity StockBalance @ 1 (additive) {\n    @key id: uuid\n    qty: int\n  }\n}',
            "modelable.migration.json": json.dumps(
                {
                    "$schema": "modelable.migration/v1",
                    "mappings": [
                        {"kind": "move", "sources": ["legacy.Stock@1"], "targets": ["inventory.StockBalance@1"]},
                    ],
                }
            ),
        },
    )
    results["4_move_entity_migration"] = _cli(["migration", "plan", "--from", "legacy.Stock@1", "--to", "inventory.StockBalance@1", "--path", str(d4), "--format", "json"])

    # 5. Type widening (i32 -> i64, binary(16) -> binary)
    results["5a_type_widen_i32_i64"] = _run_model_pair(
        "5a_type_widen",
        "    @key id: uuid\n    cnt: i32",
        "    @key id: uuid\n    cnt: i64",
        "additive",
    )
    results["5b_binary_fixed_to_var"] = _run_model_pair(
        "5b_binary_fixed_to_var",
        "    @key id: uuid\n    digest: binary(16)",
        "    @key id: uuid\n    digest: binary",
        "additive",
    )

    # 6. Decimal precision & scale widening vs narrowing
    results["6a_decimal_widen"] = _run_model_pair(
        "6a_decimal_widen",
        "    @key id: uuid\n    qty: decimal(10, 2)",
        "    @key id: uuid\n    qty: decimal(12, 2)",
        "additive",
    )
    results["6b_decimal_narrow"] = _run_model_pair(
        "6b_decimal_narrow",
        "    @key id: uuid\n    qty: decimal(12, 2)",
        "    @key id: uuid\n    qty: decimal(8, 2)",
        "breaking",
    )

    # 7. Nullability & Optionality
    results["7a_nonnull_to_nullable"] = _run_model_pair(
        "7a_nonnull_to_nullable",
        "    @key id: uuid\n    note: string",
        "    @key id: uuid\n    note: string?",
        "additive",
    )
    results["7b_nullable_to_nonnull"] = _run_model_pair(
        "7b_nullable_to_nonnull",
        "    @key id: uuid\n    note: string?",
        "    @key id: uuid\n    note: string",
        "breaking",
    )

    # 8. Default value changed
    results["8_default_changed"] = _run_model_pair(
        "8_default_changed",
        "    @key id: uuid\n    retryCount: int = 0",
        "    @key id: uuid\n    retryCount: int = 5",
        "additive",
    )

    # 9. Enum evolution (inline, semantic, enum projection, nested array<Status@v>)
    results["9a_inline_enum_add"] = _run_model_pair(
        "9a_inline_enum_add",
        "    @key id: uuid\n    kind: enum(a, b)",
        "    @key id: uuid\n    kind: enum(a, b, c)",
        "additive",
    )
    results["9b_semantic_enum_add"] = _run_model_pair(
        "9b_semantic_enum_add",
        "    @key id: uuid\n    st: Status @ 1",
        "    @key id: uuid\n    st: Status @ 2",
        "additive",
    )
    results["9c_nested_array_semantic_enum_add"] = _run_model_pair(
        "9c_nested_array_semantic_enum_add",
        "    @key id: uuid\n    statuses: array<Status @ 1>",
        "    @key id: uuid\n    statuses: array<Status @ 2>",
        "additive",
    )

    # 10. Identifier changes (@key reordered, @key changed)
    results["10_key_reordered"] = _run_model_pair(
        "10_key_reordered",
        "    @key a: uuid\n    @key b: string",
        "    @key b: string\n    @key a: uuid",
        "breaking",
    )

    # 12. Relationship version bump to breaking target
    results["12_ref_to_breaking_target"] = _run_model_pair(
        "12_ref_to_breaking_target",
        "    @key id: uuid\n    targetId: ref<inv.Target @ 1>",
        "    @key id: uuid\n    targetId: ref<inv.Target @ 2>",
        "additive",
    )

    # 13. Cardinality change
    results["13_cardinality_scalar_to_array"] = _run_model_pair(
        "13_cardinality_scalar_to_array",
        "    @key id: uuid\n    tag: string",
        "    @key id: uuid\n    tag: array<string>",
        "breaking",
    )

    # 14. Structurally compatible but semantically breaking changes!
    results["14a_constraint_tightened"] = _run_model_pair(
        "14a_constraint_tightened",
        '    @key id: uuid\n    qty: int constraint { min: 0 }\n    sku: string constraint { max_length: 100 }',
        '    @key id: uuid\n    qty: int constraint { min: 10 }\n    sku: string constraint { max_length: 10, pattern: "^[A-Z]+$" }',
        "additive",
    )
    results["14b_protobuf_field_reorder"] = _run_model_pair(
        "14b_protobuf_field_reorder",
        "    @key id: uuid\n    warehouseCode: string\n    skuCode: string",
        "    @key id: uuid\n    skuCode: string\n    warehouseCode: string",
        "additive",
    )
    # Also test validate-compat protobuf on field reorder
    results["14b_protobuf_field_reorder_target"] = _run_v1_v2_dirs(
        "14b_proto_reorder_dirs",
        'domain inv {\n  owner: "t"\n  entity Item @ 1 (additive) {\n    @key id: uuid\n    warehouseCode: string\n    skuCode: string\n  }\n}',
        'domain inv {\n  owner: "t"\n  entity Item @ 1 (additive) {\n    @key id: uuid\n    skuCode: string\n    warehouseCode: string\n  }\n}',
        ["protobuf"],
    )

    # 14c. Projection semantic remap, computed type change, API request contravariance
    d14c = _write_case(
        "14c_projection_and_api",
        {
            "inv.mdl": """
domain inv {
  owner: "t"
  entity Order @ 1 (additive) {
    @key id: uuid
    grossTotal: decimal(12, 2)
    netTotal: decimal(12, 2)
    countInt: int
    labelStr: string
    nullableField: string?
  }
  projection OrderView @ 1 from inv.Order @ 1 as o {
    id <- o.id
    amount <- o.grossTotal
    metric = o.countInt + 1
    optNote <- o.nullableField
  }
  projection OrderView @ 2 from inv.Order @ 1 as o {
    id <- o.id
    amount <- o.netTotal
    metric = o.labelStr
    optNote <- o.nullableField
  }
  projection CreateReq @ 1 from inv.Order @ 1 as o {
    grossTotal <- o.grossTotal
  }
  projection CreateReq @ 2 from inv.Order @ 1 as o {
    grossTotal <- o.grossTotal
    netTotal <- o.netTotal
  }
  api Order @ 1 {
    operation "createOrder" {
      method: POST
      path: "/orders"
      request: CreateReq @ 1
      responses { 200: OrderView @ 1 }
    }
  }
  api Order @ 2 {
    operation "createOrder" {
      method: POST
      path: "/orders"
      request: CreateReq @ 2
      responses { 200: OrderView @ 2 }
    }
  }
}
"""
        },
    )
    ws14c = load_workspace(d14c)
    proj_rep = check_projection_version_compatibility(ws14c.mdl, "inv", "OrderView", 1, 2)
    req_rep = check_projection_version_compatibility(ws14c.mdl, "inv", "CreateReq", 1, 2)
    api_rep = check_api_version_compatibility(ws14c.mdl, "inv", "Order", 1, 2)
    results["14c_projection_semantic_and_api_request"] = {
        "order_view_compat": {"status": proj_rep.status, "changes": [_to_dict(c) for c in proj_rep.changes]},
        "create_req_compat": {"status": req_rep.status, "changes": [_to_dict(c) for c in req_rep.changes]},
        "api_compat": {"status": api_rep.status, "changes": [_to_dict(c) for c in api_rep.changes]},
    }

    # 15. Forward / Full profile false-positive check on pure additive optional field
    results["15_profiles_additive_optional"] = _run_v1_v2_dirs(
        "15_profiles_additive_optional",
        'domain inv {\n  owner: "t"\n  entity Item @ 1 (additive) {\n    @key id: uuid\n    sku: string\n  }\n  auto projections Item @ 1 { request reply event }\n}',
        'domain inv {\n  owner: "t"\n  entity Item @ 1 (additive) {\n    @key id: uuid\n    sku: string\n    note?: string\n  }\n  auto projections Item @ 1 { request reply event }\n}',
        ["json-schema", "protobuf", "avro", "openapi"],
    )
    # Run explicit forward & full profile check
    d15_v1 = TMP_EVO / "15_profiles_additive_optional_v1"
    d15_v2 = TMP_EVO / "15_profiles_additive_optional_v2"
    pol_path = d15_v2 / "profiles.yaml"
    pol_path.write_text(
        """
profiles:
  fwd_check:
    targets: [json-schema, protobuf, avro]
    requirement: forward
  full_check:
    targets: [json-schema, protobuf, avro]
    requirement: full
""".strip()
        + "\n",
        encoding="utf-8",
    )
    results["15_profile_forward"] = _cli(["validate-compat", "--from", str(d15_v1), "--to", str(d15_v2), "--profile", "fwd_check", "--policy", str(pol_path), "--format", "json"])
    results["15_profile_full"] = _cli(["validate-compat", "--from", str(d15_v1), "--to", str(d15_v2), "--profile", "full_check", "--policy", str(pol_path), "--format", "json"])

    # 16. Governance change on model vs projection
    results["16a_model_pii_removed"] = _run_model_pair(
        "16a_model_pii_removed",
        "    @key id: uuid\n    @pii contact: string",
        "    @key id: uuid\n    contact: string",
        "additive",
    )

    # 17. Impact analysis coverage gap (transitive projection + pii_changed)
    d17 = _write_case(
        "17_impact_transitive",
        {
            "inv.mdl": """
domain inv {
  owner: "t"
  entity Item @ 1 (additive) {
    @key id: uuid
    @pii email: string
    title: string
  }
  entity Item @ 2 (breaking) {
    @key id: uuid
    email: string
    title?: string
  }
  projection Hop1 @ 1 from inv.Item @ 1 as i {
    id <- i.id
    @pii email <- i.email
    title <- i.title
  }
  projection Hop2 @ 1 from inv.Hop1 @ 1 as h {
    id <- h.id
    email <- h.email
    title <- h.title
  }
}
"""
        },
    )
    ws17 = load_workspace(d17)
    rep17 = check_model_version_compatibility(ws17.mdl, "inv", "Item", 1, 2)
    dependents17 = find_dependents(ws17.mdl, "inv", "Item", 1)
    imp_hop1 = analyze_impact(ws17.mdl, rep17, ("inv", "Hop1", 1))
    imp_hop2 = analyze_impact(ws17.mdl, rep17, ("inv", "Hop2", 1))
    results["17_impact_transitive"] = {
        "model_compat": {"status": rep17.status, "changes": [_to_dict(c) for c in rep17.changes]},
        "find_dependents": dependents17,
        "impact_hop1": _to_dict(imp_hop1),
        "impact_hop2": _to_dict(imp_hop2),
    }

    RESULTS_PATH.write_text(json.dumps(results, indent=2, default=str), encoding="utf-8")
    print("Wrote", RESULTS_PATH)
    for k, v in results.items():
        if isinstance(v, dict) and "compat_status" in v:
            print(f"  {k:34s} status={v['compat_status']} validate_rc={v['validate_rc']} changes={[c['kind'] for c in v['changes']]}")


if __name__ == "__main__":
    main()
