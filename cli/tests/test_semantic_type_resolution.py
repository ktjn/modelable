import pytest
from helpers import legacy_intake_errors

from modelable.parser.parse import parse_text_to_ir
from modelable.registry.resolver import (
    ResolvedDeclaration,
    ResolvedDeclarationView,
    resolve_enum_type_ref,
    resolve_named_declaration,
    resolve_semantic_type_ref,
)
from modelable.registry.signature import compute_version_signature
from modelable.registry.snapshot import _dependencies


def test_bare_name_resolves_in_current_domain_first():
    mdl = parse_text_to_ir("""
    domain orders {
      owner: "test-team"
      semantic Id: uuid
    }
    domain billing {
      owner: "test-team"
      semantic Id: string
    }
    """)

    domain_name, decl = resolve_semantic_type_ref(mdl, "billing", "Id")

    # billing's own Id (string), not orders' Id (uuid) — if workspace-wide
    # fallback had run instead of domain-local shadowing, this would have
    # raised LookupError for ambiguity between orders.Id and billing.Id.
    assert domain_name == "billing"
    assert decl.name == "Id"
    assert decl.underlying.kind == "string"


def test_qualified_name_resolves_across_domains():
    mdl = parse_text_to_ir("""
    domain orders {
      owner: "test-team"
      semantic Id: uuid
    }
    domain billing {
      owner: "test-team"
      semantic Id: string
    }
    """)

    domain_name, decl = resolve_semantic_type_ref(mdl, "billing", "orders.Id")

    assert domain_name == "orders"
    assert decl.name == "Id"


def test_bare_name_falls_back_to_workspace_when_current_domain_has_no_match():
    mdl = parse_text_to_ir("""
    domain orders {
      owner: "test-team"
      semantic Id: uuid
    }
    domain billing {
      owner: "test-team"
      entity Invoice @ 1 (additive) {
        @key invoiceId: uuid
      }
    }
    """)

    domain_name, decl = resolve_semantic_type_ref(mdl, "billing", "Id")

    assert domain_name == "orders"
    assert decl.name == "Id"


def test_ambiguous_bare_reference_is_an_error():
    mdl = parse_text_to_ir("""
    domain alpha {
      owner: "test-team"
      semantic SharedId: uuid
    }
    domain beta {
      owner: "test-team"
      semantic SharedId: string
    }
    domain consumer {
      owner: "test-team"
      entity Event @ 1 (additive) {
        @key eventId: uuid
      }
    }
    """)

    with pytest.raises(
        LookupError, match=r"ambiguous semantic type 'SharedId'; candidates: alpha\.SharedId, beta\.SharedId"
    ):
        resolve_semantic_type_ref(mdl, "consumer", "SharedId")


def test_unknown_bare_name_is_an_error():
    mdl = parse_text_to_ir("""
    domain orders {
      owner: "test-team"
      semantic Id: uuid
    }
    """)

    with pytest.raises(LookupError, match="unknown semantic type 'DoesNotExist'"):
        resolve_semantic_type_ref(mdl, "orders", "DoesNotExist")


def test_qualified_reference_to_unknown_domain_is_an_error():
    mdl = parse_text_to_ir("""
    domain orders {
      owner: "test-team"
      semantic Id: uuid
    }
    """)

    with pytest.raises(LookupError, match="unknown domain 'nope'"):
        resolve_semantic_type_ref(mdl, "orders", "nope.Id")


def test_qualified_reference_to_unknown_name_in_known_domain_is_an_error():
    mdl = parse_text_to_ir("""
    domain orders {
      owner: "test-team"
      semantic Id: uuid
    }
    """)

    with pytest.raises(LookupError, match=r"unknown semantic type 'orders\.DoesNotExist'"):
        resolve_semantic_type_ref(mdl, "orders", "orders.DoesNotExist")


