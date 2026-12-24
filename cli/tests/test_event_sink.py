from __future__ import annotations

import json

from modelable.compiler.workspace import load_workspace
from modelable.emitters.event_sink import emit_event_sink
from modelable.planner.plans import build_plan_documents
from modelable.planner.protocol import PLAN_V1_SCHEMA

_MODEL = """
domain booking {
  entity Appointment @ 1 (additive) {
    @key
    appointmentId: uuid
    status: string
  }

  auto projections Appointment @ 1 {
    event on [created, deleted]
  }
}
"""


def test_event_sink_requests_v1_plan_documents(tmp_path, monkeypatch):
    (tmp_path / "booking.mdl").write_text(_MODEL, encoding="utf-8")
    workspace = load_workspace(tmp_path)
    observed: list[dict[str, object]] = []

    def observe_plan_request(workspace, **kwargs):
        observed.append(kwargs)
        return build_plan_documents(workspace, **kwargs)

    monkeypatch.setattr("modelable.emitters.event_sink.build_plan_documents", observe_plan_request)

    emit_event_sink(workspace, tmp_path / "out")

    assert observed == [{"schema": PLAN_V1_SCHEMA}]


def test_event_sink_emits_envelope_outbox_and_event_payload_schema(tmp_path):
    (tmp_path / "booking.mdl").write_text(_MODEL, encoding="utf-8")

    artifacts = emit_event_sink(load_workspace(tmp_path), tmp_path / "out")

    assert len(artifacts) == 1
    artifact = artifacts[0]
    assert artifact.path == tmp_path / "out" / "event-sink.json"
    document = json.loads(artifact.content)
    assert document["format"] == "modelable.event-sink.v1"
    assert document["envelope"]["required"] == [
        "domain",
        "model",
        "version",
        "operation",
        "key",
        "timestamp",
        "payload",
    ]
    event = document["events"][0]
    assert event["channel"] == "booking.Appointment.events.v1"
    assert event["operations"] == ["insert", "delete"]
    assert event["payload_schema"]["$ref"] in {
        f"#/components/schemas/{schema_id}" for schema_id in document["components"]["schemas"]
    }
    assert document["outbox"]["delivery"] == "transactional"


def test_event_sink_preserves_channel_and_operations_across_a_payload_rename(tmp_path):
    """Renaming a payload field (or the event projection itself) must never
    change the event's channel or operation set, and two different Event
    projections with a same-named, differently-shaped nested payload field
    must never collide in the shared components.schemas dict (T25, T23,
    D4)."""
    (tmp_path / "model.mdl").write_text(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    address: object { street: string secretNote: string }
  }
  entity Shipment @ 1 (additive) {
    @key shipmentId: uuid
    address: object { street: string }
  }
  projection OrderEvent @ 1 from orders.Order @ 1 as o {
    orderId <- o.orderId
    shippingAddress <- o.address
  }
  projection ShipmentEvent @ 1 from orders.Shipment @ 1 as s {
    shipmentId <- s.shipmentId
    address <- s.address
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    document = json.loads(emit_event_sink(workspace, tmp_path / "out")[0].content)

    events_by_ref = {event["ref"]: event for event in document["events"]}
    order_event = events_by_ref["orders.OrderEvent@1"]
    shipment_event = events_by_ref["orders.ShipmentEvent@1"]
    assert order_event["channel"] == "orders.Order.events.v1"
    assert shipment_event["channel"] == "orders.Shipment.events.v1"
    assert order_event["operations"] == ["insert", "update", "delete"]

    order_schema = document["components"]["schemas"][order_event["payload_schema"]["$ref"].rsplit("/", 1)[-1]]
    shipment_schema = document["components"]["schemas"][shipment_event["payload_schema"]["$ref"].rsplit("/", 1)[-1]]
    order_address_ref = order_schema["properties"]["shippingAddress"]["$ref"]
    shipment_address_ref = shipment_schema["properties"]["address"]["$ref"]
    assert order_address_ref != shipment_address_ref

    order_address = document["components"]["schemas"][order_address_ref.rsplit("/", 1)[-1]]
    shipment_address = document["components"]["schemas"][shipment_address_ref.rsplit("/", 1)[-1]]
    assert set(order_address["properties"]) == {"street", "secretNote"}
    assert set(shipment_address["properties"]) == {"street"}
