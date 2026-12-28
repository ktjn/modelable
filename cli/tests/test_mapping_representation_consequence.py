"""A mapping's representation change is a compatibility consequence (C26, D5).

Two published versions of one projection that differ only in how a field is
represented for a target have always reported a breaking `wire` consequence --
through `modelable impact`, `modelable diff` and the registry snapshot diff.
That comparison reads inline `@wire` annotations only (`compat.diff._compare_wire`),
so with the annotation rejected the dimension would have no authoring route
left: a representation change expressed as a `mapping` would be reported as no
change at all.

C13 built the representation comparison itself and deliberately deferred wiring
it into any report. This closes that deferral for the one surface the retirement
would otherwise orphan: the same declaration's representation resolved at two
versions, compared through `check_projection_version_compatibility` so every
existing consumer of it follows.
"""

import json
from pathlib import Path

from click.testing import CliRunner

from modelable.cli import cli
from modelable.compat.checker import check_projection_version_compatibility
from modelable.compiler.workspace import load_workspace

_MAPPED = """domain orders {
  owner: "orders-team"

  entity Order @ 1 (additive) {
    @key
    orderId: int
      constraint { min: 0, max: 2147483647 }
  }

  projection OrderView @ 1 from orders.Order @ 1 as o {
    orderId <- o.orderId
  }

  projection OrderView @ 2 from orders.Order @ 1 as o {
    orderId <- o.orderId
  }

  mapping First for orders.OrderView @ 1 {
    rust {
      orderId type "u32"
    }
  }

  mapping Second for orders.OrderView @ 2 {
    rust {
      orderId type "u64"
    }
  }
}
"""

_UNMAPPED = _MAPPED[: _MAPPED.index("  mapping First")] + "}\n"


def _report(root: Path, source: str):
    root.mkdir(parents=True, exist_ok=True)
    path = root / "orders.mdl"
    path.write_text(source, encoding="utf-8")
    workspace = load_workspace(path)
    assert not workspace.errors, workspace.errors
    return check_projection_version_compatibility(workspace.sources[0].mdl, "orders", "OrderView", 1, 2)


def test_a_changed_mapped_representation_is_breaking(tmp_path: Path) -> None:
    report = _report(tmp_path, _MAPPED)

    assert report.status == "breaking"
    assert [change.kind for change in report.changes if change.dimension == "wire"] == ["wire_hint_changed"]
    assert any("representation for 'rust' changed" in change.message for change in report.changes)


def test_a_workspace_without_mappings_reports_no_representation_change(tmp_path: Path) -> None:
    report = _report(tmp_path, _UNMAPPED)

    assert [change for change in report.changes if change.dimension == "wire"] == []
    assert report.status == "compatible"


def test_an_added_mapped_representation_is_compatible(tmp_path: Path) -> None:
    source = _MAPPED.replace(
        """  mapping First for orders.OrderView @ 1 {
    rust {
      orderId type "u32"
    }
  }

""",
        "",
    )

    report = _report(tmp_path / "added", source)

    assert [change.kind for change in report.changes if change.dimension == "wire"] == ["wire_hint_added"]
    assert report.status == "compatible"


def test_a_removed_mapped_representation_is_compatible(tmp_path: Path) -> None:
    source = _MAPPED.replace(
        """
  mapping Second for orders.OrderView @ 2 {
    rust {
      orderId type "u64"
    }
  }
""",
        "",
    )

    report = _report(tmp_path / "removed", source)

    assert [change.kind for change in report.changes if change.dimension == "wire"] == ["wire_hint_removed"]
    assert report.status == "compatible"


def test_a_renamed_mapped_field_is_a_representation_change(tmp_path: Path) -> None:
    source = _MAPPED.replace('orderId type "u64"', 'orderId as "order_id"').replace(
        'orderId type "u32"', 'orderId as "legacy_order_id"'
    )

    report = _report(tmp_path / "renamed", source)

    assert [change.kind for change in report.changes if change.dimension == "wire"] == ["wire_hint_changed"]


def test_impact_reports_the_mapped_representation_consequence(tmp_path: Path) -> None:
    source = tmp_path / "orders.mdl"
    source.write_text(_MAPPED, encoding="utf-8")

    result = CliRunner().invoke(
        cli,
        [
            "impact",
            "--from",
            "orders.OrderView@1",
            "--to",
            "orders.OrderView@2",
            "--path",
            str(source),
            "--format",
            "json",
        ],
    )

    assert result.exit_code == 1, result.output
    payload = json.loads(result.output)
    assert {
        "action": "breaking",
        "causal_path": [
            "orders.OrderView@1",
            "orders.OrderView@2",
            "wire:orders.OrderView:wire_hint_changed",
        ],
        "reason": "field 'orderId' representation for 'rust' changed",
        "status": "breaking",
        "subject": "wire:orders.OrderView:wire_hint_changed",
    } in payload["consequences"]
