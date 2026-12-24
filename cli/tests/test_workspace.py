import json
from pathlib import Path

import pytest

from modelable.compiler.render import render_mdl
from modelable.compiler.workspace import (
    WorkspaceDocumentSource,
    discover_mdl_files,
    load_workspace,
    load_workspace_from_sources,
)
from modelable.parser.parse import parse_text_to_ir


def _write_model(path: Path, domain: str, model: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        f"""
domain {domain} {{
  owner: "test-team"
  entity {model} @ 1 (additive) {{
    @key id: uuid
  }}
}}
""",
        encoding="utf-8",
    )


def test_discover_mdl_files_returns_single_file(tmp_path):
    mdl = tmp_path / "customer.mdl"
    _write_model(mdl, "customer", "Customer")

    assert discover_mdl_files(mdl) == [mdl]


def test_discover_mdl_files_returns_directory_files_in_stable_order(tmp_path):
    second = tmp_path / "z-last.mdl"
    first = tmp_path / "nested" / "a-first.mdl"
    ignored = tmp_path / "notes.txt"
    _write_model(second, "orders", "Order")
    _write_model(first, "customer", "Customer")
    ignored.write_text("not modelable", encoding="utf-8")

    assert discover_mdl_files(tmp_path) == [first, second]


def test_load_workspace_parses_all_discovered_files(tmp_path):
    _write_model(tmp_path / "customer.mdl", "customer", "Customer")
    _write_model(tmp_path / "orders.mdl", "orders", "Order")

    workspace = load_workspace(tmp_path)

    assert [source.path.name for source in workspace.sources] == [
        "customer.mdl",
        "orders.mdl",
    ]
    assert [domain.name for domain in workspace.mdl.domains] == ["customer", "orders"]
    assert workspace.errors == []


