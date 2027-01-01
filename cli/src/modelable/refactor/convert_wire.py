"""Convert a declaration's inline `@wire(json: ...)` hints into an equivalent
3.0 `mapping` declaration (migration plan M02a, D1/D2/D6).

M02 converted a *configured TOML overlay*; this is the other half it
deliberately narrowed away -- the inline annotation form, which is the only
2.x representation syntax some workspaces use at all. The Observable
consumer-check record lists it as the second of three blockers on
consumer-check step 3: with neither a projection source block nor an overlay,
`modelable migrate --preview` reported `0 ready, 0 blocked` for a workspace
carrying 52 inline `@wire` annotations.

Translation, per declaration:

- a field's `@wire(json: "<encoding>")` becomes `json { <field> using <encoding> }`
- a field's `@wire(json.case: "<style>")` becomes an explicit per-field `as`

- a declaration's `@wire(json.fieldCase: "<style>")` expands to one explicit
  per-field `as` for each field whose cased name differs from its own, because
  `naming` resolves only at domain scope (C06) and would otherwise change every
  other declaration in the domain

Anything else under the `json` target, and any annotation that also carries a
non-`json` target, is likewise reported untranslatable and the declaration is
refused rather than partially converted -- M02's zero-tolerance stance.

The equivalence gate is not plain byte-identity, because it cannot be: the 2.x
`registry.signature.compute_version_signature` counts a declaration's wire
annotations as part of its schema identity, so moving a representation option
out of an inline `@wire` and into a sibling `mapping` necessarily changes that
signature -- and every artifact embedding it (rust's
`SCHEMA_CONTENT_SIGNATURE`, protobuf's `modelable_signature`, the registry
manifest). That is the identity split D5 anticipated and C10/T24 began. The
gate instead requires:

1. the declaration's C10 semantic-only signature is unchanged -- the
   conversion must be semantically inert;
2. every implemented target's artifact bytes are identical, except where the
   difference is provably confined to an embedded legacy signature, checked by
   substituting the recorded old signature for the new one in each of its known
   renderings and requiring an exact match afterwards.

Clause 2 is what verifies the *effective* representation is preserved. A
declaration whose hint still reaches a target that does not yet consume
mappings therefore fails clause 2 with that target named, rather than silently
changing its output.

A remaining *content* difference is reported rather than refused outright
(M02e): some conversions are correct and still not byte-identical, because a
projection inherits its source's resolved representation (C21) where the 2.x
annotation reached only some targets. Such a difference is named per artifact
and converts only when the caller passes that exact list back as
`accept_differences`, so nothing is written on the strength of a difference
nobody reviewed. A structural break -- a changed artifact set or changed
warnings -- is not a representation difference and no acceptance can authorise
it. C13's representation fingerprint is deliberately not part
of the gate: it reads only the mapping system, so it necessarily changes when a
representation moves out of the legacy hint into a mapping.
"""

from __future__ import annotations

import difflib
import json
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lark import Token, Tree

from modelable.compiler.render import _indent, _render_mapping
from modelable.compiler.workspace import Workspace, WorkspaceDocumentSource, load_workspace, load_workspace_from_sources
from modelable.config import load_config
from modelable.diagnostics.model import render_diagnostic
from modelable.emitters.naming import apply_case_style
from modelable.parser.ir import (
    MappingDecl,
    MappingFieldOption,
    MappingTargetBlock,
    ParseError,
    ProjectionField,
    ProjectionVersion,
    VersionExact,
)
from modelable.parser.parse import parse_text
from modelable.refactor._legacy_intake import blocking_errors
from modelable.refactor._projection_source_block import _domain_name, _offset
from modelable.refactor._target_emitters import TARGET_EMITTERS
from modelable.registry.signature import compute_semantic_only_signature, compute_version_signature

_DECLARATION_RULES = ("model_decl", "projection_decl", "model_evolution_decl")

WIRE_CONTRACT_TARGETS: tuple[str, ...] = (
    "json-schema",
    "typescript",
    "csharp",
    "python",
    "go",
    "rust",
    "protobuf",
    "grpc",
    "avro",
    "openapi",
    "event-sink",
    "registry",
)
"""Every target carrying a wire or schema contract this conversion must preserve.

`markdown`, `dbt-yaml`, `odcs`, `openmetadata`, `openlineage` and the `sql-*`
dialects are excluded: they document or physically model a declaration rather
than defining its JSON wire representation, and `markdown` in particular lists a
field's annotations verbatim, so byte-identity there would require printing
retired `@wire` syntax into 3.0 documentation. A caller that needs one of them
verified passes it explicitly.
"""


class ConvertWireError(ValueError):
    pass


