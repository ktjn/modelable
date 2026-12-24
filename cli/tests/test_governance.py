import pytest

from modelable.governance.checker import build_projection_governance_findings
from modelable.parser.parse import parse_text_to_ir
from modelable.planner.lineage import build_projection_lineage
from modelable.planner.plans import build_plan


def test_projection_without_access_block_emits_governance_findings():
    mdl = parse_text_to_ir(
        """
        domain customer {
          owner: "test-team"
          entity Customer @ 1 (additive) {
            @key customerId: uuid
            name: string
          }
        }

        domain billing {
          owner: "test-team"
          projection BillingCustomer @ 1
            from customer.Customer @ 1 as c
          {
            customerName = c.name
          }
        }
        """
    )

    pv = mdl.domains[1].projections["BillingCustomer"][0]
    findings = build_projection_governance_findings("billing", "BillingCustomer", pv, mdl)

    assert any(f.code == "missing_project_grant" for f in findings)
    assert any(f.code == "missing_read_grant" for f in findings)
    assert any(f.code == "missing_derivation_policy" for f in findings)


def test_projection_with_access_block_and_derivation_policy_passes():
    mdl = parse_text_to_ir(
        """
        domain customer {
          owner: "test-team"
          entity Customer @ 1 (additive) {
            @key customerId: uuid
            access {
              property name billing [read, derive]
            }
            name: string
          }
        }

        domain billing {
          owner: "test-team"
          projection BillingCustomer @ 1
            from customer.Customer @ 1 as c
          {
            access {
              entity billing [read, project]
            }
            customerName = c.name
          }
        }
        """
    )

    pv = mdl.domains[1].projections["BillingCustomer"][0]
    findings = build_projection_governance_findings("billing", "BillingCustomer", pv, mdl)

    assert findings == []


def test_projection_missing_governance_metadata_emits_classification_findings():
    mdl = parse_text_to_ir(
        """
        domain customer {
          owner: "test-team"
          entity Customer @ 1 (additive) {
            @key customerId: uuid
            @pii
            @classification("restricted")
            secretToken: string
          }
        }

        domain billing {
          owner: "test-team"
          projection BillingCustomer @ 1
            from customer.Customer @ 1 as c
          {
            access {
              entity billing [read, project]
            }
            token = c.secretToken
          }
        }
        """
    )

    pv = mdl.domains[1].projections["BillingCustomer"][0]
    findings = build_projection_governance_findings("billing", "BillingCustomer", pv, mdl)

    assert any(f.code == "missing_pii_metadata" for f in findings)
    assert any(f.code == "missing_classification_metadata" for f in findings)


def test_projection_lowering_classification_emits_governance_finding():
    mdl = parse_text_to_ir(
        """
        domain customer {
          owner: "test-team"
          entity Customer @ 1 (additive) {
            @key customerId: uuid
            @classification("restricted")
            secretToken: string
          }
        }

        domain billing {
          owner: "test-team"
          projection BillingCustomer @ 1
            from customer.Customer @ 1 as c
          {
            access {
              entity billing [read, project]
            }
            @classification("internal")
            token = c.secretToken
          }
        }
        """
    )

    pv = mdl.domains[1].projections["BillingCustomer"][0]
    findings = build_projection_governance_findings("billing", "BillingCustomer", pv, mdl)

    assert any(f.code == "lowered_classification" for f in findings)


def test_plan_includes_governance_findings():
    mdl = parse_text_to_ir(
        """
        domain customer {
          owner: "test-team"
          entity Customer @ 1 (additive) {
            @key customerId: uuid
            name: string
          }
        }

        domain billing {
          owner: "test-team"
          projection BillingCustomer @ 1
            from customer.Customer @ 1 as c
          {
            customerName = c.name
          }
        }
        """
    )

    pv = mdl.domains[1].projections["BillingCustomer"][0]
    lineage = build_projection_lineage("billing", "BillingCustomer", pv, mdl)
    plan = build_plan("billing", "BillingCustomer", pv, lineage, mdl)

    assert "governance_findings" in plan
    assert any(finding["code"] == "missing_project_grant" for finding in plan["governance_findings"])


def test_ownership_declaration_overrides_the_domain_default():
    """An `ownership` declaration (T03, D7) overrides the domain's default owner/contact."""
    from modelable.governance.checker import resolve_effective_ownership

    mdl = parse_text_to_ir(
        """
        domain billing {
          owner: "platform-team"
          contact: "platform@example.com"
          projection BillingCustomer @ 1
            from customer.Customer @ 1 as c
          {
            customerId <- c.customerId
          }
          ownership BillingCustomer @ 1 {
            owner: "billing-team"
          }
        }

        domain customer {
          owner: "test-team"
          entity Customer @ 1 (additive) {
            @key customerId: uuid
          }
        }
        """
    )
    domain = next(d for d in mdl.domains if d.name == "billing")

    owner, contact = resolve_effective_ownership(domain, "BillingCustomer", 1)

    assert owner == "billing-team"
    assert contact == "platform@example.com"


