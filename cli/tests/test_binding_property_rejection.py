"""Unsupported `binding {}` properties are rejected in Modelable 3.0 (M07, D4).

A binding wires a model to a concrete adapter instance. The compiler honours
exactly three properties -- `adapter`, `model`, `table` -- and parsed everything
else into nothing, warning that it was ignored. Deployment and broker
configuration is explicitly outside the product boundary (see ROADMAP,
"Explicitly not planned"), so there is no 3.0 construct for that content to move
to; the guidance is therefore to remove it, and the rejection is located so the
author can see exactly what to delete.
"""

from pathlib import Path

import pytest
from click.testing import CliRunner

from modelable.cli import cli
from modelable.compiler.workspace import load_workspace

_HONORED = """binding customer-postgres {
  adapter: postgres
  model: customer.Customer @ 1
  table: "customers"
}
"""

_DOMAIN = """domain customer {
  owner: "customer-team"

  entity Customer @ 1 (additive) {
    @key
    customerId: uuid
  }
}
"""


def _workspace(root: Path, binding: str) -> Path:
    (root / "customer.mdl").write_text(_DOMAIN, encoding="utf-8")
    (root / "bindings.mdl").write_text(binding, encoding="utf-8")
    return root


def _errors(root: Path) -> list[str]:
    return [d.message for d in load_workspace(root).errors if d.severity == "error"]


def test_an_unsupported_scalar_property_is_rejected(tmp_path: Path) -> None:
    _workspace(tmp_path, _HONORED.replace("  adapter: postgres\n", "  adapter: postgres\n  role: sink\n"))

    messages = _errors(tmp_path)

    assert any("binding" in message for message in messages)
    assert any("adapter" in message and "model" in message and "table" in message for message in messages)


def test_an_unsupported_block_property_is_rejected(tmp_path: Path) -> None:
    _workspace(
        tmp_path,
        _HONORED.replace(
            "  adapter: postgres\n",
            '  adapter: postgres\n  config: {\n    host: "db.internal"\n    port: 5432\n  }\n',
        ),
    )

    assert any("binding" in message for message in _errors(tmp_path))


def test_the_rejection_names_its_own_binding(tmp_path: Path) -> None:
    _workspace(tmp_path, _HONORED.replace("  adapter: postgres\n", "  adapter: postgres\n  role: sink\n"))

    rejected = [d for d in load_workspace(tmp_path).errors if d.severity == "error" and "binding" in d.message]

    assert len(rejected) == 1
    assert "customer-postgres" in rejected[0].message
    assert rejected[0].path.endswith("bindings.mdl")


def test_a_binding_with_only_honored_properties_is_accepted(tmp_path: Path) -> None:
    _workspace(tmp_path, _HONORED)

    assert _errors(tmp_path) == []
    assert not [d for d in load_workspace(tmp_path).warnings if "binding" in d.message]


def test_validate_fails_and_names_the_unsupported_property(tmp_path: Path) -> None:
    _workspace(tmp_path, _HONORED.replace("  adapter: postgres\n", "  adapter: postgres\n  role: sink\n"))

    result = CliRunner().invoke(cli, ["validate", str(tmp_path)])

    assert result.exit_code != 0
    assert "role" in result.output


@pytest.mark.parametrize("prop", ["role", "config", "fields", "topic", "source", "projection", "mode"])
def test_every_property_the_samples_used_is_rejected(tmp_path: Path, prop: str) -> None:
    """Each of these appeared in this repository's own sample bindings and was
    silently discarded; the conversion removed them."""
    _workspace(tmp_path, _HONORED.replace("  adapter: postgres\n", f"  adapter: postgres\n  {prop}: sink\n"))

    assert _errors(tmp_path)
