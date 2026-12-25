"""Browser API surface for M08a's explain capability (Modelable 3.0
migration/authoring plan M09, D6/D8, narrowed to the API layer only --
the React UI/navigation half is a deliberate, separate gap)."""

import json

import pytest

import modelable.browser.dispatch as browser_dispatch
from modelable.browser import dispatch_browser_request

CUSTOMER_SOURCE = (
    "domain customer {\n"
    '  owner: "team"\n'
    "  entity Customer @ 1 (additive) {\n"
    "    @key customerId: uuid\n"
    "    legalName: string\n"
    "  }\n"
    "\n"
    "  mapping PublicApi for customer.Customer @ 1 {\n"
    "    json {\n"
    '      legalName as "legal_name"\n'
    "    }\n"
    "  }\n"
    "}\n"
)
URI = "file:///customer.mdl"
SOURCES = [{"uri": URI, "text": CUSTOMER_SOURCE, "version": 1}]


@pytest.fixture(autouse=True)
def reset_browser_dispatch():
    browser_dispatch._reset_compiler_for_tests()


def dispatch(method, payload):
    return json.loads(dispatch_browser_request(method, json.dumps(payload)))


def open_workspace(revision=100, sources=SOURCES):
    result = dispatch("workspace.open", {"workspaceRevision": revision, "sources": sources})
    assert result["ok"]
    return result


def test_explain_with_target_returns_semantics_and_resolved_fields():
    open_workspace()
    result = dispatch(
        "workspace.explain",
        {"workspaceRevision": 100, "domain": "customer", "declaration": "Customer", "version": 1, "target": "json"},
    )

    assert result["ok"]
    r = result["result"]
    assert r["semantic_signature"]
    assert len(r["targets"]) == 1
    target = r["targets"][0]
    assert target["target"] == "json"
    legal_name_field = next(f for f in target["fields"] if f["field"] == "legalName")
    assert legal_name_field["values"]["name"] == "legal_name"


def test_explain_without_target_discovers_configured_targets():
    open_workspace()
    result = dispatch(
        "workspace.explain",
        {"workspaceRevision": 100, "domain": "customer", "declaration": "Customer", "version": 1, "target": None},
    )

    assert result["ok"]
    assert [t["target"] for t in result["result"]["targets"]] == ["json"]


def test_explain_rejects_an_unresolved_declaration():
    open_workspace()
    result = dispatch(
        "workspace.explain",
        {"workspaceRevision": 100, "domain": "customer", "declaration": "Customer", "version": 99, "target": None},
    )

    assert not result["ok"]


def test_explain_rejects_a_stale_workspace_revision():
    open_workspace()
    result = dispatch(
        "workspace.explain",
        {"workspaceRevision": 1, "domain": "customer", "declaration": "Customer", "version": 1, "target": None},
    )

    assert not result["ok"]
