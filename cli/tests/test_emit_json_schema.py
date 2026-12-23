import hashlib
import json
from pathlib import PurePath, PurePosixPath
from typing import get_type_hints

from click.testing import CliRunner
from jsonschema import Draft202012Validator

from modelable.cli import cli
from modelable.compiler.workspace import load_workspace
from modelable.emitters.base import EmittedArtifact, render_artifact_text
from modelable.emitters.json_schema import emit_json_schema, emit_json_schema_artifacts
from modelable.emitters.json_schema_plan import emit_json_schema_plan
from modelable.planner.plans import build_plan_documents
from modelable.planner.protocol import PLAN_V1_SCHEMA


def test_json_schema_emitter_requests_v1_plan_documents(tmp_path, monkeypatch):
    (tmp_path / "workspace.mdl").write_text(
        """
domain customer {
  entity Customer @ 1 { id: uuid }
  projection CustomerView @ 1 from Customer @ 1 as c { id <- c.id }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    observed: list[dict[str, object]] = []

    def observe_plan_request(workspace, **kwargs):
        observed.append(kwargs)
        return build_plan_documents(workspace, **kwargs)

    monkeypatch.setattr("modelable.emitters.json_schema.build_plan_documents", observe_plan_request)

    emit_json_schema_artifacts(workspace)

    assert observed == [{"schema": PLAN_V1_SCHEMA}]


def test_json_schema_artifacts_are_relative_and_rendered_in_memory(tmp_path):
    source = tmp_path / "workspace.mdl"
    source.write_text(
        'domain customer {\n  owner: "team"\n  entity Customer @ 1 (additive) {\n    @key id: uuid\n  }\n}\n',
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)

    artifacts = emit_json_schema_artifacts(workspace)

    assert [artifact.path for artifact in artifacts] == [PurePosixPath("customer.Customer.v1.json")]
    rendered = render_artifact_text(artifacts[0])
    assert rendered.endswith("\n")
    assert '"title": "Customer"' in rendered
    assert not (tmp_path / "customer.Customer.v1.json").exists()


def test_emitted_artifact_path_contract_accepts_pure_paths():
    assert get_type_hints(EmittedArtifact)["path"] is PurePath


def test_projection_json_schema_plan_consumer_preserves_existing_output(tmp_path):
    source = tmp_path / "workspace.mdl"
    source.write_text(
        """
domain customer {
  owner: "customer-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    name: string
    age?: int
  }
  projection CustomerView @ 1 from Customer @ 1 as c {
    customerId <- c.customerId
    name <- c.name
    age <- c.age
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    plan = next(
        item for item in build_plan_documents(workspace, schema=PLAN_V1_SCHEMA) if item["projection"] == "CustomerView"
    )

    existing = next(item for item in emit_json_schema_artifacts(workspace) if item.ref == "customer.CustomerView@1")
    migrated = emit_json_schema_plan(plan, PurePosixPath(), domain_owner="customer-team")

    assert migrated.content == existing.content
    assert migrated.content_hash == existing.content_hash


def test_discriminated_union_emits_one_of_and_discriminator(tmp_path):
    source = tmp_path / "workspace.mdl"
    source.write_text(
        """
domain payments {
  entity Card @ 1 (additive) {
    number: string
  }
  entity Bank @ 1 (additive) {
    iban: string
  }
  entity Payment @ 1 (additive) {
    method: union<kind> { card: ref<payments.Card>, bank: ref<payments.Bank> }
  }
}
""",
        encoding="utf-8",
    )

    artifact = next(
        item
        for item in emit_json_schema_artifacts(load_workspace(tmp_path))
        if item.artifact_id == "payments.Payment.v1"
    )

    union_schema = artifact.content["properties"]["method"]
    assert union_schema["discriminator"] == {
        "propertyName": "kind",
        "mapping": {
            "bank": "#/$defs/payments.Bank.v1",
            "card": "#/$defs/payments.Card.v1",
        },
    }
    assert [item["allOf"][1]["properties"]["kind"]["const"] for item in union_schema["oneOf"]] == ["card", "bank"]


def test_emit_simple_model(tmp_path):
    mdl = tmp_path / "test.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "customer-team"
  contact: "customer-team@example.com"
  description: "Customer identity and lifecycle."
    entity Customer @ 1 (additive) {
    @key customerId: uuid
    name: string
    age?: int
    marketingConsent: bool = false
    address: object {
      line1: string
      line2?: string
    }
    active: bool
    balance: decimal(12, 2)
    tags: array<string>
    meta: map<string, int>
    status: enum(active, blocked)
    createdAt: timestamp
    birthDate: date
    wakeTime: time
    ttl: duration
    avatar: binary
  }
}
""",
        encoding="utf-8",
    )

    workspace = load_workspace(tmp_path)
    artifacts = emit_json_schema(workspace, tmp_path / "out")
    assert len(artifacts) == 1

    art = artifacts[0]
    assert art.target == "json-schema"
    assert art.ref == "customer.Customer@1"
    assert art.artifact_id == "customer.Customer.v1"
    assert (
        art.content_hash
        == hashlib.sha256((json.dumps(art.content, indent=2, ensure_ascii=False) + "\n").encode("utf-8")).hexdigest()
    )

    schema = art.content
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["type"] == "object"
    assert schema["title"] == "Customer"
    assert schema["x-modelable"]["domain"] == "customer"
    assert schema["x-modelable"]["owner"] == "customer-team"
    assert schema["x-modelable"]["contact"] == "customer-team@example.com"
    assert schema["x-modelable"]["description"] == "Customer identity and lifecycle."
    assert schema["x-modelable"]["version"] == 1

    props = schema["properties"]
    assert props["customerId"]["type"] == "string"
    assert props["customerId"]["format"] == "uuid"
    assert props["customerId"]["x-modelable-field"]["key"] is True

    assert props["name"]["type"] == "string"
    assert props["age"]["type"] == "integer"
    assert props["age"]["format"] == "int64"
    assert "age" not in schema.get("required", [])
    assert "customerId" in schema["required"]
    assert props["marketingConsent"]["default"] is False

    assert props["address"]["$ref"] == "#/$defs/Address"
    assert schema["$defs"]["Address"]["type"] == "object"
    assert schema["$defs"]["Address"]["properties"]["line1"]["type"] == "string"
    assert "line2" not in schema["$defs"]["Address"].get("required", [])

    assert props["active"]["type"] == "boolean"
    assert props["balance"]["type"] == "string"
    assert props["balance"]["pattern"] == r"^-?\d{1,10}(?:\.\d{1,2})?$"

    assert props["tags"]["type"] == "array"
    assert props["tags"]["items"]["type"] == "string"

    assert props["meta"]["type"] == "object"
    assert props["meta"]["additionalProperties"]["type"] == "integer"

    assert props["status"]["type"] == "string"
    assert props["status"]["enum"] == ["active", "blocked"]

    assert props["createdAt"]["format"] == "date-time"
    assert props["birthDate"]["format"] == "date"
    assert props["wakeTime"]["format"] == "time"
    assert props["ttl"]["format"] == "duration"
    assert props["avatar"]["contentEncoding"] == "base64"

    # Schema must validate
    Draft202012Validator.check_schema(schema)


def test_emit_fixed_width_integers_have_bounds(tmp_path):
    mdl = tmp_path / "test.mdl"
    mdl.write_text(
        """
domain types {
  owner: "test-team"
  entity Widths @ 1 (additive) {
    @key id: uuid
    a: u8
    e: u128
    j: i128
  }
}
""",
        encoding="utf-8",
    )

    workspace = load_workspace(tmp_path)
    artifacts = emit_json_schema(workspace, tmp_path / "out")
    schema = artifacts[0].content
    props = schema["properties"]

    assert props["a"]["type"] == "integer"
    assert props["a"]["minimum"] == 0
    assert props["a"]["maximum"] == 255

    assert props["e"]["type"] == "string"
    assert props["e"]["pattern"] == r"^\d+$"
    assert props["e"]["x-modelable-integer"] == "u128"

    assert props["j"]["type"] == "string"
    assert props["j"]["pattern"] == r"^-?\d+$"
    assert props["j"]["x-modelable-integer"] == "i128"

    Draft202012Validator.check_schema(schema)


def test_emit_fixed_length_binary_has_length_extension(tmp_path):
    mdl = tmp_path / "test.mdl"
    mdl.write_text(
        """
domain types {
  owner: "test-team"
  entity Widths @ 1 (additive) {
    @key id: uuid
    keyHash: binary(32)
    avatar: binary
  }
}
""",
        encoding="utf-8",
    )

    workspace = load_workspace(tmp_path)
    artifacts = emit_json_schema(workspace, tmp_path / "out")
    schema = artifacts[0].content
    props = schema["properties"]

    assert props["keyHash"]["type"] == "string"
    assert props["keyHash"]["contentEncoding"] == "base64"
    assert props["keyHash"]["x-modelable-fixed-length"] == 32
    assert "x-modelable-fixed-length" not in props["avatar"]

    Draft202012Validator.check_schema(schema)


def test_emit_projection_with_lineage(tmp_path):
    mdl = tmp_path / "test.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    legalName: string
    @pii
    email?: string
  }

  projection CustomerBrief @ 1
    from customer.Customer @ 1 as c
    where c.status == "active"
    group by c.status
  {
    briefId <- c.customerId
    displayName = c.legalName + " (" + c.email + ")"
  }
}
""",
        encoding="utf-8",
    )

    workspace = load_workspace(tmp_path)
    artifacts = emit_json_schema(workspace, tmp_path / "out")
    proj_artifacts = [a for a in artifacts if a.ref == "customer.CustomerBrief@1"]
    assert len(proj_artifacts) == 1

    schema = proj_artifacts[0].content
    props = schema["properties"]

    assert schema["x-modelable"]["where"] == 'c.status == "active"'
    assert schema["x-modelable"]["groupBy"] == ["c.status"]
    assert props["briefId"]["x-modelable-lineage"]["kind"] == "direct"
    assert props["briefId"]["x-modelable-lineage"]["source"] == "c.customerId"
    assert props["briefId"]["x-modelable-lineage"]["sourceModel"] == "customer.Customer"

    assert props["displayName"]["x-modelable-lineage"]["kind"] == "computed"
    assert "c.legalName" in props["displayName"]["x-modelable-lineage"]["expression"]

    Draft202012Validator.check_schema(schema)