def test_enum_type_reference_resolves_projection_and_exact_version():
    mdl = parse_text_to_ir("""
    domain orders {
      owner: "test-team"
      semantic OrderStatus @ 1 (additive): enum(pending, paid)
      enum projection PublicStatus @ 1 (additive)
        from OrderStatus @ 1
        pick(paid)
      enum projection PublicStatus @ 2 (additive)
        from OrderStatus @ 1
        pick(pending, paid)
    }
    """)

    domain_name, decl = resolve_enum_type_ref(mdl, "orders", "PublicStatus", exact_version=1)

    assert domain_name == "orders"
    assert decl.name == "PublicStatus"
    assert decl.version == 1


def test_named_declaration_view_unifies_semantic_and_enum_projection_identity():
    mdl = parse_text_to_ir("""
    domain orders {
      owner: "test-team"
      semantic OrderStatus @ 1 (additive): enum(pending, paid)
      enum projection PublicStatus @ 1 (additive)
        from OrderStatus @ 1
        pick(paid)
    }
    """)

    semantic = resolve_named_declaration(mdl, "orders", "OrderStatus", exact_version=1)
    projection = resolve_named_declaration(mdl, "orders", "PublicStatus", exact_version=1)

    assert (semantic.domain_name, semantic.name, semantic.version_number, semantic.kind) == (
        "orders",
        "OrderStatus",
        1,
        "semantic_type",
    )
    assert (projection.domain_name, projection.name, projection.version_number, projection.kind) == (
        "orders",
        "PublicStatus",
        1,
        "enum_projection",
    )
    assert isinstance(semantic, ResolvedDeclaration)
    assert isinstance(projection, ResolvedDeclaration)
    assert isinstance(semantic, ResolvedDeclarationView)
    assert isinstance(projection, ResolvedDeclarationView)
    assert semantic.version_number == projection.version_number == 1


def test_enum_type_reference_rejects_ambiguous_cross_domain_projections():
    mdl = parse_text_to_ir("""
    domain alpha {
      owner: "test-team"
      semantic Status @ 1 (additive): enum(active)
      enum projection PublicStatus @ 1 (additive)
        from Status @ 1
        pick(active)
    }
    domain beta {
      owner: "test-team"
      semantic Status @ 1 (additive): enum(active)
      enum projection PublicStatus @ 1 (additive)
        from Status @ 1
        pick(active)
    }
    domain consumer {
      owner: "test-team"
    }
    """)

    with pytest.raises(LookupError, match=r"ambiguous enum type 'PublicStatus'"):
        resolve_enum_type_ref(mdl, "consumer", "PublicStatus", exact_version=1)


def test_projection_fallback_can_resolve_exact_version_when_semantic_version_is_absent():
    mdl = parse_text_to_ir("""
    domain source {
      owner: "test-team"
      semantic PublicStatus @ 1 (additive): enum(active)
    }
    domain consumer {
      owner: "test-team"
      enum projection PublicStatus @ 2 (additive)
        from source.PublicStatus @ 1
        pick(active)
    }
    """)

    domain_name, decl = resolve_enum_type_ref(mdl, "consumer", "PublicStatus", exact_version=2)

    assert domain_name == "consumer"
    assert decl.name == "PublicStatus"


def test_local_projection_does_not_hide_ambiguous_semantic_reference():
    mdl = parse_text_to_ir("""
    domain alpha {
      owner: "test-team"
      semantic PublicStatus @ 1 (additive): enum(active)
    }
    domain beta {
      owner: "test-team"
      semantic PublicStatus @ 1 (additive): enum(active)
    }
    domain consumer {
      owner: "test-team"
      semantic Status @ 1 (additive): enum(active)
      enum projection PublicStatus @ 1 (additive)
        from Status @ 1
        pick(active)
    }
    """)

    with pytest.raises(LookupError, match=r"ambiguous semantic type 'PublicStatus'"):
        resolve_enum_type_ref(mdl, "consumer", "PublicStatus")


