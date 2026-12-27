"""Convert an inline `generate {}` block into `[generate]` in modelable.toml.

M03's row moves "generation paths to `[generate]` in `modelable.toml`"; M03 was
recorded as a pure gap because reading `[generate]` did not exist, and named it
the first blocker to bind. T05a built `[generate].targets`; this is the
conversion half, plus the per-target output paths a `generate {}` block
carries.
"""

from pathlib import Path

import pytest
from click.testing import CliRunner

from modelable.cli import cli
from modelable.compiler.workspace import load_workspace
from modelable.config import load_config
from modelable.emitters.json_schema import emit_json_schema
from modelable.refactor.apply_migration import apply_migration
from modelable.refactor.convert_generate import (
    ConvertGenerateError,
    apply_convert_generate,
    convert_generate,
    discover_generate_blocks,
)
from modelable.refactor.plan_migration import preview_migration

_DOMAIN = """domain orders {
  owner: "orders-team"

  entity Order @ 1 (additive) {
    @key
    orderId: uuid
    amount: int
  }

  generate {
    jsonschema -> "./generated/schema/"
    docs -> "./generated/docs/"
  }
}
"""

_DOMAIN_WITHOUT_GENERATE = """domain orders {
  owner: "orders-team"

  entity Order @ 1 (additive) {
    @key
    orderId: uuid
    amount: int
  }
}
"""

_WORKSPACE_DECL = """workspace {
  name: "orders-workspace"

  generate {
    typescript -> "./generated/types/"
  }
}
"""


def _workspace(root: Path, *, domain: str = _DOMAIN, workspace_decl: str | None = None, config: str = "") -> Path:
    (root / "orders.mdl").write_text(domain, encoding="utf-8")
    if workspace_decl is not None:
        (root / "workspace.mdl").write_text(workspace_decl, encoding="utf-8")
    (root / "modelable.toml").write_text(config, encoding="utf-8")
    return root


def _sources(root: Path) -> dict[Path, str]:
    return {source.path: source.text for source in load_workspace(root).sources if source.path is not None}


def test_discovery_finds_domain_and_workspace_blocks(tmp_path: Path) -> None:
    _workspace(tmp_path, workspace_decl=_WORKSPACE_DECL)

    found = discover_generate_blocks(_sources(tmp_path))

    assert [(path.name, scope) for path, scope in found] == [
        ("orders.mdl", "domain orders"),
        ("workspace.mdl", "workspace"),
    ]


def test_discovery_reports_nothing_without_a_generate_block(tmp_path: Path) -> None:
    _workspace(tmp_path, domain=_DOMAIN_WITHOUT_GENERATE)

    assert discover_generate_blocks(_sources(tmp_path)) == []


def test_conversion_moves_targets_and_paths_into_the_config(tmp_path: Path) -> None:
    _workspace(tmp_path, workspace_decl=_WORKSPACE_DECL)

    result = convert_generate(tmp_path)

    assert result.targets == ("json-schema", "markdown", "typescript")
    assert result.out_dirs == {
        "json-schema": "./generated/schema/",
        "markdown": "./generated/docs/",
        "typescript": "./generated/types/",
    }
    assert "generate {" not in result.changes[tmp_path / "orders.mdl"]
    assert "generate {" not in result.changes[tmp_path / "workspace.mdl"]
    assert "entity Order @ 1" in result.changes[tmp_path / "orders.mdl"]
    config_text = result.changes[tmp_path / "modelable.toml"]
    assert "[generate]" in config_text
    assert '"json-schema"' in config_text


def test_applied_configuration_reproduces_the_declared_paths(tmp_path: Path) -> None:
    _workspace(tmp_path, workspace_decl=_WORKSPACE_DECL)

    apply_convert_generate(tmp_path)

    config = load_config(tmp_path)
    assert config.generate_targets() == ["json-schema", "markdown", "typescript"]
    assert config.generate_out_dirs() == {
        "json-schema": Path("generated/schema"),
        "markdown": Path("generated/docs"),
        "typescript": Path("generated/types"),
    }


def test_conversion_clears_the_retired_syntax_rejection(tmp_path: Path) -> None:
    """M07 rejects the block outright, so the converter is the only way back to
    a compiling workspace -- and must itself still read the rejected one."""
    _workspace(tmp_path)
    before = load_workspace(tmp_path)
    assert any(d.code == "MIGRATE" and "generate {}" in d.message for d in before.errors)

    apply_convert_generate(tmp_path)

    after = load_workspace(tmp_path)
    assert not [d for d in after.errors if d.severity == "error"]
    assert not [d for d in after.warnings if "generate {}" in d.message]


def test_conversion_leaves_generated_output_byte_identical(tmp_path: Path) -> None:
    _workspace(tmp_path)
    before = {
        artifact.ref: artifact.content for artifact in emit_json_schema(load_workspace(tmp_path), Path("preview"))
    }

    apply_convert_generate(tmp_path)

    after = {artifact.ref: artifact.content for artifact in emit_json_schema(load_workspace(tmp_path), Path("preview"))}
    assert after == before