def test_emit_projection_with_source_version_range_uses_matching_source_types(tmp_path):
    mdl = tmp_path / "test.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    name: string
  }

  entity Customer @ 2 (additive) {
    @key customerId: uuid
    name: int
    email: string
  }

  projection CustomerView @ 1
    from customer.Customer @ >=1<3 as c
  {
    customerId <- c.customerId
    name <- c.name
  }
}
""",
        encoding="utf-8",
    )

    workspace = load_workspace(tmp_path)
    artifacts = emit_json_schema(workspace, tmp_path / "out")
    schema = next(artifact.content for artifact in artifacts if artifact.ref == "customer.CustomerView@1")

    assert schema["x-modelable"]["source"]["version"] == {
        "kind": "range",
        "minInclusive": 1,
        "maxExclusive": 3,
    }
    assert schema["properties"]["name"]["type"] == "integer"
    assert schema["properties"]["name"]["format"] == "int64"


def test_emit_classification_extension(tmp_path):
    mdl = tmp_path / "test.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    @classification("confidential")
    ssn?: string
  }
}
""",
        encoding="utf-8",
    )

    workspace = load_workspace(tmp_path)
    artifacts = emit_json_schema(workspace, tmp_path / "out")
    props = artifacts[0].content["properties"]
    assert props["ssn"]["x-modelable-classification"] == "confidential"