class RepresentationDifferenceError(ConvertWireError):
    """A conversion changes a verified target's content, and the change needs a
    decision rather than a fix (M02e, D6).

    Raised instead of a plain refusal when every remaining difference is an
    artifact's *content*. The caller reviews `artifacts` and passes the exact
    list back as `accept_differences` to convert; nothing is written on the
    strength of a difference nobody looked at. A structural break -- a changed
    artifact set or changed warnings -- is not this, and stays a plain
    :class:`ConvertWireError` no acceptance can authorise.
    """

    def __init__(self, message: str, artifacts: Sequence[str]) -> None:
        super().__init__(message)
        self.artifacts = tuple(artifacts)


@dataclass(frozen=True)
class ConvertWireResult:
    path: Path
    """The source file the declaration itself lives in."""
    changes: dict[Path, str]
    """Every file the conversion rewrites or creates, with its candidate text."""
    created: tuple[Path, ...]
    """The subset of `changes` that does not exist on disk yet."""
    diff_text: str
    mapping: MappingDecl
    workspace: Workspace
    semantic_signature: str
    legacy_signature_before: str
    legacy_signature_after: str
    signature_only_artifacts: tuple[str, ...]
    wire_metadata_only_artifacts: tuple[str, ...] = ()
    """Artifacts whose only further difference is a moved hint's echoed metadata.

    `json-schema` copies the source annotation into `x-modelable-wire`,
    including hints belonging to other targets, so moving one into a mapping
    removes that key from the document. The difference is confined to exactly
    the hint targets this conversion moved; everything else must still match.
    """
    accepted_difference_artifacts: tuple[str, ...] = ()
    """Artifacts whose content difference was reviewed and explicitly accepted (M02e).

    Empty for a conversion that preserved every verified target's bytes, which
    is still the normal case. A non-empty list means the caller passed exactly
    these refs as `accept_differences` after reviewing them.
    """

    @property
    def candidate_text(self) -> str:
        """The declaration's own file's candidate text."""
        return self.changes[self.path]


@dataclass(frozen=True)
class _WireSpan:
    start: int
    end: int
    field_name: str | None


def _declaration_identity(node: Tree[Any]) -> tuple[str, int] | None:
    tokens = [child for child in node.children if isinstance(child, Token)]
    name = next((str(token) for token in tokens if token.type == "IDENT"), None)
    version = next((int(token) for token in tokens if token.type == "INT"), None)
    if version is None:
        # `model_decl` carries its version inside `model_header`, not as a
        # direct child the way `projection_decl` does.
        header = next(
            (child for child in node.children if isinstance(child, Tree) and child.data == "model_header"), None
        )
        if header is not None:
            version = next((int(token) for token in header.children if isinstance(token, Token)), None)
        elif node.data == "model_decl":
            # `model_header` is optional, so a declaration written without one
            # is version 0 -- the IR default, and what a mapping's `for ... @ 0`
            # resolves against (M02f). Discovery previously skipped these, so a
            # workspace kept an annotation the preview never reported.
            version = 0
    if name is None or version is None:
        return None
    return name, version


def _wire_targets(node: Tree[Any]) -> dict[str, dict[str, str]]:
    """Read one `ann_wire` node's `target[.modifier] = value` options from the raw tree."""
    options: dict[str, dict[str, str]] = {}
    for option in node.find_data("wire_option"):
        key_node = next(child for child in option.children if isinstance(child, Tree) and child.data == "wire_key")
        key_tokens = [str(token) for token in key_node.children if isinstance(token, Token)]
        target = key_tokens[0]
        modifier = key_tokens[1] if len(key_tokens) > 1 else ""
        value_node = next(
            (child for child in option.children if isinstance(child, Tree) and child.data == "wire_string"), None
        )
        value = str(value_node.children[0]).strip('"') if value_node is not None else ""
        options.setdefault(target, {})[modifier] = value
    return options


def _field_decl_name(field_node: Tree[Any]) -> str | None:
    """Read a `field_decl`'s name from its `field_ident` alternative.

    `field_ident` aliases every branch to `fi_<name>`; only `fi_ident` carries
    a token, the keyword branches spell the name in the alias itself.
    """
    ident = next(
        (
            child
            for child in field_node.children
            if isinstance(child, Tree) and isinstance(child.data, str) and child.data.startswith("fi_")
        ),
        None,
    )
    if ident is None:
        return None
    token = next((child for child in ident.children if isinstance(child, Token)), None)
    return str(token) if token is not None else str(ident.data).removeprefix("fi_")


