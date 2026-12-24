from __future__ import annotations

import json

from click.testing import CliRunner

from modelable.cli import cli
from modelable.compiler.workspace import load_workspace
from modelable.emitters.openlineage import emit_openlineage
from modelable.planner.plans import build_plan_documents
from modelable.planner.protocol import PLAN_V1_SCHEMA


def test_openlineage_emitter_requests_v1_plan_documents(monkeypatch, tmp_path):
    source = """
domain customer {
  owner: "customer-team"
  entity Customer @ 1 (additive) { @key customerId: uuid }
  projection CustomerSummary @ 1 from customer.Customer @ 1 as c { customerId <- c.customerId }
}
"""
    (tmp_path / "customer.mdl").write_text(source, encoding="utf-8")
    workspace = load_workspace(tmp_path)
    observed: list[dict[str, str]] = []

    def observe_plan_request(workspace, **kwargs):
        observed.append(kwargs)
        return build_plan_documents(workspace, **kwargs)

    monkeypatch.setattr("modelable.emitters.openlineage.build_plan_documents", observe_plan_request)

    emit_openlineage(workspace, tmp_path / "out")

    assert observed == [{"schema": PLAN_V1_SCHEMA}]


def test_emit_openlineage_projection_event_with_column_lineage(tmp_path):
    (tmp_path / "customer.mdl").write_text(
        """
domain customer {
  owner: "customer-team"
  description: "Manage customers and accounts"

  entity Customer @ 1 (additive) {
    @key customerId: uuid
    @pii
    @classification("confidential")
    email: string
    name: string
  }

  projection CustomerSummary @ 1
    from customer.Customer @ 1 as c
  {
    customerId <- c.customerId
    name <- c.name
    email <- c.email
    displayName = c.name
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = emit_openlineage(workspace, tmp_path / "out")

    projection_art = next(art for art in artifacts if art.ref == "customer.CustomerSummary@1")
    assert projection_art.target == "openlineage"
    assert projection_art.artifact_id == "customer.CustomerSummary.v1"
    assert projection_art.path == tmp_path / "out" / "customer.CustomerSummary.v1.openlineage.json"

    event = projection_art.content
    assert event["eventType"] == "COMPLETE"
    assert event["producer"] == "https://github.com/ktjn/modelable"
    assert event["schemaURL"] == "https://openlineage.io/spec/1-0-5/OpenLineage.json#/definitions/RunEvent"
    assert event["job"] == {
        "namespace": "modelable://customer",
        "name": "compile/customer.CustomerSummary.v1",
    }
    assert event["run"]["runId"] == "modelable-customer-CustomerSummary-v1"
    assert event["inputs"] == [
        {
            "namespace": "modelable://customer",
            "name": "customer.Customer.v1",
            "facets": {
                "schema": {
                    "_producer": "https://github.com/ktjn/modelable",
                    "_schemaURL": "https://openlineage.io/spec/facets/1-1-1/SchemaDatasetFacet.json",
                    "fields": [
                        {"name": "customerId", "type": "uuid"},
                        {"name": "email", "type": "string", "description": "classification=confidential; pii=true"},
                        {"name": "name", "type": "string"},
                    ],
                }
            },
        }
    ]

    output = event["outputs"][0]
    assert output["namespace"] == "modelable://customer"
    assert output["name"] == "customer.CustomerSummary.v1"
    assert output["facets"]["schema"]["fields"] == [
        {"name": "customerId", "type": "uuid"},
        {"name": "name", "type": "string"},
        {"name": "email", "type": "string", "description": "classification=confidential; pii=true"},
        {"name": "displayName", "type": "string"},
    ]
    assert output["facets"]["columnLineage"] == {
        "_producer": "https://github.com/ktjn/modelable",
        "_schemaURL": "https://openlineage.io/spec/facets/1-2-0/ColumnLineageDatasetFacet.json",
        "fields": {
            "customerId": {
                "inputFields": [
                    {"namespace": "modelable://customer", "name": "customer.Customer.v1", "field": "customerId"}
                ]
            },
            "name": {
                "inputFields": [{"namespace": "modelable://customer", "name": "customer.Customer.v1", "field": "name"}]
            },
            "email": {
                "inputFields": [{"namespace": "modelable://customer", "name": "customer.Customer.v1", "field": "email"}]
            },
            "displayName": {
                "inputFields": [{"namespace": "modelable://customer", "name": "customer.Customer.v1", "field": "name"}],
                "transformationDescription": "c.name",
                "transformationType": "TRANSFORMATION",
            },
        },
    }


def test_chained_projection_column_lineage_connects_to_ultimate_source(tmp_path):
    """A field sourced through a chained projection (a projection sourced from
    another projection) must still resolve its column-lineage input, since the
    plan's own `lineage` list already carries the fully-resolved ultimate
    source path (T02) -- even though that dataset is never one of this plan's
    own direct `source`/`joins` relations (T18)."""
    (tmp_path / "model.mdl").write_text(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) { @key orderId: uuid total: int }
  projection OrderBase @ 1 from orders.Order @ 1 as o {
    orderId <- o.orderId
    total <- o.total
  }
  projection OrderChained @ 1 from orders.OrderBase @ 1 as b {
    orderId <- b.orderId
    total <- b.total
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = emit_openlineage(workspace, tmp_path / "out")

    chained = next(a for a in artifacts if a.ref == "orders.OrderChained@1")
    lineage_fields = chained.content["outputs"][0]["facets"]["columnLineage"]["fields"]

    assert lineage_fields["orderId"]["inputFields"] == [
        {"namespace": "modelable://orders", "name": "orders.Order.v1", "field": "orderId"}
    ]
    assert lineage_fields["total"]["inputFields"] == [
        {"namespace": "modelable://orders", "name": "orders.Order.v1", "field": "total"}
    ]


def test_compile_openlineage_writes_json_artifact(tmp_path):
    mdl = tmp_path / "customer.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "customer-team"

  entity Customer @ 1 (additive) {
    @key customerId: uuid
    email?: string
  }
}
""",
        encoding="utf-8",
    )

    out = tmp_path / "dist"
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        result = runner.invoke(cli, ["compile", str(mdl), "--target", "openlineage", "--out", str(out)])

    assert result.exit_code == 0, result.output
    artifact = out / "customer.Customer.v1.openlineage.json"
    assert artifact.exists()
    event = json.loads(artifact.read_text(encoding="utf-8"))
    assert event["outputs"][0]["name"] == "customer.Customer.v1"
