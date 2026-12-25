from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from modelable.language.dto import (
    LanguageCompletion,
    LanguageHover,
    LanguageLocation,
    LanguagePreparedRename,
    LanguageWorkspaceEdit,
)


@dataclass(frozen=True)
class BrowserSource:
    uri: str
    text: str
    version: int


@dataclass(frozen=True)
class BrowserFacetDocument:
    """Explicit in-memory facet sidecar for one browser workspace."""

    document: Mapping[str, object]


@dataclass(frozen=True)
class BrowserDiagnostic:
    code: str
    severity: str
    message: str
    uri: str
    line: int | None
    column: int | None
    end_line: int | None
    end_column: int | None


@dataclass(frozen=True)
class BrowserArtifact:
    path: str
    media_type: str
    content: str
    source_refs: tuple[str, ...]
    warnings: tuple[str, ...]


@dataclass(frozen=True)
class BrowserWorkspaceResult:
    workspace_revision: int
    diagnostics: tuple[BrowserDiagnostic, ...]
    source_hashes: Mapping[str, str]


@dataclass(frozen=True)
class BrowserLanguagePosition:
    workspace_revision: int
    uri: str
    line: int
    character: int


@dataclass(frozen=True)
class BrowserCompletionResult:
    items: tuple[LanguageCompletion, ...]


@dataclass(frozen=True)
class BrowserHoverResult:
    hover: LanguageHover | None


@dataclass(frozen=True)
class BrowserFormatResult:
    diagnostics: tuple[BrowserDiagnostic, ...]
    replacement_text: str | None


@dataclass(frozen=True)
class BrowserDefinitionResult:
    location: LanguageLocation | None


@dataclass(frozen=True)
class BrowserReferencesResult:
    locations: tuple[LanguageLocation, ...]


@dataclass(frozen=True)
class BrowserPreparedRenameResult:
    prepared: LanguagePreparedRename | None


@dataclass(frozen=True)
class BrowserRenameResult:
    edit: LanguageWorkspaceEdit


@dataclass(frozen=True)
class BrowserCompileResult:
    diagnostics: tuple[BrowserDiagnostic, ...]
    artifacts: tuple[BrowserArtifact, ...]


@dataclass(frozen=True)
class BrowserPlanResult:
    workspace_revision: int
    plans: tuple[str, ...]


@dataclass(frozen=True)
class BrowserSourceRange:
    uri: str
    start_line: int
    start_character: int
    end_line: int
    end_character: int


@dataclass(frozen=True)
class BrowserGraphNode:
    id: str
    kind: str
    label: str
    metadata: dict[str, Any] = field(default_factory=dict)
    source_range: BrowserSourceRange | None = None


@dataclass(frozen=True)
class BrowserGraphEdge:
    id: str
    source: str
    target: str
    kind: str
    label: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class BrowserGraph:
    schema_version: int
    nodes: tuple[BrowserGraphNode, ...]
    edges: tuple[BrowserGraphEdge, ...]


@dataclass(frozen=True)
class BrowserGraphResult:
    workspace_revision: int
    mode: str
    graph: BrowserGraph


@dataclass(frozen=True)
class BrowserFieldLineage:
    field_name: str
    kind: str
    lineage: tuple[str, ...]
    expression: str | None = None


@dataclass(frozen=True)
class BrowserProjectionLineage:
    domain: str
    projection: str
    version: int
    fields: tuple[BrowserFieldLineage, ...]


@dataclass(frozen=True)
class BrowserLineageResult:
    workspace_revision: int
    projections: tuple[BrowserProjectionLineage, ...]


@dataclass(frozen=True)
class BrowserFieldChange:
    kind: str
    field_name: str
    previous_name: str | None = None
    replacement: str | None = None
    from_optional: bool | None = None
    to_optional: bool | None = None
    from_nullable: bool | None = None
    to_nullable: bool | None = None
    from_type: str | None = None
    to_type: str | None = None


@dataclass(frozen=True)
class BrowserCompatibilityReport:
    domain_name: str
    model_name: str
    from_version: int
    to_version: int
    status: str
    findings: tuple[str, ...]
    changes: tuple[BrowserFieldChange, ...]


@dataclass(frozen=True)
class BrowserProjectionImpact:
    domain_name: str
    projection_name: str
    version: int
    status: str
    reason: str | None = None


@dataclass(frozen=True)
class BrowserCompatibilityResult:
    workspace_revision: int
    reports: tuple[BrowserCompatibilityReport, ...]
    impacts: tuple[BrowserProjectionImpact, ...]
    consequence_graph: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class BrowserGovernanceFinding:
    code: str
    subject: str
    message: str


@dataclass(frozen=True)
class BrowserGovernanceResult:
    workspace_revision: int
    findings: tuple[BrowserGovernanceFinding, ...]


@dataclass(frozen=True)
class BrowserExplainFieldResolution:
    field: str
    values: dict[str, Any]
    provenance: dict[str, str]


@dataclass(frozen=True)
class BrowserExplainTarget:
    target: str
    fields: tuple[BrowserExplainFieldResolution, ...]


@dataclass(frozen=True)
class BrowserExplainResult:
    workspace_revision: int
    domain: str
    declaration: str
    version: int
    semantic_signature: str
    targets: tuple[BrowserExplainTarget, ...]
