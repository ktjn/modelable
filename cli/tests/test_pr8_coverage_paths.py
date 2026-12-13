from __future__ import annotations

import json
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

import pytest
from lsprotocol import types

from modelable.browser.graph import build_browser_graph
from modelable.compat.checker import _check_ref_target_compatibility
from modelable.compat.diff import (
    FieldChange,
    compare_model_versions,
    describe_bool_word,
    describe_field_change,
    describe_nullable_word,
    is_field_change_breaking,
    is_field_change_forward_breaking,
)
from modelable.compat.targets import (
    compare_avro_artifacts,
    compare_json_schema_artifacts,
    compare_registry_artifacts,
    compare_sql_artifacts,
)
from modelable.compiler.workspace import load_workspace_from_sources
from modelable.emitters.base import EmittedArtifact
from modelable.language.workspace import LanguageDocument, LanguageWorkspace
from modelable.lsp.server import (
    ModelableLanguageServer,
    code_action,
    completion,
    definition,
    did_change_watched_files,
    did_open,
    document_formatting,
    document_highlight,
    document_symbol,
    folding_range,
    hover,
    inlay_hint,
    prepare_rename,
    references,
    rename,
    semantic_tokens_full,
    workspace_symbol,
)
from modelable.parser import parse_text_to_ir

if TYPE_CHECKING:
    from pathlib import Path


def _artifact(target: str, ref: str, path: str, content: object) -> EmittedArtifact:
    return EmittedArtifact(
        target=target,
        ref=ref,
        artifact_id=ref.replace("@", ".v"),
        path=PurePosixPath(path),
        content=content,  # type: ignore[arg-type]
        content_hash="test",
    )


def test_compat_checker_ref_target_edge_cases() -> None:
    mdl = parse_text_to_ir(
        """
domain catalog {
  entity Alpha @1 (additive) {
    @key
    id: uuid
  }
  entity Beta @1 (additive) {
    @key
    id: uuid
  }
  entity Order @1 (additive) {
    @key
    id: uuid
    party: ref<catalog.Alpha>
    missing_ref: ref<catalog.Missing>
    same_ver: ref<catalog.Alpha>
  }
  entity Order @2 (additive) {
    @key
    id: uuid
    party: ref<catalog.Beta>
    missing_ref: ref<catalog.Missing>
    same_ver: ref<catalog.Alpha>
  }
}
"""
    )
    order_versions = mdl.domains[0].models["Order"]
    changes = _check_ref_target_compatibility(mdl, order_versions[0], order_versions[1])
    assert changes == []


def test_compat_diff_constraints_widenings_and_descriptors() -> None:
    mdl = parse_text_to_ir(
        """
domain d {
  entity Item @1 (additive) {
    @key
    id: uuid
    count: u8 constraint { min: 0, max: 100, pattern: "^[0-9]+$" }
    code: binary(8) constraint { max_length: 8 }
    raw_blob: binary(8)
    alt_code: binary(8)
    tags: array<i32> constraint { unique_items: false }
    scores: map<string, i32>
  }
  entity Item @2 (additive) {
    @key
    id: uuid
    count: u32 constraint { min: 0, max: 50, pattern: "^[a-z]+$" }
    code: binary(16) constraint { max_length: 8 }
    raw_blob: binary
    alt_code: string
    tags: array<i64> constraint { unique_items: true }
    scores: map<string, i64>
  }
}
"""
    )
    model_versions = mdl.domains[0].models["Item"]
    changes = compare_model_versions(model_versions[0], model_versions[1])
    kinds = {(c.field_name, c.kind, c.breaking_override) for c in changes}
    assert ("count", "constraint_changed", True) in kinds
    assert ("count", "type_changed", False) in kinds
    assert ("code", "type_changed", False) in kinds
    assert ("raw_blob", "type_changed", False) in kinds
    assert ("alt_code", "type_changed", None) in kinds
    assert ("tags", "constraint_changed", True) in kinds
    assert ("tags", "type_changed", False) in kinds
    assert ("scores", "type_changed", False) in kinds

    cls_change = FieldChange(
        kind="classification_changed",
        field_name="secret_note",
        from_type="public",
        to_type="confidential",
    )
    assert is_field_change_breaking(cls_change) is True
    assert is_field_change_forward_breaking(
        FieldChange(kind="presence_changed", field_name="opt", from_optional=False, to_optional=True)
    )
    assert is_field_change_forward_breaking(
        FieldChange(kind="nullability_changed", field_name="nul", from_nullable=False, to_nullable=True)
    )
    assert is_field_change_forward_breaking(FieldChange(kind="type_changed", field_name="t"))
    assert describe_bool_word(None) == "unknown"
    assert describe_nullable_word(None) == "unknown"
    assert "union_discriminator_changed" in describe_field_change(
        FieldChange(kind="union_discriminator_changed", field_name="u", from_type="a", to_type="b")
    )
    assert "access_grant_removed" in describe_field_change(
        FieldChange(kind="access_grant_removed", field_name="m", from_type="read:team")
    )
    assert "access_grant_added" in describe_field_change(
        FieldChange(kind="access_grant_added", field_name="m", to_type="read:team")
    )
    assert "classification_changed" in describe_field_change(cls_change)


