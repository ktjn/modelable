from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from modelable.compiler.workspace import WorkspaceDocumentSource, load_workspace, load_workspace_from_sources
from modelable.expressions.cel import parse_cel
from modelable.package_artifact import verify_package_artifact
from modelable.parser.parse import parse_text_to_ir
from modelable.planner.plans import build_plan_documents
from modelable.registry.signature import compute_version_signature
from modelable.registry.sources import LocalSourceAdapter


def test_registry_import_traversal_rejected(tmp_path: Path) -> None:
    secret_dir = tmp_path / "outside_secret"
    secret_dir.mkdir()
    (secret_dir / "leak.mdl").write_text(
        'domain leaked_dom {\n  owner: "attacker"\n  value Secret @ 1 (additive) {\n    s: string\n  }\n}\n',
        encoding="utf-8",
    )

    ws_dir = tmp_path / "app"
    ws_dir.mkdir()
    (ws_dir / "mirror").mkdir()
    (ws_dir / "app.mdl").write_text(
        'import domain leaked_dom from registry "../../outside_secret"\n'
        'domain app {\n  owner: "team"\n  entity E @ 1 (additive) {\n    @key id: uuid\n  }\n}\n',
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="mirror"):
        LocalSourceAdapter().load(ws_dir)


@pytest.mark.parametrize(
    "bad_domain",
    [
        "../escaped_dom",
        "foo/bar",
        r"foo\bar",
        "C:escaped",
    ],
)
def test_quoted_domain_path_traversal_rejected(bad_domain: str) -> None:
    src = WorkspaceDocumentSource(
        path=Path("bad.mdl"),
        uri="file:///bad.mdl",
        text=f'domain "{bad_domain}" {{\n  owner: "t"\n  value V @ 1 (additive) {{ x: string }}\n}}\n',
    )
    ws = load_workspace_from_sources([src])
    assert any(err.severity == "error" for err in ws.errors)


def test_sql_binding_table_injection_rejected_and_valid_accepted() -> None:
    bad_src = WorkspaceDocumentSource(
        path=Path("bad_binding.mdl"),
        uri="file:///bad_binding.mdl",
        text="""
domain inv {
  owner: "t"
  entity Order @ 1 (additive) { @key id: uuid }
}
binding order_db {
  adapter: postgres
  model: inv.Order @ 1
  table: "orders; DROP TABLE audit_log; --"
}
""",
    )
    bad_ws = load_workspace_from_sources([bad_src])
    assert any(err.severity == "error" for err in bad_ws.errors)

    good_src = WorkspaceDocumentSource(
        path=Path("good_binding.mdl"),
        uri="file:///good_binding.mdl",
        text="""
domain inv {
  owner: "t"
  entity Order @ 1 (additive) { @key id: uuid }
}
binding order_db {
  adapter: postgres
  model: inv.Order @ 1
  table: "public.orders_v1"
}
""",
    )
    good_ws = load_workspace_from_sources([good_src])
    assert good_ws.errors == []


def test_rust_wire_type_injection_rejected_and_valid_accepted() -> None:
    bad_src = WorkspaceDocumentSource(
        path=Path("bad_wire.mdl"),
        uri="file:///bad_wire.mdl",
        text="""
domain inv {
  owner: "t"
  entity Item @ 1 (additive) {
    @key id: uuid
    payload: int
  }
  mapping Native for Item @ 1 {
    rust {
      payload type "i64, pub injected_backdoor: u8 //"
    }
  }
}
""",
    )
    bad_ws = load_workspace_from_sources([bad_src])
    assert any(err.severity == "error" for err in bad_ws.errors)

    good_src = WorkspaceDocumentSource(
        path=Path("good_wire.mdl"),
        uri="file:///good_wire.mdl",
        text="""
domain inv {
  owner: "t"
  semantic When @ 1 (additive): timestamp
  semantic Ts @ 1 (additive): timestamp
  entity Item @ 1 (additive) {
    @key id: uuid
    count: int constraint { min: 0 }
  }
  mapping NativeTs for Ts @ 1 {
    rust {
      type "jiff::Timestamp"
    }
  }
  mapping NativeItem for Item @ 1 {
    rust {
      count type "u64"
    }
  }
}
""",
    )
    good_ws = load_workspace_from_sources([good_src])
    assert not [d for d in good_ws.errors if d.severity == "error"]


def test_package_artifact_zip_bomb_rejected_before_extraction(tmp_path: Path) -> None:
    pkg_path = tmp_path / "bomb.pkg.zip"
    payload = b"A" * (12 * 1024 * 1024)
    with zipfile.ZipFile(pkg_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps({"$schema": "modelable.package/v1"}))
        archive.writestr("package-metadata.json", json.dumps({"format": "modelable.package/v1"}))
        archive.writestr("objects/blob.json", payload)

    with pytest.raises(ValueError, match=r"size|limit|large"):
        verify_package_artifact(pkg_path)


