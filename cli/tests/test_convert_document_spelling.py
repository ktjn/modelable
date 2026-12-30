"""Respell the retired `json` value type as `document` (M02g, D3/D6).

C16 added the `document` keyword for the JSON value domain and left the 2.x
`json` spelling parsing with a `MIGRATE` warning. M07a could not reject it: with
no converter, a rejection would point a workspace at a keyword it had no way to
reach. This is that converter.

The two keywords declare one value domain -- they share a `kind`, every
emitter, signature and compatibility result -- so unlike a representation move
this conversion is verifiably *byte*-identical for every target, with no
signature tolerance at all. The gate says so rather than assuming it.

Only a type position is respelled. `json` also names a mapping target block, a
field, and the retired `@wire(json: ...)` annotation's target; each is a
different grammar rule, and the conversion reads the parse tree rather than the
text, so none of them is touched.
"""

from pathlib import Path

import pytest

from modelable.compiler.workspace import load_workspace
from modelable.refactor.convert_document_spelling import (
    ConvertDocumentSpellingError,
    apply_convert_document_spelling,
    convert_document_spelling,
    discover_json_spellings,
)

_SOURCE = """domain logs {
  owner: "logs-team"

  entity Record @ 1 (additive) {
    @key
    recordId: uuid
    payload: json
    attributes: map<string, json>
    history: array<json>
  }
}
"""

_MAPPED = """domain logs {
  owner: "logs-team"

  entity Record @ 1 (additive) {
    @key
    recordId: uuid
    payload: json
  }

  mapping RecordJson for Record @ 1 {
    json {
      payload as "payload_json"
    }
    rust {
      payload using clickhouse_string
    }
  }
}
"""


def _workspace(root: Path, source: str = _SOURCE) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "logs.mdl").write_text(source, encoding="utf-8")
    return root


def test_discovery_reports_each_file_carrying_the_retired_spelling(tmp_path: Path) -> None:
    root = _workspace(tmp_path)

    found = discover_json_spellings({root / "logs.mdl": _SOURCE})

    assert found == [(root / "logs.mdl", 3)]


def test_discovery_ignores_a_workspace_already_respelled(tmp_path: Path) -> None:
    source = _SOURCE.replace(": json", ": document").replace("<string, json>", "<string, document>")
    source = source.replace("array<json>", "array<document>")
    _workspace(tmp_path, source)

    assert discover_json_spellings({tmp_path / "logs.mdl": source}) == []


def test_every_type_position_is_respelled(tmp_path: Path) -> None:
    root = _workspace(tmp_path)

    result = convert_document_spelling(root)

    candidate = result.changes[root / "logs.mdl"]
    assert "payload: document" in candidate
    assert "map<string, document>" in candidate
    assert "array<document>" in candidate
    assert ": json" not in candidate


def test_a_mapping_target_block_named_json_is_untouched(tmp_path: Path) -> None:
    """`json` names a mapping's target block too. The conversion reads the parse
    tree, so only a type position is a candidate."""
    root = _workspace(tmp_path, _MAPPED)

    result = convert_document_spelling(root)

    candidate = result.changes[root / "logs.mdl"]
    assert "payload: document" in candidate
    assert "    json {" in candidate
    assert "document {" not in candidate


def test_the_conversion_is_byte_identical_for_every_target(tmp_path: Path) -> None:
    """Stronger than the representation conversions' gate: the two keywords are
    one value domain, so no signature tolerance applies and every verified
    target's bytes must match exactly."""
    root = _workspace(tmp_path)

    result = convert_document_spelling(root)

    assert result.verified_targets
    assert result.signature_before == result.signature_after


def test_apply_writes_the_respelling_and_reloads_clean(tmp_path: Path) -> None:
    root = _workspace(tmp_path)

    apply_convert_document_spelling(root)

    written = (root / "logs.mdl").read_text(encoding="utf-8")
    assert ": json" not in written
    assert "payload: document" in written
    assert not load_workspace(root).errors


def test_a_workspace_without_the_spelling_is_refused(tmp_path: Path) -> None:
    source = _SOURCE.replace(": json", ": document").replace("<string, json>", "<string, document>")
    source = source.replace("array<json>", "array<document>")
    root = _workspace(tmp_path, source)

    with pytest.raises(ConvertDocumentSpellingError) as error:
        convert_document_spelling(root)

    assert "nothing to convert" in str(error.value)


def test_migrate_preview_lists_the_respelling(tmp_path: Path) -> None:
    from modelable.refactor.plan_migration import preview_migration

    root = _workspace(tmp_path)

    preview = preview_migration(root)

    entry = next(iter(preview.document_spelling_conversions))
    assert entry.ready, entry.error
    assert entry.files == (root / "logs.mdl",)


def test_migrate_apply_writes_the_respelling(tmp_path: Path) -> None:
    from modelable.refactor.apply_migration import apply_migration
    from modelable.refactor.plan_migration import preview_migration

    root = _workspace(tmp_path)
    preview = preview_migration(root)

    apply_migration(root, accept=[entry.acceptance_key for entry in preview.wire_conversions])

    written = (root / "logs.mdl").read_text(encoding="utf-8")
    assert ": json" not in written
    assert not load_workspace(root).errors
    assert preview.document_spelling_conversions