def test_compat_targets_avro_json_schema_sql_and_registry_branches() -> None:
    old_avro = [
        _artifact(
            "avro",
            "d.Old@1",
            "old.avsc",
            {"type": "record", "name": "Old", "namespace": "d", "fields": [], "x-modelable": {"ref": "d.Old@1"}},
        )
    ]
    new_avro = [
        _artifact(
            "avro",
            "d.New@1",
            "new.avsc",
            {"type": "record", "name": "New", "namespace": "d", "fields": [], "x-modelable": {"ref": "d.New@1"}},
        )
    ]
    avro_report = compare_avro_artifacts(old_avro, new_avro)
    assert any(f.code == "schema_removed" and f.ref == "d.Old@1" for f in avro_report.findings)

    old_js = [_artifact("json-schema", "d.Old@1", "old.json", {"type": "object"})]
    new_js = [_artifact("json-schema", "d.New@1", "new.json", {"type": "object"})]
    js_report = compare_json_schema_artifacts(old_js, new_js)
    assert any(f.code == "schema_removed" and f.ref == "d.Old@1" for f in js_report.findings)

    with pytest.raises(ValueError, match="unsupported SQL compatibility target"):
        compare_sql_artifacts([], [], target="sql-sqlite")

    old_reg = [
        _artifact(
            "registry",
            "reg",
            "registry.json",
            json.dumps(
                {
                    "contracts": [
                        {
                            "ref": "d.Removed@1",
                            "kind": "model",
                            "signature": "sig1",
                            "registry_id": 1,
                            "schema_version": 1,
                        },
                        {
                            "ref": "d.Changed@1",
                            "kind": "model",
                            "signature": "sig1",
                            "registry_id": 2,
                            "schema_version": 1,
                        },
                    ]
                }
            ),
        )
    ]
    new_reg = [
        _artifact(
            "registry",
            "reg",
            "registry.json",
            json.dumps(
                {
                    "contracts": [
                        {
                            "ref": "d.Added@1",
                            "kind": "model",
                            "signature": "sig3",
                            "registry_id": 3,
                            "schema_version": 1,
                        },
                        {
                            "ref": "d.Changed@1",
                            "kind": "projection",
                            "signature": "sig1",
                            "registry_id": 9,
                            "schema_version": 2,
                        },
                    ]
                }
            ),
        )
    ]
    reg_report = compare_registry_artifacts(old_reg, new_reg)
    codes = {f.code for f in reg_report.findings}
    assert {"contract_removed", "contract_kind_changed", "registry_id_changed", "schema_version_changed"} <= codes


