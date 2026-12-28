from __future__ import annotations

from modelable.compiler.workspace import WorkspaceDocumentSource, load_workspace_from_sources
from modelable.planner.plans import attach_target_representations, build_plan_documents, build_target_representation


def test_plan_v1_projects_normalized_facets_without_overlay_metadata() -> None:
    """Bypassing normalized workspace facets would lose typed facts or leak target overlay fields."""
    workspace = load_workspace_from_sources(
        [
            WorkspaceDocumentSource(
                path=None,
                uri="memory://facet-plan.mdl",
                text="""
domain orders {
  owner: "test-team"
  entity Order @ 1 (additive) {
    @key id: uuid
    customerId: string
  }
  projection OrderView @ 1
    from orders.Order @ 1 as order
  {
    customerId <- order.customerId
  }
}
""",
            )
        ],
        facets_document={
            "$schema": "modelable.facets/v1",
            "schemas": [
                {
                    "identity": "org.example/jurisdiction@1",
                    "value_schema": {"type": "string"},
                    "allowed_subjects": ["declaration", "field"],
                    "propagation": "inherit",
                },
                {
                    "identity": "org.example/retention-class@1",
                    "value_schema": {"type": "string", "enum": ["regulated"]},
                    "allowed_subjects": ["field", "projection_field"],
                    "propagation": "project",
                },
            ],
            "facets": [
                {
                    "identity": "org.example/jurisdiction@1",
                    "value": "SE",
                    "subject": "declaration:orders.Order@1",
                    "propagation": "inherit",
                },
                {
                    "identity": "org.example/retention-class@1",
                    "value": "regulated",
                    "subject": "field:orders.Order@1#customerId",
                    "propagation": "project",
                },
            ],
        },
    )
    assert workspace.errors == []

    plan = build_plan_documents(workspace)[0]
    source = plan["source"]
    source_customer_id = source["resolved"]["fields"][1]
    projected_customer_id = plan["fields"][0]

    assert [facet["identity"] for facet in source["facets"]] == ["org.example/jurisdiction@1"]
    assert [facet["identity"] for facet in source_customer_id["facets"]] == [
        "org.example/jurisdiction@1",
        "org.example/retention-class@1",
    ]
    assert [facet["identity"] for facet in projected_customer_id["facets"]] == [
        "org.example/retention-class@1",
    ]
    assert all(
        set(facet) <= {"identity", "value", "subject", "propagation", "source", "interpretation"}
        for facet in projected_customer_id["facets"]
    )


def test_attach_target_representations_adds_the_resolved_mapping_fingerprint():
    """A plan's target_representations must reflect the resolved mapping, not raw MDL (C14, D8)."""
    workspace = load_workspace_from_sources(
        [
            WorkspaceDocumentSource(
                path=None,
                uri="memory://target-representations.mdl",
                text="""
domain orders {
  owner: "test-team"
  entity Order @ 1 (additive) {
    @key id: uuid
    customerId: string
  }
  projection OrderView @ 1
    from orders.Order @ 1 as order
  {
    customerId <- order.customerId
  }
  mapping Legacy @ 1 for OrderView @ 1 {
    json { customerId as "customer_id" }
  }
}
""",
            )
        ]
    )
    assert workspace.errors == []

    plan = build_plan_documents(workspace)[0]
    representation = build_target_representation(
        workspace.mdl, "orders", "OrderView", 1, "json", mapping_selection="Legacy"
    )
    enriched = attach_target_representations(plan, [representation])

    assert enriched["target_representations"] == [representation]
    # C23 populates the sidecar during plan building, so the entry is present
    # before this call; what `attach_target_representations` adds is an explicit
    # set, here carrying a mapping selection the build-time default has none of.
    assert plan["target_representations"][0]["mapping_selection"] is None
    assert representation["mapping_selection"] == "Legacy"


def test_combined_and_split_domain_layouts_yield_equivalent_field_representations():
    """Whether a model lives in the same domain as its projection/mapping, or in a
    separate domain referenced by qualified name, must not change the effective
    resolved field representation (C15, D8). A domain's declarations cannot be
    split across multiple source files (workspace.py rejects a repeated domain
    name as a duplicate), so "split" here is split-by-domain, not split-by-file."""
    combined = load_workspace_from_sources(
        [
            WorkspaceDocumentSource(
                path=None,
                uri="memory://combined.mdl",
                text="""
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) { @key orderId: uuid customerName: string }
  projection OrderView @ 1 from orders.Order @ 1 as o {
    customerName <- o.customerName
  }
  mapping Legacy @ 1 for OrderView @ 1 {
    json { customerName as "customer_name" }
  }
}
""",
            )
        ]
    )
    split = load_workspace_from_sources(
        [
            WorkspaceDocumentSource(
                path=None,
                uri="memory://split.mdl",
                text="""
domain catalog {
  owner: "catalog-team"
  entity Order @ 1 (additive) { @key orderId: uuid customerName: string }
}
domain orders {
  owner: "orders-team"
  projection OrderView @ 1 from catalog.Order @ 1 as o {
    customerName <- o.customerName
  }
  mapping Legacy @ 1 for OrderView @ 1 {
    json { customerName as "customer_name" }
  }
}
""",
            )
        ]
    )
    assert combined.errors == []
    assert split.errors == []

    combined_field = next(
        field for field in build_plan_documents(combined)[0]["fields"] if field["name"] == "customerName"
    )
    split_field = next(field for field in build_plan_documents(split)[0]["fields"] if field["name"] == "customerName")
    assert combined_field["type"] == split_field["type"]
    assert combined_field["optional"] == split_field["optional"]
    assert combined_field["nullable"] == split_field["nullable"]

    combined_representation = build_target_representation(
        combined.mdl, "orders", "OrderView", 1, "json", mapping_selection="Legacy"
    )
    split_representation = build_target_representation(
        split.mdl, "orders", "OrderView", 1, "json", mapping_selection="Legacy"
    )
    assert combined_representation == split_representation