def _collect_wire_spans(text: str, node: Tree[Any]) -> list[tuple[_WireSpan, dict[str, dict[str, str]]]]:
    lines = text.splitlines(keepends=True)
    collected: list[tuple[_WireSpan, dict[str, dict[str, str]]]] = []
    for wire_node in node.children:
        if isinstance(wire_node, Tree) and wire_node.data == "ann_wire":
            collected.append((_span(lines, wire_node, None), _wire_targets(wire_node)))
    for field_node in node.find_data("field_decl"):
        field_name = _field_decl_name(field_node)
        if field_name is None:
            continue
        for wire_node in field_node.find_data("ann_wire"):
            collected.append((_span(lines, wire_node, field_name), _wire_targets(wire_node)))
    # A projection's fields are `direct_field`/`computed_field`, not
    # `field_decl`, so an annotation on one was invisible to this walk -- which
    # is where clickhouse hints live in practice (M02c).
    for rule in ("direct_field", "computed_field"):
        for field_node in node.find_data(rule):
            field_name = _field_decl_name(field_node)
            if field_name is None:
                continue
            for wire_node in field_node.find_data("ann_wire"):
                collected.append((_span(lines, wire_node, field_name), _wire_targets(wire_node)))
    return collected


def _span(lines: list[str], node: Tree[Any], field_name: str | None) -> _WireSpan:
    meta = node.meta
    return _WireSpan(
        start=_offset(lines, meta.line, meta.column),
        end=_offset(lines, meta.end_line, meta.end_column),
        field_name=field_name,
    )


def _find_declaration(
    sources_by_path: dict[Path, str],
    domain: str,
    name: str,
    version: int,
) -> tuple[Path, str, Tree[Any]]:
    for path, text in sources_by_path.items():
        tree = parse_text(text)
        for domain_node in tree.find_data("domain_decl"):
            if _domain_name(domain_node) != domain:
                continue
            for rule in _DECLARATION_RULES:
                for decl_node in domain_node.find_data(rule):
                    if _declaration_identity(decl_node) == (name, version):
                        return path, text, decl_node
    raise ConvertWireError(f"{domain}.{name}@{version}: declaration not found")


def discover_wire_annotations(sources_by_path: dict[Path, str]) -> list[tuple[str, str, int]]:
    """List every `(domain, declaration, version)` carrying an inline `json` wire
    hint -- the discovery step `modelable migrate --preview` (M06) needs before
    previewing each conversion individually."""
    found: list[tuple[str, str, int]] = []
    for text in sources_by_path.values():
        tree = parse_text(text)
        for domain_node in tree.find_data("domain_decl"):
            domain_name = _domain_name(domain_node)
            if domain_name is None:
                continue
            for rule in _DECLARATION_RULES:
                for decl_node in domain_node.find_data(rule):
                    identity = _declaration_identity(decl_node)
                    if identity is None:
                        continue
                    spans = _collect_wire_spans(text, decl_node)
                    if any(targets for _, targets in spans):
                        entry = (domain_name, *identity)
                        if entry not in found:
                            found.append(entry)
    return found


def _legacy_signature(workspace: Workspace, domain: str, name: str, version: int) -> str:
    domain_def = next(item for item in workspace.mdl.domains if item.name == domain)
    for versions in (domain_def.models.get(name, ()), domain_def.projections.get(name, ())):
        for candidate in versions:
            if candidate.version == version:
                return compute_version_signature(domain, name, candidate)
    raise ConvertWireError(f"{domain}.{name}@{version}: declaration not found in the resolved workspace")


def _field_names(workspace: Workspace, domain: str, name: str, version: int) -> list[str]:
    domain_def = next((item for item in workspace.mdl.domains if item.name == domain), None)
    if domain_def is None:
        raise ConvertWireError(f"domain '{domain}' not found")
    for versions in (domain_def.models.get(name, ()), domain_def.projections.get(name, ())):
        for candidate in versions:
            if candidate.version == version:
                return [field.name for field in candidate.fields]
    raise ConvertWireError(f"{domain}.{name}@{version}: declaration not found in the resolved workspace")


_CLICKHOUSE_CONVERSIONS: dict[str, tuple[tuple[str, str, str], ...]] = {
    # encoding -> every (target, option, value) entry its effect requires
    "uuid": (("rust", "using", "clickhouse_uuid"),),
    "u8": (("sql-clickhouse", "type", "UInt8"),),
    "string": (("rust", "using", "clickhouse_string"), ("sql-clickhouse", "type", "String")),
}
"""How each clickhouse encoding converts, judged by what it actually affects.

`uuid` leaves the ClickHouse column type alone -- a uuid field already maps to
`UUID` -- so its only real effect is the clickhouse-rs codec. `u8` forces a
non-default column type and is never read by rust, so the whole effect is the
SQL column. `string` affects both, but only for a field rust renders as a JSON
document: a `document`/`json` field or a `map<string, json>` (C29), each of
which rust forces to `String` while the column becomes `String` too. For any
other field type rust ignores it, so the codec entry is dropped from the
conversion -- writing one would be rejected, since the value belongs to the
document family.
"""

