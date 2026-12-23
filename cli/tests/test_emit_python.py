import hashlib

from click.testing import CliRunner

from modelable.cli import cli
from modelable.compiler.workspace import load_workspace
from modelable.emitters import python as python_emitter
from modelable.emitters.python import emit_python
from modelable.emitters.python_plan import emit_python_projection_plan
from modelable.planner.plans import build_plan_documents
from modelable.planner.protocol import PLAN_V1_SCHEMA


def test_emit_python_requests_v1_plan_documents(tmp_path, monkeypatch):
    mdl = tmp_path / "test.mdl"
    mdl.write_text(
        """
domain customer {
  entity Customer @ 1 (additive) {
    @key customerId: uuid
  }

  projection CustomerView @ 1
    from customer.Customer @ 1 as c
  {
    customerId <- c.customerId
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    observed: list[dict[str, object]] = []
    original = python_emitter.build_plan_documents

    def build_plans(workspace, **kwargs):
        observed.append(kwargs)
        return original(workspace, **kwargs)

    monkeypatch.setattr(python_emitter, "build_plan_documents", build_plans)

    emit_python(workspace, tmp_path / "out")

    assert observed == [{"schema": PLAN_V1_SCHEMA}]


def test_emit_python_model_and_projection(tmp_path):
    mdl = tmp_path / "test.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    displayName: string
    tags: array<string>
    nickname?: string
    attributes?: map<string, int>
    address?: object {
      line1: string
      line2?: string
    }
  }

  projection CustomerView @ 1
    from customer.Customer @ 1 as c
  {
    customerId <- c.customerId
    displayName <- c.displayName
    tags <- c.tags
    nickname <- c.nickname
    attributes <- c.attributes
    address <- c.address
  }
}
""",
        encoding="utf-8",
    )

    workspace = load_workspace(tmp_path)
    artifacts = emit_python(workspace, tmp_path / "out")
    refs = {artifact.ref for artifact in artifacts}
    assert "customer.Customer@1" in refs
    assert "customer.CustomerView@1" in refs

    model_art = next(artifact for artifact in artifacts if artifact.ref == "customer.Customer@1")
    assert model_art.content_hash == hashlib.sha256(model_art.content.encode("utf-8")).hexdigest()
    assert model_art.path.as_posix().endswith("customer/customer_customer_v1.py")
    assert "from __future__ import annotations" in model_art.content
    assert "from dataclasses import dataclass" in model_art.content
    assert "class CustomerCustomerV1:" in model_art.content
    assert "customerId: UUID" in model_art.content
    assert "displayName: str" in model_art.content
    assert "tags: list[str]" in model_art.content
    assert "nickname: Optional[str] = None" in model_art.content
    assert "attributes: Optional[dict[str, int]] = None" in model_art.content
    assert "address: Optional[CustomerCustomerV1Address] = None" in model_art.content
    assert "class CustomerCustomerV1Address:" in model_art.content
    assert "line1: str" in model_art.content
    assert "line2: Optional[str] = None" in model_art.content
    proj_art = next(artifact for artifact in artifacts if artifact.ref == "customer.CustomerView@1")
    assert proj_art.content_hash == hashlib.sha256(proj_art.content.encode("utf-8")).hexdigest()
    assert proj_art.path.as_posix().endswith("customer/customer_customer_view_v1.py")
    assert "class CustomerCustomerViewV1:" in proj_art.content
    assert "customerId: UUID" in proj_art.content
    assert "displayName: str" in proj_art.content
    assert "tags: list[str]" in proj_art.content
    assert "nickname: Optional[str] = None" in proj_art.content
    assert "attributes: Optional[dict[str, int]] = None" in proj_art.content
    assert "address: Optional[CustomerCustomerViewV1Address] = None" in proj_art.content
    assert "class CustomerCustomerViewV1Address:" in proj_art.content


