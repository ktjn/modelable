import pytest
from lark import Tree

from modelable.compiler.render import render_mdl
from modelable.parser.ir import MdlFile, SortField, VersionRange
from modelable.parser.parse import ParseError, parse_file, parse_text, parse_text_to_ir, parse_text_to_ir_with_tree


def test_import():
    assert parse_text is not None


def test_parse_text_to_ir_with_tree_returns_ir_and_raw_tree():
    mdl, tree = parse_text_to_ir_with_tree("""
    domain customer {
      owner: "customer-platform"
      entity Customer @ 1 (additive) {
        @key customerId: uuid
      }
    }
    """)

    assert isinstance(mdl, MdlFile)
    assert mdl.domains[0].name == "customer"
    assert isinstance(tree, Tree)
    assert tree.data == "start"


def test_parse_import_domain_retains_registry_requirement() -> None:
    mdl = parse_text_to_ir(
        """
        import domain customer from registry "customer-platform-registry"
          at customer.Customer@3#abc123 @ >=2 <4
        domain analytics {}
        """
    )

    assert len(mdl.imports) == 1
    requirement = mdl.imports[0]
    assert requirement.domain == "customer"
    assert requirement.registry == "customer-platform-registry"
    assert requirement.version == VersionRange(min_inclusive=2, max_exclusive=4)
    assert requirement.pinned_ref == "customer.Customer"
    assert requirement.pinned_version == 3
    assert requirement.pinned_signature == "abc123"


SIMPLE_MODEL = """
domain customer {
  owner: "customer-platform"
  description: "Customer data."

  entity Customer @ 2 (additive) {
    @key
    customerId: uuid
    @pii
    email?: string
    status: enum(active, blocked, deleted)
    total: decimal(12, 2)
    tags: array<string>
    createdAt: timestamp
  }
}
"""


def test_parse_simple_model():
    tree = parse_text(SIMPLE_MODEL)
    assert tree.data == "start"


def test_parse_domain_contact_metadata():
    tree = parse_text("""
    domain customer {
      owner: "customer-platform"
      contact: "customer@example.com"
      description: "Customer data."
    }
    """)
    assert tree.data == "start"


def test_parse_all_primitive_types():
    tree = parse_text("""
    domain types {
      owner: "test-team"
      entity AllTypes @ 1 (additive) {
        a: string
        b: int
        c: float
        d: bool
        e: uuid
        f: timestamp
        g: date
        h: time
        i: duration
        j: binary
      }
    }
    """)
    assert tree.data == "start"


def test_parse_all_fixed_width_integer_types():
    tree = parse_text("""
    domain types {
      owner: "test-team"
      entity FixedWidth @ 1 (additive) {
        a: u8
        b: u16
        c: u32
        d: u64
        e: u128
        f: i8
        g: i16
        h: i32
        i: i64
        j: i128
      }
    }
    """)
    assert tree.data == "start"


def test_fixed_width_integer_ir_kinds():
    ir = parse_text_to_ir(
        SIMPLE_MODEL.replace(
            "total: decimal(12, 2)",
            "total: decimal(12, 2)\n    moduleId: u32\n    delta: i64",
        )
    )
    fields = {f.name: f.type for f in ir.domains[0].models["Customer"][0].fields}
    assert fields["moduleId"].kind == "u32"
    assert fields["delta"].kind == "i64"


def test_parse_fixed_length_binary():
    tree = parse_text("""
    domain types {
      owner: "test-team"
      entity Widths @ 1 (additive) {
        @key id: uuid
        keyHash: binary(32)
        avatar: binary
      }
    }
    """)
    assert tree.data == "start"


def test_fixed_length_binary_ir_shape():
    ir = parse_text_to_ir(
        SIMPLE_MODEL.replace(
            "total: decimal(12, 2)",
            "total: decimal(12, 2)\n    keyHash: binary(32)",
        )
    )
    fields = {f.name: f.type for f in ir.domains[0].models["Customer"][0].fields}
    assert fields["keyHash"].kind == "fixed_binary"
    assert fields["keyHash"].length == 32


