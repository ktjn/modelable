from __future__ import annotations

from typing import Any, Literal

from lark import Token, Tree

from modelable.diagnostics.model import Diagnostic

_DEFERRED_BLOCK_MESSAGES: dict[str, str] = {
    "registry_block": (
        "`registry {}` is parsed but not enforced by the compiler; declared registry "
        "configuration has no effect. Deferred — see `modelable capabilities`."
    ),
    "peers_block": (
        "`peers: [...]` is parsed but not validated by the compiler; declared peer "
        "entries have no effect on compilation. Deferred — see `modelable capabilities`."
    ),
    "consumer_decl": (
        "`consumer {}` declarations are parsed but not tracked by the compiler; "
        "declared consumer registration has no effect. Deferred — see `modelable capabilities`."
    ),
    "subscription_block": (
        "`subscription {}` is parsed but the compiler implements no runtime "
        "subscription behavior; declared settings have no effect. Deferred — see "
        "`modelable capabilities`."
    ),
    "subscription_decl": (
        "`subscription NAME {}` is parsed but the compiler implements no runtime "
        "subscription behavior; declared settings have no effect. Deferred — see "
        "`modelable capabilities`."
    ),
    "materialisation_block": (
        "`materialisation {}` is parsed but the compiler implements no runtime "
        "materialization; declared settings have no effect. Deferred — see "
        "`modelable capabilities`."
    ),
}

_BINDING_UNSUPPORTED_PROPERTY_TEMPLATE = (
    "binding '{binding}' declares `{property}`, which is removed in Modelable 3.0; a binding honours "
    "only `adapter`, `model` and `table`. Deployment, broker and connection settings are outside the "
    "product boundary and were never read by the compiler -- remove this property, and keep those "
    "settings in the deployment tooling that applies them."
)


_TOP_LEVEL_PROJECTION_MESSAGE = (
    "top-level `projection` outside `domain {}` is parsed but discarded before IR; "
    "declare projections inside a `domain {}` block."
)


_DUPLICATE_PROJECTION_SOURCE_MESSAGE = (
    "a projection combining the block source form (`{ from ... }`) with an inline `from ...` "
    "has two sources; only the first was silently kept. Use exactly one source form."
)


_MIGRATION_RETIRED_MESSAGES: dict[str, str] = {
    "reservation_block": (
        "`reserved protobuf {}` is removed in Modelable 3.0; reservations move to a "
        "version-controlled Protobuf field-number lockfile, allocated per mapping."
    ),
}
"""Retired in 3.0, still a warning: one shape of this one cannot convert.

- `reservation_block` -- M04a gave the ledger unpaired reservations and M04b
  landed the converter, so the schema mismatch M04 recorded is gone. What keeps
  this a warning is narrower: inline evidence is version-scoped by where the
  block sits, and the ledger's is declaration-wide. A block on `Order @ 2`
  reserving a name `Order @ 1` still declares cannot move without turning the
  earlier version's own field into a reintroduction, so the converter refuses
  it by name. Expressing it needs per-version unpaired evidence in the ledger.

A converter landing is not on its own enough to move an entry into
`_MIGRATION_REJECTED_MESSAGES`: rejecting a form while any shape of it cannot
convert would strand that workspace, which is the condition M07a set. Move it
when every shape converts.
"""

_MIGRATION_REJECTED_MESSAGES: dict[str, str] = {
    "pt_json": (
        "the `json` value type is renamed to `document` in Modelable 3.0; both keywords declare the "
        "same JSON value domain, so respelling changes no generated artifact, signature or "
        "compatibility result. Modelable 3.1.x is the last release that can convert it: pin that version, run "
        "`modelable migrate --apply`, then upgrade."
    ),
    "ann_wire": (
        "inline `@wire(...)` is removed in Modelable 3.0; representation options move to an "
        "independent MDL `mapping` declaration (`as`/`using`/`type`). Modelable 3.1.x is the last release that can convert it: pin that version, run "
        "`modelable migrate --apply`, then upgrade."
    ),
    "ann_custom": (
        "`@custom(...)` is removed in Modelable 3.0; convert the payload to a typed facet "
        "(see `modelable.facets/v1`), which carries the same metadata with a declared schema."
    ),
    "generate_block": (
        "an inline `generate {}` block is removed in Modelable 3.0; target selection and output "
        "paths move entirely to `[generate]` in `modelable.toml`. Modelable 3.1.x is the last release that can convert it: pin that version, run "
        "`modelable migrate --apply`, then upgrade."
    ),
}
"""Retired in 3.0 and rejected: the replacement exists and the message names it.

A rejected form still *parses* -- `refactor/`'s converters read it through the
raw parse tree -- so legacy intake stays confined to migration rather than being
removed from the grammar.
"""


