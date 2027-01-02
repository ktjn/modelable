"""A direct-mapped projection field inherits its source's mapping options (C21).

A representation declared for a model has to reach every projection that maps
it (report #981). Resolution asked only the projection's own mapping, so every
derived projection fell back to its default representation -- which is exactly
what `samples/mvp/customer.mdl` showed: the model's own output matched, and four
auto-projections changed.

The projection's own entry still wins, option by option, so a projection can
override what it inherits without discarding the rest.
"""

from pathlib import Path

from modelable.compiler.workspace import load_workspace
from modelable.registry.mapping_resolver import explain_target_mapping

_SOURCE = """domain billing {
  owner: "billing-team"

  entity Invoice @ 1 (additive) {
    @key invoiceId: uuid
    totalCents: u64
    reference: string
  }

  projection InvoiceView @ 1
    from billing.Invoice @ 1 as i
  {
    invoiceId <- i.invoiceId
    totalCents <- i.totalCents
    reference <- i.reference
  }

  mapping Public for billing.Invoice @ 1 {
    json {
      totalCents using number
      reference as "ref"
    }
  }
}
"""


def _options(root: Path, declaration: str) -> dict[str, tuple[dict[str, object], dict[str, str]]]:
    (root / "billing.mdl").write_text(_SOURCE, encoding="utf-8") if not (root / "billing.mdl").exists() else None
    workspace = load_workspace(root)
    assert not [d for d in workspace.errors if d.severity == "error"], workspace.errors
    return explain_target_mapping(workspace.mdl, "billing", declaration, 1, "json")


def _write(root: Path, source: str = _SOURCE) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "billing.mdl").write_text(source, encoding="utf-8")
    return root


def test_a_projection_inherits_its_sources_using_option(tmp_path: Path) -> None:
    _write(tmp_path)

    options, origin = _options(tmp_path, "InvoiceView")["totalCents"]

    assert options["using"] == "number"
    assert origin["using"] == "Public"


def test_a_projection_inherits_its_sources_name_override(tmp_path: Path) -> None:
    _write(tmp_path)

    options, _ = _options(tmp_path, "InvoiceView")["reference"]

    assert options["name"] == "ref"


def test_the_source_declaration_itself_is_unchanged(tmp_path: Path) -> None:
    _write(tmp_path)

    options, _ = _options(tmp_path, "Invoice")["totalCents"]

    assert options["using"] == "number"


def test_a_projections_own_entry_wins_over_what_it_inherits(tmp_path: Path) -> None:
    source = _SOURCE.replace(
        "  mapping Public for billing.Invoice @ 1 {",
        "  mapping ViewPublic for billing.InvoiceView @ 1 {\n"
        "    json {\n"
        "      totalCents using string\n"
        "    }\n"
        "  }\n\n"
        "  mapping Public for billing.Invoice @ 1 {",
    )
    _write(tmp_path, source)

    options, _ = _options(tmp_path, "InvoiceView")["totalCents"]

    assert options["using"] == "string"


def test_an_inherited_option_does_not_erase_a_sibling_override(tmp_path: Path) -> None:
    """Inheritance merges per option, so overriding one does not discard the
    rest of what the source declared."""
    source = _SOURCE.replace(
        "  mapping Public for billing.Invoice @ 1 {",
        "  mapping ViewPublic for billing.InvoiceView @ 1 {\n"
        "    json {\n"
        "      totalCents using string\n"
        "    }\n"
        "  }\n\n"
        "  mapping Public for billing.Invoice @ 1 {",
    )
    _write(tmp_path, source)

    resolved = _options(tmp_path, "InvoiceView")

    assert resolved["totalCents"][0]["using"] == "string"
    assert resolved["reference"][0]["name"] == "ref"


def test_a_computed_field_inherits_nothing(tmp_path: Path) -> None:
    """Only a direct-mapped field has a source field to inherit from."""
    source = _SOURCE.replace("    reference <- i.reference", '    reference = "fixed"')
    _write(tmp_path, source)

    _, origin = _options(tmp_path, "InvoiceView")["reference"]

    assert origin.get("name") in (None, "built-in")


def test_a_projection_without_any_mapping_is_unaffected(tmp_path: Path) -> None:
    source = _SOURCE.replace(
        """  mapping Public for billing.Invoice @ 1 {
    json {
      totalCents using number
      reference as "ref"
    }
  }
""",
        "",
    )
    _write(tmp_path, source)

    resolved = _options(tmp_path, "InvoiceView")

    assert all(origin.get("using") in (None, "built-in") for _, origin in resolved.values())


_CHAINED = _SOURCE.replace(
    "  mapping Public for billing.Invoice @ 1 {",
    """  projection InvoiceDigest @ 1
    from billing.InvoiceView @ 1 as v
  {
    invoiceId <- v.invoiceId
    totalCents <- v.totalCents
    reference <- v.reference
  }

  mapping Public for billing.Invoice @ 1 {""",
)


def test_a_projection_of_a_projection_inherits_through_the_chain(tmp_path: Path) -> None:
    """Inheriting only one level drops the representation for a projection of a
    projection, which resolves through its source the same way."""
    _write(tmp_path, _CHAINED)

    resolved = _options(tmp_path, "InvoiceDigest")

    assert resolved["totalCents"][0]["using"] == "number"
    assert resolved["reference"][0]["name"] == "ref"
