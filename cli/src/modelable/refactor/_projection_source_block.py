"""Locate a projection's legacy `{ from ... }` source-block span (Modelable
3.0 migration plan M01) for surgical, brace-only text replacement.

Unlike `_model_block.py`'s line-oriented regex scan, this walks the raw
parse tree (`parser.parse.parse_text`) and uses each node's `meta` span
directly -- the grammar already gives exact line/column bounds for
`projection_source_block` and its inner `source_clause`, so there is no
need to re-derive them from text patterns.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lark import Token, Tree

from modelable.parser.parse import parse_text


class ProjectionSourceBlockNotFoundError(ValueError):
    pass


class DuplicateProjectionSourceError(ValueError):
    pass


@dataclass(frozen=True)
class ProjectionSourceBlockSpan:
    path: Path
    block_start: int
    block_end: int
    inner_text: str


def _offset(lines: list[str], line: int, column: int) -> int:
    return sum(len(text_line) for text_line in lines[: line - 1]) + (column - 1)


def _domain_name(node: Tree[Any]) -> str | None:
    name_node = next((c for c in node.children if isinstance(c, Tree) and c.data == "domain_name"), None)
    if name_node is None:
        return None
    token = next((c for c in name_node.children if isinstance(c, Token)), None)
    if token is None:
        return None
    return str(token).strip('"')


def discover_projection_source_blocks(sources_by_path: dict[Path, str]) -> list[tuple[str, str, int]]:
    """List every `(domain, projection, version)` with a legacy block source
    form, across every source file -- the discovery step migration tooling
    (M06) needs before converting each one individually."""
    found: list[tuple[str, str, int]] = []
    for text in sources_by_path.values():
        tree = parse_text(text)
        for domain_node in tree.find_data("domain_decl"):
            domain_name = _domain_name(domain_node)
            if domain_name is None:
                continue
            for proj_node in domain_node.find_data("projection_decl"):
                tokens = [c for c in proj_node.children if isinstance(c, Token)]
                if len(tokens) < 2:
                    continue
                has_block = any(isinstance(c, Tree) and c.data == "projection_source_block" for c in proj_node.children)
                if has_block:
                    found.append((domain_name, str(tokens[0]), int(tokens[1])))
    return found


def find_projection_source_block(
    sources_by_path: dict[Path, str],
    domain_name: str,
    projection_name: str,
    version: int,
) -> ProjectionSourceBlockSpan:
    for path, text in sources_by_path.items():
        tree = parse_text(text)
        for domain_node in tree.find_data("domain_decl"):
            if _domain_name(domain_node) != domain_name:
                continue
            for proj_node in domain_node.find_data("projection_decl"):
                tokens = [c for c in proj_node.children if isinstance(c, Token)]
                if len(tokens) < 2 or str(tokens[0]) != projection_name or int(tokens[1]) != version:
                    continue
                block_node = next(
                    (c for c in proj_node.children if isinstance(c, Tree) and c.data == "projection_source_block"),
                    None,
                )
                has_inline = any(isinstance(c, Tree) and c.data == "source_clause" for c in proj_node.children)
                if block_node is not None and has_inline:
                    raise DuplicateProjectionSourceError(
                        f"{domain_name}.{projection_name}@{version}: combines the block source form "
                        "(`{ from ... }`) with an inline `from ...`; use exactly one source form "
                        "before converting"
                    )
                if block_node is None:
                    raise ProjectionSourceBlockNotFoundError(
                        f"{domain_name}.{projection_name}@{version}: no legacy block source form found, "
                        "nothing to convert"
                    )
                source_clause = next(
                    c for c in block_node.children if isinstance(c, Tree) and c.data == "source_clause"
                )
                lines = text.splitlines(keepends=True)
                block_meta = block_node.meta
                clause_meta = source_clause.meta
                block_start = _offset(lines, block_meta.line, block_meta.column)
                block_end = _offset(lines, block_meta.end_line, block_meta.end_column)
                clause_start = _offset(lines, clause_meta.line, clause_meta.column)
                clause_end = _offset(lines, clause_meta.end_line, clause_meta.end_column)
                return ProjectionSourceBlockSpan(
                    path=path,
                    block_start=block_start,
                    block_end=block_end,
                    inner_text=text[clause_start:clause_end],
                )
    raise ProjectionSourceBlockNotFoundError(f"{domain_name}.{projection_name}@{version}: projection not found")
