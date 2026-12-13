from __future__ import annotations

from pathlib import Path

from modelable.compiler.workspace import WorkspaceDocumentSource, load_workspace_from_sources
from modelable.governance.checker import build_projection_governance_findings
from modelable.governance.por import build_por_record, build_por_reference, sign_por_record, verify_por_record
from modelable.planner.plans import build_plan_documents


def test_auto_projections_reply_and_event_exclude_pii_and_confidential_by_default() -> None:
    src = WorkspaceDocumentSource(
        path=Path("suppliers.mdl"),
        uri="file:///suppliers.mdl",
        text="""
domain suppliers {
  owner: "vendor-ops"
  entity Supplier @ 1 (additive) {
    @key id: uuid
    code: string
    @pii
    @classification("secret")
    taxId: string
    @pii
    contactEmail: string
    @classification("restricted")
    bankAccount: string
    @classification("internal")
    tierCode: string
  }
  auto projections Supplier @ 1 {
    db
    reply
    event
  }
}
""",
    )
    ws = load_workspace_from_sources([src])
    assert ws.errors == []

    domains = {d.name: d for d in ws.mdl.domains}
    reply_fields = {f.name for f in domains["suppliers"].projections["SupplierReply"][0].fields}
    event_fields = {f.name for f in domains["suppliers"].projections["SupplierEvent"][0].fields}
    db_fields = {f.name for f in domains["suppliers"].projections["SupplierDb"][0].fields}

    assert reply_fields == {"id", "code", "tierCode"}
    assert event_fields == {"id", "code", "tierCode"}
    assert {"taxId", "contactEmail", "bankAccount", "tierCode", "code", "id"}.issubset(db_fields)


def test_computed_projection_omitting_pii_or_secret_blocks_workspace_and_preserves_plan_facts() -> None:
    src = WorkspaceDocumentSource(
        path=Path("sup.mdl"),
        uri="file:///sup.mdl",
        text="""
domain suppliers {
  owner: "vendor-ops"
  entity Supplier @ 1 (additive) {
    @key id: uuid
    @pii
    @classification("secret")
    taxId: string
  }
  projection Hop1Omitted @ 1
    from suppliers.Supplier @ 1 as s
  {
    access {
      entity suppliers [read, project]
    }
    id <- s.id
    maskedTax = s.taxId
  }
}
""",
    )
    ws = load_workspace_from_sources([src])
    assert any(err.code == "GOV" and err.severity == "error" for err in ws.errors)

    plans = build_plan_documents(ws)
    masked = next(f for f in plans[0]["fields"] if f["name"] == "maskedTax")
    assert masked["pii"] is True
    assert masked["classification"] == "secret"


def test_two_hop_projection_laundering_still_fails_validation_and_propagates_plan_facts() -> None:
    src = WorkspaceDocumentSource(
        path=Path("two_hop.mdl"),
        uri="file:///two_hop.mdl",
        text="""
domain suppliers {
  owner: "vendor-ops"
  entity Supplier @ 1 (additive) {
    @key id: uuid
    @pii
    @classification("secret")
    taxId: string
  }
  projection Hop1Omitted @ 1
    from suppliers.Supplier @ 1 as s
  {
    access {
      entity suppliers [read, project]
    }
    id <- s.id
    maskedTax = s.taxId
  }
}

domain analytics {
  owner: "bi-team"
  projection Hop2Public @ 1
    from suppliers.Hop1Omitted @ 1 as h
  {
    access {
      entity analytics [read, project]
    }
    id <- h.id
    exportedTax <- h.maskedTax
  }
}
""",
    )
    ws = load_workspace_from_sources([src])
    gov_errors = [err for err in ws.errors if err.code == "GOV" and err.severity == "error"]
    assert any("Hop2Public" in err.message and "@pii" in err.message for err in gov_errors)
    assert any("Hop2Public" in err.message and "classification" in err.message for err in gov_errors)

    plans = build_plan_documents(ws)
    hop2 = next(p for p in plans if p["projection"] == "Hop2Public")
    exported = next(f for f in hop2["fields"] if f["name"] == "exportedTax")
    assert exported["pii"] is True
    assert exported["classification"] == "secret"


