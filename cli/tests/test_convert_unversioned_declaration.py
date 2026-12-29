"""An unversioned declaration's inline `@wire` converts too (M02f, D2/D6).

Found by applying the migration to the Observable consumer workspace: 23 of its
declarations converted and 6 annotations were silently left behind, all on
`value` declarations written without a version header --

    @wire(json.fieldCase: "snake_case")
    value NlqTimeRange {

A `model_decl`'s version lives in an optional `model_header`, so such a
declaration is version 0 (the IR default, and what a mapping's `for ... @ 0`
already resolves against, exactly as for a `semantic` declaration). Discovery
required an explicit version and skipped them, so `migrate --preview` reported
nothing to convert while the workspace still carried the annotation -- which
after the retirement means a workspace that neither compiles nor migrates, with
no diagnostic explaining why.
"""

from pathlib import Path

import pytest

from modelable.compiler.workspace import load_workspace
from modelable.refactor.convert_wire import (
    WIRE_CONTRACT_TARGETS,
    apply_convert_wire,
    convert_wire,
    discover_wire_annotations,
)

_SOURCE = """domain nlq {
  owner: "nlq-team"

  @wire(json.fieldCase: "snake_case")
  value NlqTimeRange {
    fromTime: string
    toTime: string
  }

  entity Query @ 1 (additive) {
    @key
    queryId: uuid
    timeRange: NlqTimeRange
  }
}
"""


def _workspace(root: Path, source: str = _SOURCE) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "nlq.mdl").write_text(source, encoding="utf-8")
    return root


def test_discovery_finds_an_unversioned_declaration(tmp_path: Path) -> None:
    _workspace(tmp_path)

    found = discover_wire_annotations({tmp_path / "nlq.mdl": (tmp_path / "nlq.mdl").read_text(encoding="utf-8")})

    assert ("nlq", "NlqTimeRange", 0) in found


def test_an_unversioned_declaration_converts(tmp_path: Path) -> None:
    root = _workspace(tmp_path)

    result = convert_wire(root, "nlq", "NlqTimeRange", 0, targets=WIRE_CONTRACT_TARGETS)

    assert "mapping NlqTimeRangeJson for NlqTimeRange @ 0" in result.changes[root / "nlq.mdl"]
    assert "@wire(" not in result.changes[root / "nlq.mdl"]


def test_the_converted_workspace_loads_clean(tmp_path: Path) -> None:
    root = _workspace(tmp_path)

    apply_convert_wire(root, "nlq", "NlqTimeRange", 0, targets=WIRE_CONTRACT_TARGETS)

    assert not load_workspace(root).errors


@pytest.mark.parametrize("kind", ["value", "event"])
def test_every_headerless_model_kind_is_discovered(tmp_path: Path, kind: str) -> None:
    """`model_header` is optional for every model kind, not just `value`."""
    root = _workspace(tmp_path / kind, _SOURCE.replace("value NlqTimeRange", f"{kind} NlqTimeRange"))

    found = discover_wire_annotations({root / "nlq.mdl": (root / "nlq.mdl").read_text(encoding="utf-8")})

    assert ("nlq", "NlqTimeRange", 0) in found


def test_a_versioned_declaration_still_reports_its_own_version(tmp_path: Path) -> None:
    """The default must not shadow a declared version."""
    source = _SOURCE.replace("value NlqTimeRange {", "value NlqTimeRange @ 3 {")
    root = _workspace(tmp_path / "versioned", source)

    found = discover_wire_annotations({root / "nlq.mdl": (root / "nlq.mdl").read_text(encoding="utf-8")})

    assert ("nlq", "NlqTimeRange", 3) in found
    assert ("nlq", "NlqTimeRange", 0) not in found


def test_nothing_is_left_behind_after_a_full_workspace_migration(tmp_path: Path) -> None:
    """The property the Observable run actually checked: after applying every
    discovered conversion, no annotation remains anywhere in the workspace."""
    from modelable.refactor.apply_migration import apply_migration
    from modelable.refactor.plan_migration import preview_migration

    root = _workspace(tmp_path)
    preview = preview_migration(root)

    apply_migration(root, accept=[entry.acceptance_key for entry in preview.wire_conversions])

    remaining = (root / "nlq.mdl").read_text(encoding="utf-8")
    assert "@wire(" not in remaining
    assert not load_workspace(root).errors


_INERT = """domain nlq {
  owner: "nlq-team"

  @wire(json.fieldCase: "snake_case")
  value NlqFilter {
    field: string
    op: string
    value: string
  }

  entity Query @ 1 (additive) {
    @key
    queryId: uuid
    filter: NlqFilter
  }
}
"""


def test_an_inert_hint_is_removed_without_writing_a_mapping(tmp_path: Path) -> None:
    """Every field's cased name already equals its declared name, so the hint
    changes nothing. The conversion is a deletion: refusing it would leave a
    workspace carrying a rejected annotation the tool declines to remove, which
    is what the Observable run hit on four declarations."""
    root = _workspace(tmp_path / "inert", _INERT)

    result = convert_wire(root, "nlq", "NlqFilter", 0, targets=WIRE_CONTRACT_TARGETS)

    candidate = result.changes[root / "nlq.mdl"]
    assert "@wire(" not in candidate
    assert "mapping" not in candidate
    assert result.mapping.targets == []


def test_an_inert_hint_removal_is_verified_like_any_other_conversion(tmp_path: Path) -> None:
    """Deletion is not a special case in the gate: every contract target's bytes
    are still compared, which is what proves the hint was inert. Nothing needed
    acceptance, and this declaration's legacy signature does not move either --
    a stronger result than the usual conversion, where moving an option out of
    an annotation necessarily changes the 2.x schema identity."""
    root = _workspace(tmp_path / "verified", _INERT)

    result = convert_wire(root, "nlq", "NlqFilter", 0, targets=WIRE_CONTRACT_TARGETS)

    assert result.accepted_difference_artifacts == ()
    assert result.legacy_signature_before == result.legacy_signature_after


def test_the_workspace_loads_clean_after_removing_an_inert_hint(tmp_path: Path) -> None:
    root = _workspace(tmp_path / "applied", _INERT)

    apply_convert_wire(root, "nlq", "NlqFilter", 0, targets=WIRE_CONTRACT_TARGETS)

    assert not load_workspace(root).errors