def test_projection_typed_field_has_deterministic_nominal_signature():
    mdl = parse_text_to_ir("""
    domain orders {
      owner: "test-team"
      semantic Status @ 1 (additive): enum(pending, paid)
      enum projection PublicStatus @ 1 (additive)
        from Status @ 1
        pick(paid)
      entity Order @ 1 (additive) {
        @key orderId: uuid
        status: PublicStatus @ 1
      }
    }
    """)
    version = mdl.domains[0].models["Order"][0]

    first = compute_version_signature("orders", "Order", version)
    second = compute_version_signature("orders", "Order", version.model_copy(deep=True))

    assert first == second
    semantic_mdl = parse_text_to_ir("""
    domain orders {
      owner: "test-team"
      semantic Status @ 1 (additive): enum(pending, paid)
      entity Order @ 1 (additive) {
        @key orderId: uuid
        status: Status @ 1
      }
    }
    """)

    assert first != compute_version_signature("orders", "Order", semantic_mdl.domains[0].models["Order"][0])


def test_snapshot_dependencies_resolve_projection_field_identity():
    mdl = parse_text_to_ir("""
    domain source {
      owner: "test-team"
      semantic Status @ 1 (additive): enum(active)
      enum projection PublicStatus @ 1 (additive)
        from Status @ 1
        pick(active)
    }
    domain consumer {
      owner: "test-team"
      entity Order @ 1 (additive) {
        @key orderId: uuid
        status: source.PublicStatus @ 1
      }
    }
    """)
    version = mdl.domains[1].models["Order"][0]

    dependencies = _dependencies(version, mdl, "consumer")
    assert dependencies == ["source.PublicStatus@1"]


def _ws(text: str):
    from pathlib import Path

    from modelable.compiler.workspace import WorkspaceDocumentSource, load_workspace_from_sources

    return load_workspace_from_sources([WorkspaceDocumentSource(path=Path("w.mdl"), uri="file:///w.mdl", text=text)])


def test_semantic_only_signature_ignores_a_json_representation():
    """A representation is not part of what a declaration means, so declaring
    one must not move the semantic-only signature (C10, D5).

    This asserted the same property against the 2.x `@wire(json: "number")`
    lowering, which mutated mdl's fields and therefore had to be kept out of
    `semantic_mdl`. Nothing mutates fields now -- a semantic type's
    representation resolves at semantic-type scope -- so the mechanism under
    test is a `mapping`, and the version signature agrees with the
    semantic-only one instead of diverging from it.
    """
    from modelable.registry.signature import compute_semantic_only_signature, compute_version_signature

    def build(wired: bool):
        mapping = (
            "\n          mapping LoyaltyPointsJson for LoyaltyPoints @ 0 { json { using number } }" if wired else ""
        )
        return _ws(f"""
        domain customer {{
          owner: "test-team"
          semantic LoyaltyPoints: int{mapping}
          entity Customer @ 1 (additive) {{
            @key id: uuid
            points: LoyaltyPoints
          }}
        }}
        """)

    plain = build(False)
    wired = build(True)
    assert not legacy_intake_errors(plain)
    assert not legacy_intake_errors(wired)

    new_plain = compute_semantic_only_signature(plain.semantic_mdl, "customer", "Customer", 1)
    new_wired = compute_semantic_only_signature(wired.semantic_mdl, "customer", "Customer", 1)
    assert new_plain == new_wired

    # The version signature reads the same unmutated fields, so it agrees too:
    # a representation lives beside the declaration rather than in it.
    old_plain = compute_version_signature("customer", "Customer", plain.mdl.domains[0].models["Customer"][0])
    old_wired = compute_version_signature("customer", "Customer", wired.mdl.domains[0].models["Customer"][0])
    assert old_plain == old_wired