def test_a_configured_default_survives_the_candidate_check(tmp_path: Path) -> None:
    """`[defaults] auto_projections` lowers into planner input at load time, so a
    candidate workspace loaded without the workspace's own configuration loses
    every expanded projection and reports unresolved references the conversion
    never caused. Found converting `samples/scenarios/09-auto-projections`."""
    (tmp_path / "orders.mdl").write_text(
        'domain orders {\n  owner: "orders-team"\n\n  entity Order @ 1 (additive) {\n    @key\n'
        "    orderId: uuid\n    amount: int\n  }\n\n"
        '  generate {\n    jsonschema -> "./generated/schema/"\n  }\n}\n',
        encoding="utf-8",
    )
    (tmp_path / "modelable.toml").write_text(
        '[defaults]\nauto_projections = ["request", "reply"]\n',
        encoding="utf-8",
    )

    result = convert_generate(tmp_path)

    assert result.targets == ("json-schema",)


def test_a_target_without_an_implemented_equivalent_is_refused(tmp_path: Path) -> None:
    _workspace(tmp_path, domain=_DOMAIN.replace('jsonschema -> "./generated/schema/"', "asyncapi"))

    with pytest.raises(ConvertGenerateError, match="asyncapi"):
        convert_generate(tmp_path)


def test_an_unimplemented_sql_dialect_is_refused(tmp_path: Path) -> None:
    _workspace(tmp_path, domain=_DOMAIN.replace('jsonschema -> "./generated/schema/"', "sql(mysql)"))

    with pytest.raises(ConvertGenerateError, match="sql\\(mysql\\)"):
        convert_generate(tmp_path)


def test_conflicting_paths_for_one_target_are_refused(tmp_path: Path) -> None:
    conflicting = _WORKSPACE_DECL.replace('typescript -> "./generated/types/"', 'docs -> "./other/docs/"')
    _workspace(tmp_path, workspace_decl=conflicting)

    with pytest.raises(ConvertGenerateError, match="docs"):
        convert_generate(tmp_path)


def test_an_existing_conflicting_generate_table_is_refused(tmp_path: Path) -> None:
    _workspace(tmp_path, config='[generate]\ntargets = ["rust"]\n')

    with pytest.raises(ConvertGenerateError, match="already"):
        convert_generate(tmp_path)


def test_a_workspace_without_a_generate_block_has_nothing_to_convert(tmp_path: Path) -> None:
    _workspace(tmp_path, domain=_DOMAIN_WITHOUT_GENERATE)

    with pytest.raises(ConvertGenerateError, match="nothing to convert"):
        convert_generate(tmp_path)


def test_a_second_conversion_is_rejected_rather_than_written_twice(tmp_path: Path) -> None:
    _workspace(tmp_path)
    apply_convert_generate(tmp_path)

    with pytest.raises(ConvertGenerateError, match="nothing to convert"):
        convert_generate(tmp_path)


def test_a_failed_apply_restores_every_original_byte(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _workspace(tmp_path)
    original_mdl = (tmp_path / "orders.mdl").read_bytes()
    original_config = (tmp_path / "modelable.toml").read_bytes()

    def _fail(root: Path, result: object) -> None:
        raise OSError("verification failed after writing")

    # Injected after every write, so rollback has real writes to undo.
    monkeypatch.setattr("modelable.refactor.convert_generate._assert_configuration_reproduces", _fail)
    with pytest.raises(OSError, match="verification failed"):
        apply_convert_generate(tmp_path)

    assert (tmp_path / "orders.mdl").read_bytes() == original_mdl
    assert (tmp_path / "modelable.toml").read_bytes() == original_config


def test_a_failed_apply_removes_a_configuration_file_it_created(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "orders.mdl").write_text(_DOMAIN, encoding="utf-8")

    def _fail(root: Path, result: object) -> None:
        raise OSError("verification failed after writing")

    monkeypatch.setattr("modelable.refactor.convert_generate._assert_configuration_reproduces", _fail)
    with pytest.raises(OSError, match="verification failed"):
        apply_convert_generate(tmp_path)

    assert not (tmp_path / "modelable.toml").exists()
    assert "generate {" in (tmp_path / "orders.mdl").read_text(encoding="utf-8")


def test_preview_reports_the_generate_conversion(tmp_path: Path) -> None:
    _workspace(tmp_path)

    preview = preview_migration(tmp_path)

    assert len(preview.generate_conversions) == 1
    entry = preview.generate_conversions[0]
    assert entry.ready
    assert entry.targets == ("json-schema", "markdown")
    assert entry.diff_text and "generate {" in entry.diff_text


def test_apply_migration_writes_the_generate_conversion(tmp_path: Path) -> None:
    _workspace(tmp_path)

    applied = apply_migration(tmp_path)

    assert applied.generate is not None
    assert applied.generate.targets == ("json-schema", "markdown")
    assert load_config(tmp_path).generate_targets() == ["json-schema", "markdown"]
    assert "generate {" not in (tmp_path / "orders.mdl").read_text(encoding="utf-8")


def test_the_cli_previews_and_applies_the_generate_conversion(tmp_path: Path) -> None:
    _workspace(tmp_path)

    preview = CliRunner().invoke(cli, ["migrate", str(tmp_path), "--preview"])
    assert preview.exit_code == 0, preview.output
    assert "generate {}" in preview.output

    applied = CliRunner().invoke(cli, ["migrate", str(tmp_path), "--apply"])
    assert applied.exit_code == 0, applied.output
    assert load_config(tmp_path).generate_targets() == ["json-schema", "markdown"]
