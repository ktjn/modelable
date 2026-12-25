"""Explain a declaration's semantics and effective per-target mapping
resolution (Modelable 3.0 migration/authoring plan M08a, D1/D5/D8).

Reuses C07's `registry.mapping_resolver.explain_target_mapping` (built for
exactly this purpose but never exposed as a command) for the per-target
half, and C10's `compute_semantic_only_signature` for the semantic half --
the same representation-independent signature used throughout the
migration track to prove a representation-only change (a mapping rename,
for example) never looks like a semantic break. The two halves are kept
visibly separate in `DeclarationExplanation` rather than merged into one
blob, so a caller can tell a semantic difference from a per-target
representation difference at a glance.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from modelable.compiler.workspace import Workspace
from modelable.registry.mapping_resolver import _version_bounds, explain_target_mapping
from modelable.registry.signature import compute_semantic_only_signature


class ExplainDeclarationError(ValueError):
    pass


@dataclass(frozen=True)
class TargetExplanation:
    target: str
    fields: dict[str, tuple[dict[str, Any], dict[str, str]]]


@dataclass(frozen=True)
class DeclarationExplanation:
    domain: str
    declaration: str
    version: int
    semantic_signature: str
    targets: tuple[TargetExplanation, ...]


def _configured_targets(workspace: Workspace, domain_name: str, decl_name: str, version: int) -> list[str]:
    targets: list[str] = []
    for domain in workspace.mdl.domains:
        if domain.name != domain_name:
            continue
        for mapping in domain.mappings:
            if mapping.for_declaration != f"{domain_name}.{decl_name}" or mapping.for_version is None:
                continue
            low, high = _version_bounds(mapping.for_version)
            if low <= version and (high is None or version <= high):
                targets.extend(block.target for block in mapping.targets)
    seen: set[str] = set()
    ordered: list[str] = []
    for found_target in targets:
        if found_target not in seen:
            seen.add(found_target)
            ordered.append(found_target)
    return ordered


def explain_declaration(
    workspace: Workspace,
    domain_name: str,
    decl_name: str,
    version: int,
    *,
    target: str | None = None,
) -> DeclarationExplanation:
    """Explain `domain_name.decl_name@version`: its representation-
    independent semantic signature (C10), and its effective per-field
    name/using resolution for `target`, or for every target with an
    explicit `mapping` configured for it when `target` is omitted."""
    domain = next((item for item in workspace.mdl.domains if item.name == domain_name), None)
    if domain is None:
        raise ExplainDeclarationError(f"unknown domain {domain_name!r}")
    exists = version in {v.version for v in domain.models.get(decl_name, ())} or version in {
        v.version for v in domain.projections.get(decl_name, ())
    }
    if not exists:
        raise ExplainDeclarationError(f"unresolved declaration {domain_name}.{decl_name}@{version}")

    semantic_signature = compute_semantic_only_signature(workspace.semantic_mdl, domain_name, decl_name, version)

    targets = [target] if target is not None else _configured_targets(workspace, domain_name, decl_name, version)
    explanations = tuple(
        TargetExplanation(
            target=target_name,
            fields=explain_target_mapping(workspace.mdl, domain_name, decl_name, version, target_name),
        )
        for target_name in targets
    )
    return DeclarationExplanation(
        domain=domain_name,
        declaration=decl_name,
        version=version,
        semantic_signature=semantic_signature,
        targets=explanations,
    )