def test_python_projection_plan_consumer_preserves_existing_output(tmp_path):
    mdl = tmp_path / "test.mdl"
    mdl.write_text(
        """
domain customer {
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
    plan = next(
        item for item in build_plan_documents(workspace, schema=PLAN_V1_SCHEMA) if item["projection"] == "CustomerView"
    )
    existing = next(item for item in emit_python(workspace, tmp_path / "out") if item.ref == "customer.CustomerView@1")

    migrated = emit_python_projection_plan(plan, tmp_path / "out")

    assert migrated.content == existing.content
    assert migrated.content_hash == existing.content_hash


def test_cli_compile_python_writes_files(tmp_path):
    mdl = tmp_path / "customer.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    displayName: string
    nickname?: string
  }
}
""",
        encoding="utf-8",
    )

    out = tmp_path / "dist" / "python"
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        result = runner.invoke(
            cli,
            ["compile", str(mdl), "--target", "python", "--out", str(out)],
        )

    assert result.exit_code == 0, result.output
    assert (out / "customer" / "customer_customer_v1.py").exists()
    assert any(
        len(part) == 64 and all(ch in "0123456789abcdef" for ch in part.lower()) for part in result.output.split()
    )
    text = (out / "customer" / "customer_customer_v1.py").read_text(encoding="utf-8")
    assert "class CustomerCustomerV1:" in text
    assert "customerId: UUID" in text
    assert "nickname: Optional[str] = None" in text