def test_emit_ref_type(tmp_path):
    mdl = tmp_path / "test.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    address: ref<address.Address>
  }
}
""",
        encoding="utf-8",
    )

    workspace = load_workspace(tmp_path)
    artifacts = emit_json_schema(workspace, tmp_path / "out")
    props = artifacts[0].content["properties"]
    assert props["address"]["type"] == "string"
    assert props["address"]["x-modelable-ref"] == "address.Address"


def test_emit_inline_object_uses_nested_defs(tmp_path):
    mdl = tmp_path / "test.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    shipping: object {
      address: object {
        line1: string
        line2?: string
      }
    }
  }
}
""",
        encoding="utf-8",
    )

    workspace = load_workspace(tmp_path)
    artifacts = emit_json_schema(workspace, tmp_path / "out")
    schema = artifacts[0].content

    assert schema["properties"]["shipping"]["$ref"] == "#/$defs/Shipping"
    assert schema["$defs"]["Shipping"]["properties"]["address"]["$ref"] == "#/$defs/ShippingAddress"
    assert schema["$defs"]["Shipping"]["title"] == "Shipping"
    assert schema["$defs"]["ShippingAddress"]["title"] == "ShippingAddress"
    assert schema["$defs"]["ShippingAddress"]["properties"]["line1"]["type"] == "string"
    assert "line2" not in schema["$defs"]["ShippingAddress"].get("required", [])


