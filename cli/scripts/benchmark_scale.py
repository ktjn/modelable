#!/usr/bin/env python3
"""Reproducible Small / Medium / Large (10k-declaration) compiler & LSP benchmarks."""

from __future__ import annotations

import json
import sys
import time
from dataclasses import dataclass

from modelable.language.workspace import LanguageDocument, LanguageWorkspace
from modelable.parser.parse import parse_text_to_ir


@dataclass(frozen=True)
class ScaleScenario:
    name: str
    domains: int
    entities_per_domain: int
    versions_per_entity: int

    @property
    def declarations(self) -> int:
        return self.domains * self.entities_per_domain * self.versions_per_entity


SCENARIOS: tuple[ScaleScenario, ...] = (
    ScaleScenario("small", domains=5, entities_per_domain=10, versions_per_entity=2),
    ScaleScenario("medium", domains=20, entities_per_domain=10, versions_per_entity=5),
    ScaleScenario("large", domains=100, entities_per_domain=10, versions_per_entity=10),
)


def _build_documents(scenario: ScaleScenario) -> list[LanguageDocument]:
    docs: list[LanguageDocument] = []
    for d in range(scenario.domains):
        parts = [f'domain d{d} {{\n  owner: "team-{d}"']
        for e in range(scenario.entities_per_domain):
            for v in range(1, scenario.versions_per_entity + 1):
                parts.append(
                    f"  entity E{e} @ {v} (additive) {{\n    @key id: uuid\n    name: string\n    qty: i64\n  }}"
                )
        parts.append("}")
        docs.append(LanguageDocument.from_text(f"file:///d{d}.mdl", "\n".join(parts), 1))
    return docs


def run_benchmark(scenario: ScaleScenario) -> dict[str, object]:
    docs = _build_documents(scenario)
    parse_text_to_ir.cache_clear() if hasattr(parse_text_to_ir, "cache_clear") else None

    t0 = time.perf_counter()
    for doc in docs:
        parse_text_to_ir(doc.text, path=doc.uri)
    parse_seconds = time.perf_counter() - t0

    lw = LanguageWorkspace()
    t1 = time.perf_counter()
    sync1 = lw.synchronize(1, tuple(docs))
    full_sync_seconds = time.perf_counter() - t1

    edited = list(docs)
    edited[0] = LanguageDocument.from_text(docs[0].uri, docs[0].text + "\n// edit", 2)
    t2 = time.perf_counter()
    sync2 = lw.synchronize(2, tuple(edited))
    incremental_sync_ms = (time.perf_counter() - t2) * 1000.0

    return {
        "scenario": scenario.name,
        "domains": scenario.domains,
        "declarations": scenario.declarations,
        "parse_seconds": round(parse_seconds, 4),
        "full_sync_seconds": round(full_sync_seconds, 4),
        "incremental_sync_ms": round(incremental_sync_ms, 2),
        "diagnostics": len(sync1.diagnostics) + len(sync2.diagnostics),
    }


def main(argv: list[str] | None = None) -> int:
    selected = set(argv or [])
    results = [run_benchmark(scenario) for scenario in SCENARIOS if not selected or scenario.name in selected]
    print(json.dumps({"benchmarks": results}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
