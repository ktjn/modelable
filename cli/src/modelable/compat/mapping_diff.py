"""Representation-only compatibility comparison for a resolved `mapping`
target (Modelable 3.0 roadmap C13, D5).

A `mapping`'s `as`/`using` overrides change how a model or projection's
fields are named and encoded for one target -- never what the declaration
means. This module compares two resolved target representations (same
declaration/version/target, different workspace revisions or mapping
selections) and fingerprints one, entirely independent of
`registry.signature.compute_semantic_only_signature`: a representation-only
rename changes the fingerprint and is reported here, but never shows up as a
semantic break, while a removed required field still does (via the existing
`compat.diff.compare_model_versions`/`is_field_change_breaking`, which this
module does not touch or duplicate).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from modelable.compat.diff import ProjectionChange
from modelable.parser.ir import MdlFile
from modelable.registry.mapping_resolver import explain_target_mapping


@dataclass(frozen=True)
class RepresentationChange:
    """One field's effective target representation changed between two
    resolutions of the same declaration/version/target."""

    field_name: str
    kind: str  # "name_changed" | "using_changed" | "name_added" | "name_removed"
    from_value: str | None = None
    to_value: str | None = None


def compare_target_representations(
    old_mdl: MdlFile,
    new_mdl: MdlFile,
    domain_name: str,
    decl_name: str,
    version: int,
    target: str,
    *,
    old_mapping_selection: str | None = None,
    new_mapping_selection: str | None = None,
) -> list[RepresentationChange]:
    """Compare one declaration/version's effective field representation for
    *target* across two workspace revisions (or two mapping selections of
    the same workspace). Never breaking by construction: only `as`/`using`
    changes are visible here, and resolution already rejects an unknown
    field/version/mapping before this is reached."""
    old_resolved = explain_target_mapping(
        old_mdl, domain_name, decl_name, version, target, mapping_selection=old_mapping_selection
    )
    new_resolved = explain_target_mapping(
        new_mdl, domain_name, decl_name, version, target, mapping_selection=new_mapping_selection
    )

    changes: list[RepresentationChange] = []
    for field_name in sorted(set(old_resolved) & set(new_resolved)):
        old_options = old_resolved[field_name][0]
        new_options = new_resolved[field_name][0]
        old_name = old_options.get("name")
        new_name = new_options.get("name")
        if old_name != new_name:
            changes.append(RepresentationChange(field_name, "name_changed", old_name, new_name))
        old_using = old_options.get("using")
        new_using = new_options.get("using")
        if old_using != new_using:
            changes.append(RepresentationChange(field_name, "using_changed", old_using, new_using))
    return changes


def compute_target_representation_fingerprint(
    mdl: MdlFile,
    domain_name: str,
    decl_name: str,
    version: int,
    target: str,
    *,
    mapping_selection: str | None = None,
) -> str:
    """A representation-only artifact identity for one declaration/version's
    resolved target representation: changes exactly when an effective field
    name or encoding changes for *target*, independent of the declaration's
    semantic identity."""
    resolved = explain_target_mapping(mdl, domain_name, decl_name, version, target, mapping_selection=mapping_selection)
    payload = {
        field_name: {"name": options.get("name"), "using": options.get("using")}
        for field_name, (options, _origin) in sorted(resolved.items())
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def compare_projection_version_representations(
    mdl: MdlFile,
    domain_name: str,
    projection_name: str,
    from_version: int,
    to_version: int,
) -> list[ProjectionChange]:
    """Report one projection's mapping-carried representation differences
    between two of its versions as `wire`-dimension changes (C26, D5).

    The same classification the inline annotation's comparison applies in
    `compat.diff._compare_wire`: a changed representation is breaking for the
    target, an added or removed one is not. Only targets some mapping in the
    domain actually declares are resolved, so a workspace without mappings
    reports nothing and costs nothing.
    """
    domain = next((item for item in mdl.domains if item.name == domain_name), None)
    if domain is None:
        return []
    targets = sorted({block.target for mapping in domain.mappings for block in mapping.targets})
    if not targets:
        return []

    changes: list[ProjectionChange] = []
    for target in targets:
        old_resolved = explain_target_mapping(mdl, domain_name, projection_name, from_version, target)
        new_resolved = explain_target_mapping(mdl, domain_name, projection_name, to_version, target)
        for field_name in sorted(set(old_resolved) & set(new_resolved)):
            old_options = _declared_options(old_resolved[field_name])
            new_options = _declared_options(new_resolved[field_name])
            if old_options == new_options:
                continue
            if not old_options:
                kind, breaking, summary = "wire_hint_added", False, f"added for {target!r}"
            elif not new_options:
                kind, breaking, summary = "wire_hint_removed", False, f"removed for {target!r}"
            else:
                kind, breaking, summary = "wire_hint_changed", True, f"for {target!r} changed"
            changes.append(
                ProjectionChange(
                    dimension="wire",
                    kind=kind,
                    breaking=breaking,
                    field_name=field_name,
                    message=f"field {field_name!r} representation {summary}",
                )
            )
    return changes


def _declared_options(resolution: tuple[dict[str, Any], dict[str, str]]) -> dict[str, Any]:
    """A field's explicitly mapped options, excluding the built-in default name
    every resolution carries -- which is equal for both versions and would
    otherwise make an added mapping look like a changed one."""
    options, origin = resolution
    return {key: value for key, value in options.items() if origin.get(key) not in (None, "built-in")}