def test_load_workspace_reads_fixed_sibling_facet_sidecar_in_canonical_order(tmp_path: Path) -> None:
    """Removing sidecar discovery must leave the workspace without these normalized facts."""
    _write_model(tmp_path / "orders.mdl", "orders", "Order")
    (tmp_path / "modelable.facets.json").write_text(
        json.dumps(
            {
                "$schema": "modelable.facets/v1",
                "schemas": [
                    {
                        "identity": "org.example/retention-class@1",
                        "value_schema": {"type": "string", "enum": ["regulated"]},
                        "allowed_subjects": ["field"],
                        "propagation": "project",
                    },
                    {
                        "identity": "org.example/confidentiality@1",
                        "value_schema": {"type": "string"},
                        "allowed_subjects": ["declaration"],
                        "propagation": "inherit",
                    },
                ],
                "facets": [
                    {
                        "identity": "org.example/retention-class@1",
                        "value": "regulated",
                        "subject": "field:orders.Order@1#id",
                        "propagation": "project",
                    },
                    {
                        "identity": "org.example/confidentiality@1",
                        "value": "restricted",
                        "subject": "declaration:orders.Order@1",
                        "propagation": "inherit",
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    workspace = load_workspace(tmp_path)

    assert workspace.errors == []
    assert [facet.identity.canonical for facet in workspace.facets] == [
        "org.example/confidentiality@1",
        "org.example/retention-class@1",
    ]
    assert [facet.interpretation for facet in workspace.facets] == ["known", "known"]


def test_load_workspace_preserves_missing_sidecar_compatibility(tmp_path: Path) -> None:
    """Adding sidecar support must not make an ordinary workspace require one."""
    _write_model(tmp_path / "orders.mdl", "orders", "Order")

    workspace = load_workspace(tmp_path)

    assert workspace.errors == []
    assert workspace.facets == ()
    assert workspace.facet_registry is None


@pytest.mark.parametrize(
    ("sidecar_text", "expected_message"),
    [
        ("{not valid JSON", "invalid JSON"),
        (
            json.dumps(
                {
                    "$schema": "modelable.facets/v1",
                    "schemas": [
                        {
                            "identity": "org.example/retention-class@1",
                            "value_schema": {"type": "string"},
                            "allowed_subjects": ["field"],
                            "propagation": "none",
                        }
                    ],
                    "facets": [
                        {
                            "identity": "org.example/retention-class@1",
                            "value": 42,
                            "subject": "field:orders.Order@1#id",
                            "propagation": "none",
                        }
                    ],
                }
            ),
            "facet value",
        ),
    ],
)
def test_load_workspace_reports_invalid_facet_sidecars_as_diagnostics(
    tmp_path: Path, sidecar_text: str, expected_message: str
) -> None:
    """Swallowing malformed sidecars or known invalid values would hide semantic errors."""
    _write_model(tmp_path / "orders.mdl", "orders", "Order")
    (tmp_path / "modelable.facets.json").write_text(sidecar_text, encoding="utf-8")

    workspace = load_workspace(tmp_path)

    diagnostics = [diagnostic for diagnostic in workspace.errors if diagnostic.code == "FACET"]
    assert len(diagnostics) == 1
    assert expected_message in diagnostics[0].message
    assert diagnostics[0].path == str(tmp_path / "modelable.facets.json")


def test_load_workspace_from_sources_normalizes_explicit_in_memory_facet_document() -> None:
    """Removing the in-memory document argument would disconnect browser callers from facets."""
    workspace = load_workspace_from_sources(
        [
            WorkspaceDocumentSource(
                path=None,
                uri="inmemory:///orders.mdl",
                text="""
domain orders {
  owner: \"test-team\"
  entity Order @ 1 (additive) {
    @key id: uuid
  }
}
""",
            )
        ],
        facets_document={
            "$schema": "modelable.facets/v1",
            "schemas": [],
            "facets": [
                {
                    "identity": "org.example/future-fact@1",
                    "value": True,
                    "subject": "field:orders.Order@1#id",
                    "propagation": "none",
                }
            ],
        },
    )

    assert workspace.errors == []
    assert workspace.facet_registry is not None
    assert [facet.as_dict() for facet in workspace.facets] == [
        {
            "identity": "org.example/future-fact@1",
            "value": True,
            "subject": "field:orders.Order@1#id",
            "propagation": "none",
            "interpretation": "unknown",
        }
    ]


def test_discover_mdl_files_rejects_path_without_mdl_files(tmp_path):
    with pytest.raises(FileNotFoundError):
        discover_mdl_files(tmp_path)


def test_load_workspace_reports_duplicate_domains_across_files(tmp_path):
    _write_model(tmp_path / "customer-a.mdl", "customer", "Customer")
    _write_model(tmp_path / "customer-b.mdl", "customer", "CustomerProfile")

    workspace = load_workspace(tmp_path)

    assert any("duplicate domain 'customer'" in diagnostic.message for diagnostic in workspace.errors)


def test_load_workspace_reports_duplicate_model_versions_across_files(tmp_path):
    _write_model(tmp_path / "customer-v1-a.mdl", "customer", "Customer")
    _write_model(tmp_path / "customer-v1-b.mdl", "customer", "Customer")

    workspace = load_workspace(tmp_path)

    assert any("duplicate model version customer.Customer@1" in diagnostic.message for diagnostic in workspace.errors)


def test_load_workspace_reports_duplicates_across_uri_only_sources():
    source_text = """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key id: uuid
  }
}
"""
    workspace = load_workspace_from_sources(
        [
            WorkspaceDocumentSource(
                path=None,
                uri="inmemory:///customer-a.mdl",
                text=source_text,
            ),
            WorkspaceDocumentSource(
                path=None,
                uri="inmemory:///customer-b.mdl",
                text=source_text,
            ),
        ]
    )

    assert any(
        diagnostic.message == "duplicate domain 'customer' also defined in inmemory:///customer-a.mdl"
        for diagnostic in workspace.errors
    )
    assert any(
        diagnostic.message == ("duplicate model version customer.Customer@1 also defined in inmemory:///customer-a.mdl")
        for diagnostic in workspace.errors
    )


def test_load_workspace_reports_auto_projection_generated_name_conflict(tmp_path):
    mdl = tmp_path / "customer.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
  }

  auto projections Customer @ 1 {
    db
    request
    reply
    event
  }

  projection CustomerReply @ 1
    from customer.Customer @ 1 as c
  {
    customerId <- c.customerId
  }
}
""",
        encoding="utf-8",
    )

    workspace = load_workspace(tmp_path)

    assert any(
        "generated projection name customer.CustomerReply@1 conflicts" in diagnostic.message
        for diagnostic in workspace.errors
    )


def test_load_workspace_deduplicates_identical_bindings_across_files(tmp_path):
    (tmp_path / "customer.mdl").write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
  }
}

binding pg-conn {
  adapter: postgres
}

binding customer-pg {
  adapter: pg-conn
  model: customer.Customer @ 1
  table: "customers"
}
""",
        encoding="utf-8",
    )
    (tmp_path / "order.mdl").write_text(
        """
domain order {
  owner: "test-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
  }
}

binding pg-conn {
  adapter: postgres
}

binding order-pg {
  adapter: pg-conn
  model: order.Order @ 1
  table: "orders"
}
""",
        encoding="utf-8",
    )

    workspace = load_workspace(tmp_path)
    assert not workspace.errors
    # identical pg-conn bindings must be deduplicated to a single entry
    pg_conn_count = sum(1 for b in workspace.mdl.bindings if b.name == "pg-conn")
    assert pg_conn_count == 1


def test_load_workspace_errors_on_conflicting_binding_definitions(tmp_path):
    (tmp_path / "a.mdl").write_text(
        """
domain alpha {
  owner: "test-team"
  entity Alpha @ 1 (additive) {
    @key alphaId: uuid
  }
}

binding shared-conn {
  adapter: postgres
}
""",
        encoding="utf-8",
    )
    (tmp_path / "b.mdl").write_text(
        """
domain beta {
  owner: "test-team"
  entity Beta @ 1 (additive) {
    @key betaId: uuid
  }
}

binding shared-conn {
  adapter: clickhouse
}
""",
        encoding="utf-8",
    )

    workspace = load_workspace(tmp_path)
    # same binding name with different adapter is a conflict
    assert any("binding 'shared-conn'" in d.message for d in workspace.errors)


def test_load_workspace_warns_on_unbound_optional_model_in_postcard_domain(tmp_path):
    """Issue #439: a domain that binds some models to postcard but leaves a
    sibling model with optional fields unbound silently reintroduces #430
    for that model -- warn instead of staying silent."""
    (tmp_path / "orders.mdl").write_text(
        """
domain orders {
  owner: "test-team"
  entity Cart @ 1 (additive) {
    @key cartId: uuid
    coupon?: string
  }
  entity Wishlist @ 1 (additive) {
    @key wishlistId: uuid
    note?: string
  }
}

binding cart-codec {
  model: orders.Cart @ 1
  adapter: postcard
}
""",
        encoding="utf-8",
    )

    workspace = load_workspace(tmp_path)

    assert not workspace.errors
    postcard_warnings = [w for w in workspace.warnings if w.code == "POSTCARD"]
    assert len(postcard_warnings) == 1
    assert "orders.Wishlist" in postcard_warnings[0].message
    assert "orders.Cart" not in postcard_warnings[0].message


def test_load_workspace_no_postcard_warning_when_no_model_is_postcard_bound(tmp_path):
    """A domain with no postcard bindings at all is not opining on encoding --
    optional fields there are just ordinary JSON-shaped output."""
    (tmp_path / "orders.mdl").write_text(
        """
domain orders {
  owner: "test-team"
  entity Wishlist @ 1 (additive) {
    @key wishlistId: uuid
    note?: string
  }
}
""",
        encoding="utf-8",
    )

    workspace = load_workspace(tmp_path)

    assert not [w for w in workspace.warnings if w.code == "POSTCARD"]


def test_load_workspace_no_postcard_warning_when_unbound_model_has_no_optional_fields(tmp_path):
    """A sibling model with no optional fields has nothing for postcard's
    skip_serializing_if gap to corrupt, so it should not be flagged."""
    (tmp_path / "orders.mdl").write_text(
        """
domain orders {
  owner: "test-team"
  entity Cart @ 1 (additive) {
    @key cartId: uuid
    coupon?: string
  }
  entity Wishlist @ 1 (additive) {
    @key wishlistId: uuid
    note: string
  }
}

binding cart-codec {
  model: orders.Cart @ 1
  adapter: postcard
}
""",
        encoding="utf-8",
    )

    workspace = load_workspace(tmp_path)

    assert not [w for w in workspace.warnings if w.code == "POSTCARD"]


def test_named_versioned_mapping_with_as_and_using_parses():
    text = """
    domain customer {
      owner: "test-team"
      entity Customer @ 1 (additive) {
        @key id: uuid
        createdAt: timestamp
      }
      mapping Legacy @ 3 for customer.Customer @ 1 {
        json {
          id as "customer_id"
          createdAt as "joined_at" using epochMicros
        }
      }
    }
    """
    mdl = parse_text_to_ir(text)
    domain = mdl.domains[0]
    assert len(domain.mappings) == 1
    mapping = domain.mappings[0]
    assert mapping.name == "Legacy"
    assert mapping.version == 3
    assert mapping.for_declaration == "customer.Customer"
    assert mapping.for_version.kind == "exact"
    assert mapping.for_version.version == 1
    assert len(mapping.targets) == 1
    target = mapping.targets[0]
    assert target.target == "json"
    assert target.naming is None
    assert [f.field_path for f in target.fields] == ["id", "createdAt"]
    assert target.fields[0].as_name == "customer_id"
    assert target.fields[0].using is None
    assert target.fields[1].as_name == "joined_at"
    assert target.fields[1].using == "epochMicros"


def test_unnamed_default_mapping_with_naming_parses():
    text = """
    domain customer {
      owner: "test-team"
      entity Customer @ 1 (additive) {
        @key id: uuid
      }
      mapping defaults {
        json {
          naming snake_case
        }
      }
    }
    """
    mdl = parse_text_to_ir(text)
    mapping = mdl.domains[0].mappings[0]
    assert mapping.name == "defaults"
    assert mapping.version is None
    assert mapping.for_declaration is None
    assert mapping.for_version is None
    assert mapping.targets[0].naming == "snake_case"
    assert mapping.targets[0].fields == []


def test_mapping_round_trips_through_render_and_reparse():
    text = """
    domain customer {
      owner: "test-team"
      entity Customer @ 1 (additive) {
        @key id: uuid
        createdAt: timestamp
      }
      mapping Legacy @ 3 for customer.Customer @ 1 {
        json {
          naming snake_case
          id as "customer_id"
          createdAt as "joined_at" using epochMicros
        }
      }
    }
    """
    first = parse_text_to_ir(text)
    rendered = render_mdl(first)
    second = parse_text_to_ir(rendered)

    assert first.domains[0].mappings == second.domains[0].mappings
    # Reproducible: rendering the reparsed tree again yields the same text.
    assert rendered == render_mdl(second)


def _mapping_sources(mapping_first: bool) -> list[WorkspaceDocumentSource]:
    entity_text = """
    domain customer {
      owner: "test-team"
      entity Customer @ 1 (additive) {
        @key id: uuid
        createdAt: timestamp
      }
    }
    """
    mapping_text = """
    domain customer {
      owner: "test-team"
      mapping Legacy @ 3 for customer.Customer @ 1 {
        json {
          id as "customer_id"
        }
      }
    }
    """
    entity_source = WorkspaceDocumentSource(path=Path("entity.mdl"), uri="file:///entity.mdl", text=entity_text)
    mapping_source = WorkspaceDocumentSource(path=Path("mapping.mdl"), uri="file:///mapping.mdl", text=mapping_text)
    return [mapping_source, entity_source] if mapping_first else [entity_source, mapping_source]


def test_mapping_resolves_across_files_regardless_of_order():
    for sources in (_mapping_sources(mapping_first=True), _mapping_sources(mapping_first=False)):
        workspace = load_workspace_from_sources(sources)
        map_errors = [e for e in workspace.errors if e.code.startswith("MAP-")]
        assert map_errors == [], map_errors


def test_mapping_unqualified_and_qualified_local_reference_both_resolve():
    text = """
    domain customer {
      owner: "test-team"
      entity Customer @ 1 (additive) {
        @key id: uuid
        legalName: string
      }
      mapping Unqualified for Customer @ 1 {
        json { id as "customer_id" }
      }
      mapping Qualified for customer.Customer @ 1 {
        json { legalName as "legal_name" }
      }
    }
    """
    source = WorkspaceDocumentSource(path=Path("customer.mdl"), uri="file:///customer.mdl", text=text)
    workspace = load_workspace_from_sources([source])
    assert [e for e in workspace.errors if e.code.startswith("MAP-")] == []


def test_mapping_cross_domain_qualified_reference_resolves():
    text = """
    domain customer {
      owner: "test-team"
      entity Customer @ 1 (additive) {
        @key id: uuid
      }
    }
    domain billing {
      owner: "test-team"
      mapping External for customer.Customer @ 1 {
        json { id as "cust_id" }
      }
    }
    """
    source = WorkspaceDocumentSource(path=Path("workspace.mdl"), uri="file:///workspace.mdl", text=text)
    workspace = load_workspace_from_sources([source])
    assert [e for e in workspace.errors if e.code.startswith("MAP-")] == []


def test_mapping_unknown_declaration_is_rejected():
    text = """
    domain customer {
      owner: "test-team"
      entity Customer @ 1 (additive) {
        @key id: uuid
      }
      mapping Ghost for Missing @ 1 {
        json { id as "x" }
      }
    }
    """
    source = WorkspaceDocumentSource(path=Path("customer.mdl"), uri="file:///customer.mdl", text=text)
    workspace = load_workspace_from_sources([source])
    map_errors = [e for e in workspace.errors if e.code == "MAP-001"]
    assert len(map_errors) == 1
    assert "customer.Missing" in map_errors[0].message


def test_mapping_unknown_field_is_rejected():
    text = """
    domain customer {
      owner: "test-team"
      entity Customer @ 1 (additive) {
        @key id: uuid
      }
      mapping Legacy for Customer @ 1 {
        json { nope as "x" }
      }
    }
    """
    source = WorkspaceDocumentSource(path=Path("customer.mdl"), uri="file:///customer.mdl", text=text)
    workspace = load_workspace_from_sources([source])
    map_errors = [e for e in workspace.errors if e.code == "MAP-001"]
    assert len(map_errors) == 1
    assert "nope" in map_errors[0].message


def test_mapping_unmatched_version_selector_is_rejected():
    text = """
    domain customer {
      owner: "test-team"
      entity Customer @ 1 (additive) {
        @key id: uuid
      }
      mapping Legacy for Customer @ 2 {
        json { id as "x" }
      }
    }
    """
    source = WorkspaceDocumentSource(path=Path("customer.mdl"), uri="file:///customer.mdl", text=text)
    workspace = load_workspace_from_sources([source])
    map_errors = [e for e in workspace.errors if e.code == "MAP-005"]
    assert len(map_errors) == 1


def _overlapping_range_sources(reversed_order: bool) -> list[WorkspaceDocumentSource]:
    entity_text = """
    domain customer {
      owner: "test-team"
      entity Customer @ 1 (additive) {
        @key id: uuid
      }
      entity Customer @ 2 (additive) {
        @key id: uuid
      }
      entity Customer @ 3 (additive) {
        @key id: uuid
      }
      entity Customer @ 4 (additive) {
        @key id: uuid
      }
    }
    """
    first_range_text = """
    domain customer {
      owner: "test-team"
      mapping Early for Customer @ >=1<5 {
        json { id as "a" }
      }
    }
    """
    second_range_text = """
    domain customer {
      owner: "test-team"
      mapping Late for Customer @ >=3<7 {
        json { id as "b" }
      }
    }
    """
    entity_source = WorkspaceDocumentSource(path=Path("entity.mdl"), uri="file:///entity.mdl", text=entity_text)
    first_source = WorkspaceDocumentSource(path=Path("early.mdl"), uri="file:///early.mdl", text=first_range_text)
    second_source = WorkspaceDocumentSource(path=Path("late.mdl"), uri="file:///late.mdl", text=second_range_text)
    return (
        [entity_source, second_source, first_source] if reversed_order else [entity_source, first_source, second_source]
    )


def test_mapping_overlapping_noncontaining_ranges_are_rejected_in_either_file_order():
    for sources in (_overlapping_range_sources(False), _overlapping_range_sources(True)):
        workspace = load_workspace_from_sources(sources)
        map_errors = [e for e in workspace.errors if e.code == "MAP-003"]
        assert len(map_errors) == 1, workspace.errors
        assert "Early" in map_errors[0].message
        assert "Late" in map_errors[0].message


def test_removed_mapping_file_leaves_no_stale_rule():
    sources = _mapping_sources(mapping_first=False)
    first = load_workspace_from_sources(sources)
    assert [e for e in first.errors if e.code.startswith("MAP-")] == []

    cached_sources = {source.uri: ws_source for source, ws_source in zip(sources, first.sources, strict=True)}
    remaining = [sources[0]]  # drop the mapping-only file
    second = load_workspace_from_sources(remaining, cached_sources=cached_sources)
    assert second.mdl.domains[0].mappings == []


def test_load_workspace_postcard_warning_resolves_indirect_connector_binding(tmp_path):
    """The postcard warning must resolve two-level bindings the same way the
    Rust emitter does (a model binding referencing a connector binding's
    adapter by name)."""
    (tmp_path / "orders.mdl").write_text(
        """
domain orders {
  owner: "test-team"
  entity Cart @ 1 (additive) {
    @key cartId: uuid
    coupon?: string
  }
  entity Wishlist @ 1 (additive) {
    @key wishlistId: uuid
    note?: string
  }
}

binding cart-codec-conn {
  adapter: postcard
}

binding cart-row {
  model: orders.Cart @ 1
  adapter: cart-codec-conn
}
""",
        encoding="utf-8",
    )

    workspace = load_workspace(tmp_path)

    postcard_warnings = [w for w in workspace.warnings if w.code == "POSTCARD"]
    assert len(postcard_warnings) == 1
    assert "orders.Wishlist" in postcard_warnings[0].message


def _scope_source(text: str) -> WorkspaceDocumentSource:
    return WorkspaceDocumentSource(path=Path("customer.mdl"), uri="file:///customer.mdl", text=text)


_SCOPE_FIXTURE = """
domain customer {{
  owner: "test-team"
  entity Customer @ 1 (additive) {{
    @key id: uuid
    legalName: string
  }}
{mappings}
}}
"""


def test_field_override_wins_over_domain_naming_convention_which_wins_over_builtin():
    """Remove each winning override successively; only that option falls back (C06, D1)."""
    with_both = _SCOPE_FIXTURE.format(
        mappings="""
  mapping defaults {
    json { naming snake_case }
  }
  mapping Legacy for Customer @ 1 {
    json { legalName as "legal_name_override" }
  }
"""
    )
    with_domain_only = _SCOPE_FIXTURE.format(
        mappings="""
  mapping defaults {
    json { naming snake_case }
  }
"""
    )
    with_neither = _SCOPE_FIXTURE.format(mappings="")

    from modelable.registry.mapping_resolver import resolve_field_representation
    from modelable.registry.resolver import _iter_candidates_for_name

    def resolved_name(text: str) -> str:
        workspace = load_workspace_from_sources([_scope_source(text)])
        assert workspace.errors == []
        domain = workspace.mdl.domains[0]
        candidate = next(
            c for c in _iter_candidates_for_name(workspace.mdl, "customer", "Customer") if c.version_number == 1
        )
        values, _ = resolve_field_representation(workspace.mdl, domain, candidate, "json", "legalName")
        return values["name"]

    assert resolved_name(with_both) == "legal_name_override"
    assert resolved_name(with_domain_only) == "legal_name"
    assert resolved_name(with_neither) == "legalName"


def test_conflicting_domain_naming_conventions_are_rejected_in_either_order():
    first = _SCOPE_FIXTURE.format(
        mappings="""
  mapping A { json { naming snake_case } }
  mapping B { json { naming camelCase } }
"""
    )
    second = _SCOPE_FIXTURE.format(
        mappings="""
  mapping B { json { naming camelCase } }
  mapping A { json { naming snake_case } }
"""
    )
    for text in (first, second):
        workspace = load_workspace_from_sources([_scope_source(text)])
        map_errors = [e for e in workspace.errors if e.code == "MAP-002"]
        assert len(map_errors) == 1, workspace.errors
        assert "'A'" in map_errors[0].message
        assert "'B'" in map_errors[0].message


def test_identical_domain_naming_conventions_are_accepted():
    text = _SCOPE_FIXTURE.format(
        mappings="""
  mapping A { json { naming snake_case } }
  mapping B { json { naming snake_case } }
"""
    )
    workspace = load_workspace_from_sources([_scope_source(text)])
    assert [e for e in workspace.errors if e.code.startswith("MAP-")] == []


def test_unsupported_using_representation_is_rejected():
    text = _SCOPE_FIXTURE.format(
        mappings="""
  mapping Legacy for Customer @ 1 {
    json { legalName using epochMicros }
  }
"""
    )
    workspace = load_workspace_from_sources([_scope_source(text)])
    map_errors = [e for e in workspace.errors if e.code == "MAP-002"]
    assert len(map_errors) == 1
    assert "epochMicros" in map_errors[0].message


def test_supported_using_representation_for_value_family_is_accepted():
    text = """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key id: uuid
    createdAt: timestamp
  }
  mapping Legacy for Customer @ 1 {
    json { createdAt using epochMicros }
  }
}
"""
    workspace = load_workspace_from_sources([_scope_source(text)])
    assert [e for e in workspace.errors if e.code.startswith("MAP-")] == []