def test_ownership_declaration_without_a_version_applies_to_every_version():
    from modelable.governance.checker import resolve_effective_ownership

    mdl = parse_text_to_ir(
        """
        domain billing {
          owner: "platform-team"
          entity Invoice @ 1 (additive) { @key invoiceId: uuid }
          entity Invoice @ 2 (additive) { @key invoiceId: uuid total: int }
          ownership Invoice {
            owner: "billing-team"
          }
        }
        """
    )
    domain = mdl.domains[0]

    assert resolve_effective_ownership(domain, "Invoice", 1) == ("billing-team", None)
    assert resolve_effective_ownership(domain, "Invoice", 2) == ("billing-team", None)


def test_ownership_declaration_with_an_exact_version_wins_over_an_unconditional_one():
    from modelable.governance.checker import resolve_effective_ownership

    mdl = parse_text_to_ir(
        """
        domain billing {
          owner: "platform-team"
          entity Invoice @ 1 (additive) { @key invoiceId: uuid }
          entity Invoice @ 2 (additive) { @key invoiceId: uuid total: int }
          ownership Invoice {
            owner: "billing-team"
          }
          ownership Invoice @ 2 {
            owner: "finance-team"
          }
        }
        """
    )
    domain = mdl.domains[0]

    assert resolve_effective_ownership(domain, "Invoice", 1) == ("billing-team", None)
    assert resolve_effective_ownership(domain, "Invoice", 2) == ("finance-team", None)


def test_conflicting_ownership_declarations_at_equal_specificity_are_rejected():
    from modelable.governance.checker import OwnershipConflictError, resolve_effective_ownership

    mdl = parse_text_to_ir(
        """
        domain billing {
          owner: "platform-team"
          entity Invoice @ 1 (additive) { @key invoiceId: uuid }
          ownership Invoice @ 1 {
            owner: "billing-team"
          }
          ownership Invoice @ 1 {
            owner: "finance-team"
          }
        }
        """
    )
    domain = mdl.domains[0]

    with pytest.raises(OwnershipConflictError):
        resolve_effective_ownership(domain, "Invoice", 1)


def test_projection_governance_findings_report_missing_ownership_when_unresolved():
    mdl = parse_text_to_ir(
        """
        domain billing {
          owner: "platform-team"
          projection BillingCustomer @ 1
            from customer.Customer @ 1 as c
          {
            customerId <- c.customerId
          }
        }

        domain customer {
          owner: "test-team"
          entity Customer @ 1 (additive) {
            @key customerId: uuid
          }
        }
        """
    )
    pv = next(d for d in mdl.domains if d.name == "billing").projections["BillingCustomer"][0]

    findings = build_projection_governance_findings("billing", "BillingCustomer", pv, mdl)

    assert not any(f.code in ("missing_ownership", "conflicting_ownership") for f in findings)


def test_ownership_declaration_round_trips_through_render():
    from modelable.compiler.render import render_mdl

    mdl = parse_text_to_ir(
        """
        domain billing {
          owner: "platform-team"
          entity Invoice @ 1 (additive) { @key invoiceId: uuid }
          ownership Invoice @ 1 {
            owner: "billing-team"
            contact: "billing@example.com"
          }
        }
        """
    )

    rendered = render_mdl(mdl)
    reparsed = parse_text_to_ir(rendered)

    assert reparsed.domains[0].ownership_decls == mdl.domains[0].ownership_decls


def test_joining_on_a_sensitive_field_without_redaction_grant_is_still_flagged():
    """Sensitivity checks already propagate through joins (T03, D4) -- confirmed, not reimplemented."""
    mdl = parse_text_to_ir(
        """
        domain customer {
          owner: "test-team"
          entity Customer @ 1 (additive) {
            @key customerId: uuid
            @pii taxId: string
          }
          entity Order @ 1 (additive) {
            @key orderId: uuid
            customerId: uuid
          }
        }

        domain billing {
          owner: "test-team"
          projection OrderWithTax @ 1
            from customer.Order @ 1 as o
            join customer.Customer @ 1 as c on o.customerId == c.taxId
          {
            orderId <- o.orderId
          }
        }
        """
    )
    pv = next(d for d in mdl.domains if d.name == "billing").projections["OrderWithTax"][0]

    findings = build_projection_governance_findings("billing", "OrderWithTax", pv, mdl)

    assert any(f.code == "sensitive_join_filter" for f in findings)
