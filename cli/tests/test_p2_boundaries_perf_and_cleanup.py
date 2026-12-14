from __future__ import annotations

import importlib.util
import time
from pathlib import Path

from click.testing import CliRunner

from modelable.browser.api import BrowserCompiler
from modelable.browser.dto import BrowserSource
from modelable.cli import cli
from modelable.compiler.workspace import Workspace, WorkspaceDocumentSource, load_workspace_from_sources
from modelable.emitters.base import EmittedArtifact
from modelable.emitters.targets import CODEGEN_TARGETS
from modelable.language.workspace import LanguageDocument, LanguageWorkspace
from modelable.parser.ir import ParseError
from modelable.parser.parse import _parser, parse_text_to_ir


def test_cross_domain_boundary_enforces_projection_contracts() -> None:
    bad_source = """
domain catalog {
  owner: "catalog-team"
  entity Product @ 1 (additive) {
    @key productId: uuid
    sku: string
  }
}
domain orders {
  owner: "orders-team"
  entity OrderLine @ 1 (additive) {
    @key lineId: uuid
    product: ref<catalog.Product @ 1>
  }
}
"""
    bad_ws = load_workspace_from_sources([WorkspaceDocumentSource(path=None, uri="file:///bad.mdl", text=bad_source)])
    assert any("projection" in d.message.lower() or "cross-domain" in d.message.lower() for d in bad_ws.errors)

    good_source = """
domain catalog {
  owner: "catalog-team"
  entity Product @ 1 (additive) {
    @key productId: uuid
    sku: string
  }
  projection ProductContract @ 1 from catalog.Product @ 1 as p {
    productId <- p.productId
    sku <- p.sku
  }
}
domain orders {
  owner: "orders-team"
  entity LineItem @ 1 (additive) {
    @key itemId: uuid
  }
  entity OrderLine @ 1 (additive) {
    @key lineId: uuid
    item: ref<orders.LineItem @ 1>
    product: ref<catalog.ProductContract @ 1>
  }
}
"""
    good_ws = load_workspace_from_sources(
        [WorkspaceDocumentSource(path=None, uri="file:///good.mdl", text=good_source)]
    )
    assert not good_ws.errors, good_ws.errors


def test_llm_rag_fhir_and_ai_block_removed() -> None:
    assert importlib.util.find_spec("modelable.llm") is None
    assert importlib.util.find_spec("modelable.rag") is None
    assert importlib.util.find_spec("modelable.emitters.fhir") is None

    target_names = {t.name for t in CODEGEN_TARGETS}
    assert "fhir-profile" not in target_names

    result = CliRunner().invoke(cli, ["--help"])
    assert result.exit_code == 0
    for removed_cmd in ("chat", "ask", "docs-ask", "docs-eval", "docs-index"):
        assert f"\n  {removed_cmd} " not in result.output

    try:
        parse_text_to_ir('workspace { ai { provider: "ollama" } }')
        raise AssertionError("expected ParseError for removed ai {} block")
    except ParseError:
        pass


def test_unified_target_registry_and_browser_parity(tmp_path: Path) -> None:
    from modelable.emitters.targets import (
        CodegenTarget as TargetSpec,
    )
    from modelable.emitters.targets import (
        register_codegen_target,
        unregister_codegen_target,
    )

    register = register_codegen_target
    unregister = unregister_codegen_target

    compiler = BrowserCompiler()
    src = BrowserSource(
        uri="file:///inv.mdl",
        text="""
domain inventory {
  owner: "inv-team"
  entity Item @ 1 (additive) {
    @key itemId: uuid
    sku: string
  }
  projection ItemView @ 1 from inventory.Item @ 1 as i {
    itemId <- i.itemId
    sku <- i.sku
  }
}
""",
        version=1,
    )

    for target in ("openapi", "avro", "grpc", "odcs", "registry", "event-sink"):
        compiled = compiler.compile((src,), target)
        assert not compiled.diagnostics, f"{target}: {compiled.diagnostics}"
        assert compiled.artifacts, f"no artifacts emitted for {target}"

    def custom_emit(workspace: Workspace, out_dir: Path, **_kwargs: object) -> list[EmittedArtifact]:
        return [
            EmittedArtifact(
                target="custom-echo",
                ref="custom.echo",
                artifact_id="custom.echo",
                path=out_dir / "echo.txt",
                content=f"domains={len(workspace.mdl.domains)}",
                content_hash="custom",
            )
        ]

    custom_target = TargetSpec(
        name="custom-echo",
        description="Custom test plugin target",
        status="implemented",
        kind="artifact",
        default_out_dir=tmp_path / "custom",
    )
    register(custom_target, custom_emit, media_type="text/plain")
    try:
        compiled_custom = compiler.compile((src,), "custom-echo")
        assert len(compiled_custom.artifacts) == 1
        assert compiled_custom.artifacts[0].content == "domains=1"
    finally:
        unregister("custom-echo")


def test_lalr_parser_and_incremental_language_sync() -> None:
    import modelable.parser.parse as parse_mod

    assert _parser().options.parser == "lalr"

    docs = []
    for i in range(50):
        models = "\n".join(f"  entity M{i}_{j} @ 1 (additive) {{ @key id: uuid val: string }}" for j in range(10))
        docs.append(
            LanguageDocument.from_text(
                f"file:///d{i}.mdl",
                f'domain d{i} {{\n  owner: "team"\n{models}\n}}',
                1,
            )
        )

    lw = LanguageWorkspace()
    sync1 = lw.synchronize(1, tuple(docs))
    assert not sync1.diagnostics

    parse_calls = 0
    orig_parse_text = parse_mod.parse_text

    def counted_parse(text: str):
        nonlocal parse_calls
        parse_calls += 1
        return orig_parse_text(text)

    # Clear cache or edit 1 document to ensure only the edited file is parsed on incremental sync.
    parse_calls = 0
    edited_docs = list(docs)
    edited_docs[0] = LanguageDocument.from_text(
        "file:///d0.mdl",
        edited_docs[0].text + "\n  // edited",
        2,
    )
    t0 = time.perf_counter()
    orig_attr = parse_mod.parse_text
    parse_mod.parse_text = counted_parse
    try:
        sync2 = lw.synchronize(2, tuple(edited_docs))
    finally:
        parse_mod.parse_text = orig_attr
    elapsed = time.perf_counter() - t0
    assert not sync2.diagnostics
    assert parse_calls == 1
    assert elapsed < 0.5