def test_emit_named_type_warns_on_placeholder(tmp_path):
    mdl = tmp_path / "test.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    address: Address
  }
}
""",
        encoding="utf-8",
    )

    workspace = load_workspace(tmp_path)
    artifacts = emit_json_schema(workspace, tmp_path / "out")
    art = artifacts[0]
    assert art.content["properties"]["address"]["$ref"] == "#/$defs/Address"
    assert art.content["$defs"]["Address"]["x-modelable-field"]["namedType"] == "Address"
    assert art.content["$defs"]["Address"]["title"] == "Address"
    assert art.warnings
    assert any("EMIT002" in warning for warning in art.warnings)


def test_emit_validates_against_draft202012(tmp_path):
    mdl = tmp_path / "test.mdl"
    mdl.write_text(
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
    artifacts = emit_json_schema(workspace, tmp_path / "out")
    for art in artifacts:
        assert not art.warnings
        Draft202012Validator.check_schema(art.content)


def test_emit_json_schema_output_unchanged_after_schema_mapping_extraction(tmp_path):
    mdl = tmp_path / "test.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "customer-team"
  contact: "customer-team@example.com"
  description: "Customer identity and lifecycle."
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    name: string
    age?: int
    marketingConsent: bool = false
    address: object {
      line1: string
      line2?: string
    }
    active: bool
    balance: decimal(12, 2)
    tags: array<string>
    meta: map<string, int>
    status: enum(active, blocked)
    createdAt: timestamp
    birthDate: date
    wakeTime: time
    ttl: duration
    avatar: binary
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = emit_json_schema(workspace, tmp_path / "out")
    assert len(artifacts) == 1
    rendered = render_artifact_text(artifacts[0])
    Draft202012Validator.check_schema(artifacts[0].content)
    # Pin the exact serialized shape so the extraction refactor in this task
    # cannot silently change json_schema.py's output.
    assert artifacts[0].content["properties"]["balance"] == {
        "type": "string",
        "pattern": r"^-?\d{1,10}(?:\.\d{1,2})?$",
        "x-modelable-field": {"decimalPrecision": 12, "decimalScale": 2},
    }
    assert artifacts[0].content["properties"]["avatar"] == {
        "type": "string",
        "contentEncoding": "base64",
    }
    assert artifacts[0].content["properties"]["tags"] == {
        "type": "array",
        "items": {"type": "string"},
    }
    assert artifacts[0].content["properties"]["meta"] == {
        "type": "object",
        "additionalProperties": {"type": "integer", "format": "int64"},
    }
    assert artifacts[0].content["properties"]["status"] == {
        "type": "string",
        "enum": ["active", "blocked"],
    }
    assert rendered.endswith("\n")


def test_cli_compile_json_schema_writes_files(tmp_path):
    mdl = tmp_path / "customer.mdl"
    mdl.write_text(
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

    out = tmp_path / "dist" / "jsonschema"
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        result = runner.invoke(
            cli,
            ["compile", str(mdl), "--target", "json-schema", "--out", str(out)],
        )

    assert result.exit_code == 0
    assert (out / "customer.Customer.v1.json").exists()
    assert any(
        len(part) == 64 and all(ch in "0123456789abcdef" for ch in part.lower()) for part in result.output.split()
    )
    schema = json.loads((out / "customer.Customer.v1.json").read_text(encoding="utf-8"))
    assert schema["title"] == "Customer"
    Draft202012Validator.check_schema(schema)


def test_emit_json_primitive_type_is_empty_schema(tmp_path):
    mdl = tmp_path / "test.mdl"
    mdl.write_text(
        """
domain example {
  owner: "test-team"
  entity Widget @ 1 (additive) {
    @key id: uuid
    payload: json
    attributes: map<string, json>
    tags: array<json>
  }
}
""",
        encoding="utf-8",
    )

    workspace = load_workspace(tmp_path)
    artifacts = emit_json_schema(workspace, tmp_path / "out")
    schema = artifacts[0].content
    props = schema["properties"]

    assert props["payload"] == {}
    assert props["attributes"]["type"] == "object"
    assert props["attributes"]["additionalProperties"] == {}
    assert props["tags"]["type"] == "array"
    assert props["tags"]["items"] == {}

    Draft202012Validator.check_schema(schema)


def test_emit_json_schema_uuid_v7_adds_version_extension(tmp_path):
    mdl = tmp_path / "test.mdl"
    mdl.write_text(
        """