def _migration_location(node: Tree[Any]) -> tuple[int | None, int | None, int | None, int | None]:
    meta = node.meta
    if meta.empty:
        return None, None, None, None
    return meta.line, meta.column, meta.end_line, meta.end_column


def find_migration_diagnostics(tree: Tree[Any], path: str) -> list[Diagnostic]:
    """Diagnose 2.x constructs that Modelable 3.0 removes or replaces (D1-D9).

    Distinct from :func:`find_deferred_syntax_diagnostics`: these constructs are
    fully implemented in 2.x today and only retire at the 3.0 language boundary.

    A form whose replacement exists is reported as an error (M07); one whose
    conversion is still incomplete keeps warning, so no workspace is rejected
    without somewhere to go.
    """
    diagnostics: list[Diagnostic] = []
    retired: tuple[tuple[Literal["error", "warning"], dict[str, str]], ...] = (
        ("warning", _MIGRATION_RETIRED_MESSAGES),
        ("error", _MIGRATION_REJECTED_MESSAGES),
    )
    for severity, messages in retired:
        for rule_name, message in messages.items():
            for node in tree.find_data(rule_name):
                line, column, end_line, end_column = _migration_location(node)
                diagnostics.append(
                    Diagnostic(
                        code="MIGRATE",
                        message=message,
                        severity=severity,
                        path=path,
                        line=line,
                        column=column,
                        end_line=end_line,
                        end_column=end_column,
                    )
                )
    return diagnostics


def find_duplicate_projection_source_diagnostics(tree: Tree[Any], path: str) -> list[Diagnostic]:
    """Reject a projection declaring both a block source and an inline ``from`` (C02).

    Must run on the raw syntax tree, before ``MdlTransformer.projection_decl``
    picks the first matching source and silently discards the second.
    """
    diagnostics: list[Diagnostic] = []
    for node in tree.find_data("projection_decl"):
        has_block = any(isinstance(child, Tree) and child.data == "projection_source_block" for child in node.children)
        has_inline = any(isinstance(child, Tree) and child.data == "source_clause" for child in node.children)
        if has_block and has_inline:
            line, column, end_line, end_column = _migration_location(node)
            diagnostics.append(
                Diagnostic(
                    code="SEM",
                    message=_DUPLICATE_PROJECTION_SOURCE_MESSAGE,
                    severity="error",
                    path=path,
                    line=line,
                    column=column,
                    end_line=end_line,
                    end_column=end_column,
                )
            )
    return diagnostics


def find_deferred_syntax_diagnostics(tree: Tree[Any], path: str) -> list[Diagnostic]:
    """Diagnose grammar constructs that parse successfully but are discarded before IR."""
    diagnostics = [
        Diagnostic(code="DEFERRED", message=message, severity="warning", path=path)
        for rule_name, message in _DEFERRED_BLOCK_MESSAGES.items()
        for _node in tree.find_data(rule_name)
    ]
    diagnostics.extend(
        Diagnostic(code="SEM", message=_TOP_LEVEL_PROJECTION_MESSAGE, severity="error", path=path)
        for stmt in tree.find_data("statement")
        if any(isinstance(child, Tree) and child.data == "projection_decl" for child in stmt.children)
    )
    diagnostics.extend(_binding_property_diagnostics(tree, path))
    return diagnostics


def _binding_name(node: Tree[Any]) -> str:
    token = next((child for child in node.children if isinstance(child, Token)), None)
    return str(token) if token is not None else "<unnamed>"


def _opaque_property_name(node: Tree[Any]) -> str:
    """Read the property name from a `binding_opaque_item`, which is `IDENT ":" ...`."""
    token = next((child for child in node.children if isinstance(child, Token)), None)
    return str(token) if token is not None else "<unknown>"


def _binding_property_diagnostics(tree: Tree[Any], path: str) -> list[Diagnostic]:
    """Reject every `binding {}` property the compiler does not honour (M07, D4).

    Located on the property itself, not the binding, so the author can see
    exactly what to delete. `ignored_block_item` covers content nested inside an
    opaque property's own braces, which the enclosing property already reports --
    only the outer property is diagnosed, to keep one message per deletion.
    """
    diagnostics: list[Diagnostic] = []
    for binding in tree.find_data("binding_decl"):
        name = _binding_name(binding)
        for item in binding.children:
            if not (isinstance(item, Tree) and item.data == "binding_item"):
                continue
            for child in item.children:
                if not (isinstance(child, Tree) and child.data == "binding_opaque_item"):
                    continue
                line, column, end_line, end_column = _migration_location(child)
                diagnostics.append(
                    Diagnostic(
                        code="SEM",
                        message=_BINDING_UNSUPPORTED_PROPERTY_TEMPLATE.format(
                            binding=name, property=_opaque_property_name(child)
                        ),
                        severity="error",
                        path=path,
                        line=line,
                        column=column,
                        end_line=end_line,
                        end_column=end_column,
                    )
                )
    return diagnostics