def test_parse_semantic_type_decl():
    tree = parse_text("""
    domain platform {
      owner: "platform-team"

      semantic ModuleId : u32 {
        registry: true
      }

      semantic Identity128 : u128

      entity Schema @ 1 (additive) {
        @key moduleId: ModuleId
      }
    }
    """)
    assert tree.data == "start"


def test_semantic_type_decl_ir_shape():
    ir = parse_text_to_ir("""
    domain platform {
      owner: "platform-team"

      semantic ModuleId : u32 {
        registry: true
      }

      semantic Identity128 : u128
    }
    """)
    domain = ir.domains[0]
    by_name = {s.name: s for s in domain.semantic_types}
    assert by_name["ModuleId"].underlying.kind == "u32"
    assert by_name["ModuleId"].registry is True
    assert by_name["Identity128"].underlying.kind == "u128"
    assert by_name["Identity128"].registry is False


def test_field_referencing_semantic_type_is_named_type():
    ir = parse_text_to_ir("""
    domain platform {
      owner: "platform-team"

      semantic ModuleId : u32

      entity Schema @ 1 (additive) {
        @key moduleId: ModuleId
      }
    }
    """)
    field = ir.domains[0].models["Schema"][0].fields[0]
    assert field.type.kind == "named"
    assert field.type.name == "ModuleId"


def test_parse_composite_types():
    tree = parse_text("""
    domain types {
      owner: "test-team"
      entity Composite @ 1 (additive) {
        @key id: uuid
        tags: array<string>
        meta: map<string, int>
        total: decimal(12, 2)
        addr: ref<address.Address>
        status: enum(active, inactive)
      }
    }
    """)
    assert tree.data == "start"


def test_parse_annotations():
    tree = parse_text("""
    domain types {
      owner: "test-team"
      entity Annotated @ 1 (additive) {
        @key id: uuid
        @pii email?: string
        @classification("restricted") secret: string
        @deprecated(replacedBy: "email") oldEmail?: string
        @owner("team-a") managed: string
      }
    }
    """)
    assert tree.data == "start"


def test_parse_file(tmp_path):
    model = tmp_path / "simple_model.mdl"
    model.write_text(SIMPLE_MODEL, encoding="utf-8")

    tree = parse_file(model)

    assert tree.data == "start"


def test_parse_invalid_syntax_raises_parse_error():
    with pytest.raises(ParseError):
        parse_text("domain customer { entity Customer @ }")


def test_parse_customer_fixture(fixture_path):
    tree = parse_file(fixture_path / "customer.mdl")
    assert tree.data == "start"


def test_parse_billing_projection_fixture(fixture_path):
    tree = parse_file(fixture_path / "billing_projection.mdl")
    assert tree.data == "start"


def test_parse_direct_mapping():
    tree = parse_text("""
    domain billing {
      owner: "test-team"
      projection BillingCustomer @ 1
        from customer.Customer @ 2 as c
      {
        id <- c.customerId
        name <- c.legalName
      }
    }
    """)
    assert tree.data == "start"


def test_parse_join():
    tree = parse_text("""
    domain billing {
      owner: "test-team"
      projection OrderLine @ 1
        from orders.Order @ 1 as o
        join customer.Customer @ 2 as c on o.customerId == c.customerId
      {
        orderId <- o.orderId
        customerName <- c.legalName
      }
    }
    """)
    assert tree.data == "start"


def test_parse_version_range():
    tree = parse_text("""
    domain billing {
      owner: "test-team"
      projection Ranged @ 1
        from customer.Customer @ >=2 <3 as c
      {
        id <- c.customerId
      }
    }
    """)
    assert tree.data == "start"


def test_parse_aggregation():
    tree = parse_text("""
    domain stats {
      owner: "test-team"
      projection OrderStats @ 1
        from orders.Order @ 1 as o
        group by o.customerId
      {
        customerId <- o.customerId
        total = sum(o.amount)
      }
    }
    """)
    assert tree.data == "start"