def test_downgraded_classification_blocks_workspace_and_plan_retains_upper_bound() -> None:
    src = WorkspaceDocumentSource(
        path=Path("downgrade.mdl"),
        uri="file:///downgrade.mdl",
        text="""
domain suppliers {
  owner: "vendor-ops"
  entity Supplier @ 1 (additive) {
    @key id: uuid
    @classification("secret")
    taxId: string
  }
  projection DowngradedView @ 1
    from suppliers.Supplier @ 1 as s
  {
    access {
      entity suppliers [read, project]
    }
    id <- s.id
    @classification("open")
    publicTax <- s.taxId
  }
}
""",
    )
    ws = load_workspace_from_sources([src])
    assert any(err.code == "GOV" and err.severity == "error" and "classification" in err.message for err in ws.errors)

    plans = build_plan_documents(ws)
    field = next(f for f in plans[0]["fields"] if f["name"] == "publicTax")
    assert field["classification"] == "secret"


def test_where_clause_filtering_on_sensitive_field_emits_finding_and_blocks_workspace() -> None:
    src = WorkspaceDocumentSource(
        path=Path("where_leak.mdl"),
        uri="file:///where_leak.mdl",
        text="""
domain suppliers {
  owner: "vendor-ops"
  entity Supplier @ 1 (additive) {
    @key id: uuid
    legalName: string
    @pii
    @classification("secret")
    taxId: string
  }
  projection SecretFiltered @ 1
    from suppliers.Supplier @ 1 as s
    where s.taxId == "US-999"
  {
    access {
      entity suppliers [read, project]
    }
    id <- s.id
    legalName <- s.legalName
  }
}
""",
    )
    ws = load_workspace_from_sources([src])
    pv = ws.mdl.domains[0].projections["SecretFiltered"][0]
    findings = build_projection_governance_findings("suppliers", "SecretFiltered", pv, ws.mdl)
    assert any(f.code == "sensitive_where_filter" for f in findings)
    assert any(err.code == "GOV" and err.severity == "error" and "SecretFiltered" in err.message for err in ws.errors)


def test_access_grant_with_mismatched_principal_fails_permission_check() -> None:
    src = WorkspaceDocumentSource(
        path=Path("principal.mdl"),
        uri="file:///principal.mdl",
        text="""
domain customer {
  owner: "c"
  entity Customer @ 1 (additive) {
    @key id: uuid
    name: string
  }
}
domain billing {
  owner: "b"
  projection BillingView @ 1
    from customer.Customer @ 1 as c
  {
    access {
      entity unrelated_team [read, project]
    }
    id <- c.id
    name <- c.name
  }
}
""",
    )
    ws = load_workspace_from_sources([src])
    billing_dom = next(d for d in ws.mdl.domains if d.name == "billing")
    pv = billing_dom.projections["BillingView"][0]
    findings = build_projection_governance_findings("billing", "BillingView", pv, ws.mdl)
    assert any(f.code == "missing_project_grant" for f in findings)
    assert any(f.code == "missing_read_grant" for f in findings)
    assert any(err.code == "GOV" and err.severity == "error" and "BillingView" in err.message for err in ws.errors)


def test_por_marks_unsigned_unverified_and_supports_hmac_sign_verify() -> None:
    ref = build_por_reference("customer.Customer.v1")
    assert ref["verified"] is False

    unsigned = build_por_record("customer.Customer.v1")
    assert unsigned.as_dict()["verified"] is False
    assert verify_por_record(unsigned, b"test-secret") is False

    signed = sign_por_record(unsigned, b"test-secret", issuer="ci-signer", issued_at="2026-12-13T16:00:00Z")
    signed_dict = signed.as_dict()
    assert signed_dict["verified"] is True
    assert isinstance(signed_dict["signature"], str) and len(signed_dict["signature"]) == 64
    assert verify_por_record(signed, b"test-secret") is True
    assert verify_por_record(signed, b"wrong-secret") is False
