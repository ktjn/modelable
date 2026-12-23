from pathlib import Path
from shutil import copyfile

import pytest
from click.testing import CliRunner

from modelable.cli import cli
from modelable.operations.compilation import CompilationRequest, CompilationService
from modelable.registry.sources import LocalSourceAdapter

FIXTURE = Path(__file__).parent / "fixtures" / "customer.mdl"


def test_core_analysis_does_not_contact_network(tmp_path: Path, monkeypatch) -> None:
    """The ordinary compiler/analysis commands use local source only."""

    def forbidden_network_call(*_args, **_kwargs):
        raise AssertionError("ordinary compiler analysis contacted the network")

    monkeypatch.setattr("urllib.request.urlopen", forbidden_network_call)
    runner = CliRunner()
    source = FIXTURE.resolve()

    checks = [
        ["validate", str(source)],
        ["compile", str(source), "--target", "json-schema", "--out", str(tmp_path / "artifacts")],
        ["diff", "customer.Customer@1", "customer.Customer@2", "--path", str(source)],
        [
            "impact",
            "--from",
            "customer.Customer@1",
            "--to",
            "customer.Customer@2",
            "--path",
            str(source),
        ],
        ["lineage", "customer.Customer@2", "--path", str(source)],
    ]

    for arguments in checks:
        result = runner.invoke(cli, arguments)
        assert result.exit_code == 0, f"{arguments}: {result.output}"


def test_core_analysis_does_not_invoke_source_adapter_or_network(tmp_path: Path, monkeypatch) -> None:
    """Ordinary analysis and compilation use only the checked-out workspace."""

    def forbidden_operation(*_args, **_kwargs):
        raise AssertionError("ordinary compiler analysis invoked an external operation")

    monkeypatch.setattr("urllib.request.urlopen", forbidden_operation)
    monkeypatch.setattr(LocalSourceAdapter, "load", forbidden_operation)
    source = tmp_path / "customer.mdl"
    copyfile(FIXTURE, source)
    stages = tmp_path / "stages"
    stages.mkdir()

    result = CompilationService(temp_root=stages).execute_direct(
        CompilationRequest(
            source=source,
            target="json-schema",
            out_dir=tmp_path / "out",
            registry_path=str(tmp_path / ".modelable" / "registry.db"),
        )
    )

    assert result.written_paths


def test_identity_link_append_and_resolve_round_trip(tmp_path: Path) -> None:
    """Record an explicit 2.x -> 3.0 identity link and resolve a reference through it offline (C11, D5)."""
    from modelable.registry.identity_links import IdentityLink, append_identity_link, load_identity_links

    links_path = tmp_path / "identity-links.json"
    link = IdentityLink(
        from_identity="customer.Customer@1",
        to_identity="customer.CustomerAccount@1",
        revision="abc123",
        evidence="manifest.json",
    )

    append_identity_link(links_path, link)

    assert load_identity_links(links_path) == [link]


def test_identity_link_repeated_append_is_a_no_op(tmp_path: Path) -> None:
    from modelable.registry.identity_links import IdentityLink, append_identity_link, load_identity_links

    links_path = tmp_path / "identity-links.json"
    link = IdentityLink("customer.Customer@1", "customer.CustomerAccount@1", "abc123", "manifest.json")

    append_identity_link(links_path, link)
    append_identity_link(links_path, link)

    assert load_identity_links(links_path) == [link]


def test_identity_link_diverging_repeat_is_rejected(tmp_path: Path) -> None:
    """Migrating the same declaration twice with a different record never silently rewrites history."""
    from modelable.registry.identity_links import IdentityLink, IdentityLinkError, append_identity_link

    links_path = tmp_path / "identity-links.json"
    append_identity_link(links_path, IdentityLink("customer.Customer@1", "customer.CustomerAccount@1", "abc123", "m"))

    with pytest.raises(IdentityLinkError):
        append_identity_link(links_path, IdentityLink("customer.Customer@1", "customer.Other@1", "abc123", "m"))


def test_resolve_migrated_declaration_offline_through_identity_link() -> None:
    """Resolve an old (2.x) identity through an explicit link to the migrated declaration, offline."""
    from modelable.parser.parse import parse_text_to_ir
    from modelable.registry.identity_links import IdentityLink
    from modelable.registry.resolver import resolve_declaration_with_migration_links

    mdl = parse_text_to_ir("""
    domain customer {
      owner: "test-team"
      entity CustomerAccount @ 1 (additive) {
        @key id: uuid
      }
    }
    """)
    links = [IdentityLink("customer.Customer@1", "customer.CustomerAccount@1", "abc123", "manifest.json")]

    resolved = resolve_declaration_with_migration_links(mdl, links, "customer.Customer", 1)

    assert resolved.identity == "customer.CustomerAccount@1"


def test_resolve_declaration_with_migration_links_rejects_unlinked_unknown_reference() -> None:
    """An unknown reference with no matching link fails without substituting any declaration."""
    from modelable.parser.parse import parse_text_to_ir
    from modelable.registry.resolver import resolve_declaration_with_migration_links

    mdl = parse_text_to_ir("""
    domain customer {
      owner: "test-team"
      entity CustomerAccount @ 1 (additive) {
        @key id: uuid
      }
    }
    """)

    with pytest.raises(LookupError):
        resolve_declaration_with_migration_links(mdl, [], "customer.Ghost", 1)


def test_resolve_declaration_with_migration_links_still_resolves_unmigrated_references_directly() -> None:
    """A reference that was never migrated resolves exactly as resolve_declaration would, unaffected by links."""
    from modelable.parser.parse import parse_text_to_ir
    from modelable.registry.identity_links import IdentityLink
    from modelable.registry.resolver import resolve_declaration_with_migration_links

    mdl = parse_text_to_ir("""
    domain customer {
      owner: "test-team"
      entity Customer @ 1 (additive) {
        @key id: uuid
      }
    }
    """)
    unrelated_links = [IdentityLink("billing.Invoice@1", "billing.InvoiceRecord@1", "abc123", "manifest.json")]

    resolved = resolve_declaration_with_migration_links(mdl, unrelated_links, "customer.Customer", 1)

    assert resolved.identity == "customer.Customer@1"


def test_resolve_declaration_with_version_pinned_rejects_a_mismatched_hash() -> None:
    """A hash-pinned reference whose content_hash no longer matches is rejected, offline (C11, D5)."""
    from modelable.parser.ir import VersionPinned
    from modelable.parser.parse import parse_text_to_ir
    from modelable.registry.resolver import resolve_declaration

    mdl = parse_text_to_ir("""
    domain customer {
      owner: "test-team"
      entity Customer @ 1 (additive) {
        @key id: uuid
      }
    }
    """)

    with pytest.raises(LookupError):
        resolve_declaration(mdl, "customer.Customer", VersionPinned(version=1, content_hash="0" * 64))
