"""Modelable 3.0 rejects the retired 2.x forms whose replacement exists (M07).

The parser still accepts every retired form -- `refactor/`'s converters read it
through the raw parse tree, so legacy intake is confined to migration rather
than removed from the grammar. Rejection happens in validation, with guidance
naming the replacement and the command that performs the conversion.

Only the forms with a complete 3.0 destination are rejected here. `reserved
protobuf {}` and the `json` value-type spelling still warn, each because its
own conversion is incomplete; `test_still_warns_*` pins that distinction so
neither half drifts silently.
"""

from pathlib import Path

import pytest
from click.testing import CliRunner

from modelable.cli import cli
from modelable.compiler.workspace import load_workspace

_HEADER = """domain orders {
  owner: "orders-team"

  entity Order @ 1 (additive) {
    @key
    orderId: uuid
    amount: int
  }
"""


def _workspace(root: Path, body: str) -> Path:
    (root / "orders.mdl").write_text(_HEADER + body + "}\n", encoding="utf-8")
    return root


def _errors(root: Path) -> list[str]:
    return [d.message for d in load_workspace(root).errors if d.severity == "error"]


def _warnings(root: Path) -> list[str]:
    return [d.message for d in load_workspace(root).warnings]


def test_a_domain_generate_block_is_rejected_with_guidance(tmp_path: Path) -> None:
    _workspace(tmp_path, '\n  generate {\n    jsonschema -> "./generated/schema/"\n  }\n')

    messages = _errors(tmp_path)

    assert any("generate {}" in message for message in messages)
    assert any("[generate]" in message and "modelable migrate" in message for message in messages)


def test_a_rejected_form_reports_its_own_location(tmp_path: Path) -> None:
    _workspace(tmp_path, '\n  generate {\n    jsonschema -> "./generated/schema/"\n  }\n')

    rejected = [d for d in load_workspace(tmp_path).errors if d.severity == "error" and "generate {}" in d.message]

    assert len(rejected) == 1
    assert rejected[0].line == 10
    assert rejected[0].column == 3
    assert rejected[0].end_line == 12
    assert rejected[0].path.endswith("orders.mdl")


def test_a_workspace_level_generate_block_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "orders.mdl").write_text(_HEADER + "}\n", encoding="utf-8")
    (tmp_path / "workspace.mdl").write_text(
        'workspace {\n  name: "orders"\n\n  generate {\n    typescript -> "./types/"\n  }\n}\n',
        encoding="utf-8",
    )

    assert any("generate {}" in message for message in _errors(tmp_path))


def test_a_custom_annotation_is_rejected_with_guidance(tmp_path: Path) -> None:
    (tmp_path / "orders.mdl").write_text(
        'domain orders {\n  owner: "orders-team"\n\n  entity Order @ 1 (additive) {\n    @key\n'
        '    orderId: uuid\n    @custom("retention", "seven-years")\n    amount: int\n  }\n}\n',
        encoding="utf-8",
    )

    messages = _errors(tmp_path)

    assert any("@custom" in message for message in messages)
    assert any("modelable.facets/v1" in message for message in messages)


def test_a_converted_workspace_is_accepted(tmp_path: Path) -> None:
    (tmp_path / "orders.mdl").write_text(_HEADER + "}\n", encoding="utf-8")
    (tmp_path / "modelable.toml").write_text(
        '[generate]\ntargets = ["json-schema"]\n\n[generate.out]\njson-schema = "./generated/schema/"\n',
        encoding="utf-8",
    )

    assert _errors(tmp_path) == []


def test_validate_fails_on_a_retired_form(tmp_path: Path) -> None:
    _workspace(tmp_path, '\n  generate {\n    jsonschema -> "./generated/schema/"\n  }\n')

    result = CliRunner().invoke(cli, ["validate", str(tmp_path)])

    assert result.exit_code != 0
    assert "generate" in result.output


