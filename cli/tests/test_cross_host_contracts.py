"""Q02 cross-host contracts: exercise an unrelated mapping edit, a breaking
target edit and a semantic change, comparing native and browser results on
the same workspace with fixed allocations and offline inputs (Modelable 3.0
qualification track, D5/D6/D8). Requires equivalent split (native CLI
helpers) and combined (one BrowserCompiler session) outputs, distinct
compatibility outcomes per edit, and that M08a's explain/M09's
workspace.explain agree on the representation-independent semantic
signature regardless of host."""

from __future__ import annotations

from modelable.browser.api import BrowserCompiler
from modelable.browser.dto import BrowserSource
from modelable.compat.checker import check_model_version_compatibility
from modelable.compiler.workspace import WorkspaceDocumentSource, load_workspace_from_sources
from modelable.refactor.explain_declaration import explain_declaration
from modelable.registry.signature import compute_semantic_only_signature

_BASE = """
domain platform {{
  owner: "platform-team"

  entity Widget @ 1 (additive) {{
    @key widgetId: uuid
    legacyStatus: string
    count: int
  }}

  entity Widget @ 2 (additive) {{
    @key widgetId: uuid
    legacyStatus: string
{field_two}
  }}
{mapping}
}}
"""


def _text(field_two: str, mapping: str = "") -> str:
    return _BASE.format(field_two=field_two, mapping=mapping)


def _sources(text: str) -> list[WorkspaceDocumentSource]:
    from pathlib import Path

    return [WorkspaceDocumentSource(path=Path("platform.mdl"), uri="fixture:///platform.mdl", text=text)]


def _browser_sources(text: str) -> tuple[BrowserSource, ...]:
    return (BrowserSource(uri="fixture:///platform.mdl", text=text, version=1),)


def test_unrelated_mapping_edit_is_wire_compatible_with_unchanged_semantic_signature() -> None:
    mapping_text = _text(
        field_two="    count: int",
        mapping="""
  mapping defaults for Widget @ 2 {
    json { count as "item_count" }
  }
""",
    )
    native_workspace = load_workspace_from_sources(_sources(mapping_text))
    report = check_model_version_compatibility(native_workspace.mdl, "platform", "Widget", 1, 2)
    assert report.status == "compatible"
    assert report.changes == []

    signature_with_mapping = compute_semantic_only_signature(native_workspace.semantic_mdl, "platform", "Widget", 2)

    unmapped_text = _text(field_two="    count: int")
    unmapped_workspace = load_workspace_from_sources(_sources(unmapped_text))
    signature_without_mapping = compute_semantic_only_signature(
        unmapped_workspace.semantic_mdl, "platform", "Widget", 2
    )
    assert signature_with_mapping == signature_without_mapping

    native_explanation = explain_declaration(native_workspace, "platform", "Widget", 2, target="json")
    assert native_explanation.semantic_signature == signature_with_mapping
    assert native_explanation.targets[0].fields["count"][0]["name"] == "item_count"

    browser = BrowserCompiler()
    browser.open_workspace(1, _browser_sources(mapping_text))
    browser_compat = browser.compatibility(1)
    assert len(browser_compat.reports) == 1
    assert browser_compat.reports[0].status == "compatible"

    browser_explain = browser.explain(1, "platform", "Widget", 2, "json")
    assert browser_explain.semantic_signature == native_explanation.semantic_signature
    assert {f.field: f.values["name"] for f in browser_explain.targets[0].fields} == {
        field: resolution[0]["name"] for field, resolution in native_explanation.targets[0].fields.items()
    }


def test_breaking_target_edit_is_reported_breaking_by_both_hosts() -> None:
    text = _text(field_two="    description?: string")
    native_workspace = load_workspace_from_sources(_sources(text))
    native_report = check_model_version_compatibility(native_workspace.mdl, "platform", "Widget", 1, 2)
    assert native_report.status == "breaking"
    assert any(change.kind == "removed_field" for change in native_report.changes)

    browser = BrowserCompiler()
    browser.open_workspace(1, _browser_sources(text))
    browser_report = browser.compatibility(1).reports[0]
    assert browser_report.status == "breaking"
    assert any(change.kind == "removed_field" for change in browser_report.changes)


_CONSTRAINT_BASE = """
domain platform {{
  owner: "platform-team"

  entity Widget @ 1 (additive) {{
    @key widgetId: uuid
    legacyStatus: string
    count: int constraint {{ min: 0 }}
  }}

  entity Widget @ 2 (additive) {{
    @key widgetId: uuid
    legacyStatus: string
    count: int constraint {{ min: {bound} }}
  }}
}}
"""


def test_semantic_constraint_change_is_wire_compatible_but_changes_the_semantic_signature() -> None:
    baseline_text = _CONSTRAINT_BASE.format(bound=0)
    loosened_text = _CONSTRAINT_BASE.format(bound=-100)

    baseline_workspace = load_workspace_from_sources(_sources(baseline_text))
    loosened_workspace = load_workspace_from_sources(_sources(loosened_text))

    report = check_model_version_compatibility(loosened_workspace.mdl, "platform", "Widget", 1, 2)
    assert report.status == "compatible"
    assert any(change.kind == "constraint_changed" for change in report.changes)

    baseline_signature = compute_semantic_only_signature(baseline_workspace.semantic_mdl, "platform", "Widget", 2)
    loosened_signature = compute_semantic_only_signature(loosened_workspace.semantic_mdl, "platform", "Widget", 2)
    assert baseline_signature != loosened_signature

    browser = BrowserCompiler()
    browser.open_workspace(1, _browser_sources(loosened_text))
    browser_report = browser.compatibility(1).reports[0]
    assert browser_report.status == report.status
    assert [c.kind for c in browser_report.changes] == [c.kind for c in report.changes]
