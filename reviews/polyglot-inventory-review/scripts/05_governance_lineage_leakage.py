from __future__ import annotations

import json
import shutil
from pathlib import Path

from modelable.compiler.workspace import load_workspace
from modelable.emitters.json_schema import emit_json_schema
from modelable.emitters.odcs import emit_odcs
from modelable.emitters.openapi import emit_openapi
from modelable.emitters.openlineage import emit_openlineage
from modelable.emitters.openmetadata import emit_openmetadata
from modelable.facets import FacetSubject, facets_for_subject
from modelable.governance.checker import build_projection_governance_findings
from modelable.planner.lineage import build_projection_lineage
from modelable.planner.plans import build_plan_documents
from modelable.planner.protocol import PLAN_V1_SCHEMA

BASE_DIR = Path(
    r"C:\Users\ktjn\.gemini\antigravity-cli\brain\9e944e3a-69a4-4d54-8dd2-a421e7290713\scratch\inventory-eval"
)
GOV_DIR = BASE_DIR / "tmp" / "gov"
RESULTS_PATH = BASE_DIR / "results" / "05_governance_results.json"


def main() -> None:
    if GOV_DIR.exists():
        shutil.rmtree(GOV_DIR)
    GOV_DIR.mkdir(parents=True)
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)

    (GOV_DIR / "suppliers.mdl").write_text(
        """
domain suppliers {
  owner: "vendor-ops"

  entity Supplier @ 1 (additive) {
    @key supplierId: uuid
    legalName: string
    @pii @classification("secret") taxId: string
    @pii @classification("restricted") contactEmail: string
    @classification("confidential") bankAccount: string

    access {
      entity vendor-ops [read, project, derive]
      property taxId vendor-ops [read]
    }
  }

  auto projections Supplier @ 1 {
    reply
    event
  }
}
""".strip()
        + "\n",
        encoding="utf-8",
    )

    (GOV_DIR / "public_api.mdl").write_text(
        """
domain partner_api {
  owner: "partner-team"

  // 1. Direct projection omitting @pii/@classification
  projection Hop1Omitted @ 1
    from suppliers.Supplier @ 1 as s
  {
    supplierId <- s.supplierId
    taxId <- s.taxId
    maskedTax = slice(s.taxId, 0, 4)
  }

  // 2. 2-hop projection-of-projection from Hop1Omitted
  projection Hop2Public @ 1
    from partner_api.Hop1Omitted @ 1 as h
  {
    supplierId <- h.supplierId
    taxId <- h.taxId
    maskedTax <- h.maskedTax
  }

  // 3. Explicit downgrade: @classification("secret") -> @classification("open")
  projection DowngradedView @ 1
    from suppliers.Supplier @ 1 as s
  {
    supplierId <- s.supplierId
    @classification("open") taxId <- s.taxId
  }

  // 4. Secret field used in where clause (side-channel filter)
  projection SecretFiltered @ 1
    from suppliers.Supplier @ 1 as s
    where s.taxId == "US-999"
  {
    supplierId <- s.supplierId
    legalName <- s.legalName
  }

  // API must bind to a model in the same domain; also include a local PartnerSummary model
  entity PartnerLink @ 1 (additive) {
    @key supplierId: uuid
  }

  api PartnerLink @ 1 {
    operation "getPartnerSupplier" {
      method: GET
      path: "/partners/suppliers/{supplierId}"
      responses {
        200: Hop2Public @ 1
      }
    }
  }
}
""".strip()
        + "\n",
        encoding="utf-8",
    )

    (GOV_DIR / "modelable.facets.json").write_text(
        json.dumps(
            {
                "$schema": "modelable.facets/v1",
                "schemas": [
                    {
                        "identity": "enterprise.sec/audit-tier@1",
                        "value_schema": {"type": "string", "enum": ["standard", "strict-pii"]},
                        "allowed_subjects": ["field", "projection_field"],
                        "propagation": "project",
                    }
                ],
                "facets": [
                    {
                        "identity": "enterprise.sec/audit-tier@1",
                        "value": "strict-pii",
                        "subject": "field:suppliers.Supplier@1#taxId",
                        "propagation": "project",
                    }
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    ws = load_workspace(GOV_DIR)
    plans = {
        (p["domain"], p["projection"], p["version"]): p
        for p in build_plan_documents(ws, schema=PLAN_V1_SCHEMA)
    }

    findings_by_proj = {}
    lineage_by_proj = {}
    for d in ws.mdl.domains:
        for pname, pvs in d.projections.items():
            for pv in pvs:
                key = f"{d.name}.{pname}@{pv.version}"
                findings_by_proj[key] = [
                    f.as_dict() for f in build_projection_governance_findings(d.name, pname, pv, ws.mdl)
                ]
                lin = build_projection_lineage(d.name, pname, pv, ws.mdl)
                lineage_by_proj[key] = [
                    {
                        "field": fl.field_name,
                        "kind": fl.kind,
                        "lineage": fl.lineage,
                    }
                    for fl in lin.fields
                ]

    out_dir = GOV_DIR / "out"
    json_schema_arts = {a.ref: a.content for a in emit_json_schema(ws, out_dir / "js")}
    openapi_arts = {a.ref: a.content for a in emit_openapi(ws, out_dir / "oa")}
    odcs_arts = {a.ref: a.content for a in emit_odcs(ws, out_dir / "odcs")}
    openlineage_arts = {a.ref: a.content for a in emit_openlineage(ws, out_dir / "ol")}
    openmeta_arts = {a.ref: a.content for a in emit_openmetadata(ws, out_dir / "om")}

    facet_secret_filtered = [
        {"identity": f.identity.canonical, "value": f.value, "subject": f.subject.canonical}
        for f in facets_for_subject(ws, FacetSubject("projection_field", "partner_api.SecretFiltered@1#legalName"))
    ]
    facet_hop2_tax = [
        {"identity": f.identity.canonical, "value": f.value, "subject": f.subject.canonical}
        for f in facets_for_subject(ws, FacetSubject("projection_field", "partner_api.Hop2Public@1#taxId"))
    ]

    payload = {
        "workspace_errors": [str(e) for e in ws.errors],
        "workspace_warnings": [str(w) for w in ws.warnings],
        "governance_findings": findings_by_proj,
        "plans_fields": {
            "Hop1Omitted": plans[("partner_api", "Hop1Omitted", 1)]["fields"],
            "Hop2Public": plans[("partner_api", "Hop2Public", 1)]["fields"],
            "DowngradedView": plans[("partner_api", "DowngradedView", 1)]["fields"],
            "SecretFiltered": plans[("partner_api", "SecretFiltered", 1)]["fields"],
        },
        "lineage": lineage_by_proj,
        "facets": {
            "Hop2Public.taxId": facet_hop2_tax,
            "SecretFiltered.legalName": facet_secret_filtered,
        },
        "json_schema": {
            "Supplier@1_por": json_schema_arts["suppliers.Supplier@1"].get("x-modelable-por"),
            "Hop1Omitted@1": json_schema_arts["partner_api.Hop1Omitted@1"],
            "Hop2Public@1": json_schema_arts["partner_api.Hop2Public@1"],
            "SupplierReply@1": json_schema_arts["suppliers.SupplierReply@1"],
        },
        "openapi_keys": list(openapi_arts.keys()),
        "openapi_first": next(iter(openapi_arts.values()), None),
        "odcs_DowngradedView": odcs_arts.get("partner_api.DowngradedView@1"),
        "odcs_Hop1Omitted": odcs_arts.get("partner_api.Hop1Omitted@1"),
        "openlineage_Hop1Omitted": openlineage_arts.get("partner_api.Hop1Omitted@1"),
        "openmetadata_partner_api": openmeta_arts.get("partner_api"),
    }
    RESULTS_PATH.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    print("Wrote", RESULTS_PATH)
    print("Workspace errors:", payload["workspace_errors"])
    for k, v in findings_by_proj.items():
        print(f"  findings[{k}]: {v}")


if __name__ == "__main__":
    main()