_CODEC_FAMILIES: dict[str, str] = {"clickhouse_string": "document", "clickhouse_uuid": "uuid"}
"""The value family each codec applies to, used to drop an inapplicable entry."""

_NATIVE_TYPE_TARGETS: dict[str, str] = {"rust": "rust", "postgres": "sql-postgres"}
"""`@wire(<target>.type: ...)` hints whose native type now has a mapping home.

`rust` is C18's `rust` block; `postgres` is C17's storage mapping `type`. The
Postgres hint is a special case worth naming: `postgres` is absent from
`_VALID_WIRE_TARGETS`, so a workspace carrying it is *already invalid* while
both SQL emitters honour it -- converting such a field makes the workspace valid
rather than merely tidier.
"""


def _field_families(workspace: Workspace, domain: str, name: str, version: int) -> dict[str, str | None]:
    """Each field's value family, for judging which codec entries apply.

    Reuses the resolver's own family classification rather than restating which
    types a codec covers, and a projection field's type through the same source
    walk the resolver uses.
    """
    from modelable.registry.mapping_resolver import _value_family

    domain_def = next((item for item in workspace.mdl.domains if item.name == domain), None)
    if domain_def is None:
        return {}
    for versions in (domain_def.models.get(name, ()), domain_def.projections.get(name, ())):
        for candidate in versions:
            if candidate.version != version:
                continue
            families: dict[str, str | None] = {}
            for field in candidate.fields:
                field_type = getattr(field, "type", None)
                if (
                    field_type is None
                    and isinstance(candidate, ProjectionVersion)
                    and isinstance(field, ProjectionField)
                ):
                    from modelable.compat.projection_fields import resolve_projection_field_type_and_optionality

                    field_type, _ = resolve_projection_field_type_and_optionality(field, candidate, workspace.mdl)
                families[field.name] = _value_family(field_type) if field_type is not None else None
            return families
    return {}


def _translate(
    spans: list[tuple[_WireSpan, dict[str, dict[str, str]]]],
    field_names: list[str],
    field_families: Mapping[str, str | None] | None = None,
) -> tuple[dict[str, list[MappingFieldOption]], list[str]]:
    """Return per-target mapping options, plus every untranslatable option found."""
    by_target: dict[str, dict[str, MappingFieldOption]] = {}
    untranslatable: list[str] = []
    field_families = dict(field_families or {})

    def record(
        field_name: str,
        *,
        target: str = "json",
        as_name: str | None = None,
        using: str | None = None,
        physical_type: str | None = None,
    ) -> None:
        by_field = by_target.setdefault(target, {})
        existing = by_field.get(field_name, MappingFieldOption(field_path=field_name))
        by_field[field_name] = MappingFieldOption(
            field_path=field_name,
            as_name=as_name if as_name is not None else existing.as_name,
            using=using if using is not None else existing.using,
            physical_type=physical_type if physical_type is not None else existing.physical_type,
        )

    for span, targets in spans:
        owner = span.field_name or "<declaration>"
        for target, modifiers in targets.items():
            if target in _NATIVE_TYPE_TARGETS:
                native = modifiers.get("type")
                leftover = sorted(key for key in modifiers if key != "type")
                if native and span.field_name is not None:
                    record(
                        span.field_name,
                        target=_NATIVE_TYPE_TARGETS[target],
                        physical_type=native,
                    )
                elif native:
                    untranslatable.append(
                        f"{owner}: a declaration-level '{target}.type' has no per-field mapping equivalent"
                    )
                for key in leftover:
                    untranslatable.append(f"{owner}: '{target}.{key or 'type'}' has no equivalent mapping option")
                continue
            if target == "clickhouse":
                encoding = modifiers.get("")
                conversion = _CLICKHOUSE_CONVERSIONS.get(str(encoding))
                if conversion is None or span.field_name is None:
                    # Every encoding the grammar accepts has a destination since
                    # C20, so this covers a declaration-level hint or an
                    # encoding added to the grammar without one.
                    untranslatable.append(
                        f"{owner}: 'clickhouse: {encoding!r}' has no mapping destination for this position"
                    )
                    continue
                applied = False
                for conversion_target, option, value in conversion:
                    family = _CODEC_FAMILIES.get(value)
                    if family is not None and field_families.get(span.field_name) != family:
                        # rust ignores this encoding for the field's type, so
                        # there is no codec to carry over; the column entry
                        # alone preserves the whole effect.
                        continue
                    record(
                        span.field_name,
                        target=conversion_target,
                        **({"using": value} if option == "using" else {"physical_type": value}),
                    )
                    applied = True
                if not applied:
                    untranslatable.append(
                        f"{owner}: 'clickhouse: {encoding!r}' has no applicable mapping entry for this field's type"
                    )
                continue
            if target != "json":
                untranslatable.append(f"{owner}: target '{target}' has no mapping representation")
                continue
            for modifier, value in modifiers.items():
                if modifier == "" and span.field_name is not None:
                    record(span.field_name, using=value)
                elif modifier == "case" and span.field_name is not None:
                    record(span.field_name, as_name=apply_case_style(span.field_name, value))
                elif modifier == "fieldCase" and span.field_name is None:
                    # `naming` resolves only at domain scope (C06) and would
                    # change every other declaration in the domain, so a
                    # declaration-level convention expands to one explicit
                    # per-field `as`. Unblocked by T06a/T07a/T08a, which made
                    # json-schema honour the convention and TypeScript/C#
                    # consume a mapping's per-field `as`.
                    for field_name in field_names:
                        cased = apply_case_style(field_name, value)
                        if cased != field_name:
                            record(field_name, as_name=cased)
                else:
                    key = f"json.{modifier}" if modifier else "json"
                    untranslatable.append(f"{owner}: '{key}' has no equivalent mapping option")

    ordered = {
        target: [fields[name] for name in field_names if name in fields] for target, fields in sorted(by_target.items())
    }
    return {target: options for target, options in ordered.items() if options}, untranslatable


