from __future__ import annotations

import hashlib

import pytest

from modelable.compiler.workspace import load_workspace
from modelable.emitters.sql import emit_sql
from modelable.emitters.sql_plan import emit_sql_projection_plan
from modelable.overlays import OverlayError, parse_overlay
from modelable.planner.plans import build_plan_documents
from modelable.planner.protocol import PLAN_V1_SCHEMA
from modelable.registry.mapping_resolver import MappingSelectionError


def test_sql_emitter_requests_v1_plan_documents(monkeypatch, tmp_path):
    (tmp_path / "model.mdl").write_text(
        """
domain alerts {
  entity AlertRule @ 1 (additive) { @key ruleId: uuid }
  projection AlertRuleRow @ 1 from alerts.AlertRule @ 1 as a { ruleId <- a.ruleId }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    observed: list[dict[str, str]] = []

    def observe_plan_request(workspace, **kwargs):
        observed.append(kwargs)
        return build_plan_documents(workspace, **kwargs)

    monkeypatch.setattr("modelable.emitters.sql.build_plan_documents", observe_plan_request)

    emit_sql(workspace, tmp_path / "out", "postgres")

    assert observed == [{"schema": PLAN_V1_SCHEMA}]


def test_emit_sql_postgres_basic(tmp_path):
    (tmp_path / "model.mdl").write_text(
        """
domain alerts {
  owner: "test-team"
  entity AlertRule @ 1 (additive) {
    @key ruleId: uuid
    name: string
    threshold: float
    enabled: bool
    createdAt?: timestamp
  }

  projection AlertRuleRow @ 1
    from alerts.AlertRule @ 1 as a
  {
    ruleId <- a.ruleId
    name <- a.name
    threshold <- a.threshold
    enabled <- a.enabled
    createdAt <- a.createdAt
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = emit_sql(workspace, tmp_path / "out", "postgres")
    art = next(a for a in artifacts if a.ref == "alerts.AlertRuleRow@1")
    assert "CREATE TABLE IF NOT EXISTS alert_rule_row" in art.content
    assert "rule_id UUID NOT NULL" in art.content
    assert "name TEXT NOT NULL" in art.content
    assert "threshold DOUBLE PRECISION NOT NULL" in art.content
    assert "enabled BOOLEAN NOT NULL" in art.content
    assert "created_at TIMESTAMPTZ" in art.content
    # optional field should NOT have NOT NULL
    assert "created_at TIMESTAMPTZ NOT NULL" not in art.content
    assert art.content_hash == hashlib.sha256(art.content.encode("utf-8")).hexdigest()


def test_sql_projection_plan_consumer_preserves_existing_output(tmp_path):
    (tmp_path / "model.mdl").write_text(
        """
domain alerts {
  owner: "test-team"
  entity AlertRule @ 1 (additive) {
    @key ruleId: uuid
    name: string
  }

  projection AlertRuleRow @ 1
    from alerts.AlertRule @ 1 as a
  {
    ruleId <- a.ruleId
    name <- a.name
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    plan = next(item for item in build_plan_documents(workspace) if item["projection"] == "AlertRuleRow")
    existing = next(item for item in emit_sql(workspace, tmp_path / "out", "postgres"))

    migrated = emit_sql_projection_plan(plan, tmp_path / "out", "postgres")

    assert migrated.content == existing.content
    assert migrated.content_hash == existing.content_hash


def test_sql_projection_plan_preserves_composite_source_key_order(tmp_path):
    (tmp_path / "model.mdl").write_text(
        """
domain orders {
  owner: "test-team"
  entity OrderLine @ 1 (additive) {
    @key orderId: uuid
    @key lineNumber: int
    quantity: int
  }

  projection OrderLineRow @ 1
    from orders.OrderLine @ 1 as line
  {
    lineNumber <- line.lineNumber
    orderId <- line.orderId
    quantity <- line.quantity
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    plan = next(item for item in build_plan_documents(workspace) if item["projection"] == "OrderLineRow")

    artifact = emit_sql_projection_plan(plan, tmp_path / "out", "postgres")

    assert "PRIMARY KEY (order_id, line_number)" in artifact.content


def test_emit_sql_overlay_overrides_table_and_column_names(tmp_path):
    (tmp_path / "model.mdl").write_text(
        """
domain orders {
  owner: "test-team"
  entity Order @ 4 (additive) {
    @key orderId: uuid
    total: int
  }

  projection OrderRow @ 1
    from orders.Order @ 4 as o
  {
    orderId <- o.orderId
    total <- o.total
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    overlay = parse_overlay(
        {
            "target": "sql-postgres",
            "version": 1,
            "models": {"orders.Order@*": {"table": "order_records"}},
            "fields": {"orders.Order@4#orderId": {"column": "id"}},
        }
    )

    artifacts = emit_sql(workspace, tmp_path / "out", "postgres", overlay)
    content = next(a.content for a in artifacts if a.ref == "orders.OrderRow@1")

    assert "CREATE TABLE IF NOT EXISTS order_records" in content
    assert "    id UUID NOT NULL" in content
    assert "    total BIGINT NOT NULL" in content


def test_emit_sql_overlay_rejects_wrong_target_and_unsupported_keys(tmp_path):
    (tmp_path / "model.mdl").write_text(
        'domain orders { owner: "test-team" entity Order @ 1 (additive) { id: string } }',
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    wrong_target = parse_overlay({"target": "csharp", "version": 1})
    with pytest.raises(OverlayError, match="does not match"):
        emit_sql(workspace, tmp_path / "out", "postgres", wrong_target)

    unsupported = parse_overlay(
        {"target": "sql-postgres", "version": 1, "models": {"orders.Order@1": {"package": "x"}}}
    )
    with pytest.raises(OverlayError, match="unsupported"):
        emit_sql(workspace, tmp_path / "out", "postgres", unsupported)


def test_emit_sql_postgres_table_name_from_binding(tmp_path):
    (tmp_path / "all.mdl").write_text(
        """
domain orders {
  owner: "test-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    total: int
  }

  projection OrderRow @ 1
    from orders.Order @ 1 as o
  {
    orderId <- o.orderId
    total <- o.total
  }
}

binding pg-conn {
  adapter: postgres
}

binding order-binding {
  model: orders.Order @ 1
  adapter: pg-conn
  table: "orders"
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = emit_sql(workspace, tmp_path / "out", "postgres")
    art = next(a for a in artifacts if a.ref == "orders.OrderRow@1")
    assert "CREATE TABLE IF NOT EXISTS orders" in art.content
    assert "order_id UUID NOT NULL" in art.content
    assert "total BIGINT NOT NULL" in art.content


def test_emit_sql_postgres_wire_u64_maps_to_bigint(tmp_path):
    (tmp_path / "model.mdl").write_text(
        """
domain tracing {
  owner: "test-team"
  entity Span @ 1 (additive) {
    @key spanId: string
    @wire(json: "string", rust.type: "u64")
    startTimeUnixNano: int
  }

  projection SpanRow @ 1
    from tracing.Span @ 1 as s
  {
    spanId <- s.spanId
    startTimeUnixNano <- s.startTimeUnixNano
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = emit_sql(workspace, tmp_path / "out", "postgres")
    art = next(a for a in artifacts if a.ref == "tracing.SpanRow@1")
    assert "start_time_unix_nano BIGINT NOT NULL" in art.content


def test_emit_sql_postgres_decimal_type(tmp_path):
    (tmp_path / "model.mdl").write_text(
        """
domain finance {
  owner: "test-team"
  entity Invoice @ 1 (additive) {
    @key invoiceId: uuid
    amount: decimal(12, 2)
  }

  projection InvoiceRow @ 1
    from finance.Invoice @ 1 as i
  {
    invoiceId <- i.invoiceId
    amount <- i.amount
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = emit_sql(workspace, tmp_path / "out", "postgres")
    art = next(a for a in artifacts if a.ref == "finance.InvoiceRow@1")
    assert "amount NUMERIC(12, 2) NOT NULL" in art.content


def test_emit_sql_postgres_fixed_width_integers(tmp_path):
    (tmp_path / "model.mdl").write_text(
        """
domain types {
  owner: "test-team"
  entity Widths @ 1 (additive) {
    @key id: uuid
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

  projection WidthsRow @ 1
    from types.Widths @ 1 as w
  {
    id <- w.id
    a <- w.a
    b <- w.b
    c <- w.c
    d <- w.d
    e <- w.e
    f <- w.f
    g <- w.g
    h <- w.h
    i <- w.i
    j <- w.j
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = emit_sql(workspace, tmp_path / "out", "postgres")
    art = next(a for a in artifacts if a.ref == "types.WidthsRow@1")
    assert "a SMALLINT NOT NULL" in art.content
    assert "b INTEGER NOT NULL" in art.content
    assert "c BIGINT NOT NULL" in art.content
    assert "d NUMERIC(20, 0) NOT NULL" in art.content
    assert "e NUMERIC(39, 0) NOT NULL" in art.content
    assert "f SMALLINT NOT NULL" in art.content
    assert "g SMALLINT NOT NULL" in art.content
    assert "h INTEGER NOT NULL" in art.content
    assert "i BIGINT NOT NULL" in art.content
    assert "j NUMERIC(39, 0) NOT NULL" in art.content
    assert "CHECK (a >= 0)" in art.content
    assert "CHECK (b >= 0)" in art.content
    assert "CHECK (c >= 0)" in art.content
    assert "CHECK (d >= 0)" in art.content
    assert "CHECK (e >= 0)" in art.content
    assert "CHECK (f >= 0)" not in art.content
    assert "CHECK (g >= 0)" not in art.content
    assert "CHECK (h >= 0)" not in art.content
    assert "CHECK (i >= 0)" not in art.content
    assert "CHECK (j >= 0)" not in art.content


def test_emit_sql_clickhouse_fixed_width_integers(tmp_path):
    (tmp_path / "model.mdl").write_text(
        """
domain types {
  owner: "test-team"
  entity Widths @ 1 (additive) {
    @key id: uuid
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

  projection WidthsRow @ 1
    from types.Widths @ 1 as w
  {
    id <- w.id
    a <- w.a
    b <- w.b
    c <- w.c
    d <- w.d
    e <- w.e
    f <- w.f
    g <- w.g
    h <- w.h
    i <- w.i
    j <- w.j
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = emit_sql(workspace, tmp_path / "out", "clickhouse")
    art = next(a for a in artifacts if a.ref == "types.WidthsRow@1")
    assert "a UInt8" in art.content
    assert "b UInt16" in art.content
    assert "c UInt32" in art.content
    assert "d UInt64" in art.content
    assert "e UInt128" in art.content
    assert "f Int8" in art.content
    assert "g Int16" in art.content
    assert "h Int32" in art.content
    assert "i Int64" in art.content
    assert "j Int128" in art.content
    assert art.warnings == []


def test_emit_sql_postgres_fixed_length_binary(tmp_path):
    (tmp_path / "model.mdl").write_text(
        """
domain types {
  owner: "test-team"
  entity Widths @ 1 (additive) {
    @key id: uuid
    keyHash: binary(32)
    avatar: binary
  }

  projection WidthsRow @ 1
    from types.Widths @ 1 as w
  {
    id <- w.id
    keyHash <- w.keyHash
    avatar <- w.avatar
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = emit_sql(workspace, tmp_path / "out", "postgres")
    art = next(a for a in artifacts if a.ref == "types.WidthsRow@1")
    assert "key_hash BYTEA NOT NULL" in art.content
    assert "avatar BYTEA NOT NULL" in art.content
    assert "CHECK (octet_length(key_hash) = 32)" in art.content
    assert "CHECK (octet_length(avatar)" not in art.content


def test_emit_sql_clickhouse_fixed_length_binary(tmp_path):
    (tmp_path / "model.mdl").write_text(
        """
domain types {
  owner: "test-team"
  entity Widths @ 1 (additive) {
    @key id: uuid
    keyHash: binary(32)
    avatar: binary
  }

  projection WidthsRow @ 1
    from types.Widths @ 1 as w
  {
    id <- w.id
    keyHash <- w.keyHash
    avatar <- w.avatar
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = emit_sql(workspace, tmp_path / "out", "clickhouse")
    art = next(a for a in artifacts if a.ref == "types.WidthsRow@1")
    assert "key_hash FixedString(32)" in art.content
    assert "avatar String" in art.content
    assert art.warnings == []


def test_emit_sql_clickhouse_basic(tmp_path):
    (tmp_path / "model.mdl").write_text(
        """
domain telemetry {
  owner: "test-team"
  entity Span @ 1 (additive) {
    @key spanId: string
    tenantId: uuid
    startTimeUnixNano: int constraint { min: 0 }
    name: string
    duration?: float
  }

  projection SpanRow @ 1
    from telemetry.Span @ 1 as s
  {
    spanId <- s.spanId
    tenantId <- s.tenantId
    startTimeUnixNano <- s.startTimeUnixNano
    name <- s.name
    duration <- s.duration
  }

  mapping RowTypes for telemetry.SpanRow @ 1 {
    sql-clickhouse {
      tenantId type "UUID"
      startTimeUnixNano type "UInt64"
    }
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = emit_sql(workspace, tmp_path / "out", "clickhouse")
    art = next(a for a in artifacts if a.ref == "telemetry.SpanRow@1")
    assert "CREATE TABLE IF NOT EXISTS span_row" in art.content
    assert "ENGINE = MergeTree()" in art.content
    assert "ORDER BY (span_id);" in art.content
    assert "TODO" not in art.content
    # mapped physical types
    assert "tenant_id UUID" in art.content
    assert "start_time_unix_nano UInt64" in art.content
    # required string
    assert "name String" in art.content
    # optional float becomes Nullable
    assert "duration Nullable(Float64)" in art.content
    # @generated header
    assert "-- @generated by Modelable" in art.content


def test_emit_sql_clickhouse_table_name_from_binding(tmp_path):
    (tmp_path / "all.mdl").write_text(
        """
domain logs {
  owner: "test-team"
  entity Log @ 1 (additive) {
    @key logId: uuid
    message: string
  }

  projection LogRow @ 1
    from logs.Log @ 1 as l
  {
    logId <- l.logId
    message <- l.message
  }
}

binding ch-conn {
  adapter: clickhouse
}

binding log-binding {
  model: logs.Log @ 1
  adapter: ch-conn
  table: "logs"
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = emit_sql(workspace, tmp_path / "out", "clickhouse")
    art = next(a for a in artifacts if a.ref == "logs.LogRow@1")
    assert "CREATE TABLE IF NOT EXISTS logs" in art.content


def test_emit_sql_clickhouse_array_and_map_types(tmp_path):
    (tmp_path / "model.mdl").write_text(
        """
domain events {
  owner: "test-team"
  entity Event @ 1 (additive) {
    @key eventId: uuid
    tags: array<string>
    attributes: map<string, string>
  }

  projection EventRow @ 1
    from events.Event @ 1 as e
  {
    eventId <- e.eventId
    tags <- e.tags
    attributes <- e.attributes
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = emit_sql(workspace, tmp_path / "out", "clickhouse")
    art = next(a for a in artifacts if a.ref == "events.EventRow@1")
    assert "Array(String)" in art.content
    assert "Map(String, String)" in art.content


def test_emit_sql_postgres_array_and_jsonb(tmp_path):
    (tmp_path / "model.mdl").write_text(
        """
domain events {
  owner: "test-team"
  entity Event @ 1 (additive) {
    @key eventId: uuid
    tags: array<string>
    metadata: map<string, int>
  }

  projection EventRow @ 1
    from events.Event @ 1 as e
  {
    eventId <- e.eventId
    tags <- e.tags
    metadata <- e.metadata
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = emit_sql(workspace, tmp_path / "out", "postgres")
    art = next(a for a in artifacts if a.ref == "events.EventRow@1")
    assert "tags TEXT[] NOT NULL" in art.content
    assert "metadata JSONB NOT NULL" in art.content


def test_emit_sql_postgres_qualified_value_type_is_jsonb(tmp_path):
    (tmp_path / "model.mdl").write_text(
        """
domain patient {
  owner: "patient-team"
  value Address @ 0 (additive) {
    street: string
  }
}
domain billing {
  owner: "billing-team"
  entity Invoice @ 1 (additive) {
    @key invoiceId: uuid
    address: patient.Address
  }
  projection InvoiceRow @ 1 from billing.Invoice @ 1 as i {
    invoiceId <- i.invoiceId
    address <- i.address
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = emit_sql(workspace, tmp_path / "out", "postgres")
    art = next(a for a in artifacts if a.ref == "billing.InvoiceRow@1")
    assert "address JSONB NOT NULL" in art.content


def test_emit_sql_no_artifacts_for_models_only(tmp_path):
    """emit_sql only emits DDL for projections, not standalone models."""
    (tmp_path / "model.mdl").write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    name: string
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = emit_sql(workspace, tmp_path / "out", "postgres")
    assert artifacts == []


def test_emit_sql_artifact_path_is_flat(tmp_path):
    (tmp_path / "model.mdl").write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    name: string
  }

  projection CustomerView @ 1
    from customer.Customer @ 1 as c
  {
    customerId <- c.customerId
    name <- c.name
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = emit_sql(workspace, tmp_path / "out", "postgres")
    art = next(a for a in artifacts if a.ref == "customer.CustomerView@1")
    assert art.path.name == "customer.CustomerView.v1.sql"


def test_postgres_ddl_includes_secondary_index(tmp_path):
    (tmp_path / "model.mdl").write_text(
        """
domain platform {
  owner: "test-team"

  entity Order @ 1 (additive) {
    @key orderId:    uuid
         customerId: uuid
         createdAt:  timestamp
  }

  index Order @ 1 {
    primary orderId
    secondary byCustomer {
      key:    [customerId]
      sort:   [createdAt desc]
      unique: false
    }
  }

  auto projections Order @ 1 {
    db
  }
}

binding pg-conn {
  adapter: postgres
}

binding order-binding {
  model: platform.Order @ 1
  adapter: pg-conn
  table: "orders"
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = emit_sql(workspace, tmp_path / "out", "postgres")
    art = next(a for a in artifacts if a.ref == "platform.OrderDb@1")
    assert "CREATE INDEX IF NOT EXISTS orders_by_customer ON orders (customer_id, created_at DESC);" in art.content


def test_postgres_foreign_key_uses_referenced_model_binding(tmp_path):
    (tmp_path / "model.mdl").write_text(
        """
domain billing {
  owner: "billing-team"
  entity Invoice @ 1 (additive) {
    @key invoiceId: uuid
    customerId: ref<customers.Customer @ 1>
  }
  auto projections Invoice @ 1 { db }
}

domain customers {
  owner: "customer-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
  }
  auto projections Customer @ 1 { db }
}

binding pg {
  adapter: postgres
}

binding invoice-table {
  model: billing.Invoice @ 1
  adapter: pg
  table: "invoice_records"
}

binding customer-table {
  model: customers.Customer @ 1
  adapter: pg
  table: "customer_records"
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = emit_sql(workspace, tmp_path / "out", "postgres")
    invoice = next(a for a in artifacts if a.ref == "billing.InvoiceDb@1")

    assert "FOREIGN KEY (customer_id) REFERENCES customer_records (customer_id)" in invoice.content
    assert "REFERENCES customer (customer_id)" not in invoice.content


def test_postgres_foreign_key_uses_default_db_projection_name(tmp_path):
    (tmp_path / "model.mdl").write_text(
        """
domain billing {
  owner: "billing-team"
  entity Invoice @ 1 (additive) {
    @key invoiceId: uuid
    customerId: ref<customers.Customer @ 1>
  }
  auto projections Invoice @ 1 { db }
}

domain customers {
  owner: "customer-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
  }
  auto projections Customer @ 1 { db }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = emit_sql(workspace, tmp_path / "out", "postgres")
    invoice = next(a for a in artifacts if a.ref == "billing.InvoiceDb@1")

    assert "FOREIGN KEY (customer_id) REFERENCES customer_db (customer_id)" in invoice.content


def test_postgres_overlay_names_flow_through_keys_indexes_and_foreign_keys(tmp_path):
    (tmp_path / "model.mdl").write_text(
        """
domain billing {
  owner: "billing-team"
  entity Invoice @ 1 (additive) {
    @key invoiceId: uuid
    customerId: ref<customers.Customer @ 1>
  }
  index Invoice @ 1 {
    primary invoiceId
    secondary byCustomer { key: [customerId] }
  }
  auto projections Invoice @ 1 { db }
}

domain customers {
  owner: "customer-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
  }
  auto projections Customer @ 1 { db }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    overlay = parse_overlay(
        {
            "target": "sql-postgres",
            "version": 1,
            "models": {
                "billing.Invoice@1": {"table": "invoices"},
                "customers.Customer@1": {"table": "customer_records"},
            },
            "fields": {
                "billing.Invoice@1#invoiceId": {"column": "id"},
                "billing.Invoice@1#customerId": {"column": "customerId"},
                "customers.Customer@1#customerId": {"column": "id"},
            },
        }
    )

    artifacts = emit_sql(workspace, tmp_path / "out", "postgres", overlay)
    invoice = next(a for a in artifacts if a.ref == "billing.InvoiceDb@1")

    assert "CREATE TABLE IF NOT EXISTS invoices" in invoice.content
    assert "id UUID NOT NULL PRIMARY KEY" in invoice.content
    assert "CREATE INDEX IF NOT EXISTS invoices_by_customer ON invoices (customerId);" in invoice.content
    assert "FOREIGN KEY (customerId) REFERENCES customer_records (id)" in invoice.content


def test_postgres_ddl_unique_secondary_index_uses_unique_keyword(tmp_path):
    (tmp_path / "model.mdl").write_text(
        """
domain platform {
  owner: "test-team"

  entity Order @ 1 (additive) {
    @key orderId: uuid
         email:   string
  }

  index Order @ 1 {
    primary orderId
    secondary byEmail {
      key:    [email]
      unique: true
    }
  }

  auto projections Order @ 1 {
    db
  }
}

binding pg-conn {
  adapter: postgres
}

binding order-binding {
  model: platform.Order @ 1
  adapter: pg-conn
  table: "orders"
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = emit_sql(workspace, tmp_path / "out", "postgres")
    art = next(a for a in artifacts if a.ref == "platform.OrderDb@1")
    assert "CREATE UNIQUE INDEX IF NOT EXISTS orders_by_email ON orders (email);" in art.content


def test_clickhouse_ddl_emits_secondary_index_as_inline_data_skipping_index(tmp_path):
    (tmp_path / "model.mdl").write_text(
        """
domain platform {
  owner: "test-team"

  entity Order @ 1 (additive) {
    @key orderId: uuid
         email:   string
  }

  index Order @ 1 {
    primary orderId
    secondary byEmail {
      key: [email]
    }
  }

  auto projections Order @ 1 {
    db
  }
}

binding ch-conn {
  adapter: clickhouse
}

binding order-binding {
  model: platform.Order @ 1
  adapter: ch-conn
  table: "orders"
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = emit_sql(workspace, tmp_path / "out", "clickhouse")
    art = next(a for a in artifacts if a.ref == "platform.OrderDb@1")
    assert "INDEX idx_by_email (email) TYPE bloom_filter GRANULARITY 1" in art.content
    assert art.warnings == []


def test_clickhouse_ddl_uses_minmax_for_datetime_secondary_index(tmp_path):
    (tmp_path / "model.mdl").write_text(
        """
domain platform {
  owner: "test-team"

  entity Order @ 1 (additive) {
    @key orderId: uuid
    issuedAt: timestamp
  }

  index Order @ 1 {
    primary orderId
    secondary byIssuedAt {
      key: [issuedAt]
    }
  }

  auto projections Order @ 1 {
    db
  }
}

binding ch-conn {
  adapter: clickhouse
}

binding order-binding {
  model: platform.Order @ 1
  adapter: ch-conn
  table: "orders"
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = emit_sql(workspace, tmp_path / "out", "clickhouse")
    art = next(a for a in artifacts if a.ref == "platform.OrderDb@1")
    assert "INDEX idx_by_issued_at (issued_at) TYPE minmax GRANULARITY 1" in art.content
    assert "INDEX idx_by_issued_at (issued_at) TYPE bloom_filter" not in art.content


def test_clickhouse_ddl_unique_secondary_index_warns_uniqueness_not_enforced(tmp_path):
    (tmp_path / "model.mdl").write_text(
        """
domain platform {
  owner: "test-team"

  entity Order @ 1 (additive) {
    @key orderId: uuid
         email:   string
  }

  index Order @ 1 {
    primary orderId
    secondary byEmail {
      key:    [email]
      unique: true
    }
  }

  auto projections Order @ 1 {
    db
  }
}

binding ch-conn {
  adapter: clickhouse
}

binding order-binding {
  model: platform.Order @ 1
  adapter: ch-conn
  table: "orders"
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = emit_sql(workspace, tmp_path / "out", "clickhouse")
    art = next(a for a in artifacts if a.ref == "platform.OrderDb@1")
    assert "INDEX idx_by_email (email) TYPE bloom_filter GRANULARITY 1" in art.content
    assert len(art.warnings) == 1
    assert "cannot enforce uniqueness" in art.warnings[0]


def test_sql_dialect_registry_lists_postgres_and_clickhouse():
    from modelable.emitters.sql import list_sql_dialects

    dialects = {dialect.name: dialect.description for dialect in list_sql_dialects()}

    assert set(dialects) == {"postgres", "clickhouse"}
    assert all(description for description in dialects.values())


def test_emit_sql_still_rejects_unknown_dialect(tmp_path):
    (tmp_path / "model.mdl").write_text(
        """
domain billing {
  owner: "test-team"
  entity Invoice @ 1 (additive) {
    @key invoiceId: uuid
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)

    import pytest

    with pytest.raises(ValueError, match="unsupported SQL dialect: 'mysql'"):
        emit_sql(workspace, tmp_path / "dist", "mysql")


def test_postgres_mapping_names_flow_through_keys_indexes_and_foreign_keys(tmp_path):
    """A storage `mapping`'s table/column `as` overrides (T13, D7) stay consistent
    across CREATE TABLE, primary key, secondary index and foreign key clauses --
    the same guarantee already proven for the legacy overlay above."""
    (tmp_path / "model.mdl").write_text(
        """
domain billing {
  owner: "billing-team"
  entity Invoice @ 1 (additive) {
    @key invoiceId: uuid
    customerId: ref<customers.Customer @ 1>
  }
  index Invoice @ 1 {
    primary invoiceId
    secondary byCustomer { key: [customerId] }
  }
  auto projections Invoice @ 1 { db }
  mapping StorageNames for Invoice @ 1 {
    sql-postgres {
      as "invoices"
      invoiceId as "id"
      customerId as "customerId"
    }
  }
}

domain customers {
  owner: "customer-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
  }
  auto projections Customer @ 1 { db }
  mapping StorageNames for Customer @ 1 {
    sql-postgres {
      as "customer_records"
      customerId as "id"
    }
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)

    artifacts = emit_sql(workspace, tmp_path / "out", "postgres")
    invoice = next(a for a in artifacts if a.ref == "billing.InvoiceDb@1")

    assert "CREATE TABLE IF NOT EXISTS invoices" in invoice.content
    assert "id UUID NOT NULL PRIMARY KEY" in invoice.content
    assert "CREATE INDEX IF NOT EXISTS invoices_by_customer ON invoices (customerId);" in invoice.content
    assert "FOREIGN KEY (customerId) REFERENCES customer_records (id)" in invoice.content


def test_postgres_mapping_table_name_overrides_binding(tmp_path):
    """A mapping's declaration-level `as` (T13, D7) takes priority over a binding's
    `table` for the same model."""
    (tmp_path / "all.mdl").write_text(
        """
domain orders {
  owner: "test-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    total: int
  }

  projection OrderRow @ 1
    from orders.Order @ 1 as o
  {
    orderId <- o.orderId
    total <- o.total
  }

  mapping StorageNames for Order @ 1 {
    sql-postgres {
      as "orders_v2"
    }
  }
}

binding pg-conn {
  adapter: postgres
}

binding order-binding {
  model: orders.Order @ 1
  adapter: pg-conn
  table: "orders"
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    assert workspace.errors == []

    artifacts = emit_sql(workspace, tmp_path / "out", "postgres")
    art = next(a for a in artifacts if a.ref == "orders.OrderRow@1")

    assert "CREATE TABLE IF NOT EXISTS orders_v2" in art.content


def test_postgres_ambiguous_table_name_mapping_selection_fails(tmp_path):
    """Two named mappings both claiming a model's storage name for the same
    target must fail without an explicit selection, never silently picking
    one (T13, D1/D7)."""
    (tmp_path / "model.mdl").write_text(
        """
domain orders {
  owner: "test-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
  }
  projection OrderRow @ 1 from orders.Order @ 1 as o {
    orderId <- o.orderId
  }
  mapping Legacy for Order @ 1 {
    sql-postgres {
      as "orders_legacy"
    }
  }
  mapping Current for Order @ 1 {
    sql-postgres {
      as "orders_current"
    }
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)

    with pytest.raises(MappingSelectionError):
        emit_sql(workspace, tmp_path / "out", "postgres")


def test_clickhouse_mapping_names_flow_through_order_by_and_secondary_index(tmp_path):
    """A storage `mapping`'s table/column `as` overrides (T14, D7) stay consistent
    across CREATE TABLE, the ORDER BY key clause and a secondary index on ClickHouse,
    mirroring T13's postgres guarantee for the clickhouse dialect dispatch."""
    (tmp_path / "model.mdl").write_text(
        """
domain platform {
  owner: "test-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
         email:   string
  }
  index Order @ 1 {
    primary orderId
    secondary byEmail { key: [email] }
  }
  auto projections Order @ 1 { db }
  mapping StorageNames for Order @ 1 {
    sql-clickhouse {
      as "orders_ch"
      orderId as "id"
      email as "email_address"
    }
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)

    artifacts = emit_sql(workspace, tmp_path / "out", "clickhouse")
    art = next(a for a in artifacts if a.ref == "platform.OrderDb@1")

    assert "CREATE TABLE IF NOT EXISTS orders_ch" in art.content
    assert "ORDER BY (id);" in art.content
    assert "INDEX idx_by_email (email_address) TYPE bloom_filter GRANULARITY 1" in art.content


def test_clickhouse_mapping_isolated_from_postgres_only_mapping(tmp_path):
    """A mapping's `sql-postgres` target block must not apply when emitting
    `sql-clickhouse` for the same declaration -- each dialect resolves only its
    own target block (T14, D7)."""
    (tmp_path / "model.mdl").write_text(
        """
domain platform {
  owner: "test-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
  }
  auto projections Order @ 1 { db }
  mapping StorageNames for Order @ 1 {
    sql-postgres {
      as "orders_pg_only"
    }
  }
}

binding ch-conn {
  adapter: clickhouse
}

binding order-binding {
  model: platform.Order @ 1
  adapter: ch-conn
  table: "orders_binding"
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)

    artifacts = emit_sql(workspace, tmp_path / "out", "clickhouse")
    art = next(a for a in artifacts if a.ref == "platform.OrderDb@1")

    assert "CREATE TABLE IF NOT EXISTS orders_binding" in art.content
    assert "orders_pg_only" not in art.content
