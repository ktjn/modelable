"""Every complete `mdl` example in the language reference's mapping section loads.

The reference is the language's authority document, so an example that does not
parse is worse than no example. The mapping section (§4) was written against the
implementation and verified this way, and this keeps it that way.

Scoped to §4 deliberately. Running the same collector over the whole document
reports six older examples that read as complete workspaces but are teaching
fragments: four in §3 (projections referencing models declared in neighbouring
examples), one in §5 (a binding whose model lives elsewhere) and one in §11 (a
domain with no `owner`). Those are pre-existing and worth fixing, but fixing
them is its own change -- widen `_SECTIONS` once they load.

A syntax template with `[...]` placeholders is skipped by construction rather
than by a list, so adding one needs no change here.
"""

import re
from pathlib import Path

import pytest

from modelable.compiler.workspace import load_workspace

_REFERENCE = Path(__file__).resolve().parents[2] / "docs" / "language-reference.md"
_SECTION = re.compile(r"^## (\d+)\. (.+)$", re.MULTILINE)
_SECTIONS = frozenset({"4"})
"""Section numbers whose complete examples must load; see the module docstring."""
_EXAMPLE = re.compile(r"```mdl\n(.*?)```", re.DOTALL)


def _complete_examples() -> list[tuple[str, str]]:
    """Each `mdl` example that is a whole workspace, labelled by its section."""
    text = _REFERENCE.read_text(encoding="utf-8")
    headings = [(match.start(), match.group(1), match.group(2)) for match in _SECTION.finditer(text)]
    found: list[tuple[str, str]] = []
    for index, (start, number, title) in enumerate(headings):
        if number not in _SECTIONS:
            continue
        end = headings[index + 1][0] if index + 1 < len(headings) else len(text)
        for position, example in enumerate(_EXAMPLE.findall(text[start:end]), start=1):
            if not example.lstrip().startswith(("domain ", "workspace ", "binding ")):
                continue
            if "[" in example.split("\n", 1)[0]:
                continue
            found.append((f"§{number} {title} example {position}", example))
    return found


_EXAMPLES = _complete_examples()


def test_the_reference_carries_complete_examples() -> None:
    """A guard on the collector itself: a refactor that stops finding examples
    would otherwise make every assertion below vacuous."""
    assert len(_EXAMPLES) >= 2
    assert all(label.startswith("§4 Mappings") for label, _ in _EXAMPLES)


@pytest.mark.parametrize(("label", "source"), _EXAMPLES, ids=[label for label, _ in _EXAMPLES])
def test_a_documented_example_loads(tmp_path: Path, label: str, source: str) -> None:
    root = tmp_path / re.sub(r"[^a-z0-9]+", "-", label.lower())
    root.mkdir(parents=True, exist_ok=True)
    (root / "example.mdl").write_text(source, encoding="utf-8")

    workspace = load_workspace(root)

    assert [f"{d.code}: {d.message}" for d in workspace.errors] == []


def test_the_mapping_section_documents_the_real_selection_mechanism() -> None:
    """The section once documented a `--mapping` CLI flag that does not exist;
    the selection is a `[mappings]` table in `modelable.toml`, read by
    `ModelableConfig.mapping_selection_for`."""
    import inspect

    from modelable.config import ModelableConfig

    text = _REFERENCE.read_text(encoding="utf-8")
    section = text[text.index("## 4. Mappings") : text.index("## 5. Output Targets")]
    source = inspect.getsource(ModelableConfig.mapping_selection_for)

    assert "[mappings]" in section
    assert "--mapping " not in section
    assert "mappings." in source