def _strip_spans(text: str, spans: Sequence[tuple[int, int]]) -> str:
    """Remove each `(start, end)` span, taking the whole line when the span is
    all the line holds. Shared with `convert_generate.py`."""
    out = text
    for start, end in sorted(spans, reverse=True):
        line_start = out.rfind("\n", 0, start) + 1
        trailing = end
        while trailing < len(out) and out[trailing] in " \t":
            trailing += 1
        leading_blank = out[line_start:start].strip() == ""
        trailing_blank = trailing < len(out) and out[trailing] == "\n"
        if leading_blank and trailing_blank:
            out = out[:line_start] + out[trailing + 1 :]
        else:
            out = out[:start] + out[trailing:]
    return out


def convert_wire(
    root: Path,
    domain: str,
    name: str,
    version: int,
    *,
    targets: Sequence[str] | None = None,
    split_mappings: bool = False,
    accept_differences: Sequence[str] | None = None,
) -> ConvertWireResult:
    """Convert one declaration's inline json wire hints, verifying `targets`.

    `targets` defaults to every implemented target, the strictest choice. A
    caller migrating a real workspace names the targets it actually emits, the
    same way `modelable migrate --prepare` already takes a repeatable
    `--target`. Note that `markdown` lists a field's annotations verbatim as
    documentation, so it reports a difference for any conversion by design --
    byte-identity there would require printing retired `@wire` syntax into 3.0
    documentation.

    `split_mappings` is accepted but not implemented: see the raise in the body
    for the exact missing prerequisite.
    """
    root = Path(root)
    try:
        workspace = load_workspace(root)
    except ParseError as exc:
        raise ConvertWireError(str(exc)) from exc
    errors = blocking_errors(workspace.errors)
    if errors:
        raise ConvertWireError(
            "workspace has validation errors: " + "; ".join(render_diagnostic(item) for item in errors)
        )

    sources_by_path = {source.path: source.text for source in workspace.sources if source.path is not None}
    path, text, decl_node = _find_declaration(sources_by_path, domain, name, version)
    spans = [entry for entry in _collect_wire_spans(text, decl_node) if entry[1]]
    if not spans:
        raise ConvertWireError(f"{domain}.{name}@{version}: no inline wire hint found, nothing to convert")

    options_by_target, untranslatable = _translate(
        spans,
        _field_names(workspace, domain, name, version),
        _field_families(workspace, domain, name, version),
    )
    if untranslatable:
        raise ConvertWireError(
            f"{domain}.{name}@{version} has untranslatable wire option(s), not converting: " + "; ".join(untranslatable)
        )
    # An annotation whose every option already matches the 3.0 default converts
    # by deletion: no mapping is written, because there is nothing to express.
    # Refusing it left a workspace carrying a rejected annotation the tool
    # declined to remove, with nowhere to go -- four of Observable's
    # declarations (M02f). The deletion goes through the same gate as any other
    # conversion, which is what proves the hint was inert.
    mapping = MappingDecl(
        name=f"{name}Json",
        for_declaration=name,
        for_version=VersionExact(version=version),
        targets=[MappingTargetBlock(target=target, fields=options) for target, options in options_by_target.items()],
    )

    rendered = "\n".join(_indent(_render_mapping(mapping), 2)) if mapping.targets else ""
    stripped = _strip_spans(text, [(span.start, span.end) for span, _ in spans])
    changes: dict[Path, str] = {path: stripped}
    created: list[Path] = []
    if split_mappings:
        # The approved design (D7, "Split filenames") prescribes writing
        # `<domain>.mappings.mdl` beside `<domain>.mdl`. That is not
        # implementable yet: a `mapping` is a domain body item, so such a file
        # has to open a `domain` block of the same name, and the compiler
        # rejects a domain declared in two files outright ("duplicate domain
        # 'X' also defined in ...", and the second file is separately required
        # to carry its own `owner`). Splitting needs either a domain body that
        # may span files or a top-level `mapping` form, neither of which
        # exists -- its own slice, not a flag bolted onto this one.
        raise ConvertWireError(
            f"--split-mappings is not implemented: writing '{domain}.mappings.mdl' requires a domain body "
            "that may span files (the compiler rejects a duplicate domain) or a top-level mapping form; "
            "neither exists yet. Convert without splitting, which places each mapping after its declaration."
        )
    else:
        lines = text.splitlines(keepends=True)
        insert_offset = _offset(lines, decl_node.meta.end_line, decl_node.meta.end_column)
        shift = len(stripped) - len(text)
        # Placed immediately after its declaration's closing brace, separated by
        # a blank line (the roadmap's M06 default placement); the declaration's
        # own trailing newline still follows the inserted block. An inert hint
        # renders nothing, so its conversion is the strip alone (M02f).
        if rendered:
            changes[path] = stripped[: insert_offset + shift] + "\n\n" + rendered + stripped[insert_offset + shift :]

    candidate_by_path = {**sources_by_path, **changes}
    candidate_sources = [
        WorkspaceDocumentSource(
            path=candidate_path, uri=candidate_path.resolve().as_uri(), text=candidate_by_path[candidate_path]
        )
        for candidate_path in sorted(candidate_by_path)
    ]
    # With the workspace's own configuration, for the reason convert_generate
    # records: configured defaults lower at load time.
    candidate_workspace = load_workspace_from_sources(candidate_sources, config=load_config(root))
    candidate_errors = blocking_errors(candidate_workspace.errors)
    if candidate_errors:
        raise ConvertWireError(
            "conversion would produce an invalid workspace: "
            + "; ".join(render_diagnostic(item) for item in candidate_errors)
        )

    semantic_before = compute_semantic_only_signature(workspace.semantic_mdl, domain, name, version)
    semantic_after = compute_semantic_only_signature(candidate_workspace.semantic_mdl, domain, name, version)
    if semantic_before != semantic_after:
        raise ConvertWireError(
            f"{domain}.{name}@{version}: conversion changed the semantic-only signature "
            f"({semantic_before} -> {semantic_after}); it must be semantically inert"
        )

    old_digest = _legacy_signature(workspace, domain, name, version)
    new_digest = _legacy_signature(candidate_workspace, domain, name, version)
    # Every hint target whose option this conversion moved out of the
    # annotation. `json-schema` echoes those keys, so the gate knows which
    # metadata is allowed to disappear and requires everything else to match.
    # Every hint target this conversion moves, `json` included: `json-schema`
    # echoes the annotation into `x-modelable-wire` for the declaration *and*
    # every projection of it, and that metadata documents the annotation being
    # removed. Excluding `json` here left a conversion blocked by the echo of
    # the very hint it had successfully moved (C24).
    moved_hint_targets = sorted({target for _, hint_targets in spans for target in hint_targets})
    if "clickhouse" in moved_hint_targets and targets is not None and "sql-clickhouse" not in targets:
        # A clickhouse hint can change the ClickHouse column type, and the
        # default contract set excludes the SQL dialects -- verifying only the
        # caller's set would leave exactly the output this hint touches
        # unchecked. Verification only ever gets stricter here (M02c).
        targets = (*targets, "sql-clickhouse")
    signature_only, metadata_only, differences = _compare_target_outputs(
        workspace,
        candidate_workspace,
        old_digest=old_digest,
        new_digest=new_digest,
        targets=targets,
        moved_hint_targets=moved_hint_targets,
    )
    reviewed = _reviewed_differences(f"{domain}.{name}@{version}", differences, accept_differences)

    return ConvertWireResult(
        path=path,
        changes=changes,
        created=tuple(created),
        diff_text="".join(
            _build_diff(changed, sources_by_path.get(changed, ""), changes[changed]) for changed in sorted(changes)
        ),
        mapping=mapping,
        workspace=candidate_workspace,
        semantic_signature=semantic_after,
        legacy_signature_before=old_digest,
        legacy_signature_after=new_digest,
        signature_only_artifacts=tuple(signature_only),
        wire_metadata_only_artifacts=tuple(metadata_only),
        accepted_difference_artifacts=reviewed,
    )