def test_emit_python_decimal_maps_to_decimal(tmp_path):
    mdl = tmp_path / "test.mdl"
    mdl.write_text(
        """
domain finance {
  owner: "test-team"
  entity Invoice @ 1 (additive) {
    @key invoiceId: uuid
    amount: decimal(12, 2)
    taxRate?: decimal(5, 4)
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = emit_python(workspace, tmp_path / "out")
    art = next(a for a in artifacts if a.ref == "finance.Invoice@1")
    assert "from decimal import Decimal" in art.content
    assert "amount: Decimal" in art.content
    assert "taxRate: Optional[Decimal] = None" in art.content


def test_emit_python_fixed_width_integers_map_to_int(tmp_path):
    mdl = tmp_path / "test.mdl"
    mdl.write_text(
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
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = emit_python(workspace, tmp_path / "out")
    art = next(a for a in artifacts if a.ref == "types.Widths@1")
    for name in "abcdefghij":
        assert f"{name}: int" in art.content
    assert art.warnings == []


def test_emit_python_fixed_length_binary_maps_to_bytes(tmp_path):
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
    artifacts = emit_python(workspace, tmp_path / "out")
    art = next(a for a in artifacts if a.ref == "types.Widths@1")
    assert "keyHash: bytes" in art.content
    assert "avatar: bytes" in art.content
    assert art.warnings == []


def test_emit_python_temporal_types_map_to_datetime(tmp_path):
    mdl = tmp_path / "test.mdl"
    mdl.write_text(
        """
domain events {
  owner: "test-team"
  entity Event @ 1 (additive) {
    @key eventId: uuid
    occurredAt: timestamp
    scheduledDate: date
    windowStart: time
    ttl: duration
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = emit_python(workspace, tmp_path / "out")
    art = next(a for a in artifacts if a.ref == "events.Event@1")
    assert "from datetime import date, datetime, time, timedelta" in art.content
    assert "occurredAt: datetime" in art.content
    assert "scheduledDate: date" in art.content
    assert "windowStart: time" in art.content
    assert "ttl: timedelta" in art.content


def test_emit_python_warns_on_computed_projection_field(tmp_path):
    mdl = tmp_path / "test.mdl"
    mdl.write_text(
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
    displayName = c.name + "!"
  }
}
""",
        encoding="utf-8",
    )
    from modelable.compiler.workspace import load_workspace
    from modelable.emitters.python import emit_python

    workspace = load_workspace(tmp_path)
    artifacts = emit_python(workspace, tmp_path / "out")
    proj_art = next(a for a in artifacts if a.ref == "customer.CustomerView@1")
    assert proj_art.warnings
    assert any("EMIT002" in w for w in proj_art.warnings)


def test_emit_python_projection_uses_source_field_types(tmp_path):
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

  projection CustomerView @ 2
    from customer.Customer @ 1 as c
  {
    customerId <- c.customerId
    name <- c.name
  }
}
""",
        encoding="utf-8",
    )
    from modelable.compiler.workspace import load_workspace
    from modelable.emitters.python import emit_python

    workspace = load_workspace(tmp_path)
    artifacts = emit_python(workspace, tmp_path / "out")
    proj_art = next(a for a in artifacts if a.ref == "customer.CustomerView@2")
    # name comes from Customer@1 (str), not Customer@2 (int)
    assert "name: str" in proj_art.content


def test_emit_python_pure_value_type_does_not_import_other_domains(tmp_path):
    source = tmp_path / "model.mdl"
    source.write_text(
        """domain patient {
  owner: "patient-team"
  value PatientId @ 1 (additive) {
    value: uuid
  }
}

domain pure {
  owner: "pure-team"
  entity Tag @ 1 (additive) {
    @key tagId: uuid
    label: string
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(source)
    artifact = next(item for item in emit_python(workspace, tmp_path / "out") if item.ref == "pure.Tag@1")
    assert "from patient." not in artifact.content


def test_emit_python_cross_domain_semantic_ref_emits_inline_primitive(tmp_path):
    source = tmp_path / "model.mdl"
    source.write_text(
        """domain patient {
  owner: "patient-team"
  semantic PatientId : uuid
}

domain billing {
  owner: "billing-team"
  entity Invoice @ 1 (additive) {
    @key invoiceId: uuid
    patientId: patient.PatientId
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(source)
    artifact = next(item for item in emit_python(workspace, tmp_path / "out") if item.ref == "billing.Invoice@1")
    assert "patientId: UUID" in artifact.content
    assert "PatientPatientId" not in artifact.content


def test_emit_python_cross_domain_value_ref_adds_one_import(tmp_path):
    source = tmp_path / "model.mdl"
    source.write_text(
        """domain patient {
  owner: "patient-team"
  value PatientId @ 1 (additive) {
    value: uuid
  }
}

domain billing {
  owner: "billing-team"
  entity Invoice @ 1 (additive) {
    @key invoiceId: uuid
    patientId: PatientId
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(source)
    artifact = next(item for item in emit_python(workspace, tmp_path / "out") if item.ref == "billing.Invoice@1")
    assert artifact.content.count("from patient.patient_patient_id_v1 import PatientPatientIdV1") == 1
    assert "patientId: PatientPatientIdV1" in artifact.content


def test_emit_python_same_domain_value_ref_imports_sibling_module(tmp_path):
    source = tmp_path / "model.mdl"
    source.write_text(
        """domain clinical {
  owner: "clinical-team"
  value Diagnosis @ 1 (additive) {
    value: string
  }

  entity Encounter @ 1 (additive) {
    @key encounterId: uuid
    diagnosis: Diagnosis
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(source)
    artifact = next(item for item in emit_python(workspace, tmp_path / "out") if item.ref == "clinical.Encounter@1")

    assert "from clinical.clinical_diagnosis_v1 import ClinicalDiagnosisV1" in artifact.content
    assert "diagnosis: ClinicalDiagnosisV1" in artifact.content


def test_emit_python_mapping_using_number_bypasses_string_int_codec(tmp_path):
    """A mapping's `using: number` (T10, D1) routes the field through plain int
    (de)serialization instead of the default string_int codec, scoped to just
    that field; an optional wide integer still round-trips missing vs. None
    distinctly through `.get()`."""
    mdl = tmp_path / "test.mdl"
    mdl.write_text(
        """
domain types {
  owner: "test-team"
  entity Counters @ 1 (additive) {
    @key id: uuid
    a?: u64
    b: u64
  }
  mapping Legacy for Counters @ 1 {
    json { a using number }
  }
}
""",
        encoding="utf-8",
    )
    workspace = load_workspace(tmp_path)
    artifacts = emit_python(workspace, tmp_path / "out")
    art = next(a for a in artifacts if a.ref == "types.Counters@1")

    assert "a=None if data.get('a') is None else data['a']," in art.content
    assert "b=int(data['b'])," in art.content
    assert "out['b'] = str(self.b)" in art.content
    assert "out['a'] = self.a" in art.content
