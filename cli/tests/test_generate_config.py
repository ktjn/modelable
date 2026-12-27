"""`[generate]` in modelable.toml selects the targets a bare compile builds.

T05 deferred "reading `[generate]` in `modelable.toml`, connecting generation
choices through `config.py`/`operations/compilation.py`/`targets.py`, and making
the CLI's `--target` flag optional". M08 deferred the same half, and M03 is a
pure gap record that recommended this be bound first, since it also blocks M05
and M08.
"""

from pathlib import Path

import pytest
from click.testing import CliRunner

from modelable.cli import cli
from modelable.config import load_config

_WORKSPACE = """domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key
    orderId: uuid
    amount: int
  }
}
"""


def _workspace(root: Path, config: str | None = None) -> Path:
    (root / "orders.mdl").write_text(_WORKSPACE, encoding="utf-8")
    if config is not None:
        (root / "modelable.toml").write_text(config, encoding="utf-8")
    return root


def test_generate_targets_are_read_from_the_config(tmp_path: Path) -> None:
    _workspace(tmp_path, '[generate]\ntargets = ["json-schema", "typescript"]\n')

    assert load_config(tmp_path).generate_targets() == ["json-schema", "typescript"]


def test_no_generate_table_yields_no_targets(tmp_path: Path) -> None:
    _workspace(tmp_path)

    assert load_config(tmp_path).generate_targets() == []


def test_a_non_array_generate_targets_is_rejected(tmp_path: Path) -> None:
    _workspace(tmp_path, '[generate]\ntargets = "typescript"\n')

    with pytest.raises(ValueError, match="array of target names"):
        load_config(tmp_path)


def test_an_unknown_generate_target_is_rejected(tmp_path: Path) -> None:
    _workspace(tmp_path, '[generate]\ntargets = ["json-schema", "not-a-target"]\n')

    with pytest.raises(ValueError, match="not-a-target"):
        load_config(tmp_path)


def test_a_duplicate_generate_target_is_rejected(tmp_path: Path) -> None:
    _workspace(tmp_path, '[generate]\ntargets = ["typescript", "typescript"]\n')

    with pytest.raises(ValueError, match="duplicate"):
        load_config(tmp_path)


def test_compile_without_target_builds_every_configured_target(tmp_path: Path) -> None:
    _workspace(tmp_path, '[generate]\ntargets = ["json-schema", "typescript"]\n')
    out = tmp_path / "out"

    result = CliRunner().invoke(cli, ["compile", str(tmp_path), "--out", str(out)])

    assert result.exit_code == 0, result.output
    assert (out / "json-schema").exists()
    assert (out / "typescript").exists()


def test_compile_without_target_and_without_config_explains_both_options(tmp_path: Path) -> None:
    _workspace(tmp_path)

    result = CliRunner().invoke(cli, ["compile", str(tmp_path), "--out", str(tmp_path / "out")])

    assert result.exit_code != 0
    assert "--target" in result.output
    assert "[generate]" in result.output


def test_an_explicit_target_still_overrides_the_configured_set(tmp_path: Path) -> None:
    _workspace(tmp_path, '[generate]\ntargets = ["json-schema", "typescript"]\n')
    out = tmp_path / "out"

    result = CliRunner().invoke(cli, ["compile", str(tmp_path), "--out", str(out), "--target", "typescript"])

    assert result.exit_code == 0, result.output
    # An explicit single target keeps the existing flat layout.
    assert (out / "orders.Order.v1.ts").exists()
    assert not (out / "json-schema").exists()


def test_generate_out_dirs_are_read_from_the_config(tmp_path: Path) -> None:
    _workspace(
        tmp_path,
        '[generate]\ntargets = ["typescript"]\n\n[generate.out]\ntypescript = "./generated/types/"\n',
    )

    assert load_config(tmp_path).generate_out_dirs() == {"typescript": Path("generated/types")}


def test_no_generate_out_table_yields_no_output_directories(tmp_path: Path) -> None:
    _workspace(tmp_path, '[generate]\ntargets = ["typescript"]\n')

    assert load_config(tmp_path).generate_out_dirs() == {}


def test_an_unknown_generate_out_target_is_rejected(tmp_path: Path) -> None:
    _workspace(tmp_path, '[generate.out]\nnot-a-target = "./generated/"\n')

    with pytest.raises(ValueError, match="not-a-target"):
        load_config(tmp_path)


def test_an_absolute_generate_out_path_is_rejected(tmp_path: Path) -> None:
    _workspace(tmp_path, '[generate.out]\ntypescript = "/tmp/generated/"\n')

    with pytest.raises(ValueError, match="workspace-relative"):
        load_config(tmp_path)


def test_compile_without_out_uses_the_configured_output_directory(tmp_path: Path) -> None:
    _workspace(
        tmp_path,
        '[generate]\ntargets = ["typescript", "json-schema"]\n\n'
        '[generate.out]\ntypescript = "./generated/types/"\njson-schema = "./generated/schema/"\n',
    )

    result = CliRunner().invoke(cli, ["compile", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert (tmp_path / "generated" / "types" / "orders.Order.v1.ts").exists()
    assert (tmp_path / "generated" / "schema").exists()


def test_an_explicit_out_overrides_the_configured_output_directory(tmp_path: Path) -> None:
    _workspace(
        tmp_path,
        '[generate]\ntargets = ["typescript"]\n\n[generate.out]\ntypescript = "./generated/types/"\n',
    )
    out = tmp_path / "out"

    result = CliRunner().invoke(cli, ["compile", str(tmp_path), "--out", str(out)])

    assert result.exit_code == 0, result.output
    assert (out / "typescript" / "orders.Order.v1.ts").exists()
    assert not (tmp_path / "generated").exists()


def test_an_explicit_target_uses_its_configured_output_directory(tmp_path: Path) -> None:
    _workspace(tmp_path, '[generate.out]\ntypescript = "./generated/types/"\n')

    result = CliRunner().invoke(cli, ["compile", str(tmp_path), "--target", "typescript"])

    assert result.exit_code == 0, result.output
    assert (tmp_path / "generated" / "types" / "orders.Order.v1.ts").exists()