def test_an_inline_wire_hint_is_rejected_with_guidance(tmp_path: Path) -> None:
    """Every scope and target a `@wire` annotation can name now has a mapping
    destination (C17-C20, C27) and an automated conversion (M02a-M02d), and
    every consumer of a resolved representation honours it (C21-C26), so the
    annotation is rejected rather than warned about."""
    (tmp_path / "orders.mdl").write_text(
        'domain orders {\n  owner: "orders-team"\n\n  entity Order @ 1 (additive) {\n    @key\n'
        '    orderId: uuid\n    @wire(clickhouse: "uuid")\n    amount: int\n  }\n}\n',
        encoding="utf-8",
    )

    messages = _errors(tmp_path)

    assert any("@wire" in message for message in messages)
    assert any("mapping" in message and "modelable migrate" in message for message in messages)
    assert not any("@wire" in message for message in _warnings(tmp_path))


@pytest.mark.parametrize(
    "declaration",
    [
        '@wire(rust.type: "jiff::Timestamp")\n  semantic When: timestamp',
        '@wire(json: "number")\n  semantic Big: int',
    ],
    ids=["rust-type", "json-number"],
)
def test_an_inline_wire_hint_on_a_semantic_declaration_is_rejected(tmp_path: Path, declaration: str) -> None:
    """The fourth scope, and the one that gated this retirement: its destination
    is C27's declaration-scope `type`/`using`, its conversion M02d's."""
    (tmp_path / "orders.mdl").write_text(
        f'domain orders {{\n  owner: "orders-team"\n\n  {declaration}\n\n'
        "  entity Order @ 1 (additive) {\n    @key\n    orderId: uuid\n  }\n}\n",
        encoding="utf-8",
    )

    messages = _errors(tmp_path)

    assert any("@wire" in message and "mapping" in message for message in messages)


def test_a_converted_semantic_declaration_is_accepted(tmp_path: Path) -> None:
    (tmp_path / "orders.mdl").write_text(
        'domain orders {\n  owner: "orders-team"\n\n  semantic When: timestamp\n\n'
        "  entity Order @ 1 (additive) {\n    @key\n    orderId: uuid\n    at: When\n  }\n\n"
        '  mapping WhenJson for When @ 0 {\n    rust {\n      type "jiff::Timestamp"\n    }\n  }\n}\n',
        encoding="utf-8",
    )

    assert _errors(tmp_path) == []


def test_still_warns_for_protobuf_reservations(tmp_path: Path) -> None:
    """`reserved protobuf {}` keeps warning: M04 recorded that transferring
    inline reservations into the lock file is blocked by a schema mismatch
    (unpaired name-only/number-only evidence versus paired tuples)."""
    (tmp_path / "orders.mdl").write_text(
        'domain orders {\n  owner: "orders-team"\n\n  entity Order @ 1 (additive) {\n'
        '    reserved protobuf {\n      numbers: [7]\n      names: ["legacy"]\n    }\n'
        "    @key\n    orderId: uuid\n  }\n}\n",
        encoding="utf-8",
    )

    assert _errors(tmp_path) == []
    assert any("reserved protobuf" in message for message in _warnings(tmp_path))


def test_the_json_value_type_is_rejected_with_guidance(tmp_path: Path) -> None:
    """M02g gave the respelling a converter, so the spelling joins the rejected
    set: the message names `document` and the command that writes it."""
    (tmp_path / "orders.mdl").write_text(
        'domain orders {\n  owner: "orders-team"\n\n  entity Order @ 1 (additive) {\n    @key\n'
        "    orderId: uuid\n    payload: json\n  }\n}\n",
        encoding="utf-8",
    )

    messages = _errors(tmp_path)

    assert any("document" in message for message in messages)
    assert any("modelable migrate" in message for message in messages)
    assert not any("document" in message for message in _warnings(tmp_path))


def test_a_respelled_workspace_is_accepted(tmp_path: Path) -> None:
    (tmp_path / "orders.mdl").write_text(
        'domain orders {\n  owner: "orders-team"\n\n  entity Order @ 1 (additive) {\n    @key\n'
        "    orderId: uuid\n    payload: document\n  }\n}\n",
        encoding="utf-8",
    )

    assert _errors(tmp_path) == []
