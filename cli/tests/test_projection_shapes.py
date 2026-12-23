"""`emitters.projection_shapes.projection_field_shape` tests (T02, D3/D4).

Before this fix, this function only resolved a direct-mapped field's shape
when its immediate source was a model and the primary (unaliased) source --
it silently returned None (degrading to the target's `any` type with a
type-loss warning) for a field sourced through a join alias or through
another projection, even though that shape is resolvable. csharp.py,
go.py, java.py and python.py all delegate to this one function.
"""

from __future__ import annotations

from modelable.emitters.projection_shapes import projection_field_shape
from modelable.parser.parse import parse_text_to_ir


def test_resolves_shape_through_a_chained_projection_of_a_projection():
    mdl = parse_text_to_ir("""
    domain orders {
      owner: "test-team"
      entity Order @ 1 (additive) {
        @key orderId: uuid
        status?: string
      }
      projection OrderBase @ 1 from orders.Order @ 1 as o {
        orderId <- o.orderId
        status <- o.status
      }
      projection OrderDerived @ 1 from orders.OrderBase @ 1 as b {
        orderId <- b.orderId
        status <- b.status
      }
    }
    """)
    derived = mdl.domains[0].projections["OrderDerived"][0]
    status_field = next(f for f in derived.fields if f.name == "status")

    shape = projection_field_shape(status_field, derived, mdl)

    assert shape is not None
    assert shape.kind == "primitive"
    assert shape.ref == "string"
    assert shape.optional is True


def test_resolves_shape_through_a_join_alias_not_only_the_primary_source():
    mdl = parse_text_to_ir("""
    domain orders {
      owner: "test-team"
      entity Order @ 1 (additive) {
        @key orderId: uuid
        customerId: uuid
      }
      entity Customer @ 1 (additive) {
        @key customerId: uuid
        name: string
      }
      projection OrderWithCustomer @ 1
        from orders.Order @ 1 as o
        join orders.Customer @ 1 as c on "o.customerId == c.customerId"
      {
        orderId <- o.orderId
        customerName <- c.name
      }
    }
    """)
    projection = mdl.domains[0].projections["OrderWithCustomer"][0]
    customer_name_field = next(f for f in projection.fields if f.name == "customerName")

    shape = projection_field_shape(customer_name_field, projection, mdl)

    assert shape is not None
    assert shape.kind == "primitive"
    assert shape.ref == "string"
    assert shape.optional is False


def test_a_direct_mapping_cannot_resurrect_a_field_the_source_projection_omitted():
    """Chained resolution looks at the intermediate projection's own exposed
    fields, never the underlying model's full field set -- a field the
    intermediate projection chose not to expose stays unresolvable, not
    silently reachable through its mapped name (T02)."""
    mdl = parse_text_to_ir("""
    domain orders {
      owner: "test-team"
      entity Order @ 1 (additive) {
        @key orderId: uuid
        ssn: string
      }
      projection OrderPublic @ 1 from orders.Order @ 1 as o {
        orderId <- o.orderId
      }
      projection OrderDerived @ 1 from orders.OrderPublic @ 1 as p {
        orderId <- p.orderId
        leaked <- p.ssn
      }
    }
    """)
    derived = mdl.domains[0].projections["OrderDerived"][0]
    leaked_field = next(f for f in derived.fields if f.name == "leaked")

    shape = projection_field_shape(leaked_field, derived, mdl)

    assert shape is None