def test_semantic_only_signature_unaffected_by_a_field_wire_annotation():
    """A field's own `@wire` annotation is pure representation and must not
    reach the semantic-only signature (C10, D5).

    `semantic_mdl` (C05) only protects a field's resolved *type* from 2.x
    lowering; the annotation itself is still carried on the declaration, and
    `render_signature_model_version` renders it. Without stripping it, moving a
    representation option from an inline `@wire` into an equivalent `mapping` --
    the migration D1/D2 prescribe, which is semantically inert -- changed this
    signature.
    """
    from modelable.registry.signature import compute_semantic_only_signature, compute_version_signature

    def build(wired: bool):
        hint = '@wire(json: "number")\n            ' if wired else ""
        return _ws(f"""
        domain customer {{
          owner: "test-team"
          entity Customer @ 1 (additive) {{
            @key id: uuid
            {hint}points: u64
          }}
        }}
        """)

    plain = build(False)
    wired = build(True)
    assert not legacy_intake_errors(plain)
    assert not legacy_intake_errors(wired)

    assert compute_semantic_only_signature(plain.semantic_mdl, "customer", "Customer", 1) == (
        compute_semantic_only_signature(wired.semantic_mdl, "customer", "Customer", 1)
    )

    # Contrast: the legacy signature counts the annotation as schema identity
    # and is deliberately left unchanged, since its outputs are already pinned.
    assert compute_version_signature(
        "customer", "Customer", plain.mdl.domains[0].models["Customer"][0]
    ) != compute_version_signature("customer", "Customer", wired.mdl.domains[0].models["Customer"][0])


def test_semantic_only_signature_unaffected_by_mapping_presence():
    from modelable.registry.signature import compute_semantic_only_signature

    without = _ws("""
    domain customer {
      owner: "test-team"
      entity Customer @ 1 (additive) {
        @key id: uuid
        legalName: string
      }
    }
    """)
    with_mapping = _ws("""
    domain customer {
      owner: "test-team"
      entity Customer @ 1 (additive) {
        @key id: uuid
        legalName: string
      }
      mapping Legacy for Customer @ 1 {
        json { legalName as "legal_name" }
      }
    }
    """)
    assert without.errors == []
    assert with_mapping.errors == []

    sig_without = compute_semantic_only_signature(without.semantic_mdl, "customer", "Customer", 1)
    sig_with = compute_semantic_only_signature(with_mapping.semantic_mdl, "customer", "Customer", 1)
    assert sig_without == sig_with


def test_semantic_only_signature_changes_with_a_value_constraint():
    from modelable.registry.signature import compute_semantic_only_signature

    unconstrained = _ws("""
    domain customer {
      owner: "test-team"
      entity Customer @ 1 (additive) {
        @key id: uuid
        points: int
      }
    }
    """)
    constrained = _ws("""
    domain customer {
      owner: "test-team"
      entity Customer @ 1 (additive) {
        @key id: uuid
        points: int constraint { min: 0 }
      }
    }
    """)
    assert unconstrained.errors == []
    assert constrained.errors == []

    sig_a = compute_semantic_only_signature(unconstrained.semantic_mdl, "customer", "Customer", 1)
    sig_b = compute_semantic_only_signature(constrained.semantic_mdl, "customer", "Customer", 1)
    assert sig_a != sig_b


def test_semantic_only_signature_resolves_projection_semantic_type_and_enum_projection():
    from modelable.registry.signature import compute_semantic_only_signature

    workspace = _ws("""
    domain customer {
      owner: "test-team"
      semantic Status @ 1 (additive): enum(active, blocked)
      enum projection PublicStatus @ 1 (additive)
        from Status @ 1
        pick(active)
      entity Customer @ 1 (additive) {
        @key id: uuid
        legalName: string
      }
      projection PublicCustomer @ 1 from customer.Customer @ 1 as c {
        id <- c.id
      }
    }
    """)
    assert workspace.errors == []

    assert compute_semantic_only_signature(workspace.semantic_mdl, "customer", "Customer", 1)
    assert compute_semantic_only_signature(workspace.semantic_mdl, "customer", "PublicCustomer", 1)
    assert compute_semantic_only_signature(workspace.semantic_mdl, "customer", "Status", 1)
    assert compute_semantic_only_signature(workspace.semantic_mdl, "customer", "PublicStatus", 1)


def test_semantic_only_signature_rejects_unknown_declaration():
    from modelable.registry.signature import compute_semantic_only_signature

    workspace = _ws("""
    domain customer {
      owner: "test-team"
      entity Customer @ 1 (additive) {
        @key id: uuid
      }
    }
    """)

    with pytest.raises(LookupError):
        compute_semantic_only_signature(workspace.semantic_mdl, "customer", "Missing", 1)
