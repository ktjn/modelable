from functools import cache, lru_cache
from importlib.resources import files
from pathlib import Path
from typing import Any

from lark import Lark, Tree, UnexpectedInput
from lark.exceptions import VisitError

from modelable.parser.ir import MdlFile, ParseError
from modelable.parser.transformer import MdlTransformer


@cache
def _parser() -> Lark:
    grammar_path = files("modelable.grammar").joinpath("modelable.lark")
    return Lark(
        grammar_path.read_text(encoding="utf-8"),
        parser="lalr",
        propagate_positions=True,
    )


@lru_cache(maxsize=2048)
def _cached_parse_text(text: str) -> Tree[Any]:
    return _parser().parse(text)


def _sort_expected_tokens(text: str) -> str:
    marker = "Expected one of:"
    if marker not in text:
        return text
    lines = text.splitlines()
    out: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        out.append(line)
        if line.strip() == marker:
            index += 1
            expected: list[str] = []
            while index < len(lines) and lines[index].startswith("\t* "):
                expected.append(lines[index])
                index += 1
            out.extend(sorted(expected))
            continue
        index += 1
    return "\n".join(out)


def parse_text(text: str) -> Tree[Any]:
    try:
        return _cached_parse_text(text)
    except UnexpectedInput as exc:
        context = exc.get_context(text).strip() if hasattr(exc, "get_context") else ""
        raw = _sort_expected_tokens(str(exc))
        message = f"{raw}\n{context}" if context else raw
        raise ParseError(
            message,
            line=getattr(exc, "line", None),
            column=getattr(exc, "column", None),
            end_line=getattr(exc, "end_line", None),
            end_column=getattr(exc, "end_column", None),
        ) from exc


def parse_file(path: str | Path) -> Tree[Any]:
    return parse_text(Path(path).read_text(encoding="utf-8"))


def parse_text_to_ir_with_tree(text: str, path: str | Path | None = None) -> tuple[MdlFile, Tree[Any]]:
    """Parse one source document into its per-file IR plus syntax tree.

    Parsing-level API: the returned ``MdlFile`` is an *unresolved, per-source*
    declaration set — cross-file references are not resolved, auto projections
    are not expanded, and config defaults are not applied. It is intended for
    syntax tooling (formatter, deferred-syntax scan). Canonical normalized
    contracts come only from
    :func:`modelable.compiler.workspace.load_workspace_from_sources`.
    """
    from modelable.validation.deferred_syntax import find_duplicate_projection_source_diagnostics

    tree = parse_text(text)
    duplicate_source_diags = find_duplicate_projection_source_diagnostics(tree, path=str(path) if path else "<text>")
    if duplicate_source_diags:
        first = duplicate_source_diags[0]
        raise ParseError(
            first.message,
            line=first.line,
            column=first.column,
            end_line=first.end_line,
            end_column=first.end_column,
        )
    try:
        return MdlTransformer().transform(tree), tree
    except ValueError as exc:
        raise ParseError(str(exc)) from exc
    except VisitError as exc:
        if isinstance(exc.orig_exc, ValueError):
            raise ParseError(str(exc.orig_exc)) from exc.orig_exc
        raise


def parse_text_to_ir(text: str, path: str | Path | None = None) -> MdlFile:
    """Parsing-level API — see :func:`parse_text_to_ir_with_tree`.

    Returns unresolved per-source declarations; do not treat them as canonical
    contracts for signatures, registry state, compatibility, or emission.
    """
    mdl, _tree = parse_text_to_ir_with_tree(text, path=path)
    return mdl


def parse_file_to_ir(path: str | Path) -> MdlFile:
    """Parsing-level API — see :func:`parse_text_to_ir_with_tree`."""
    path = Path(path)
    return parse_text_to_ir(path.read_text(encoding="utf-8"), path=path)
