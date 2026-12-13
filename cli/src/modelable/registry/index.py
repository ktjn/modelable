from __future__ import annotations

import itertools
import json
import os
import sqlite3
import uuid
from importlib.resources import files
from pathlib import Path
from typing import Any

from modelable.compat.checker import check_model_version_compatibility
from modelable.compiler.workspace import Workspace
from modelable.diagnostics.model import render_diagnostic
from modelable.governance.por import build_por_record
from modelable.identity import declaration_id, semantic_path
from modelable.parser.ir import (
    AccessBlock,
    AccessGrant,
    ComputedMapping,
    DirectMapping,
    ModelVersion,
    ProjectionVersion,
)
from modelable.planner.lineage import build_projection_lineage
from modelable.registry.resolver import resolved_version_spec
from modelable.registry.snapshot import load_snapshot_workspace


def build_registry(
    workspace: Workspace,
    output_dir: str | Path = ".modelable",
    *,
    registry_ids: dict[str, int] | None = None,
) -> Path:
    """Write a rebuildable SQLite registry index for a validated workspace."""
    if workspace.errors:
        joined = "\n".join(render_diagnostic(diagnostic) for diagnostic in workspace.errors)
        raise ValueError(f"Cannot build registry with validation errors:\n{joined}")

    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    gitignore_path = output_path / ".gitignore"
    if not gitignore_path.exists():
        gitignore_path.write_text("*\n", encoding="utf-8")
    registry_path = output_path / "registry.db"
    tmp_path = output_path / f".registry.db.{uuid.uuid4().hex}.tmp"

    schema = files("modelable.registry").joinpath("schema.sql").read_text(encoding="utf-8")
    try:
        conn = sqlite3.connect(tmp_path)
        try:
            conn.executescript(schema)
            _insert_workspace(conn, workspace)
            _insert_registry_ids(conn, registry_ids)
            conn.commit()
        finally:
            conn.close()
        os.replace(tmp_path, registry_path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise

    return registry_path


def build_registry_from_snapshot(
    snapshot_dir: str | Path = ".modelable",
    *,
    output_dir: str | Path | None = None,
) -> Path:
    """Rebuild the derived SQLite index from a durable snapshot offline."""
    snapshot_path = Path(snapshot_dir)
    workspace = load_snapshot_workspace(snapshot_path)
    lock = json.loads((snapshot_path / "registry.lock").read_text(encoding="utf-8"))
    registry_ids = {
        str(entry["name"]): int(entry["id"]) for entry in lock["allocations"]["registry_ids"] if isinstance(entry, dict)
    }
    return build_registry(
        workspace,
        output_dir if output_dir is not None else snapshot_path,
        registry_ids=registry_ids,
    )


def _insert_registry_ids(conn: sqlite3.Connection, registry_ids: dict[str, int] | None) -> None:
    if not registry_ids:
        return
    for name, allocated_id in registry_ids.items():
        conn.execute(
            "insert into registry_ids (name, allocated_id, first_registered_at) values (?, ?, ?)",
            (name, allocated_id, None),
        )


def _insert_workspace(conn: sqlite3.Connection, workspace: Workspace) -> None:
    source_paths = {id(domain): source.path for source in workspace.sources for domain in source.mdl.domains}

    for domain in workspace.mdl.domains:
        conn.execute(
            "insert into domains (name, owner, description) values (?, ?, ?)",
            (domain.name, domain.owner, domain.description),
        )

        for model_name, model_versions in domain.models.items():
            kind = model_versions[0].model_kind.value
            conn.execute(
                "insert into models (domain_name, name, kind) values (?, ?, ?)",
                (domain.name, model_name, kind),
            )
            for model_version in model_versions:
                conn.execute(
                    """
                    insert into model_versions
                    (domain_name, model_name, version, change_kind, source_path)
                    values (?, ?, ?, ?, ?)
                    """,
                    (
                        domain.name,
                        model_name,
                        model_version.version,
                        model_version.change_kind.value,
                        str(source_paths.get(id(domain)) or "<registry-snapshot>"),
                    ),
                )
                for position, model_field in enumerate(model_version.fields):
                    classification = model_field.classification
                    conn.execute(
                        """
                        insert into fields
                        (
                          domain_name, model_name, model_version, field_name,
                          position, type_json, optional, is_key, is_pii, classification
                        )
                        values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            domain.name,
                            model_name,
                            model_version.version,
                            model_field.name,
                            position,
                            _to_json(model_field.type),
                            int(model_field.optional),
                            int(model_field.is_key),
                            int(model_field.is_pii),
                            classification.value if classification else None,
                        ),
                    )
                _insert_access_policies(
                    conn,
                    subject_ref=f"{domain.name}.{model_name}@{model_version.version}",
                    access=model_version.access,
                    same_domain=domain.name,
                    owner=domain.owner,
                )
                _insert_por_log(
                    conn,
                    build_por_record(f"{domain.name}.{model_name}.v{model_version.version}").as_dict(),
                )
            _insert_compatibility_reports(conn, workspace, domain.name, model_name, model_versions)

        for projection_name, projection_versions in domain.projections.items():
            conn.execute(
                "insert into projections (domain_name, name) values (?, ?)",
                (domain.name, projection_name),
            )
            for projection_version in projection_versions:
                conn.execute(
                    """
                    insert into projection_versions
                    (
                      domain_name, projection_name, version, source_model,
                      source_version_json, source_alias
                    )
                    values (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        domain.name,
                        projection_name,
                        projection_version.version,
                        projection_version.source.model,
                        _to_json(
                            resolved_version_spec(
                                workspace.mdl,
                                projection_version.source.model,
                                projection_version.source.version,
                            )
                        ),
                        projection_version.source.alias,
                    ),
                )
                conn.execute(
                    """
                    insert into projection_sources
                    (
                      domain_name, projection_name, projection_version,
                      source_kind, source_model, source_version_json, source_alias
                    )
                    values (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        domain.name,
                        projection_name,
                        projection_version.version,
                        "primary",
                        projection_version.source.model,
                        _to_json(
                            resolved_version_spec(
                                workspace.mdl,
                                projection_version.source.model,
                                projection_version.source.version,
                            )
                        ),
                        projection_version.source.alias,
                    ),
                )
                for join in projection_version.joins:
                    conn.execute(
                        """
                        insert into projection_sources
                        (
                          domain_name, projection_name, projection_version,
                          source_kind, source_model, source_version_json,
                          source_alias, join_on
                        )
                        values (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            domain.name,
                            projection_name,
                            projection_version.version,
                            "join",
                            join.model,
                            _to_json(resolved_version_spec(workspace.mdl, join.model, join.version)),
                            join.alias,
                            join.on,
                        ),
                    )
                for position, projection_field in enumerate(projection_version.fields):
                    classification = projection_field.classification
                    conn.execute(
                        """
                        insert into projection_fields
                        (
                          domain_name, projection_name, projection_version,
                          field_name, position, mapping_json, is_pii, classification
                        )
                        values (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            domain.name,
                            projection_name,
                            projection_version.version,
                            projection_field.name,
                            position,
                            _to_json(projection_field.mapping),
                            int(projection_field.is_pii),
                            classification.value if classification else None,
                        ),
                    )
                    _insert_field_mapping(
                        conn,
                        domain.name,
                        projection_name,
                        projection_version.version,
                        projection_field.name,
                        projection_field.mapping,
                    )
                _insert_lineage_edges(conn, workspace, domain.name, projection_name, projection_version)
                _insert_access_policies(
                    conn,
                    subject_ref=f"{domain.name}.{projection_name}@{projection_version.version}",
                    access=projection_version.access,
                    same_domain=domain.name,
                    owner=domain.owner,
                )
                _insert_por_log(
                    conn,
                    build_por_record(f"{domain.name}.{projection_name}.v{projection_version.version}").as_dict(),
                )

    for binding in workspace.mdl.bindings:
        conn.execute(
            """
            insert into adapter_bindings (name, model_ref, adapter, table_name)
            values (?, ?, ?, ?)
            """,
            (
                binding.name,
                f"{binding.model}@{binding.model_version}",
                binding.adapter,
                binding.table,
            ),
        )


def _insert_field_mapping(
    conn: sqlite3.Connection,
    domain_name: str,
    projection_name: str,
    projection_version: int,
    target_field: str,
    mapping: DirectMapping | ComputedMapping,
) -> None:
    if isinstance(mapping, DirectMapping):
        conn.execute(
            """
            insert into field_mappings
            (
              domain_name, projection_name, projection_version, target_field,
              mapping_kind, source_alias, source_field
            )
            values (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                domain_name,
                projection_name,
                projection_version,
                target_field,
                mapping.kind,
                mapping.source_alias,
                mapping.source_field,
            ),
        )
        return

    conn.execute(
        """
        insert into field_mappings
        (
          domain_name, projection_name, projection_version, target_field,
          mapping_kind, expression
        )
        values (?, ?, ?, ?, ?, ?)
        """,
        (
            domain_name,
            projection_name,
            projection_version,
            target_field,
            mapping.kind,
            mapping.expression,
        ),
    )


def _insert_access_policies(
    conn: sqlite3.Connection,
    *,
    subject_ref: str,
    access: AccessBlock | None,
    same_domain: str,
    owner: str | None,
) -> None:
    if access is not None:
        for grant in access.entity:
            _insert_access_grant(
                conn,
                subject_ref=subject_ref,
                grant=grant,
            )
        for field_name, grants in access.properties.items():
            for grant in grants:
                _insert_access_grant(
                    conn,
                    subject_ref=f"{subject_ref}.{field_name}",
                    grant=grant,
                )
        return

    for action in ("read", "project", "subscribe"):
        conn.execute(
            """
            insert into access_policies (subject_ref, action, grantee)
            values (?, ?, ?)
            """,
            (subject_ref, action, same_domain),
        )

    if owner:
        for action in ("write", "transfer", "manage_access"):
            conn.execute(
                """
                insert into access_policies (subject_ref, action, grantee)
                values (?, ?, ?)
                """,
                (subject_ref, action, owner),
            )


def _insert_access_grant(
    conn: sqlite3.Connection,
    *,
    subject_ref: str,
    grant: AccessGrant,
) -> None:
    for action in grant.permissions:
        conn.execute(
            """
            insert into access_policies (subject_ref, action, grantee)
            values (?, ?, ?)
            """,
            (subject_ref, action, grant.principal),
        )


def _insert_compatibility_reports(
    conn: sqlite3.Connection,
    workspace: Workspace,
    domain_name: str,
    model_name: str,
    versions: list[ModelVersion],
) -> None:
    for previous, current in itertools.pairwise(versions):
        report = check_model_version_compatibility(
            workspace.mdl,
            domain_name,
            model_name,
            previous.version,
            current.version,
        )
        conn.execute(
            """
            insert into compatibility_reports
            (domain_name, model_name, from_version, to_version, status)
            values (?, ?, ?, ?, ?)
            """,
            (
                domain_name,
                model_name,
                previous.version,
                current.version,
                report.status,
            ),
        )


def _insert_lineage_edges(
    conn: sqlite3.Connection,
    workspace: Workspace,
    domain_name: str,
    projection_name: str,
    version: ProjectionVersion,
) -> None:
    lineage = build_projection_lineage(domain_name, projection_name, version, workspace.mdl)
    target_declaration = declaration_id(domain_name, projection_name, version.version)
    for field_lineage in lineage.fields:
        target_ref = semantic_path(target_declaration, field_lineage.field_name)
        for source_ref in field_lineage.lineage:
            conn.execute(
                """
                insert into lineage_edges (source_ref, target_ref, edge_kind)
                values (?, ?, ?)
                """,
                (source_ref, target_ref, field_lineage.kind),
            )


def _insert_por_log(conn: sqlite3.Connection, por_record: dict[str, str | bool | None]) -> None:
    conn.execute(
        """
        insert into por_log (model_ref, issuer, issued_at, signature)
        values (?, ?, ?, ?)
        """,
        (
            por_record["model"],
            por_record["issuer"],
            por_record["issuedAt"],
            por_record.get("signature"),
        ),
    )


def _to_json(value: Any) -> str:
    return json.dumps(value.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
