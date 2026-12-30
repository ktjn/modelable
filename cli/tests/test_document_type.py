from pathlib import Path

from modelable.compat.diff import compare_model_versions
from modelable.compiler.render import render_mdl
from modelable.compiler.workspace import WorkspaceDocumentSource, load_workspace, load_workspace_from_sources
from modelable.emitters.json_schema import emit_json_schema
from modelable.emitters.typescript import emit_typescript
from modelable.parser.ir import PrimitiveType
from modelable.parser.parse import parse_text_to_ir
from modelable.registry.signature import compute_version_signature


def _source(type_keyword: str) -> str:
    return f"""domain orders {{
  owner: "orders-team"
  entity Order @ 1 (additive) {{
    @key
    orderId: uuid
    payload: {type_keyword}
    history: array<{type_keyword}>
    index: map<string, {type_keyword}>
  }}
}}"""


def test_document_keyword_parses_to_the_json_value_type() -> None:
    mdl = parse_text_to_ir(_source("document"), "orders.mdl")

    fields = {field.name: field.type for field in mdl.domains[0].models["Order"][0].fields}
    assert fields["payload"] == PrimitiveType(kind="json")


def test_document_keyword_round_trips_without_reverting_to_json() -> None:
    mdl = parse_text_to_ir(_source("document"), "orders.mdl")

    rendered = render_mdl(mdl)

    assert "payload: document" in rendered
    assert "array<document>" in rendered
    assert "map<string, document>" in rendered
    assert "json" not in rendered
    assert render_mdl(parse_text_to_ir(rendered, "orders.mdl")) == rendered


def test_legacy_json_keyword_still_round_trips_as_json() -> None:
    mdl = parse_text_to_ir(_source("json"), "orders.mdl")

    rendered = render_mdl(mdl)

    assert "payload: json" in rendered
    assert "document" not in rendered


def test_document_and_json_produce_identical_semantic_signatures() -> None:
    document_version = parse_text_to_ir(_source("document"), "orders.mdl").domains[0].models["Order"][0]
    json_version = parse_text_to_ir(_source("json"), "orders.mdl").domains[0].models["Order"][0]

    assert compute_version_signature("orders", "Order", document_version) == compute_version_signature(
        "orders", "Order", json_version
    )


def test_respelling_json_as_document_is_not_a_compatibility_change() -> None:
    json_version = parse_text_to_ir(_source("json"), "orders.mdl").domains[0].models["Order"][0]
    document_version = parse_text_to_ir(_source("document"), "orders.mdl").domains[0].models["Order"][0]

    changes = compare_model_versions(json_version, document_version)

    assert changes == []


def test_document_emits_byte_identical_artifacts_to_json(tmp_path: Path) -> None:
    document_root = tmp_path / "document"
    json_root = tmp_path / "json"
    for root, keyword in ((document_root, "document"), (json_root, "json")):
        root.mkdir()
        (root / "orders.mdl").write_text(_source(keyword), encoding="utf-8")

    document_workspace = load_workspace(document_root / "orders.mdl")
    json_workspace = load_workspace(json_root / "orders.mdl")
    assert not document_workspace.errors

    document_schema = emit_json_schema(document_workspace, document_root / "out")
    json_schema = emit_json_schema(json_workspace, json_root / "out")
    assert [artifact.content for artifact in document_schema] == [artifact.content for artifact in json_schema]

    document_ts = emit_typescript(document_workspace, document_root / "out")
    json_ts = emit_typescript(json_workspace, json_root / "out")
    assert [artifact.content for artifact in document_ts] == [artifact.content for artifact in json_ts]


def test_document_keyword_does_not_reserve_the_identifier() -> None:
    source = """domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key
    orderId: uuid
    document: string
    json: string
  }
}"""

    mdl = parse_text_to_ir(source, "orders.mdl")

    assert [field.name for field in mdl.domains[0].models["Order"][0].fields] == [
        "orderId",
        "document",
        "json",
    ]


def test_legacy_json_type_is_rejected() -> None:
    """Rejected rather than warned since M02g gave the respelling a converter:
    the message names `document` and the command that writes it."""
    workspace = load_workspace_from_sources(
        [WorkspaceDocumentSource(path=Path("orders.mdl"), uri="file:///orders.mdl", text=_source("json"))]
    )

    rejections = [item for item in workspace.errors if item.code == "MIGRATE"]
    assert len(rejections) == 3
    assert all("document" in item.message for item in rejections)
    assert all("modelable migrate" in item.message for item in rejections)
    assert all(item.line is not None for item in rejections)
    assert not [item for item in workspace.warnings if item.code == "MIGRATE"]


def test_document_type_produces_no_migration_warning() -> None:
    workspace = load_workspace_from_sources(
        [WorkspaceDocumentSource(path=Path("orders.mdl"), uri="file:///orders.mdl", text=_source("document"))]
    )

    assert workspace.errors == []
    assert [item for item in workspace.warnings if item.code == "MIGRATE"] == []