def test_parse_field_default_values():
    tree = parse_text("""
    domain commerce {
      owner: "test-team"
      entity Order @ 1 (additive) {
        discountCents: int = 0
        isActive: bool = false
        note?: string = "[ERASED]"
      }
    }
    """)
    assert tree.data == "start"


def test_parse_and_render_custom_annotation():
    mdl = parse_text_to_ir(
        """
domain commerce {
  owner: "commerce-team"
  entity Order @ 1 (additive) {
    @custom("retention", "seven-years")
    orderId: uuid
  }
}
"""
    )

    annotation = mdl.domains[0].models["Order"][0].fields[0].annotations[0]
    assert annotation.kind == "custom"
    assert annotation.name == "retention"
    assert annotation.expression == '"seven-years"'
    rendered = render_mdl(mdl)
    assert '@custom("retention", "seven-years")' in rendered
    assert render_mdl(parse_text_to_ir(rendered)) == rendered


def test_parse_presence_and_nullability_independently():
    mdl = parse_text_to_ir(
        """
domain commerce {
  owner: "commerce-team"
  entity Order @ 1 (additive) {
    requiredNonNull: string
    optionalNonNull?: string
    requiredNullable: string?
    optionalNullable?: string?
  }
}
"""
    )

    fields = mdl.domains[0].models["Order"][0].fields
    assert [(field.optional, field.nullable) for field in fields] == [
        (False, False),
        (True, False),
        (False, True),
        (True, True),
    ]


def test_parse_workspace_metadata():
    tree = parse_text("""
    workspace "analytics-platform" {
      name: "analytics-platform"
      description: "Analytics registry"
      generate {
        docs -> "./generated/docs/"
        sql(postgres) -> "./generated/sql/"
      }
    }
    """)
    assert tree.data == "start"


def test_parse_left_join_and_where():
    tree = parse_text("""
    domain billing {
      owner: "test-team"
      projection OrderLine @ 1
        from orders.Order @ 1 as o
        left join customer.Customer @ 2 as c on o.customerId == c.customerId
        where o.status == "confirmed"
      {
        orderId <- o.orderId
      }
    }
    """)
    assert tree.data == "start"


def test_legacy_block_source_with_join_where_group_matches_inline_form():
    """The legacy `{ from ... }` block source form (kept parseable for M01
    conversion) resolves to the same IR as the equivalent inline form."""
    block_mdl = parse_text_to_ir("""
    domain billing {
      owner: "test-team"
      projection OrderLine @ 1
      {
        from orders.Order @ 1 as o
          join customer.Customer @ 2 as c on o.customerId == c.customerId
          where o.status == "confirmed"
          group by o.orderId
      }
      {
        orderId <- o.orderId
      }
    }
    """)
    inline_mdl = parse_text_to_ir("""
    domain billing {
      owner: "test-team"
      projection OrderLine @ 1
        from orders.Order @ 1 as o
        join customer.Customer @ 2 as c on o.customerId == c.customerId
        where o.status == "confirmed"
        group by o.orderId
      {
        orderId <- o.orderId
      }
    }
    """)
    block_pv = block_mdl.domains[0].projections["OrderLine"][0]
    inline_pv = inline_mdl.domains[0].projections["OrderLine"][0]
    assert block_pv.source == inline_pv.source
    assert block_pv.joins == inline_pv.joins
    assert block_pv.where == inline_pv.where
    assert block_pv.group_by == inline_pv.group_by
    assert block_pv.fields == inline_pv.fields


def test_parse_access_block():
    tree = parse_text("""
    domain customer {
      owner: "test-team"
      entity Customer @ 1 (additive) {
        @key customerId: uuid
        access {
          entity billing [read, project, subscribe]
          property email billing [read]
        }
        email?: string
      }
    }
    """)
    assert tree.data == "start"


def test_model_level_wire_field_case_annotation():
    mdl = parse_text_to_ir("""
    domain tracing {
      owner: "test-team"

      @wire(json.fieldCase: "snake_case")
      entity Span @ 1 (additive) {
        @key spanId: string
        startTimeUnixNano: int
      }
    }
    """)

    model = mdl.domains[0].models["Span"][0]
    wire_targets = model.wire_targets()
    assert wire_targets["json"].field_case == "snake_case"