def test_top_level_projection_not_silently_dropped() -> None:
    top_src = WorkspaceDocumentSource(
        path=Path("top_proj.mdl"),
        uri="file:///top_proj.mdl",
        text="""
domain d {
  owner: "t"
  entity E @ 1 (additive) { @key id: uuid }
}
projection TopView @ 1 from d.E @ 1 as e {
  id <- e.id
}
""",
    )
    top_ws = load_workspace_from_sources([top_src])
    assert any(e.code == "SEM" and "projection" in e.message and "domain" in e.message for e in top_ws.errors)

    scoped_src = WorkspaceDocumentSource(
        path=Path("scoped_proj.mdl"),
        uri="file:///scoped_proj.mdl",
        text="""
domain d {
  owner: "t"
  entity E @ 1 (additive) { @key id: uuid }
  projection ScopedView @ 1 from d.E @ 1 as e {
    id <- e.id
  }
}
""",
    )
    scoped_ws = load_workspace_from_sources([scoped_src])
    assert not any(w.code == "DEFERRED" for w in scoped_ws.warnings)


def test_model_header_without_change_kind_preserves_version() -> None:
    mdl = parse_text_to_ir(
        """
domain d {
  owner: "t"
  entity NoChangeKind @ 3 { @key id: uuid }
}
"""
    )
    mv = mdl.domains[0].models["NoChangeKind"][0]
    assert mv.version == 3
    assert mv.has_change_kind is False


def test_field_named_nullable_does_not_force_nullable_true() -> None:
    mdl = parse_text_to_ir(
        """
domain d {
  owner: "t"
  entity E @ 1 (additive) {
    @key id: uuid
    nullable: string
    actualNullable: string?
    actualOpt?: string
  }
}
"""
    )
    fields = {f.name: f for f in mdl.domains[0].models["E"][0].fields}
    assert fields["nullable"].nullable is False
    assert fields["nullable"].optional is False
    assert fields["actualNullable"].nullable is True
    assert fields["actualOpt"].optional is True


def test_fixed_binary_lengths_produce_distinct_signatures() -> None:
    mdl = parse_text_to_ir(
        """
domain d {
  owner: "t"
  value Bin16 @ 1 (additive) { f: binary(16) }
  value Bin32 @ 1 (additive) { f: binary(32) }
  value StrF @ 1 (additive) { f: string }
}
"""
    )
    sig16 = compute_version_signature("d", "Item", mdl.domains[0].models["Bin16"][0])
    sig32 = compute_version_signature("d", "Item", mdl.domains[0].models["Bin32"][0])
    sig_str = compute_version_signature("d", "Item", mdl.domains[0].models["StrF"][0])
    assert len({sig16, sig32, sig_str}) == 3


def test_cel_url_string_literal_preserves_double_slash() -> None:
    ast, errors = parse_cel('e.url == "https://example.com/v1" // trailing comment')
    assert errors == []
    assert ast is not None


def test_hyphenated_domain_field_does_not_crash_load_workspace(tmp_path: Path) -> None:
    (tmp_path / "edge.mdl").write_text(
        """
domain "multi-word" {
  owner: "t"
  entity KeywordEntity @ 1 (additive) {
    @key id: uuid
    stock-qty: int
  }
}
""",
        encoding="utf-8",
    )
    ws = load_workspace(tmp_path)
    assert ws.errors == []


def test_hyphenated_projection_subject_does_not_crash_with_unhandled_facet_error() -> None:
    from modelable.identity import parse_semantic_path

    parsed = parse_semantic_path("multi-word.KeywordEntity@1#stock-qty")
    assert parsed.declaration == "multi-word.KeywordEntity@1"
    assert parsed.segments == ("stock-qty",)


def test_build_plan_documents_normalizes_facets_at_most_once(monkeypatch: pytest.MonkeyPatch) -> None:
    import modelable.facets as facets_mod

    src = WorkspaceDocumentSource(
        path=Path("many.mdl"),
        uri="file:///many.mdl",
        text="""
domain d {
  owner: "t"
  entity E @ 1 (additive) {
    @key id: uuid
    a: string
    b: string
  }
  projection V1 @ 1 from d.E @ 1 as e {
    id <- e.id
    a <- e.a
  }
  projection V2 @ 1 from d.E @ 1 as e {
    id <- e.id
    a <- e.a
  }
  projection V3 @ 1 from d.E @ 1 as e {
    id <- e.id
    a <- e.a
  }
  projection V4 @ 1 from d.E @ 1 as e {
    id <- e.id
    a <- e.a
  }
  projection V5 @ 1 from d.E @ 1 as e {
    id <- e.id
    a <- e.a
  }
}
""",
    )
    ws = load_workspace_from_sources(
        [src],
        facets_document={
            "$schema": "modelable.facets/v1",
            "schemas": [
                {
                    "identity": "acme/tag@1",
                    "value_schema": {"type": "string"},
                    "allowed_subjects": ["field", "projection_field"],
                    "propagation": "project",
                }
            ],
            "facets": [
                {
                    "identity": "acme/tag@1",
                    "value": "pii-masked",
                    "subject": "field:d.E@1#a",
                    "propagation": "project",
                }
            ],
        },
    )
    assert ws.errors == []

    calls = 0
    orig = facets_mod.normalize_workspace_facets

    def spy(workspace):
        nonlocal calls
        calls += 1
        return orig(workspace)

    monkeypatch.setattr(facets_mod, "normalize_workspace_facets", spy)
    plans = build_plan_documents(ws)
    assert len(plans) == 5
    assert calls <= 1
    for p in plans:
        a_field = next(f for f in p["fields"] if f["name"] == "a")
        assert a_field["facets"] and a_field["facets"][0]["value"] == "pii-masked"