def apply_convert_wire(
    root: Path,
    domain: str,
    name: str,
    version: int,
    *,
    targets: Sequence[str] | None = None,
    split_mappings: bool = False,
    accept_differences: Sequence[str] | None = None,
) -> ConvertWireResult:
    result = convert_wire(
        root,
        domain,
        name,
        version,
        targets=targets,
        split_mappings=split_mappings,
        accept_differences=accept_differences,
    )
    with restore_on_failure(result.changes, result.created):
        for changed, candidate in result.changes.items():
            changed.write_text(candidate, encoding="utf-8", newline="\n")
        reloaded = load_workspace(Path(root))
        reload_errors = blocking_errors(reloaded.errors)
        if reload_errors:
            raise ConvertWireError(
                "reloaded workspace has validation errors: "
                + "; ".join(render_diagnostic(item) for item in reload_errors)
            )
    return result


class RecoveryFailedError(ConvertWireError):
    """Raised when restoring original bytes after a failed write itself failed.

    Carries the original failure as its cause, so the report names both what
    went wrong and what could not be put back.
    """


@contextmanager
def restore_on_failure(changes: Mapping[Path, str], created: Sequence[Path]) -> Iterator[None]:
    """Restore every file in `changes` to its exact original bytes, and delete
    every path in `created`, if the body raises.

    Files absent from disk are recorded as absent and removed again on
    rollback, so a newly created file never survives a failed apply. A file
    outside `changes` is never read or written, so unrelated edits elsewhere in
    the workspace survive untouched.
    """
    snapshot: dict[Path, bytes | None] = {
        path: (path.read_bytes() if path.exists() else None) for path in sorted(changes)
    }
    try:
        yield
    except Exception as failure:
        unrecovered: list[str] = []
        for path, original in snapshot.items():
            try:
                if original is None or path in set(created):
                    path.unlink(missing_ok=True)
                else:
                    path.write_bytes(original)
            except OSError as recovery_error:
                unrecovered.append(f"{path}: {recovery_error}")
        if unrecovered:
            raise RecoveryFailedError(
                f"apply failed ({failure}) and the workspace could not be fully restored: " + "; ".join(unrecovered)
            ) from failure
        raise


