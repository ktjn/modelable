from __future__ import annotations

from modelable.browser.dto import (
    BrowserExplainFieldResolution,
    BrowserExplainResult,
    BrowserExplainTarget,
)
from modelable.compiler.workspace import Workspace
from modelable.refactor.explain_declaration import explain_declaration


def build_browser_explain(
    workspace: Workspace,
    workspace_revision: int,
    domain: str,
    declaration: str,
    version: int,
    target: str | None,
) -> BrowserExplainResult:
    result = explain_declaration(workspace, domain, declaration, version, target=target)
    targets = tuple(
        BrowserExplainTarget(
            target=target_explanation.target,
            fields=tuple(
                BrowserExplainFieldResolution(field=field_name, values=dict(values), provenance=dict(provenance))
                for field_name, (values, provenance) in sorted(target_explanation.fields.items())
            ),
        )
        for target_explanation in result.targets
    )
    return BrowserExplainResult(
        workspace_revision=workspace_revision,
        domain=result.domain,
        declaration=result.declaration,
        version=result.version,
        semantic_signature=result.semantic_signature,
        targets=targets,
    )
