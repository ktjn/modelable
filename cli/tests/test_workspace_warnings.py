from pathlib import Path

from helpers import legacy_intake_errors

from modelable.compiler.workspace import WorkspaceDocumentSource, load_workspace_from_sources


def test_deferred_syntax_produces_workspace_warning_not_error():
    source = WorkspaceDocumentSource(
        path=Path("orders.mdl"),
        uri="file:///orders.mdl",
        text="""
        domain orders {
          owner: "test-team"
          entity Order @ 1 (additive) {
            @key orderId: uuid
          }
          projection OrderView @ 1 from orders.Order @ 1 as o {
            orderId <- o.orderId
            materialisation {
              strategy: incremental
            }
          }
        }
        """,
    )

    workspace = load_workspace_from_sources([source])

    assert not legacy_intake_errors(workspace)
    assert len(workspace.warnings) == 1
    assert workspace.warnings[0].code == "DEFERRED"
    assert workspace.warnings[0].severity == "warning"
    assert workspace.sources[0].warnings == workspace.warnings


def test_no_deferred_syntax_produces_no_workspace_warnings():
    source = WorkspaceDocumentSource(
        path=Path("orders.mdl"),
        uri="file:///orders.mdl",
        text="""
        domain orders {
          owner: "test-team"
          entity Order @ 1 (additive) {
            @key orderId: uuid
          }
        }
        """,
    )

    workspace = load_workspace_from_sources([source])

    assert workspace.warnings == []
    assert workspace.sources[0].warnings == []


def test_inline_wire_annotation_is_rejected_with_location():
    source = WorkspaceDocumentSource(
        path=Path("orders.mdl"),
        uri="file:///orders.mdl",
        text="""
        domain orders {
          owner: "test-team"
          @wire(json.fieldCase: "snake_case")
          entity Order @ 1 (additive) {
            @key orderId: uuid
            status: string
          }
        }
        """,
    )

    workspace = load_workspace_from_sources([source])

    rejections = [e for e in workspace.errors if e.code == "MIGRATE"]
    assert len(rejections) == 1
    assert rejections[0].severity == "error"
    assert "@wire" in rejections[0].message
    assert "mapping" in rejections[0].message
    assert "modelable migrate" in rejections[0].message
    assert rejections[0].line is not None
    assert not [w for w in workspace.warnings if w.code == "MIGRATE"]


def test_generate_block_is_rejected():
    source = WorkspaceDocumentSource(
        path=Path("orders.mdl"),
        uri="file:///orders.mdl",
        text="""
        domain orders {
          owner: "test-team"
          generate {
            typescript
          }
          entity Order @ 1 (additive) {
            @key orderId: uuid
          }
        }
        """,
    )

    workspace = load_workspace_from_sources([source])

    rejections = [e for e in workspace.errors if e.code == "MIGRATE"]
    assert len(rejections) == 1
    assert "generate" in rejections[0].message
    assert "[generate]" in rejections[0].message
    assert "modelable migrate" in rejections[0].message
    assert not [w for w in workspace.warnings if w.code == "MIGRATE"]


def test_custom_annotation_is_rejected():
    source = WorkspaceDocumentSource(
        path=Path("orders.mdl"),
        uri="file:///orders.mdl",
        text="""
        domain orders {
          owner: "test-team"
          entity Order @ 1 (additive) {
            @key orderId: uuid
            @custom("legacy")
            note: string
          }
        }
        """,
    )

    workspace = load_workspace_from_sources([source])

    rejections = [e for e in workspace.errors if e.code == "MIGRATE"]
    assert len(rejections) == 1
    assert "@custom" in rejections[0].message
    assert "facet" in rejections[0].message
    assert not [w for w in workspace.warnings if w.code == "MIGRATE"]


def test_reservation_block_produces_migration_warning():
    source = WorkspaceDocumentSource(
        path=Path("orders.mdl"),
        uri="file:///orders.mdl",
        text="""
        domain orders {
          owner: "test-team"
          entity Order @ 1 (additive) {
            @key orderId: uuid
            reserved protobuf {
              numbers: [1, 2]
            }
          }
        }
        """,
    )

    workspace = load_workspace_from_sources([source])

    migrate_warnings = [w for w in workspace.warnings if w.code == "MIGRATE"]
    assert len(migrate_warnings) == 1
    assert "reserved protobuf" in migrate_warnings[0].message


def test_ordinary_model_produces_no_migration_warnings():
    source = WorkspaceDocumentSource(
        path=Path("orders.mdl"),
        uri="file:///orders.mdl",
        text="""
        domain orders {
          owner: "test-team"
          entity Order @ 1 (additive) {
            @key orderId: uuid
          }
        }
        """,
    )

    workspace = load_workspace_from_sources([source])

    assert [w for w in workspace.warnings if w.code == "MIGRATE"] == []


def test_migration_warning_survives_cached_source_reload():
    text = """
    domain orders {
      owner: "test-team"
      entity Order @ 1 (additive) {
        @key orderId: uuid
      }
      entity Shipment @ 1 (additive) {
        @key shipmentId: uuid
        reserved protobuf {
          numbers: [7]
          names: ["legacy"]
        }
      }
    }
    """
    source = WorkspaceDocumentSource(path=Path("orders.mdl"), uri="file:///orders.mdl", text=text)

    cold = load_workspace_from_sources([source])
    cold_migrate = [w for w in cold.warnings if w.code == "MIGRATE"]
    assert len(cold_migrate) == 1

    cached_sources = {cold.sources[0].uri: cold.sources[0]}
    warm = load_workspace_from_sources([source], cached_sources=cached_sources)
    warm_migrate = [w for w in warm.warnings if w.code == "MIGRATE"]

    assert warm_migrate == cold_migrate