def test_projection_level_wire_field_case_annotation():
    mdl = parse_text_to_ir("""
    domain tracing {
      owner: "test-team"

      entity Span @ 1 (additive) {
        @key spanId: string
        startTimeUnixNano: int
      }

      @wire(json.fieldCase: "snake_case")
      projection SpanRow @ 1
        from tracing.Span @ 1 as s
      {
        spanId <- s.spanId
        startTimeUnixNano <- s.startTimeUnixNano
      }
    }
    """)

    projection = mdl.domains[0].projections["SpanRow"][0]
    wire_targets = projection.wire_targets()
    assert wire_targets["json"].field_case == "snake_case"


def test_parse_uuid_v7():
    tree = parse_text("""
    domain platform {
      owner: "platform-team"
      entity Command @ 1 (additive) {
        @key commandId: uuid(7)
      }
    }
    """)
    assert tree.data == "start"


def test_uuid_v7_ir_shape():
    ir = parse_text_to_ir("""
    domain platform {
      owner: "platform-team"
      entity Command @ 1 (additive) {
        @key commandId: uuid(7)
                legacyId: uuid
      }
    }
    """)
    fields = {f.name: f.type for f in ir.domains[0].models["Command"][0].fields}
    assert fields["commandId"].kind == "uuid"
    assert fields["commandId"].version == 7
    assert fields["legacyId"].kind == "uuid"
    assert fields["legacyId"].version == 4


def test_uuid_invalid_version_is_parse_error():
    try:
        parse_text_to_ir("""
        domain platform {
          owner: "platform-team"
          entity Command @ 1 (additive) {
            @key commandId: uuid(5)
          }
        }
        """)
        raise AssertionError("expected ParseError")
    except ParseError as exc:
        assert "uuid" in str(exc).lower()
        assert "5" in str(exc)


def test_parse_index_decl():
    tree = parse_text("""
    domain platform {
      owner: "platform-team"
      entity Order @ 3 (additive) {
        @key   orderId:    uuid
               customerId: uuid
               status:     enum(pending, shipped, delivered)
               createdAt:  timestamp
      }

      index Order @ 3 {
        primary orderId

        secondary byCustomer {
          key:    [customerId]
          sort:   [createdAt desc]
          unique: false
        }

        secondary byStatus {
          key: [status, createdAt]
        }
      }
    }
    """)
    assert tree.data == "start"


def test_index_decl_ir_shape():
    ir = parse_text_to_ir("""
    domain platform {
      owner: "platform-team"
      entity Order @ 3 (additive) {
        @key   orderId:    uuid
               customerId: uuid
               status:     enum(pending, shipped, delivered)
               createdAt:  timestamp
      }

      index Order @ 3 {
        primary orderId

        secondary byCustomer {
          key:    [customerId]
          sort:   [createdAt desc]
          unique: false
        }

        secondary byStatus {
          key:    [status, createdAt]
          unique: true
        }
      }
    }
    """)
    decl = ir.domains[0].index_decls[0]
    assert decl.model == "Order"
    assert decl.version == 3
    assert decl.primary == ["orderId"]
    by_customer = next(s for s in decl.secondary if s.name == "byCustomer")
    assert by_customer.key == ["customerId"]
    assert by_customer.sort == [SortField(field="createdAt", direction="desc")]
    assert by_customer.unique is False
    by_status = next(s for s in decl.secondary if s.name == "byStatus")
    assert by_status.key == ["status", "createdAt"]
    assert by_status.sort == []
    assert by_status.unique is True


def test_ref_type_without_version_has_none_version():
    mdl = parse_text_to_ir("""
    domain orders {
      owner: "test-team"
      entity Order @ 1 (additive) {
        @key orderId: uuid
        customerRef: ref<customer.Customer>
      }
    }
    """)
    field = mdl.domains[0].models["Order"][0].fields[1]
    assert field.type.kind == "ref"
    assert field.type.target == "customer.Customer"
    assert field.type.version is None


