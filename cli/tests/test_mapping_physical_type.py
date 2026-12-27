"""A storage mapping carries a field's physical type (D7, C17).

D7 says storage mappings carry "table and column names, physical types, indexes
and database settings". Names arrived with T13. This is the physical type: the
destination that `@wire(postgres.type: ...)` has to move to before the inline
annotation can retire, and the gap M07a recorded as the reason `@wire` is still
only a warning.

`using` cannot carry it. `using` is a closed per-value-family vocabulary --
`number`, `string`, `iso8601` -- while a physical type is an open string the
target understands (`NUMERIC(12, 2)`, `INTERVAL`), so it gets its own clause and
reuses the emitter's existing safety validation rather than trusting the author.

Found while building this: `@wire(postgres.type: ...)` emits correctly but is
*not valid source*. `postgres` is absent from `_VALID_WIRE_TARGETS`, so the
annotation reports "unknown wire target" while the emitter happily reads it --
a feature with a passing test
(`test_postgres_duration_preserves_iso_wire_text_with_native_override`) that
`modelable validate` rejects. The mapping clause is the first valid way to
declare a Postgres physical type.
"""

from pathlib import Path

import pytest

from modelable.compiler.render import render_mdl
from modelable.compiler.workspace import load_workspace
from modelable.emitters.sql import emit_sql

_MAPPED = """domain billing {
  owner: "billing-team"

  entity Invoice @ 1 (additive) {
    @key
    invoiceId: uuid
    periodLength: int
  }

  auto projections Invoice @ 1 {
    db
  }

  mapping Storage for billing.Invoice @ 1 {
    sql-postgres {
      periodLength type "INTERVAL"
    }
  }
}
"""

_LEGACY = """domain billing {
  owner: "billing-team"

  entity Invoice @ 1 (additive) {
    @key
    invoiceId: uuid
    @wire(postgres.type: "INTERVAL")
    periodLength: int
  }

  auto projections Invoice @ 1 {
    db
  }
}
"""


def _ddl(root: Path, source: str, *, expect_valid: bool = True) -> str:
    root.mkdir(parents=True, exist_ok=True)
    (root / "billing.mdl").write_text(source, encoding="utf-8")
    workspace = load_workspace(root)
    if expect_valid:
        assert not [d for d in workspace.errors if d.severity == "error"], workspace.errors
    return "\n".join(artifact.content for artifact in emit_sql(workspace, Path("preview"), "postgres"))


def test_a_mapped_physical_type_reaches_the_generated_ddl(tmp_path: Path) -> None:
    ddl = _ddl(tmp_path, _MAPPED)

    assert "INTERVAL" in ddl


def test_a_mapped_physical_type_matches_the_legacy_wire_hint(tmp_path: Path) -> None:
    """The equivalence that makes retiring the annotation possible: the mapping
    produces exactly what `@wire(postgres.type: ...)` produced in the emitter."""
    mapped = _ddl(tmp_path / "mapped", _MAPPED)
    legacy = _ddl(tmp_path / "legacy", _LEGACY, expect_valid=False)

    assert mapped == legacy


def test_the_legacy_postgres_hint_is_not_valid_source(tmp_path: Path) -> None:
    """Recorded, not fixed here: `postgres` is not a valid wire target, so the
    annotation the emitter reads is rejected by validation. The mapping clause
    is the first valid way to declare a Postgres physical type."""
    (tmp_path / "billing.mdl").write_text(_LEGACY, encoding="utf-8")

    errors = [d.message for d in load_workspace(tmp_path).errors if d.severity == "error"]

    assert any("unknown wire target 'postgres'" in message for message in errors)


def test_a_mapped_physical_type_needs_no_wire_annotation_at_all(tmp_path: Path) -> None:
    (tmp_path / "billing.mdl").write_text(_MAPPED, encoding="utf-8")

    assert [d for d in load_workspace(tmp_path).errors if d.severity == "error"] == []


def test_a_mapping_physical_type_round_trips_through_render(tmp_path: Path) -> None:
    (tmp_path / "billing.mdl").write_text(_MAPPED, encoding="utf-8")
    workspace = load_workspace(tmp_path)

    rendered = render_mdl(workspace.sources[0].mdl)

    assert 'periodLength type "INTERVAL"' in rendered
    assert render_mdl(load_workspace(tmp_path).sources[0].mdl) == rendered


def test_an_unsafe_physical_type_is_rejected(tmp_path: Path) -> None:
    """The emitter already refused an unsafe `@wire` override; a mapping must
    not be a way around it -- the string reaches generated DDL."""
    source = _MAPPED.replace('type "INTERVAL"', 'type "TEXT; DROP TABLE users"')
    (tmp_path / "billing.mdl").write_text(source, encoding="utf-8")

    errors = [d.message for d in load_workspace(tmp_path).errors if d.severity == "error"]

    assert any("unsafe" in message.lower() for message in errors)


def test_a_mapping_physical_type_overrides_the_legacy_hint(tmp_path: Path) -> None:
    source = _LEGACY.replace(
        "  auto projections Invoice @ 1 {",
        "  mapping Storage for billing.Invoice @ 1 {\n"
        "    sql-postgres {\n"
        '      periodLength type "BIGINT"\n'
        "    }\n"
        "  }\n\n"
        "  auto projections Invoice @ 1 {",
    )

    ddl = _ddl(tmp_path, source, expect_valid=False)

    assert "BIGINT" in ddl
    assert "INTERVAL" not in ddl


def test_a_field_without_a_mapped_type_keeps_its_derived_type(tmp_path: Path) -> None:
    ddl = _ddl(tmp_path, _MAPPED)

    # invoiceId carries no mapping entry, so its uuid derivation is untouched.
    assert "UUID" in ddl.upper()


@pytest.mark.parametrize("physical", ["NUMERIC(12, 2)", "INTERVAL", "TIMESTAMPTZ"])
def test_representative_physical_types_are_accepted(tmp_path: Path, physical: str) -> None:
    ddl = _ddl(tmp_path, _MAPPED.replace('type "INTERVAL"', f'type "{physical}"'))

    assert physical in ddl