def _signature_renderings(digest: str) -> list[str]:
    """Every textual form an embedded legacy signature is written in.

    Plain lowercase hex covers protobuf's `modelable_signature` and the
    registry manifest; the row-wrapped `0xNN` byte list is the exact shape
    `emitters/rust.py` renders `SCHEMA_CONTENT_SIGNATURE` in.
    """
    values = bytes.fromhex(digest)
    rows = [
        "        " + ", ".join(f"0x{value:02x}" for value in values[offset : offset + 8]) + ","
        for offset in range(0, len(values), 8)
    ]
    return [digest, "\n".join(rows)]


def _without_signature(content: Any, old_digest: str, new_digest: str) -> Any:
    """Replace either signature's renderings with one placeholder, so an
    otherwise-identical artifact compares equal."""
    if isinstance(content, str):
        out = content
        for old, new in zip(_signature_renderings(old_digest), _signature_renderings(new_digest), strict=True):
            out = out.replace(old, "<signature>").replace(new, "<signature>")
        return out
    if isinstance(content, dict):
        return {key: _without_signature(value, old_digest, new_digest) for key, value in content.items()}
    if isinstance(content, list):
        return [_without_signature(item, old_digest, new_digest) for item in content]
    return content


def _without_moved_wire_metadata(content: Any, moved_targets: Sequence[str]) -> Any:
    """Drop `x-modelable-wire` entries for the hint targets this conversion moved.

    Applied to both sides, so a document that differs in any other way still
    fails the comparison.
    """
    if isinstance(content, dict):
        out: dict[Any, Any] = {}
        for key, value in content.items():
            if key == "x-modelable-wire" and isinstance(value, dict):
                remaining = {k: v for k, v in value.items() if k not in moved_targets}
                if remaining:
                    out[key] = _without_moved_wire_metadata(remaining, moved_targets)
                continue
            out[key] = _without_moved_wire_metadata(value, moved_targets)
        return out
    if isinstance(content, list):
        return [_without_moved_wire_metadata(item, moved_targets) for item in content]
    if isinstance(content, str):
        # An artifact whose content is serialized JSON (event-sink, openapi)
        # carries the same echoed metadata as a dict-shaped one, where the walk
        # above cannot reach it. Parsed, normalised and re-serialized through
        # one canonical form, applied identically to both sides, so formatting
        # cannot mask a real difference (C25).
        try:
            parsed = json.loads(content)
        except ValueError:
            return content
        return json.dumps(_without_moved_wire_metadata(parsed, moved_targets), sort_keys=True)
    return content


