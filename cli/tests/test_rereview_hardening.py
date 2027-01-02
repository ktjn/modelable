from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from modelable.compiler.workspace import discover_mdl_files, load_workspace, load_workspace_from_sources
from modelable.emitters.rust import emit_rust
from modelable.emitters.sql_plan import emit_sql_projection_plan
from modelable.emitters.targets import emit_plan_target, emit_target
from modelable.emitters.typescript import emit_typescript
from modelable.operations.file_transaction import FileTransaction, FileTransactionError
from modelable.planner.plans import build_plan_documents
from modelable.planner.protocol import PLAN_V1_SCHEMA, validate_plan
from modelable.registry.sources import LocalSourceAdapter


def test_f001_local_source_adapter_rejects_dot_mirror_and_discover_blocks_symlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside = tmp_path / "outside.mdl"
    outside.write_text('domain leaked { owner: "sec" entity S @ 1 (additive) { @key id: uuid } }\n', encoding="utf-8")

    ws = tmp_path / "ws"
    (ws / "mirror").mkdir(parents=True)
    (ws / "app.mdl").write_text(
        'import domain leaked from registry "."\ndomain app { owner: "sec" entity A @ 1 (additive) { @key id: uuid } }\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="mirror"):
        LocalSourceAdapter().load(ws)

    sym_dir = tmp_path / "sym_ws"
    sym_dir.mkdir()
    ok_file = sym_dir / "ok.mdl"
    ok_file.write_text('domain ok { owner: "sec" entity O @ 1 (additive) { @key id: uuid } }\n', encoding="utf-8")
    link = sym_dir / "escaped.mdl"
    try:
        link.symlink_to(outside)
    except OSError:
        orig_resolve = Path.resolve

        def fake_resolve(self: Path, strict: bool = False) -> Path:
            if self == ok_file:
                return outside
            return orig_resolve(self, strict=strict)

        monkeypatch.setattr(Path, "resolve", fake_resolve)
    with pytest.raises(ValueError, match=r"escapes|outside|symlink"):
        discover_mdl_files(sym_dir)


def test_f001_plan_and_output_confinement_rejects_traversal(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "ok.mdl").write_text(
        'domain app { owner: "sec" entity A @ 1 (additive) { @key id: uuid }\n'
        "projection P @ 1 from app.A @ 1 as a { id <- a.id } }\n",
        encoding="utf-8",
    )
    loaded = load_workspace(ws)
    plan = build_plan_documents(loaded, schema=PLAN_V1_SCHEMA)[0]
    bad_plan = dict(plan)
    bad_plan["domain"] = "../escaped_dom"
    with pytest.raises(Exception, match=r"domain|identifier|invalid"):
        validate_plan(bad_plan)

    evil_ws = tmp_path / "evil"
    evil_ws.mkdir()
    (evil_ws / "evil.mdl").write_text(
        'domain "../escaped_dom" { owner: "atk" entity Bad @ 1 (additive) { @key id: uuid } }\n',
        encoding="utf-8",
    )
    evil_loaded = load_workspace(evil_ws)
    out_sub = tmp_path / "out_parent" / "sub"
    out_sub.mkdir(parents=True)
    with pytest.raises(ValueError, match=r"escapes|outside|output"):
        emit_target("typescript", evil_loaded, out_sub)


def test_f002_journal_recovery_rejects_cwd_plans_and_arbitrary_in_workspace_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cwd_dir = tmp_path / "caller_cwd"
    cwd_plans = cwd_dir / ".modelable" / "plans"
    cwd_plans.mkdir(parents=True)
    victim_cwd = cwd_plans / "precious.json"
    victim_cwd.write_text("do-not-delete", encoding="utf-8")

    ws = tmp_path / "untrusted_ws"
    (ws / ".modelable" / "locks").mkdir(parents=True)
    (ws / ".modelable" / "locks" / "compilation.journal").write_text(
        json.dumps(
            {
                "version": 1,
                "entries": [
                    {
                        "destination": str(ws / "out.txt"),
                        "temporary": str(victim_cwd),
                        "backup": None,
                        "hash": "0" * 64,
                    }
                ],
                "created_directories": [],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.chdir(cwd_dir)
    with pytest.raises(FileTransactionError, match="outside workspace root"):
        FileTransaction(workspace_root=ws).recover()
    assert victim_cwd.exists()

    in_ws_secret = ws / "workspace.mdl"
    in_ws_secret.write_text("domain keep {}", encoding="utf-8")
    (ws / ".modelable" / "locks" / "compilation.journal").write_text(
        json.dumps(
            {
                "version": 1,
                "entries": [
                    {
                        "destination": str(ws / "out.txt"),
                        "temporary": str(in_ws_secret),
                        "backup": None,
                        "hash": "0" * 64,
                    }
                ],
                "created_directories": [],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(FileTransactionError, match=r"temporary|backup|journal"):
        FileTransaction(workspace_root=ws).recover()
    assert in_ws_secret.exists()


def test_f003_blocks_ts_jsdoc_breakout_rust_regex_bypass_and_sql_wire_injection(tmp_path: Path) -> None:
    ws_ts = tmp_path / "ws_ts"
    ws_ts.mkdir()
    (ws_ts / "a.mdl").write_text(
        "domain app {\n"
        '  owner: "team */ export const INJECTED_OWNER = 1; /*"\n'
        '  description: "ok */ export const INJECTED_DESC = 1; /*"\n'
        "  entity Item @ 1 (additive) { @key id: uuid  name: string }\n"
        "  projection View @ 1\n"
        "    from app.Item @ 1 as i\n"
        '    where i.name == "x */ export const INJECTED_WHERE = 1; /*"\n'
        "  { id <- i.id }\n"
        "}\n",
        encoding="utf-8",
    )
    loaded_ts = load_workspace(ws_ts)
    ts_arts = emit_typescript(loaded_ts, ws_ts / "out")
    joined_ts = "\n".join(str(a.content) for a in ts_arts)
    assert "export const INJECTED_" not in joined_ts or "*\\/" in joined_ts
    for marker in ("INJECTED_OWNER", "INJECTED_DESC", "INJECTED_WHERE"):
        # Verify none appear outside a valid block comment: replacing /* ... */ leaves none
        stripped = joined_ts
        while "/*" in stripped:
            start = stripped.index("/*")
            end = stripped.index("*/", start + 2)
            stripped = stripped[:start] + stripped[end + 2 :]
        assert marker not in stripped

    ws_rust = tmp_path / "ws_rust"
    ws_rust.mkdir()
    (ws_rust / "a.mdl").write_text(
        "domain app {\n"
        "  entity P @ 1 (additive) {\n"
        "    @key id: uuid\n"
        "    payload: timestamp\n"
        "  }\n"
        "  mapping Native for P @ 1 {\n"
        "    rust {\n"
        '      payload type "Option<u8> #[allow(unused)] <u8>"\n'
        "    }\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    loaded_rust = load_workspace(ws_rust)
    assert any("unsafe native type" in e.message for e in loaded_rust.errors)
    with pytest.raises(ValueError, match=r"unsafe|rust\.type"):
        emit_rust(loaded_rust, ws_rust / "out")

    ws_sql = tmp_path / "ws_sql"
    ws_sql.mkdir()
    (ws_sql / "a.mdl").write_text(
        "domain app {\n"
        "  entity Order @ 1 (additive) { @key id: uuid }\n"
        "  projection OrderDb @ 1 from app.Order @ 1 as o { @key id <- o.id }\n"
        "}\n",
        encoding="utf-8",
    )
    loaded_sql = load_workspace(ws_sql)
    plan = build_plan_documents(loaded_sql, schema=PLAN_V1_SCHEMA)[0]
    with pytest.raises(ValueError, match="unsafe SQL"):
        emit_sql_projection_plan(
            plan,
            ws_sql / "out",
            "postgres",
            wire_by_field={"id": {"postgres": {"type": "UUID; DROP TABLE users; --"}}},
        )
    with pytest.raises(ValueError, match="unsafe SQL"):
        emit_sql_projection_plan(
            plan,
            ws_sql / "out",
            "postgres",
            column_names={"id": "id TEXT); DROP TABLE users; --"},
        )


def test_f005_governance_closes_self_redact_join_groupby_nested_object_schema_and_por(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = """
domain src {
  owner: "core"
  entity User @ 1 (additive) {
    @key id: uuid
    @pii
    @classification("secret")
    ssn: string
    profile: object {
      @pii
      @classification("secret")
      nestedSsn: string
    }
  }
  auto projections User @ 1 { db reply event }
}
domain pub {
  owner: "api"
  projection SelfRedactWhere @ 1
    from src.User @ 1 as u
    where u.ssn == "000"
  {
    access {
      entity pub [read, project, redact]
    }
    id <- u.id
  }
  projection JoinLeak @ 1
    from src.User @ 1 as u
    join src.User @ 1 as u2 on u.ssn == u2.ssn
  {
    id <- u.id
  }
  projection GroupLeak @ 1
    from src.User @ 1 as u
    group by u.ssn
  {
    id <- u.id
  }
  projection NestedLeak @ 1
    from src.User @ 1 as u
  {
    id <- u.id
    profile <- u.profile
  }
}
"""
    (tmp_path / "gov.mdl").write_text(src, encoding="utf-8")
    ws = load_workspace(tmp_path)
    msgs = [e.message for e in ws.errors]

    # Auto projections must exclude nested object PII/secret from reply & event
    src_dom = next(d for d in ws.mdl.domains if d.name == "src")
    assert {f.name for f in src_dom.projections["UserReply"][0].fields} == {"id"}
    assert {f.name for f in src_dom.projections["UserEvent"][0].fields} == {"id"}

    # All four bypasses must produce blocking GOV errors
    assert any("SelfRedactWhere" in m and "where" in m for m in msgs), msgs
    assert any("JoinLeak" in m and "join" in m.lower() for m in msgs), msgs
    assert any("GroupLeak" in m and "group" in m.lower() for m in msgs), msgs
    assert any("NestedLeak" in m and ("@pii" in m or "classification" in m) for m in msgs), msgs

    # Plan PII/classification must propagate to json-schema and openapi emitters
    hop_ws = tmp_path / "hop"
    hop_ws.mkdir()
    (hop_ws / "h.mdl").write_text(
        """
domain d {
  owner: "t"
  entity S @ 1 (additive) {
    @key id: uuid
    @pii
    @classification("secret")
    ssn: string
  }
  projection V @ 1 from d.S @ 1 as s {
    id <- s.id
    @classification("open")
    masked = s.ssn
  }
}
""",
        encoding="utf-8",
    )
    loaded_hop = load_workspace(hop_ws)
    plan = build_plan_documents(loaded_hop, schema=PLAN_V1_SCHEMA)[0]
    js_art = emit_plan_target("json-schema", plan, hop_ws / "js")
    assert isinstance(js_art.content, dict)
    masked_prop = js_art.content["properties"]["masked"]
    assert masked_prop["x-modelable-field"].get("pii") is True
    assert masked_prop["x-modelable-classification"] == "secret"

    oa_art = emit_plan_target("openapi", plan, hop_ws / "oa")
    assert isinstance(oa_art.content, dict)
    assert oa_art.content["properties"]["masked"]["x-modelable-classification"] == "secret"

    # Signing PoR via env key uses sign_por_record -> verified=True + signature
    monkeypatch.setenv("MODELABLE_POR_SIGNING_KEY", "unit-test-por-key")
    js_signed = emit_plan_target("json-schema", plan, hop_ws / "js_signed")
    assert isinstance(js_signed.content, dict)
    por = js_signed.content["x-modelable-por"]
    assert por["verified"] is True
    assert isinstance(por.get("signature"), str) and len(por["signature"]) == 64


def test_f007_json_schema_optional_projection_fields_and_projection_ref_defs(tmp_path: Path) -> None:
    from jsonschema import Draft202012Validator

    src = """
domain catalog {
  owner: "cat"
  entity Sku @ 1 (additive) {
    @key skuId: uuid
    title: string
    note?: string
  }
  auto projections Sku @ 1 { reply }
}
domain inv {
  owner: "inv"
  entity Movement @ 1 (additive) {
    @key movementId: uuid
    skuId: ref<catalog.SkuReply @ 1>
  }
  projection MovementView @ 1 from inv.Movement @ 1 as m {
    id <- m.movementId
    skuId <- m.skuId
    optionalNote <- null
  }
}
"""
    (tmp_path / "m.mdl").write_text(src.replace("optionalNote <- null", "skuRef <- m.skuId"), encoding="utf-8")
    # Also test optional projection field via omit/explicit optional source field
    (tmp_path / "m.mdl").write_text(
        """
domain catalog {
  owner: "cat"
  entity Sku @ 1 (additive) {
    @key skuId: uuid
    title: string
    note?: string
  }
  auto projections Sku @ 1 { reply }
}
domain inv {
  owner: "inv"
  entity Movement @ 1 (additive) {
    @key movementId: uuid
    skuId: ref<catalog.SkuReply @ 1>
    memo?: string
  }
  projection MovementView @ 1 from inv.Movement @ 1 as m {
    id <- m.movementId
    skuId <- m.skuId
    memo <- m.memo
  }
}
""",
        encoding="utf-8",
    )
    ws = load_workspace(tmp_path)
    assert ws.errors == []

    # 1. Model ref<catalog.SkuReply @ 1> must resolve cleanly in Draft202012Validator (no PointerToNowhere)
    js_arts = emit_target("json-schema", ws, tmp_path / "js")
    mv_schema = next(a.content for a in js_arts if a.artifact_id == "inv.Movement.v1")
    assert isinstance(mv_schema, dict)
    validator = Draft202012Validator(mv_schema)
    errs = list(
        validator.iter_errors(
            {
                "movementId": "01936a4a-0000-7000-8000-000000000001",
                "skuId": {
                    "skuId": "01936a4a-0000-7000-8000-000000000002",
                    "title": "Widget",
                },
            }
        )
    )
    assert errs == []

    # 2. json_schema_plan must NOT mark optional projection field `memo` as required
    view_schema = next(a.content for a in js_arts if a.artifact_id == "inv.MovementView.v1")
    assert isinstance(view_schema, dict)
    assert "memo" not in view_schema.get("required", [])


def test_f009_sql_plan_preserves_required_nullable_columns(tmp_path: Path) -> None:
    (tmp_path / "m.mdl").write_text(
        """
domain d {
  owner: "t"
  entity E @ 1 (additive) {
    @key id: uuid
    note: string?
  }
  projection EP @ 1 from d.E @ 1 as e {
    @key id <- e.id
    note <- e.note
  }
}
""",
        encoding="utf-8",
    )
    ws = load_workspace(tmp_path)
    plan = build_plan_documents(ws, schema=PLAN_V1_SCHEMA)[0]
    pg = emit_sql_projection_plan(plan, tmp_path / "pg", "postgres")
    assert "note TEXT" in str(pg.content) and "note TEXT NOT NULL" not in str(pg.content)
    ch = emit_sql_projection_plan(plan, tmp_path / "ch", "clickhouse")
    assert "note Nullable(String)" in str(ch.content)


def test_f006_semantic_integer_decimal_wrappers_keep_string_json_wire(tmp_path: Path) -> None:
    (tmp_path / "s.mdl").write_text(
        """
domain d {
  owner: "t"
  semantic Seq @ 1 (additive): i64
  semantic Amt @ 1 (additive): decimal(12, 2)
  entity Item @ 1 (additive) {
    @key id: uuid
    seq: Seq
    amt: Amt
  }
  projection ItemView @ 1 from d.Item @ 1 as i {
    @key id <- i.id
    seq <- i.seq
    amt <- i.amt
  }
}
""",
        encoding="utf-8",
    )
    ws = load_workspace(tmp_path)
    assert ws.errors == []

    cs = "\n".join(str(a.content) for a in emit_target("csharp", ws, tmp_path / "cs"))
    assert "AllowReadingFromString" in cs
    assert "ModelableDecimalJsonConverter" in cs

    go = "\n".join(str(a.content) for a in emit_target("go", ws, tmp_path / "go"))
    assert ',string"' in go

    rs = "\n".join(str(a.content) for a in emit_target("rust", ws, tmp_path / "rs"))
    assert "modelable_json_str" in rs

    # legacy TS number flag must pass through named semantic wrappers on plans too
    ts_legacy = "\n".join(
        str(a.content) for a in emit_target("typescript", ws, tmp_path / "ts", typescript_legacy_numbers=True)
    )
    assert "amt: number;" in ts_legacy or "Amt = number;" in ts_legacy


def test_f017_solver_no_false_unsat_missing_dep_backtrack_build_metadata_and_prereleases() -> None:
    from modelable.package_manifest import (
        PackageDependency,
        PackageIdentity,
        PackageManifest,
        package_version_satisfies,
        resolve_package_manifests,
    )

    def _pkg(name: str, version: str, *deps: tuple[str, str]) -> PackageManifest:
        return PackageManifest(
            identity=PackageIdentity(name=name, version=version),
            description=None,
            exports=(),
            dependencies=tuple(PackageDependency(name=d, constraint=c) for d, c in deps),
        )

    # 1. Valid diamond with leaf deps must NOT false-UNSAT via nogoods omitting selected_map
    manifests = [
        _pkg("root", "1.0.0", ("alpha", "*"), ("beta", "*"), ("gamma", "*")),
        _pkg("alpha", "2.0.0"),
        _pkg("alpha", "1.0.0"),
        _pkg("beta", "2.0.0"),
        _pkg("beta", "1.0.0"),
        _pkg("gamma", "1.0.0", ("alpha", "^1.0.0")),
    ]
    resolved = resolve_package_manifests(manifests)
    by_name = {m.identity.name: m.identity.version for m in resolved.manifests}
    assert by_name["alpha"] == "1.0.0"

    # 2. Missing dep on newest candidate should backtrack cleanly to working older version
    bt_manifests = [
        _pkg("app", "1.0.0", ("lib", "*")),
        _pkg("lib", "2.0.0", ("ghost", "*")),
        _pkg("lib", "1.0.0"),
    ]
    bt = resolve_package_manifests(bt_manifests)
    assert any(m.identity.name == "lib" and m.identity.version == "1.0.0" for m in bt.manifests)

    # 3. Build metadata & SemVer prerelease matching
    assert package_version_satisfies("1.0.0+build.1", ">=1.0.0") is True
    assert package_version_satisfies("1.1.0-alpha.1", "^1.0.0") is False
    assert package_version_satisfies("1.0.0-alpha.2", ">=1.0.0-alpha, <1.0.0") is True


def test_f016_cli_compile_defaults_cache_to_source_root_and_preserves_root_gitignore(tmp_path: Path) -> None:
    from click.testing import CliRunner

    from modelable.cli import cli

    caller_cwd = tmp_path / "caller_cwd"
    caller_cwd.mkdir()
    ws = tmp_path / "target_ws"
    ws.mkdir()
    (ws / "m.mdl").write_text(
        'domain platform {\n  owner: "t"\n  semantic SchemaId : u32 { registry: true }\n}\n',
        encoding="utf-8",
    )

    runner = CliRunner()
    old_cwd = Path.cwd()
    try:
        os.chdir(caller_cwd)
        res1 = runner.invoke(cli, ["compile", str(ws), "--target", "rust", "--out", str(tmp_path / "out1")])
        assert res1.exit_code == 0, res1.output
        assert (ws / ".modelable" / "registry-ids.lock").exists()
        assert not (caller_cwd / ".modelable").exists()

        res2 = runner.invoke(
            cli,
            ["compile", str(ws), "--target", "rust", "--out", str(tmp_path / "out2"), "--registry", "./custom.db"],
        )
        assert res2.exit_code == 0, res2.output
        assert not (caller_cwd / ".gitignore").exists()
    finally:
        os.chdir(old_cwd)


def test_f010_f011_compat_middle_insert_source_swap_forward_enums_and_validate_ref(tmp_path: Path) -> None:
    from modelable.compat.checker import check_model_version_compatibility, check_projection_version_compatibility
    from modelable.compat.diff import is_field_change_forward_breaking

    # 1. Middle optional insert emits positional_index_shifted (additive neutral; breaking in Protobuf wire check)
    ws_mid = tmp_path / "mid"
    ws_mid.mkdir()
    (ws_mid / "m.mdl").write_text(
        """
domain d {
  owner: "t"
  entity Msg @ 1 (additive) { @key id: uuid  a: string  b: string }
  entity Msg @ 2 (additive) { @key id: uuid  a: string  midOpt?: string  b: string }
}
""",
        encoding="utf-8",
    )
    loaded_mid = load_workspace(ws_mid)
    assert loaded_mid.errors == []
    r_mid = check_model_version_compatibility(loaded_mid.mdl, "d", "Msg", 1, 2)
    assert any(c.kind == "positional_index_shifted" for c in r_mid.changes)
    from modelable.compat.targets import compare_protobuf_manifests

    ws_p1 = tmp_path / "p1"
    ws_p2 = tmp_path / "p2"
    ws_p1.mkdir()
    ws_p2.mkdir()
    (ws_p1 / "m.mdl").write_text(
        'domain d { owner: "t" entity Msg @ 1 (additive) { @key id: uuid  a: string  b: string } }\n',
        encoding="utf-8",
    )
    (ws_p2 / "m.mdl").write_text(
        'domain d { owner: "t" entity Msg @ 1 (additive) { @key id: uuid  a: string  midOpt?: string  b: string } }\n',
        encoding="utf-8",
    )
    pb_rep = compare_protobuf_manifests(
        emit_target("protobuf", load_workspace(ws_p1), ws_p1 / "out"),
        emit_target("protobuf", load_workspace(ws_p2), ws_p2 / "out"),
    )
    assert pb_rep.status == "breaking"
    assert any(f.code == "field_number_reused" for f in pb_rep.findings)

    # 2. Projection source model swap + projection field constraint tightening
    ws_proj = tmp_path / "proj"
    ws_proj.mkdir()
    (ws_proj / "p.mdl").write_text(
        """
domain d {
  owner: "t"
  entity Order @ 1 (additive) { @key id: uuid  amt: int constraint { min: 0 } }
  entity Invoice @ 1 (additive) { @key id: uuid  amt: int constraint { min: 10 } }
  projection View @ 1 from d.Order @ 1 as s { id <- s.id  amt <- s.amt }
  projection View @ 2 from d.Invoice @ 1 as s { id <- s.id  amt <- s.amt }
}
""",
        encoding="utf-8",
    )
    loaded_proj = load_workspace(ws_proj)
    r_proj = check_projection_version_compatibility(loaded_proj.mdl, "d", "View", 1, 2)
    assert r_proj.status == "breaking"
    proj_kinds = {c.kind for c in r_proj.changes}
    assert "source_changed" in proj_kinds
    assert "constraint_changed" in proj_kinds

    # 3. Constraint loosening & widening must break forward compatibility; array<ref<T@1>> -> array<ref<T@2>> additive ok
    ws_fwd = tmp_path / "fwd"
    ws_fwd.mkdir()
    (ws_fwd / "f.mdl").write_text(
        """
domain d {
  owner: "t"
  semantic State @ 1 (additive): enum(open, closed)
  semantic State @ 2 (additive): enum(open, closed, archived)
  entity Target @ 1 (additive) { @key id: uuid }
  entity Target @ 2 (additive) { @key id: uuid  note?: string }
  entity BadTarget @ 1 (additive) { @key id: uuid  code: string }
  entity BadTarget @ 2 (breaking) { @key id: uuid  code: int }

  entity E @ 1 (additive) {
    @key id: uuid
    qty: i32 constraint { min: 10 }
    refs: array<ref<d.Target @ 1>>
    state: State @ 1
  }
  entity E @ 2 (additive) {
    @key id: uuid
    qty: i64 constraint { min: 0 }
    refs: array<ref<d.Target @ 2>>
    state: State @ 2
  }
  entity BadRefHolder @ 1 (additive) { @key id: uuid  t: ref<d.BadTarget @ 1> }
  entity BadRefHolder @ 2 (additive) { @key id: uuid  t: ref<d.BadTarget @ 2> }
}
""",
        encoding="utf-8",
    )
    loaded_fwd = load_workspace(ws_fwd)
    # Semantic enum add (9b/9c) & array<ref<Target @ 2 (additive)>> must NOT fail validate,
    # while BadRefHolder @ 2 (additive) pointing to breaking BadTarget @ 2 MUST fail validate!
    err_msgs = [e.message for e in loaded_fwd.errors]
    assert not any("E@2" in m and ("enum_version_changed" in m or "refs" in m) for m in err_msgs), err_msgs
    assert any("BadRefHolder@2" in m and "ref_target_breaking" in m for m in err_msgs), err_msgs

    r_e = check_model_version_compatibility(loaded_fwd.mdl, "d", "E", 1, 2)
    qty_widen = next(c for c in r_e.changes if c.kind == "type_changed" and c.field_name == "qty")
    qty_loosen = next(c for c in r_e.changes if c.kind == "constraint_changed" and c.field_name == "qty")
    assert is_field_change_forward_breaking(qty_widen) is True
    assert is_field_change_forward_breaking(qty_loosen) is True


def test_f012_impact_asymmetric_diamond_preserves_broken_leaf(tmp_path: Path) -> None:
    from modelable.compat.checker import analyze_impact, check_model_version_compatibility

    (tmp_path / "d.mdl").write_text(
        """
domain inv {
  owner: "t"
  entity Src @ 1 (additive) { @key id: uuid  a: string  b: string }
  entity Src @ 2 (breaking) { @key id: uuid  a: string }
  projection Mid @ 1 from inv.Src @ 1 as s { id <- s.id  a <- s.a  b <- s.b }
  projection Branch @ 1 from inv.Mid @ 1 as m { id <- m.id  b <- m.b }
  projection Leaf @ 1
    from inv.Mid @ 1 as m
    join inv.Branch @ 1 as br on m.id == br.id
  {
    id <- m.id
    a <- m.a
    b <- br.b
  }
}
""",
        encoding="utf-8",
    )
    ws = load_workspace(tmp_path)
    report = check_model_version_compatibility(ws.mdl, "inv", "Src", 1, 2)
    leaf_impact = analyze_impact(ws.mdl, report, ("inv", "Leaf", 1))
    assert leaf_impact.status == "broken"
    assert "'b'" in leaf_impact.reason

    # Cover Map/Object/Union ref<> target checks, mismatched/missing/equal targets, and order/grant impact
    from modelable.compat.checker import _check_ref_target_compatibility, _iter_ref_types_in_field

    (tmp_path / "refs.mdl").write_text(
        """
domain inv {
  owner: "t"
  entity Target @ 1 (additive) { @key id: uuid  code: string }
  entity Target @ 2 (breaking) { @key id: uuid  code: int }
  entity Other @ 1 (additive) { @key id: uuid }
  entity Holder @ 1 (additive) {
    @key id: uuid
    m: map<string, ref<inv.Target @ 1>>
    o: object { refField: ref<inv.Target @ 1> }
    u: union<k> {
      t: ref<inv.Target @ 1>,
      n: object { note: string }
    }
    sameVer: ref<inv.Target @ 1>
    swapped: ref<inv.Target @ 1>
    missingRef: ref<inv.Missing @ 1>
  }
  entity Holder @ 2 (breaking) {
    @key id: uuid
    m: map<string, ref<inv.Target @ 2>>
    o: object { refField: ref<inv.Target @ 2> }
    u: union<k> {
      t: ref<inv.Target @ 2>,
      n: object { note: string }
    }
    sameVer: ref<inv.Target @ 1>
    swapped: ref<inv.Other @ 1>
    missingRef: ref<inv.Missing @ 2>
  }
  projection HolderView @ 1 from inv.Holder @ 1 as h { id <- h.id }
}
""",
        encoding="utf-8",
    )
    from modelable.compiler.workspace import WorkspaceDocumentSource

    raw_text = (tmp_path / "refs.mdl").read_text(encoding="utf-8")
    ws_refs = load_workspace_from_sources([WorkspaceDocumentSource(path=None, uri="file:///refs.mdl", text=raw_text)])
    holder_v1, holder_v2 = next(d for d in ws_refs.mdl.domains if d.name == "inv").models["Holder"]
    assert len(_iter_ref_types_in_field(next(f.type for f in holder_v1.fields if f.name == "m"))) == 1
    ref_changes = _check_ref_target_compatibility(ws_refs.mdl, holder_v1, holder_v2)
    assert {c.field_name for c in ref_changes} == {"m", "o", "u"}

    (tmp_path / "order.mdl").write_text(
        """
domain ord {
  owner: "t"
  entity Seq @ 1 (additive) {
    access { entity ord [read, project]  entity ext [read] }
    @key k1: uuid
    @key k2: uuid
    a: string
    b: string
  }
  entity Seq @ 2 (breaking) {
    access { entity ord [read, project] }
    @key k2: uuid
    @key k1: uuid
    b: string
    a: string
  }
  projection SeqView @ 1 from ord.Seq @ 1 as s { k1 <- s.k1  a <- s.a }
}
""",
        encoding="utf-8",
    )
    ws_ord = load_workspace(tmp_path / "order.mdl")
    ord_report = check_model_version_compatibility(ws_ord.mdl, "ord", "Seq", 1, 2)
    ord_impact = analyze_impact(ws_ord.mdl, ord_report, ("ord", "SeqView", 1))
    assert ord_impact.status == "broken"
    assert "field_order_changed" in ord_impact.reason


def test_f013_f014_f018_f021_version0_top_proj_cel_hyphen_cycles_and_union_ref(tmp_path: Path) -> None:
    from modelable.compat.checker import check_projection_version_compatibility
    from modelable.compiler.workspace import WorkspaceDocumentSource
    from modelable.expressions.cel import parse_cel

    # 1. entity NoVer (additive) and entity ZeroVer @ 0 (additive) must emit SEM errors
    ws_v0 = load_workspace_from_sources(
        [
            WorkspaceDocumentSource(
                path=Path("v0.mdl"),
                uri="file:///v0.mdl",
                text="""
domain d {
  owner: "t"
  entity NoVer (additive) { @key id: uuid }
  entity ZeroVer @ 0 (additive) { @key id: uuid }
}
""",
            )
        ]
    )
    v0_msgs = [e.message for e in ws_v0.errors]
    assert any("NoVer" in m and "version" in m for m in v0_msgs), v0_msgs
    assert any("ZeroVer" in m and "version" in m for m in v0_msgs), v0_msgs

    # 2. Top-level projection outside domain {} must emit blocking error (not silent warning)
    ws_top = load_workspace_from_sources(
        [
            WorkspaceDocumentSource(
                path=Path("top.mdl"),
                uri="file:///top.mdl",
                text="""
domain d { owner: "t" entity E @ 1 (additive) { @key id: uuid } }
projection TopView @ 1 from d.E @ 1 as e { id <- e.id }
""",
            )
        ]
    )
    assert any("projection" in e.message and "domain" in e.message for e in ws_top.errors)

    # 3. CEL unrecognized chars fail cleanly via CEL001 / CelParseError instead of being skipped
    ast_bad, cel_errs = parse_cel("e.x == 1 @#;")
    assert ast_bad is None
    assert any("CEL001" in err for err in cel_errs)

    # 4. Hyphenated model/projection names produce SEM diagnostic, never unhandled ValueError
    ws_hy = load_workspace_from_sources(
        [
            WorkspaceDocumentSource(
                path=Path("hy.mdl"),
                uri="file:///hy.mdl",
                text="""
domain d {
  owner: "t"
  entity my-order @ 1 (additive) { @key id: uuid }
  projection my-view @ 1 from d.my-order @ 1 as o { id <- o.id }
}
""",
            )
        ]
    )
    assert any("my-order" in e.message or "my-view" in e.message for e in ws_hy.errors)

    # 5. Cyclic projections must NOT raise RecursionError in build_plan_documents / compat
    ws_cyc = load_workspace_from_sources(
        [
            WorkspaceDocumentSource(
                path=Path("cyc.mdl"),
                uri="file:///cyc.mdl",
                text="""
domain d {
  owner: "t"
  projection A @ 1 from d.B @ 1 as b { id <- b.id }
  projection A @ 2 from d.B @ 1 as b { id <- b.id }
  projection B @ 1 from d.A @ 1 as a { id <- a.id }
}
""",
            )
        ]
    )
    assert any("cyclic projection dependency" in e.message for e in ws_cyc.errors)
    assert isinstance(build_plan_documents(ws_cyc), list)
    assert check_projection_version_compatibility(ws_cyc.mdl, "d", "A", 1, 2).status in {
        "compatible",
        "breaking",
    }

    # 6. Cross-domain ref<> inside union & map keys must trigger SEM boundary error
    ws_bnd = load_workspace_from_sources(
        [
            WorkspaceDocumentSource(
                path=Path("bnd.mdl"),
                uri="file:///bnd.mdl",
                text="""
domain core { owner: "core" entity Secret @ 1 (additive) { @key id: uuid } }
domain consumer {
  owner: "app"
  entity Holder @ 1 (additive) {
    @key id: uuid
    u: union<k> {
      a: ref<core.Secret @ 1>,
      b: object { label: string }
    }
    m: map<ref<core.Secret @ 1>, string>
  }
}
""",
            )
        ]
    )
    bnd_msgs = [e.message for e in ws_bnd.errors]
    assert sum("core.Secret" in m and "published projection contract" in m for m in bnd_msgs) >= 2, bnd_msgs


def test_f019_f020_browser_facets_parse_failure_cache_and_lsp_batch_debounce(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio
    import importlib
    from unittest.mock import patch

    from lsprotocol import types

    import modelable.facets as facets_mod

    lsp_server = importlib.import_module("modelable.lsp.server")
    from modelable.browser.api import _with_browser_graph_facets
    from modelable.browser.dto import BrowserGraph, BrowserGraphNode, BrowserGraphResult
    from modelable.language.workspace import LanguageDocument, LanguageWorkspace
    from modelable.lsp.workspace import LspWorkspaceIndex

    # 1. _with_browser_graph_facets must index facets once, not call normalize_workspace_facets per node
    ws_f = tmp_path / "facets_ws"
    ws_f.mkdir()
    (ws_f / "d.mdl").write_text('domain d { owner: "t" entity A @ 1 (additive) { @key id: uuid } }\n', encoding="utf-8")
    loaded = load_workspace(ws_f)
    norm_calls = 0
    orig_norm = facets_mod.normalize_workspace_facets

    def counted_norm(*args, **kwargs):
        nonlocal norm_calls
        norm_calls += 1
        return orig_norm(*args, **kwargs)

    monkeypatch.setattr(facets_mod, "normalize_workspace_facets", counted_norm)
    nodes = tuple(BrowserGraphNode(id=f"model:d.A@{i}", label=f"A@{i}", kind="model") for i in range(1, 6))
    _with_browser_graph_facets(
        BrowserGraphResult(
            workspace_revision=1,
            mode="workspace",
            graph=BrowserGraph(schema_version=1, nodes=nodes, edges=()),
        ),
        loaded,
    )
    assert norm_calls <= 1

    # 2. _parse_failure skips re-parsing unchanged valid cached documents
    lw = LanguageWorkspace()
    d1 = LanguageDocument.from_text(
        "file:///a.mdl", 'domain a { owner: "t" entity A @ 1 (additive) { @key id: uuid } }\n', 1
    )
    d2 = LanguageDocument.from_text(
        "file:///b.mdl", 'domain b { owner: "t" entity B @ 1 (additive) { @key id: uuid } }\n', 1
    )
    lw.synchronize(1, (d1, d2))
    d2_bad = LanguageDocument.from_text("file:///b.mdl", "domain b { broken {{{", 2)
    parse_calls: list[str] = []
    import modelable.compiler.workspace as cw

    orig_loader = cw.load_workspace_from_sources

    def tracked_loader(sources, **kwargs):
        if len(sources) == 1:
            parse_calls.append(sources[0].uri)
        return orig_loader(sources, **kwargs)

    monkeypatch.setattr("modelable.language.workspace.load_workspace_from_sources", tracked_loader)
    lw.synchronize(2, (d1, d2_bad))
    assert "file:///a.mdl" not in parse_calls
    assert "file:///b.mdl" in parse_calls

    # 3. Startup background scan calls batch sync once (1 workspace synchronize for 3 files)
    scan_dir = tmp_path / "lsp_scan"
    scan_dir.mkdir()
    for i in range(3):
        (scan_dir / f"d{i}.mdl").write_text(
            f'domain d{i} {{ owner: "t" entity E{i} @ 1 (additive) {{ @key id: uuid }} }}\n', encoding="utf-8"
        )
    idx = LspWorkspaceIndex()
    syncs = 0
    orig_sync = idx._synchronize

    def counted_sync(docs):
        nonlocal syncs
        syncs += 1
        return orig_sync(docs)

    monkeypatch.setattr(idx, "_synchronize", counted_sync)

    class _ScanServer:
        def __init__(self) -> None:
            self._scanned_dirs: set[Path] = set()

    lsp_server._scan_and_load_path(_ScanServer(), scan_dir, idx)  # type: ignore[arg-type]
    assert syncs == 1

    # 4. did_change defers upsert_document until debounce fires
    async def _check_debounce() -> None:
        upserts: list[str] = []

        class _Idx:
            workspace = None

            def upsert_document(self, uri: str, text: str) -> None:
                upserts.append(text)

        class _Doc:
            uri = "file:///x.mdl"
            source = "domain x {}"

        class _Workspace:
            @staticmethod
            def get_text_document(uri: str) -> _Doc:
                return _Doc()

        class _Srv:
            def __init__(self) -> None:
                self._debounce_tasks: dict = {}
                self.workspace = _Workspace()

            def index_for(self, uri: str) -> _Idx:
                return _Idx()  # type: ignore[return-value]

            def text_document_publish_diagnostics(self, params) -> None:
                pass

        srv = _Srv()
        with patch.object(lsp_server, "_publish_document_diagnostics"):
            params = types.DidChangeTextDocumentParams(
                text_document=types.VersionedTextDocumentIdentifier(uri="file:///x.mdl", version=1),
                content_changes=[types.TextDocumentContentChangeWholeDocument(text="domain x {}")],
            )
            await lsp_server.did_change(srv, params)  # type: ignore[arg-type]
            assert upserts == []
            await asyncio.sleep(lsp_server._DEBOUNCE_DELAY + 0.05)
            assert upserts == ["domain x {}"]

    asyncio.run(_check_debounce())