def test_ref_type_with_exact_version():
    mdl = parse_text_to_ir("""
    domain orders {
      owner: "test-team"
      entity Order @ 1 (additive) {
        @key orderId: uuid
        customerRef: ref<customer.Customer @ 2>
      }
    }
    """)
    field = mdl.domains[0].models["Order"][0].fields[1]
    assert field.type.version.kind == "exact"
    assert field.type.version.version == 2


def test_ref_type_with_pinned_version():
    mdl = parse_text_to_ir("""
    domain orders {
      owner: "test-team"
      entity Order @ 1 (additive) {
        @key orderId: uuid
        customerRef: ref<customer.Customer @ 2#deadbeef>
      }
    }
    """)
    field = mdl.domains[0].models["Order"][0].fields[1]
    assert field.type.version.kind == "pinned"
    assert field.type.version.version == 2
    assert field.type.version.content_hash == "deadbeef"


def test_ref_type_with_version_range():
    mdl = parse_text_to_ir("""
    domain orders {
      owner: "test-team"
      entity Order @ 1 (additive) {
        @key orderId: uuid
        customerRef: ref<customer.Customer @ >=2 <3>
      }
    }
    """)
    field = mdl.domains[0].models["Order"][0].fields[1]
    assert field.type.version.kind == "range"
    assert field.type.version.min_inclusive == 2
    assert field.type.version.max_exclusive == 3


def test_ref_type_with_version_min():
    mdl = parse_text_to_ir("""
    domain orders {
      owner: "test-team"
      entity Order @ 1 (additive) {
        @key orderId: uuid
        customerRef: ref<customer.Customer @ >=2>
      }
    }
    """)
    field = mdl.domains[0].models["Order"][0].fields[1]
    assert field.type.version.kind == "min"
    assert field.type.version.min_inclusive == 2


def test_ref_type_with_version_nested_in_array():
    mdl = parse_text_to_ir("""
    domain orders {
      owner: "test-team"
      entity Order @ 1 (additive) {
        @key orderId: uuid
        items: array<ref<catalog.Item @ >=1>>
      }
    }
    """)
    field = mdl.domains[0].models["Order"][0].fields[1]
    assert field.type.kind == "array"
    assert field.type.item.kind == "ref"
    assert field.type.item.version.kind == "min"
    assert field.type.item.version.min_inclusive == 1


def test_empty_enum_is_parse_error():
    try:
        parse_text_to_ir("""
        domain platform {
          owner: "platform-team"
          entity Command @ 1 (additive) {
            @key commandId: uuid
            state: enum()
          }
        }
        """)
        raise AssertionError("expected ParseError")
    except ParseError as exc:
        assert "enum" in str(exc).lower()


@pytest.mark.parametrize("word", ["reserved", "access", "protobuf", "numbers", "names"])
def test_grammar_words_are_valid_field_names(word):
    # Regression: 2.0.0's LALR grammar rejected `reserved` and `access` as field names.
    mdl = parse_text_to_ir(f"""
    domain probe {{
      owner: "t"
      value A @ 1 (additive) {{
        {word}: u32
        {word}2?: u32
      }}
      entity E @ 1 (additive) {{
        @key id: uuid
        {word}: u32
      }}
      entity E @ 2 (additive) evolves @ 1 {{
        rename {word} -> other
        add {word}: string
      }}
      projection P @ 1
        from probe.E @ 1 as e
      {{
        {word} <- e.{word}
      }}
    }}
    """)
    assert [f.name for f in mdl.domains[0].models["A"][0].fields] == [word, f"{word}2"]


def test_reserved_and_access_blocks_still_parse_next_to_same_named_fields():
    parse_text("""
    domain probe {
      owner: "t"
      entity E @ 1 (additive) {
        @key id: uuid
        reserved: u32
        access: string
      }
      projection P @ 1
        from probe.E @ 1 as e
      {
        reserved <- e.reserved
        access <- e.access
        access { entity * [read] }
        reserved protobuf { numbers: [3] }
      }
    }
    """)
