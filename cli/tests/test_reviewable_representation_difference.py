"""An intentional representation difference is reviewable, not a refusal (M02e, D6).

M02a's gate requires every verified target's bytes to be identical apart from an
embedded legacy signature or the echoed metadata of the moved hint. One real
conversion cannot satisfy it, and not because anything is wrong:

A source field's `@wire(json: "string")` re-exported by a hand-written
projection reaches that projection's artifact only for `typescript` in 2.x. The
equivalent mapping reaches `csharp`, `go`, `json-schema` and `python` too,
because a projection inherits its source's resolved representation (C21, D1).
The conversion is correct and the widening is the point -- 2.x was inconsistent
across targets -- but it is not byte-identical, so the gate refused it and
`migrate --apply` blocked the whole batch.

The roadmap's own stance on this is "record each intentional difference,
reviewer and decision against the exact comparison; no blanket bypass", which is
what this implements: the difference is reported per artifact, the preview
reports the entry as needing review rather than ready or blocked, and nothing is
written unless an acceptance key bound to that exact artifact list is supplied.
A structural break -- a changed artifact set or changed warnings -- stays a hard
refusal, because it is not a representation difference at all.
"""

from pathlib import Path

import pytest

from modelable.compiler.workspace import load_workspace
from modelable.refactor.apply_migration import MigrationApplyError, UnacceptedDifferenceError, apply_migration
from modelable.refactor.convert_wire import (
    WIRE_CONTRACT_TARGETS,
    ConvertWireError,
    RepresentationDifferenceError,
    convert_wire,
)
from modelable.refactor.plan_migration import preview_migration

_INHERITED = """domain tracing {
  owner: "tracing-team"

  entity Span @ 1 (additive) {
    @key
    spanId: uuid
    @wire(json: "string")
    durationNanos: int
  }

  projection SpanRow @ 1
    from tracing.Span @ 1 as s
  {
    spanId <- s.spanId
    durationNanos <- s.durationNanos
  }
}
"""

_WIDENED_TARGETS = ("csharp", "go", "json-schema", "python")
"""The targets a mapping reaches on the projection and the annotation does not.

Measured from the conversion's own report rather than asserted from reading the
emitters: 2.x propagated the source field's hint to `typescript` alone.
"""


def _workspace(root: Path, source: str = _INHERITED) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "tracing.mdl").write_text(source, encoding="utf-8")
    return root


def test_the_difference_is_refused_by_default(tmp_path: Path) -> None:
    """The gate stays strict unless a decision is supplied: an unreviewed
    difference is never silently converted."""
    root = _workspace(tmp_path)

    with pytest.raises(RepresentationDifferenceError) as error:
        convert_wire(root, "tracing", "Span", 1, targets=WIRE_CONTRACT_TARGETS)

    assert isinstance(error.value, ConvertWireError)
    reported = {artifact.split(":", 1)[0] for artifact in error.value.artifacts}
    assert set(_WIDENED_TARGETS) <= reported


def test_the_difference_names_each_differing_artifact(tmp_path: Path) -> None:
    root = _workspace(tmp_path)

    with pytest.raises(RepresentationDifferenceError) as error:
        convert_wire(root, "tracing", "Span", 1, targets=WIRE_CONTRACT_TARGETS)

    assert "json-schema:tracing.SpanRow@1" in error.value.artifacts
    assert all(":" in artifact for artifact in error.value.artifacts)


def test_an_accepted_difference_converts(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    with pytest.raises(RepresentationDifferenceError) as error:
        convert_wire(root, "tracing", "Span", 1, targets=WIRE_CONTRACT_TARGETS)

    result = convert_wire(
        root, "tracing", "Span", 1, targets=WIRE_CONTRACT_TARGETS, accept_differences=error.value.artifacts
    )

    assert result.accepted_difference_artifacts == error.value.artifacts
    assert "durationNanos using string" in result.changes[root / "tracing.mdl"]


def test_accepting_a_different_artifact_set_still_refuses(tmp_path: Path) -> None:
    """Acceptance is per artifact, so a decision about one target's output can
    never authorise another's."""
    root = _workspace(tmp_path)

    with pytest.raises(RepresentationDifferenceError):
        convert_wire(
            root,
            "tracing",
            "Span",
            1,
            targets=WIRE_CONTRACT_TARGETS,
            accept_differences=("json-schema:tracing.SpanRow@1",),
        )


def test_preview_reports_the_entry_as_needing_review(tmp_path: Path) -> None:
    root = _workspace(tmp_path)

    preview = preview_migration(root)

    entry = next(item for item in preview.wire_conversions if item.declaration == "Span")
    assert entry.ready
    assert entry.review_artifacts
    assert "json-schema:tracing.SpanRow@1" in entry.review_artifacts
    assert entry.acceptance_key


def test_apply_writes_a_reviewed_difference(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    preview = preview_migration(root)

    apply_migration(root, accept=[entry.acceptance_key for entry in preview.wire_conversions])

    written = (root / "tracing.mdl").read_text(encoding="utf-8")
    assert "@wire(" not in written
    assert "durationNanos using string" in written
    assert not load_workspace(root).errors


def test_apply_without_the_key_writes_nothing(tmp_path: Path) -> None:
    root = _workspace(tmp_path)
    original = (root / "tracing.mdl").read_text(encoding="utf-8")

    with pytest.raises((UnacceptedDifferenceError, MigrationApplyError)):
        apply_migration(root, accept=[])

    assert (root / "tracing.mdl").read_text(encoding="utf-8") == original


def test_the_acceptance_key_covers_the_reviewed_artifacts(tmp_path: Path) -> None:
    """A key recorded against one artifact list stops matching when the set of
    differing artifacts changes, the same way it already stops matching when the
    diff or the signature pair changes."""
    from modelable.refactor.plan_migration import acceptance_key

    root = _workspace(tmp_path)
    entry = next(item for item in preview_migration(root).wire_conversions if item.declaration == "Span")

    without_artifacts = acceptance_key("tracing.Span@1", entry.diff_text or "", *[], *[])

    assert entry.acceptance_key != without_artifacts
    with pytest.raises(MigrationApplyError):
        apply_migration(root, accept=[without_artifacts])


def test_a_structural_break_is_still_a_hard_refusal(tmp_path: Path) -> None:
    """Only a content difference is reviewable. A changed artifact set or a
    changed warning is not a representation difference, so no acceptance can
    authorise it."""
    from modelable.refactor import convert_wire as module

    root = _workspace(tmp_path)
    original = module._compare_target_outputs

    def drop_an_artifact(original_workspace, candidate_workspace, **kwargs):  # type: ignore[no-untyped-def]
        original(original_workspace, candidate_workspace, **kwargs)
        raise ConvertWireError("target 'json-schema': artifact set changed")

    module._compare_target_outputs = drop_an_artifact  # type: ignore[assignment]
    try:
        with pytest.raises(ConvertWireError) as error:
            convert_wire(
                root, "tracing", "Span", 1, targets=WIRE_CONTRACT_TARGETS, accept_differences=("json-schema:anything",)
            )
    finally:
        module._compare_target_outputs = original  # type: ignore[assignment]

    assert not isinstance(error.value, RepresentationDifferenceError)
    assert "artifact set changed" in str(error.value)