domain platform {
  owner: "test-team"
  entity Command @ 1 (additive) {
    @key commandId: uuid(7)
            legacyId: uuid
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = emit_json_schema(workspace, tmp_path / "out")
    art = next(a for a in artifacts if a.ref == "platform.Command@1")
    props = art.content["properties"]
    assert props["commandId"]["x-modelable-uuid-version"] == 7
    assert "x-modelable-uuid-version" not in props["legacyId"]


def test_emit_json_schema_separates_presence_from_nullability(tmp_path):
    (tmp_path / "commerce.mdl").write_text(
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
""",
        encoding="utf-8",
    )

    schema = emit_json_schema(load_workspace(tmp_path), tmp_path / "out")[0].content

    assert schema["required"] == ["requiredNonNull", "requiredNullable"]
    assert schema["properties"]["requiredNonNull"]["type"] == "string"
    assert schema["properties"]["optionalNonNull"]["type"] == "string"
    assert schema["properties"]["requiredNullable"]["type"] == ["string", "null"]
    assert schema["properties"]["optionalNullable"]["type"] == ["string", "null"]


def test_emit_json_schema_preserves_composite_key_metadata(tmp_path):
    (tmp_path / "orders.mdl").write_text(
        """
domain orders {
  owner: "orders-team"
  entity OrderLine @ 1 (additive) {
    @key orderId: uuid
    @key lineNumber: int
    quantity: int
  }
}
""",
        encoding="utf-8",
    )

    schema = emit_json_schema(load_workspace(tmp_path), tmp_path / "out")[0].content

    assert schema["required"] == ["orderId", "lineNumber", "quantity"]
    assert schema["properties"]["orderId"]["x-modelable-field"]["key"] is True
    assert schema["properties"]["lineNumber"]["x-modelable-field"]["key"] is True


def test_emit_and_compile_json_schema_supports_enum_projections(tmp_path):
    from click.testing import CliRunner

    from modelable.cli import cli

    mdl_file = tmp_path / "orders.mdl"
    mdl_file.write_text(
        """
domain orders {
  owner: "orders-team"
  semantic OrderStatus @ 1 (additive): enum(pending, active, blocked)
  enum projection PublicStatus @ 1 (additive) from OrderStatus @ 1 pick(active, blocked)

  entity Order @ 1 (additive) {
    @key orderId: uuid
    status: PublicStatus
    secondaryStatus: PublicStatus @ 1
  }

  projection OrderReply @ 1
    from orders.Order @ 1 as o
  {
    orderId <- o.orderId
    status <- o.status
    secondaryStatus <- o.secondaryStatus
  }
}
""",
        encoding="utf-8",
    )

    out = tmp_path / "dist"
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        result = runner.invoke(
            cli,
            ["compile", str(mdl_file), "--target", "json-schema", "--out", str(out)],
        )

    assert result.exit_code == 0, result.output
    model_schema = json.loads((out / "orders.Order.v1.json").read_text(encoding="utf-8"))
    proj_schema = json.loads((out / "orders.OrderReply.v1.json").read_text(encoding="utf-8"))
    for schema in (model_schema, proj_schema):
        assert schema["properties"]["status"]["$ref"] == "#/$defs/OrdersPublicStatus"
        assert schema["properties"]["secondaryStatus"]["$ref"] == "#/$defs/OrdersPublicStatus"
        assert schema["$defs"]["OrdersPublicStatus"] == {
            "title": "PublicStatus",
            "type": "string",
            "enum": ["active", "blocked"],
        }


def test_a_mapping_renamed_optional_nullable_field_keeps_format_and_required_set(tmp_path):
    """A mapping's effective name drives the emitted property key and its entry in
    `required`, together -- never the field's own source name once overridden (T06)."""
    (tmp_path / "workspace.mdl").write_text(
        """
domain customer {
  owner: "customer-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    nickname?: string
  }
  mapping Legacy for Customer @ 1 {
    json { nickname as "preferredName" }
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    assert workspace.errors == []

    artifacts = emit_json_schema(workspace, PurePosixPath())
    customer = next(artifact for artifact in artifacts if artifact.ref == "customer.Customer@1")

    assert "preferredName" in customer.content["properties"]
    assert "nickname" not in customer.content["properties"]
    assert "preferredName" not in customer.content.get("required", [])
    assert "customerId" in customer.content["required"]


def test_without_a_mapping_property_names_are_unaffected(tmp_path):
    (tmp_path / "workspace.mdl").write_text(
        """
domain customer {
  owner: "customer-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    nickname?: string
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    assert workspace.errors == []

    artifacts = emit_json_schema(workspace, PurePosixPath())
    customer = next(artifact for artifact in artifacts if artifact.ref == "customer.Customer@1")

    assert set(customer.content["properties"]) == {"customerId", "nickname"}
    assert customer.content["required"] == ["customerId"]