def test_lsp_server_handler_dispatch_and_root_routing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ls = ModelableLanguageServer()
    published: list[types.PublishDiagnosticsParams] = []
    monkeypatch.setattr(ls, "text_document_publish_diagnostics", lambda params: published.append(params))

    ws_file = tmp_path / "workspace.mdl"
    ws_file.write_text('workspace {\n  name: "cov_test"\n}\n', encoding="utf-8")
    model_file = tmp_path / "customer.mdl"
    model_text = (
        "domain sales {\n"
        "  entity Customer @1 (additive) {\n"
        "    id: uuid @key\n"
        "    email: string\n"
        "  }\n"
        "  projection CustomerCard @1 {\n"
        "    from sales.Customer @1 as c\n"
        "    id = c.id\n"
        "  }\n"
        "}\n"
    )
    model_file.write_text(model_text, encoding="utf-8")
    uri = model_file.as_uri()

    # Fallback index routing for non-file URI
    assert ls.index_for("untitled:Untitled-1") is ls.index

    did_open(
        ls,
        types.DidOpenTextDocumentParams(
            text_document=types.TextDocumentItem(uri=uri, language_id="mdl", version=1, text=model_text)
        ),
    )
    assert published

    # Exercise workspace & feature handlers directly
    hover(ls, types.HoverParams(text_document=types.TextDocumentIdentifier(uri=uri), position=types.Position(6, 15)))
    definition(
        ls, types.DefinitionParams(text_document=types.TextDocumentIdentifier(uri=uri), position=types.Position(6, 15))
    )
    references(
        ls,
        types.ReferenceParams(
            text_document=types.TextDocumentIdentifier(uri=uri),
            position=types.Position(1, 9),
            context=types.ReferenceContext(include_declaration=True),
        ),
    )
    comp = completion(
        ls, types.CompletionParams(text_document=types.TextDocumentIdentifier(uri=uri), position=types.Position(3, 4))
    )
    assert isinstance(comp, types.CompletionList)
    document_symbol(ls, types.DocumentSymbolParams(text_document=types.TextDocumentIdentifier(uri=uri)))
    workspace_symbol(ls, types.WorkspaceSymbolParams(query="Customer"))
    document_formatting(
        ls,
        types.DocumentFormattingParams(
            text_document=types.TextDocumentIdentifier(uri=uri),
            options=types.FormattingOptions(tab_size=2, insert_spaces=True),
        ),
    )
    code_action(
        ls,
        types.CodeActionParams(
            text_document=types.TextDocumentIdentifier(uri=uri),
            range=types.Range(types.Position(0, 0), types.Position(0, 5)),
            context=types.CodeActionContext(diagnostics=[]),
        ),
    )
    assert semantic_tokens_full(
        ls, types.SemanticTokensParams(text_document=types.TextDocumentIdentifier(uri="file:///missing.mdl"))
    ) == types.SemanticTokens(data=[])
    assert (
        semantic_tokens_full(ls, types.SemanticTokensParams(text_document=types.TextDocumentIdentifier(uri=uri)))
        is not None
    )
    prepare_rename(
        ls,
        types.PrepareRenameParams(text_document=types.TextDocumentIdentifier(uri=uri), position=types.Position(1, 9)),
    )
    rename(
        ls,
        types.RenameParams(
            text_document=types.TextDocumentIdentifier(uri=uri),
            position=types.Position(1, 9),
            new_name="Client",
        ),
    )
    document_highlight(
        ls,
        types.DocumentHighlightParams(
            text_document=types.TextDocumentIdentifier(uri=uri), position=types.Position(1, 9)
        ),
    )
    folding_range(ls, types.FoldingRangeParams(text_document=types.TextDocumentIdentifier(uri=uri)))
    inlay_hint(
        ls,
        types.InlayHintParams(
            text_document=types.TextDocumentIdentifier(uri=uri),
            range=types.Range(types.Position(0, 0), types.Position(9, 0)),
        ),
    )

    did_change_watched_files(
        ls,
        types.DidChangeWatchedFilesParams(
            changes=[
                types.FileEvent(uri=uri, type=types.FileChangeType.Changed),
                types.FileEvent(uri=uri, type=types.FileChangeType.Deleted),
            ]
        ),
    )


def test_language_workspace_cached_sources_does_not_reexpand_evolutions() -> None:
    customer_mdl = """
domain customer {
  owner: "customer-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    legalName: string
  }
  entity Customer @ 2 (additive) evolves @ 1 {
    add email?: string
  }
  entity Customer @ 3 (breaking) evolves @ 2 {
    rename legalName -> fullName
  }
  auto projections Customer @ 3 {
    db
    reply
  }
}
"""
    second_mdl = """
domain sample {
  owner: "sample-team"
  entity Item @ 1 (additive) {
    @key itemId: uuid
  }
}
"""
    lw = LanguageWorkspace()
    first = lw.synchronize(1, (LanguageDocument.from_text("file:///customer.mdl", customer_mdl, 1),))
    assert first.diagnostics == ()

    second = lw.synchronize(
        2,
        (
            LanguageDocument.from_text("file:///customer.mdl", customer_mdl, 1),
            LanguageDocument.from_text("file:///sample.mdl", second_mdl, 1),
        ),
    )
    assert second.diagnostics == ()


def test_graph_export_uses_projection_version_for_projection_refs() -> None:
    from modelable.compiler.workspace import WorkspaceDocumentSource

    customer_mdl = """
domain customer {
  owner: "customer-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    name: string
  }
  entity Customer @ 2 (additive) evolves @ 1 {
    add email?: string
  }
  entity Customer @ 3 (breaking) evolves @ 2 {
    rename name -> fullName
  }
  auto projections Customer @ 3 {
    reply
  }
}
"""
    oms_mdl = """
domain oms {
  owner: "oms-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    customerId: ref<customer.CustomerReply @ 3>
  }
}
"""
    workspace = load_workspace_from_sources(
        [
            WorkspaceDocumentSource(path=None, uri="file:///customer.mdl", text=customer_mdl),
            WorkspaceDocumentSource(path=None, uri="file:///oms.mdl", text=oms_mdl),
        ]
    )
    assert workspace.errors == []

    graph = build_browser_graph(workspace, "entity", 1)
    node_ids = {node.id for node in graph.graph.nodes}
    assert any(
        edge.source == "field:oms.Order@1#customerId"
        and edge.target == "projection_version:customer.CustomerReply@3"
        and edge.kind == "references"
        for edge in graph.graph.edges
    )
    dangling = [edge for edge in graph.graph.edges if edge.source not in node_ids or edge.target not in node_ids]
    assert dangling == []