def _signature_pair_for_ref(original: Workspace, candidate: Workspace, ref: str) -> tuple[str, str] | None:
    """The legacy signature an artifact embeds, before and after the conversion.

    An artifact's own declaration -- which for a projection is not the
    declaration being converted. Returns ``None`` when the ref is not a
    declaration identity (a workspace-wide artifact) or the signature is
    unchanged.
    """
    if "@" not in ref or "." not in ref:
        return None
    identity, _, raw_version = ref.partition("@")
    domain_name, _, decl_name = identity.rpartition(".")
    try:
        version = int(raw_version)
    except ValueError:
        return None
    try:
        before = _legacy_signature(original, domain_name, decl_name, version)
        after = _legacy_signature(candidate, domain_name, decl_name, version)
    except ConvertWireError:
        return None
    return None if before == after else (before, after)


def _without_signatures(content: Any, digests: Sequence[tuple[str, str]]) -> Any:
    """Normalise every supplied signature pair out of an artifact's content."""
    out = content
    for old_digest, new_digest in digests:
        out = _without_signature(out, old_digest, new_digest)
    return out


def _compare_target_outputs(
    original: Workspace,
    candidate: Workspace,
    *,
    old_digest: str,
    new_digest: str,
    targets: Sequence[str] | None = None,
    moved_hint_targets: Sequence[str] = (),
) -> tuple[list[str], list[str], list[str]]:
    """Compare clause 2 of the gate.

    Returns the artifacts whose only difference was the embedded legacy
    signature, those whose only further difference was a moved hint's echoed
    `x-modelable-wire` metadata (M02b), and those whose content still differs.

    A content difference is returned for the caller to refuse or review (M02e);
    a structural break -- a changed artifact set or changed warnings -- raises
    here, because no acceptance decision can make it a representation
    difference.
    """
    structural: list[str] = []
    differences: list[str] = []
    signature_only: list[str] = []
    metadata_only: list[str] = []
    selected = dict(TARGET_EMITTERS) if targets is None else {name: TARGET_EMITTERS[name] for name in targets}
    for target_name, emitter in selected.items():
        out_dir = Path("convert-wire-preview")
        try:
            original_artifacts = {item.ref: item for item in emitter(original, out_dir)}  # type: ignore[operator]
            candidate_artifacts = {item.ref: item for item in emitter(candidate, out_dir)}  # type: ignore[operator]
        except Exception as exc:
            raise ConvertWireError(f"target '{target_name}' failed to generate: {exc}") from exc
        if original_artifacts.keys() != candidate_artifacts.keys():
            structural.append(f"{target_name}: artifact set changed")
            continue
        for ref, original_artifact in original_artifacts.items():
            candidate_artifact = candidate_artifacts[ref]
            # Each artifact embeds *its own* declaration's legacy signature, not
            # the converted declaration's: a projection inheriting the moved hint
            # has its own signature change too. Substituting only the converted
            # declaration's pair left every projection reported as a content
            # difference (C25).
            ref_digests = _signature_pair_for_ref(original, candidate, ref)
            if original_artifact.warnings != candidate_artifact.warnings:
                structural.append(f"{target_name}:{ref} warnings differ")
            if original_artifact.content == candidate_artifact.content:
                continue
            digests = [(old_digest, new_digest), *([ref_digests] if ref_digests is not None else [])]
            without_signature = (
                _without_signatures(original_artifact.content, digests),
                _without_signatures(candidate_artifact.content, digests),
            )
            if without_signature[0] == without_signature[1]:
                signature_only.append(f"{target_name}:{ref}")
            elif moved_hint_targets and _without_moved_wire_metadata(
                without_signature[0], moved_hint_targets
            ) == _without_moved_wire_metadata(without_signature[1], moved_hint_targets):
                metadata_only.append(f"{target_name}:{ref}")
            else:
                differences.append(f"{target_name}:{ref}")
    if structural:
        raise ConvertWireError(
            "conversion would change generated output beyond the embedded legacy signature: " + "; ".join(structural)
        )
    return signature_only, metadata_only, differences


def _reviewed_differences(
    subject: str,
    differences: Sequence[str],
    accept_differences: Sequence[str] | None,
) -> tuple[str, ...]:
    """Refuse an unreviewed content difference, or record the reviewed one (M02e).

    Acceptance is per artifact and exact: a decision about one target's output
    never authorises another's, and an empty or partial list refuses.
    """
    if not differences:
        return ()
    accepted = tuple(accept_differences or ())
    outstanding = [artifact for artifact in differences if artifact not in accepted]
    if outstanding:
        raise RepresentationDifferenceError(
            f"{subject}: conversion changes generated output for "
            + ", ".join(sorted(outstanding))
            + "; review each difference and accept it explicitly",
            sorted(differences),
        )
    return tuple(sorted(differences))


def _build_diff(path: Path, original_text: str, candidate_text: str) -> str:
    diff = difflib.unified_diff(
        original_text.splitlines(keepends=True),
        candidate_text.splitlines(keepends=True),
        fromfile=f"a/{path.name}",
        tofile=f"b/{path.name}",
    )
    return "".join(diff)
