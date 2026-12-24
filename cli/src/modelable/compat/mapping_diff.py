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
