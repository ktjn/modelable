import json
from importlib import import_module
from importlib.metadata import version
from pathlib import Path
from unittest.mock import Mock

from click.testing import CliRunner

from modelable.cli import cli
from modelable.compiler.workspace import load_workspace
from modelable.diagnostics.model import render_diagnostic
from modelable.parser.ir import ParseError
from modelable.planner.protocol import PLAN_V1_SCHEMA
from modelable.registry.signature import compute_version_signature


def test_cli_reports_package_version():
    result = CliRunner().invoke(cli, ["--version"])

    assert result.exit_code == 0
    assert result.output.strip() == f"modelable, version {version('modelable')}"


def test_root_bootstrap_script_delegates_to_uv_entrypoint():
    repo_root = Path(__file__).resolve().parents[2]
    script = repo_root / "bin" / "modelable"

    assert script.exists()
    assert script.read_text(encoding="utf-8") == (
        '#!/usr/bin/env bash\nset -euo pipefail\n\ncd "$(dirname "$0")/../cli"\nexec uv run modelable "$@"\n'
    )


def test_compile_renders_parse_failure_as_rich_error_line(tmp_path, monkeypatch):
    mdl = tmp_path / "broken.mdl"
    mdl.write_text("domain broken {", encoding="utf-8")
    try:
        load_workspace(mdl)
    except ParseError as error:
        expected = f"[red]ERROR[/red] {render_diagnostic(error.diagnostic(path=str(mdl)))}"
    else:
        raise AssertionError("expected malformed workspace to fail parsing")
    fake_console = Mock()
    monkeypatch.setattr(import_module("modelable.commands.compile"), "console", fake_console)

    result = CliRunner().invoke(
        cli,
        ["compile", str(mdl), "--target", "rust", "--out", str(tmp_path / "dist")],
    )

    assert result.exit_code == 1
    fake_console.print.assert_called_once_with(expected, emoji=False)


def test_compile_passes_overlay_path_to_compilation_request(tmp_path, monkeypatch):
    mdl = tmp_path / "workspace.mdl"
    mdl.write_text('domain customer { owner: "team" entity Customer @ 1 { @key id: uuid } }', encoding="utf-8")
    overlay = tmp_path / "postgres.toml"
    overlay.write_text('target = "sql-postgres"\nversion = 1\n', encoding="utf-8")
    captured = {}

    class FakeService:
        def execute_direct(self, request):
            captured["request"] = request
            return type("Result", (), {"events": ()})()

    monkeypatch.setattr("modelable.commands.compile.CompilationService", FakeService)

    result = CliRunner().invoke(
        cli,
        ["compile", str(mdl), "--target", "sql-postgres", "--overlay", str(overlay)],
    )

    assert result.exit_code == 0, result.output
    assert captured["request"].overlay_path == overlay


def test_compile_renders_each_semantic_diagnostic_as_unwrapped_rich_error_line():
    mdl = Path(__file__).parent / "fixtures" / "cel_error_cases.mdl"
    workspace = load_workspace(mdl)
    assert len(workspace.errors) > 1
    expected = "".join(f"ERROR {render_diagnostic(diagnostic)}\n" for diagnostic in workspace.errors)

    result = CliRunner().invoke(
        cli,
        ["compile", str(mdl), "--target", "rust", "--out", "dist"],
    )

    assert result.exit_code == 1
    assert result.output == expected


def test_validate_valid_file(tmp_path):
    mdl = tmp_path / "test.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    name: string
  }
}
""",
        encoding="utf-8",
    )

    result = CliRunner().invoke(cli, ["validate", str(mdl)])

    assert result.exit_code == 0
    assert "valid" in result.output.lower()


def test_validate_invalid_file_exits_nonzero(tmp_path):
    mdl = tmp_path / "bad.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    customerId: uuid
  }
}
""",
        encoding="utf-8",
    )

    result = CliRunner().invoke(cli, ["validate", str(mdl)])

    assert result.exit_code != 0
    assert "key" in result.output.lower()


def test_validate_prints_deferred_syntax_warning_without_failing(tmp_path):
    mdl = tmp_path / "orders.mdl"
    mdl.write_text(
        """
domain orders {
  owner: "test-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
  }
  projection OrderView @ 1 from orders.Order @ 1 as o {
    orderId <- o.orderId
    materialisation {
      strategy: incremental
    }
  }
}
""",
        encoding="utf-8",
    )

    result = CliRunner().invoke(cli, ["validate", str(mdl)])

    assert result.exit_code == 0
    assert "DEFERRED" in result.output
    assert "materialisation" in result.output


def test_validate_directory(tmp_path):
    first = tmp_path / "first.mdl"
    second = tmp_path / "nested" / "second.mdl"
    second.parent.mkdir()
    first.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
  }
}
""",
        encoding="utf-8",
    )
    second.write_text(
        """
domain orders {
  owner: "test-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
  }
}
""",
        encoding="utf-8",
    )

    result = CliRunner().invoke(cli, ["validate", str(tmp_path)])

    assert result.exit_code == 0
    assert "2 files valid" in result.output.lower()


def test_validate_strict_mode_exits_on_error(tmp_path):
    mdl = tmp_path / "bad.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    customerId: uuid
  }
}
""",
        encoding="utf-8",
    )

    result = CliRunner().invoke(cli, ["validate", str(mdl), "--strict"])

    assert result.exit_code != 0


def test_validate_directory_reports_duplicate_model_versions(tmp_path):
    first = tmp_path / "customer-a.mdl"
    second = tmp_path / "customer-b.mdl"
    definition = """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
  }
}
"""
    first.write_text(definition, encoding="utf-8")
    second.write_text(definition, encoding="utf-8")

    result = CliRunner().invoke(cli, ["validate", str(tmp_path)])

    assert result.exit_code != 0
    assert "duplicate model version customer.customer@1" in result.output.lower()


def test_compile_writes_registry_db(tmp_path):
    mdl = tmp_path / "customer.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
  }
}
""",
        encoding="utf-8",
    )

    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        result = runner.invoke(
            cli,
            ["compile", str(mdl), "--target", "markdown", "--out", str(tmp_path / "dist")],
        )

        assert result.exit_code == 0
        assert (tmp_path / ".modelable" / "registry.db").exists()
        assert "registry.db" in result.output


def test_docs_admission_uses_the_v1_plan_emitted_by_markdown(tmp_path, monkeypatch):
    mdl = tmp_path / "customer.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
  }
}
""",
        encoding="utf-8",
    )
    compile_module = import_module("modelable.commands.compile")
    observed: list[str] = []

    def observe_admission(_descriptor, _mdl, *, plan_version, **_kwargs):
        observed.append(plan_version)

    monkeypatch.setattr(compile_module, "validate_extension_admission", observe_admission)

    result = CliRunner().invoke(cli, ["docs", str(mdl), "--out", str(tmp_path / "docs")])

    assert result.exit_code == 0, result.output
    assert observed == [PLAN_V1_SCHEMA]


def test_compile_with_oci_registry_fails_loudly(tmp_path):
    mdl = tmp_path / "customer.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
  }
}
""",
        encoding="utf-8",
    )

    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        result = runner.invoke(
            cli,
            [
                "compile",
                str(mdl),
                "--target",
                "markdown",
                "--registry",
                "oci://registry.example/modelable",
                "--out",
                str(tmp_path / "dist"),
            ],
        )

        assert result.exit_code != 0
        assert "OCI registry support is not implemented" in result.output
        assert "OK wrote oci://registry.example/modelable" not in result.output


def test_compile_allocates_and_persists_registry_ids(tmp_path):
    mdl = tmp_path / "platform.mdl"
    mdl.write_text(
        """
domain platform {
  owner: "test-team"
  semantic SchemaId : u32 { registry: true }
}
""",
        encoding="utf-8",
    )

    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path) as fs_root:
        result = runner.invoke(
            cli,
            ["compile", str(mdl), "--target", "rust", "--out", str(tmp_path / "dist")],
        )

        assert result.exit_code == 0
        assert not (tmp_path / "registry-ids.lock").exists()
        lock_path = tmp_path / ".modelable" / "registry-ids.lock"
        assert lock_path.exists()
        assert not (Path(fs_root) / ".modelable" / "registry-ids.lock").exists()
        allocated = json.loads(lock_path.read_text(encoding="utf-8"))
        assert set(allocated) == {"platform.SchemaId"}
        schema_id = allocated["platform.SchemaId"]
        assert schema_id == 69558852
        generated = (tmp_path / "dist" / "platform" / "schema_id.rs").read_text(encoding="utf-8")
        assert f"pub const REGISTRY_ID: u32 = {schema_id};" in generated


def test_compile_is_stable_across_repeated_runs(tmp_path):
    mdl = tmp_path / "platform.mdl"
    mdl.write_text(
        """
domain platform {
  owner: "test-team"
  semantic SchemaId : u32 { registry: true }
}
""",
        encoding="utf-8",
    )

    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        for _ in range(2):
            result = runner.invoke(
                cli,
                ["compile", str(mdl), "--target", "rust", "--out", str(tmp_path / "dist")],
            )
            assert result.exit_code == 0

        assert json.loads((tmp_path / ".modelable" / "registry-ids.lock").read_text(encoding="utf-8")) == {
            "platform.SchemaId": 69558852
        }


def test_compile_rejects_orphaned_registry_id_without_flag(tmp_path):
    mdl = tmp_path / "platform.mdl"
    mdl.write_text(
        """
domain platform {
  owner: "test-team"
  semantic SchemaId : u32 { registry: true }
}
""",
        encoding="utf-8",
    )

    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        (tmp_path / "registry-ids.lock").write_text(
            '{"platform.RemovedId": 1, "platform.SchemaId": 2}\n', encoding="utf-8"
        )
        result = runner.invoke(
            cli,
            ["compile", str(mdl), "--target", "rust", "--out", str(tmp_path / "dist")],
        )
        assert result.exit_code != 0
        assert "platform.RemovedId" in result.output

        result_allowed = runner.invoke(
            cli,
            [
                "compile",
                str(mdl),
                "--target",
                "rust",
                "--out",
                str(tmp_path / "dist"),
                "--allow-orphaned-registry-ids",
            ],
        )
        assert result_allowed.exit_code == 0


def test_graph_export_writes_json_from_workspace(tmp_path):
    mdl = tmp_path / "workspace.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    name: string
  }
}
""",
        encoding="utf-8",
    )

    out = tmp_path / "graph.json"

    result = CliRunner().invoke(cli, ["graph", "export", str(tmp_path), "--out", str(out)])

    assert result.exit_code == 0, result.output
    graph = json.loads(out.read_text(encoding="utf-8"))
    assert graph["kind"] == "workspace_graph"
    assert any(node["kind"] == "model_version" for node in graph["nodes"])


def test_graph_export_focuses_on_projection(tmp_path):
    mdl = tmp_path / "workspace.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    name: string
  }

  projection CustomerView @ 1
    from customer.Customer @ 1 as c
  {
    customerId <- c.customerId
    displayName = c.name
  }
}
""",
        encoding="utf-8",
    )

    out = tmp_path / "graph.json"

    result = CliRunner().invoke(
        cli,
        [
            "graph",
            "export",
            str(tmp_path),
            "--focus",
            "customer.CustomerView@1",
            "--out",
            str(out),
        ],
    )

    assert result.exit_code == 0, result.output
    graph = json.loads(out.read_text(encoding="utf-8"))
    assert any(node["kind"] == "projection_version" for node in graph["nodes"])
    assert any(edge["kind"] == "maps_to" for edge in graph["edges"])


def test_graph_export_rejects_unknown_focus_ref(tmp_path):
    mdl = tmp_path / "workspace.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
  }
}
""",
        encoding="utf-8",
    )

    out = tmp_path / "graph.json"

    result = CliRunner().invoke(
        cli,
        [
            "graph",
            "export",
            str(tmp_path),
            "--focus",
            "customer.Missing@1",
            "--out",
            str(out),
        ],
    )

    assert result.exit_code == 1
    assert "unknown model or projection" in result.output


def test_diff_reports_breaking_changes(tmp_path):
    mdl = tmp_path / "customer.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    name: string
  }

  entity Customer @ 2 (additive) {
    @key customerId: uuid
  }
}
""",
        encoding="utf-8",
    )

    result = CliRunner().invoke(
        cli,
        ["diff", "customer.Customer@1", "customer.Customer@2", "--path", str(tmp_path)],
    )

    assert result.exit_code == 1, result.output
    assert "breaking" in result.output.lower()
    assert "removed_field name" in result.output.lower()


def test_diff_supports_pinned_version_specs(tmp_path):
    mdl = tmp_path / "customer.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    name: string
  }

  entity Customer @ 2 (additive) {
    @key customerId: uuid
    name: string
    email: string
  }
}
""",
        encoding="utf-8",
    )

    workspace = load_workspace(tmp_path)
    domain = workspace.mdl.domains[0]
    v1 = domain.models["Customer"][0]
    v2 = domain.models["Customer"][1]
    sig1 = compute_version_signature("customer", "Customer", v1)
    sig2 = compute_version_signature("customer", "Customer", v2)

    result = CliRunner().invoke(
        cli,
        [
            "diff",
            f"customer.Customer@1#{sig1}",
            f"customer.Customer@2#{sig2}",
            "--path",
            str(tmp_path),
        ],
    )

    assert result.exit_code == 1, result.output
    compact_output = "".join(result.output.split())
    assert f"customer.Customer@1#{sig1}->customer.Customer@2#{sig2}" in compact_output
    assert "breaking" in result.output.lower()


def test_diff_reports_required_field_addition_as_breaking(tmp_path):
    mdl = tmp_path / "customer.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
  }

  entity Customer @ 2 (additive) {
    @key customerId: uuid
    email: string
  }
}
""",
        encoding="utf-8",
    )

    result = CliRunner().invoke(
        cli,
        ["diff", "customer.Customer@1", "customer.Customer@2", "--path", str(tmp_path)],
    )

    assert result.exit_code == 1, result.output
    assert "breaking" in result.output.lower()
    assert "added_field email" in result.output.lower()


def test_diff_reports_enum_and_identity_changes(tmp_path):
    mdl = tmp_path / "customer.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    status: enum(active, blocked)
  }

  entity Customer @ 2 (additive) {
    customerId: uuid
    status: enum(active, blocked, archived)
  }
}
""",
        encoding="utf-8",
    )

    result = CliRunner().invoke(
        cli,
        ["diff", "customer.Customer@1", "customer.Customer@2", "--path", str(tmp_path)],
    )

    assert result.exit_code == 1, result.output
    assert "breaking" in result.output.lower()
    assert "identity_changed customerid" in result.output.lower()
    assert "enum_changed status" in result.output.lower()


def test_diff_supports_version_ranges(tmp_path):
    mdl = tmp_path / "customer.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    name: string
  }

  entity Customer @ 2 (additive) {
    @key customerId: uuid
    name: string
    email?: string
  }

  entity Customer @ 3 (additive) {
    @key customerId: uuid
    name: string
    email?: string
    status?: string
  }
}
""",
        encoding="utf-8",
    )

    result = CliRunner().invoke(
        cli,
        ["diff", "customer.Customer@>=1<3", "customer.Customer@>=2<4", "--path", str(tmp_path)],
    )

    assert result.exit_code == 0, result.output
    assert "customer.Customer@>=1<3 -> customer.Customer@>=2<4" in result.output
    assert "added_field status" in result.output.lower()


def test_diff_rejects_cross_model_refs(tmp_path):
    mdl = tmp_path / "workspace.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
  }
}

domain billing {
  owner: "test-team"
  entity Invoice @ 1 (additive) {
    @key invoiceId: uuid
  }
}
""",
        encoding="utf-8",
    )

    result = CliRunner().invoke(
        cli,
        ["diff", "customer.Customer@1", "billing.Invoice@1", "--path", str(tmp_path)],
    )

    assert result.exit_code != 0
    assert "same domain and model" in result.output.lower()


def test_diff_supports_projection_refs(tmp_path):
    mdl = tmp_path / "orders.mdl"
    mdl.write_text(
        """
domain orders {
  owner: "test-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    status: string
  }
  projection OrderView @ 1 from orders.Order @ 1 as o {
    orderId <- o.orderId
    status <- o.status
  }
  projection OrderView @ 2 from orders.Order @ 1 as o {
    orderId <- o.orderId
  }
}
""",
        encoding="utf-8",
    )

    result = CliRunner().invoke(
        cli,
        ["diff", "orders.OrderView@1", "orders.OrderView@2", "--path", str(tmp_path)],
    )

    assert result.exit_code == 1, result.output
    assert "breaking" in result.output.lower()
    assert "field_removed" in result.output.lower()


def test_diff_reports_compatible_projection_change(tmp_path):
    mdl = tmp_path / "orders.mdl"
    mdl.write_text(
        """
domain orders {
  owner: "test-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
    status: string
  }
  projection OrderView @ 1 from orders.Order @ 1 as o {
    orderId <- o.orderId
  }
  projection OrderView @ 2 from orders.Order @ 1 as o {
    orderId <- o.orderId
    status <- o.status
  }
}
""",
        encoding="utf-8",
    )

    result = CliRunner().invoke(
        cli,
        ["diff", "orders.OrderView@1", "orders.OrderView@2", "--path", str(tmp_path)],
    )

    assert result.exit_code == 0, result.output
    assert "status: compatible" in result.output.lower()


def test_resolve_prints_normalized_model_and_projection(tmp_path):
    mdl = tmp_path / "workspace.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "customer-platform"

  entity Customer @ 1 (additive) {
    @key customerId: uuid
    name: string
  }
}

domain billing {
  owner: "billing-platform"

  projection BillingCustomer @ 1
    from customer.Customer @ 1 as c
  {
    billingId <- c.customerId
    displayName = c.name
  }
}
""",
        encoding="utf-8",
    )

    runner = CliRunner()
    model_result = runner.invoke(cli, ["resolve", "customer.Customer@1", "--path", str(tmp_path)])
    projection_result = runner.invoke(
        cli,
        ["resolve", "billing.BillingCustomer@1", "--path", str(tmp_path)],
    )

    assert model_result.exit_code == 0, model_result.output
    assert "entity Customer @ 1 (additive)" in model_result.output
    assert 'owner: "customer-platform"' in model_result.output
    assert "name: string" in model_result.output

    assert projection_result.exit_code == 0, projection_result.output
    assert "projection BillingCustomer @ 1" in projection_result.output
    assert "from customer.Customer @ 1 as c" in projection_result.output
    assert "billingId <- c.customerId" in projection_result.output
    assert "displayName = c.name" in projection_result.output


def test_resolve_supports_version_ranges(tmp_path):
    mdl = tmp_path / "workspace.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    name: string
  }

  entity Customer @ 2 (additive) {
    @key customerId: uuid
    name: string
    email?: string
  }
}
""",
        encoding="utf-8",
    )

    result = CliRunner().invoke(cli, ["resolve", "customer.Customer@>=1<3", "--path", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert "entity Customer @ 2 (additive)" in result.output
    assert "email?: string" in result.output


def test_resolve_supports_minimum_version_specs(tmp_path):
    mdl = tmp_path / "workspace.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    name: string
  }

  entity Customer @ 2 (additive) {
    @key customerId: uuid
    name: string
    email?: string
  }
}
""",
        encoding="utf-8",
    )

    result = CliRunner().invoke(cli, ["resolve", "customer.Customer@>=2", "--path", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert "entity Customer @ 2 (additive)" in result.output
    assert "email?: string" in result.output


def test_lineage_prints_model_and_projection_details(tmp_path):
    mdl = tmp_path / "workspace.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "customer-platform"

  entity Customer @ 1 (additive) {
    @key customerId: uuid
    @pii
    email?: string
  }
}

domain billing {
  owner: "billing-platform"

  projection BillingCustomer @ 1
    from customer.Customer @ 1 as c
  {
    @pii
    email <- c.email
    domainName = "billing"
  }
}
""",
        encoding="utf-8",
    )

    runner = CliRunner()
    model_result = runner.invoke(cli, ["lineage", "customer.Customer@1", "--path", str(tmp_path)])
    projection_result = runner.invoke(
        cli,
        ["lineage", "billing.BillingCustomer@1", "--path", str(tmp_path)],
    )

    assert model_result.exit_code == 0, model_result.output
    assert "customer.Customer@1" in model_result.output
    assert "kind: entity" in model_result.output
    assert "customerId" in model_result.output
    assert "classification" not in model_result.output or "pii" in model_result.output

    assert projection_result.exit_code == 0, projection_result.output
    assert "billing.BillingCustomer@1" in projection_result.output
    assert "source: customer.Customer @ 1 as c" in projection_result.output
    assert "- email: direct" in projection_result.output
    assert "<- customer.Customer@1#email" in projection_result.output
    assert "- domainName: computed" in projection_result.output
    assert 'expr: "billing"' in projection_result.output


def test_lineage_supports_version_ranges(tmp_path):
    mdl = tmp_path / "workspace.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    name: string
  }

  entity Customer @ 2 (additive) {
    @key customerId: uuid
    name: string
    email?: string
  }
}
""",
        encoding="utf-8",
    )

    result = CliRunner().invoke(cli, ["lineage", "customer.Customer@>=1<3", "--path", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert "customer.Customer@2" in result.output
    assert "email" in result.output


def test_lineage_supports_minimum_version_specs(tmp_path):
    mdl = tmp_path / "workspace.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    name: string
  }

  entity Customer @ 2 (additive) {
    @key customerId: uuid
    name: string
    email?: string
  }
}
""",
        encoding="utf-8",
    )

    result = CliRunner().invoke(cli, ["lineage", "customer.Customer@>=2", "--path", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert "customer.Customer@2" in result.output
    assert "email" in result.output


def test_resolve_supports_pinned_version_specs(tmp_path):
    mdl = tmp_path / "workspace.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    name: string
  }
}
""",
        encoding="utf-8",
    )

    workspace = load_workspace(tmp_path)
    version = workspace.mdl.domains[0].models["Customer"][0]
    signature = compute_version_signature("customer", "Customer", version)

    result = CliRunner().invoke(
        cli,
        ["resolve", f"customer.Customer@1#{signature}", "--path", str(tmp_path)],
    )

    assert result.exit_code == 0, result.output
    assert "entity Customer @ 1 (additive)" in result.output
    assert "name: string" in result.output


def test_lineage_supports_pinned_version_specs(tmp_path):
    mdl = tmp_path / "workspace.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    name: string
  }
}
""",
        encoding="utf-8",
    )

    workspace = load_workspace(tmp_path)
    version = workspace.mdl.domains[0].models["Customer"][0]
    signature = compute_version_signature("customer", "Customer", version)

    result = CliRunner().invoke(
        cli,
        ["lineage", f"customer.Customer@1#{signature}", "--path", str(tmp_path)],
    )

    assert result.exit_code == 0, result.output
    assert "customer.Customer@1" in result.output
    assert "name" in result.output


def test_codegen_formats_and_types():
    runner = CliRunner()

    formats_result = runner.invoke(cli, ["codegen", "formats"])
    assert formats_result.exit_code == 0, formats_result.output
    assert "json-schema" in formats_result.output
    assert "markdown" in formats_result.output
    assert "typescript" in formats_result.output

    typescript_result = runner.invoke(cli, ["codegen", "types"])
    assert typescript_result.exit_code == 0, typescript_result.output
    assert "typescript type mappings" in typescript_result.output
    assert "array<T> -> T[]" in typescript_result.output

    json_schema_result = runner.invoke(cli, ["codegen", "types", "--format", "json-schema"])
    assert json_schema_result.exit_code == 0, json_schema_result.output
    assert 'string -> {"type":"string"}' in json_schema_result.output

    markdown_result = runner.invoke(cli, ["codegen", "types", "--format", "markdown"])
    assert markdown_result.exit_code == 0, markdown_result.output
    assert "rendered as canonical .mdl text" in markdown_result.output


def test_docs_rejects_models_requiring_unsupported_target_capabilities(tmp_path):
    source = tmp_path / "workspace.mdl"
    source.write_text(
        """
domain orders {
  owner: "orders-team"
  entity Card @ 1 (additive) { @key id: uuid }
  entity Bank @ 1 (additive) { @key id: uuid }
  entity Order @ 1 (additive) {
    @key id: uuid
    payment: union<kind> { card: ref<Card>, bank: ref<Bank> }
  }
}
""",
        encoding="utf-8",
    )

    result = CliRunner().invoke(cli, ["docs", str(source)])

    assert result.exit_code != 0
    assert "does not support required capability 'unions'" in result.output


def test_scenario_list_show_and_load(tmp_path):
    runner = CliRunner()

    list_result = runner.invoke(cli, ["scenario", "list"])
    assert list_result.exit_code == 0, list_result.output
    assert "01-ecommerce-data-warehouse" in list_result.output
    assert "09-auto-projections" in list_result.output
    assert "Compiler-Generated Projection Contracts" in list_result.output

    show_result = runner.invoke(cli, ["scenario", "show", "09-auto-projections"])
    assert show_result.exit_code == 0, show_result.output
    assert "09-auto-projections" in show_result.output
    assert "workspace.mdl" in show_result.output
    assert "auto projections Category @ 1" in show_result.output

    output_dir = tmp_path / "loaded"
    load_result = runner.invoke(
        cli,
        ["scenario", "load", "09-auto-projections", "--output-dir", str(output_dir)],
    )
    assert load_result.exit_code == 0, load_result.output
    loaded = output_dir / "09-auto-projections"
    assert loaded.exists()
    assert (loaded / "workspace.mdl").exists()
    assert (loaded / "catalog.mdl").exists()
    assert (loaded / "storefront.mdl").exists()
    assert (loaded / "modelable.toml").exists()


def test_resolve_bad_ref_exits_nonzero(tmp_path):
    mdl = tmp_path / "workspace.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
  }
}
""",
        encoding="utf-8",
    )

    result = CliRunner().invoke(cli, ["resolve", "bad@ref", "--path", str(tmp_path)])

    assert result.exit_code == 1
    assert "ERROR" in result.output


def test_lineage_model_field_with_classification_shows_flag(tmp_path):
    mdl = tmp_path / "workspace.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    @classification("confidential") email: string
  }
}
""",
        encoding="utf-8",
    )

    result = CliRunner().invoke(cli, ["lineage", "customer.Customer@1", "--path", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert "classification=confidential" in result.output
    assert "key" in result.output


def test_lineage_projection_with_join_shows_join_line(tmp_path):
    mdl = tmp_path / "workspace.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    name: string
  }

  entity Address @ 1 (additive) {
    @key addressId: uuid
    city: string
  }

  projection CustomerWithAddress @ 1
    from customer.Customer @ 1 as c
    join customer.Address @ 1 as a on c.customerId == a.addressId
  {
    customerId <- c.customerId
    city <- a.city
  }
}
""",
        encoding="utf-8",
    )

    result = CliRunner().invoke(cli, ["lineage", "customer.CustomerWithAddress@1", "--path", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert "join:" in result.output
    assert "customer.Address" in result.output


def test_lineage_projection_with_group_by_shows_group_by_line(tmp_path):
    mdl = tmp_path / "workspace.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    region: string
  }

  projection CustomerByRegion @ 1
    from customer.Customer @ 1 as c
    group by c.region
  {
    region <- c.region
    count = count(c.customerId)
  }
}
""",
        encoding="utf-8",
    )

    result = CliRunner().invoke(cli, ["lineage", "customer.CustomerByRegion@1", "--path", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert "group by:" in result.output
    assert "region" in result.output


def test_inspect_auto_model_not_found_in_domain_exits_nonzero(tmp_path):
    mdl = tmp_path / "workspace.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
  }
}
""",
        encoding="utf-8",
    )

    result = CliRunner().invoke(cli, ["inspect", "customer.NoSuch@1", "--auto", "--path", str(tmp_path)])

    assert result.exit_code == 1
    assert "ERROR" in result.output


_PACKAGE_CLI_MDL = """
domain dom_b {
  owner: "team-b"
  entity Other @ 1 (additive) {
    @key id: uuid
  }
}

domain dom_a {
  owner: "team-a"
  entity Thing @ 1 (additive) {
    @key id: uuid
  }
}

workspace "ws" {
  package "pkg-a" {
    include: ["dom_a"]
  }
  package "pkg-b" {
    include: ["dom_b"]
  }
}
"""


def test_compile_package_flag_filters_output(tmp_path):
    mdl = tmp_path / "model.mdl"
    mdl.write_text(_PACKAGE_CLI_MDL, encoding="utf-8")
    out = tmp_path / "dist"

    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        result = runner.invoke(
            cli,
            ["compile", str(mdl), "--target", "rust", "--out", str(out), "--package", "pkg-a"],
        )

    assert result.exit_code == 0, result.output
    assert (out / "pkg-a" / "Cargo.toml").exists()
    assert not (out / "pkg-b").exists()


def test_compile_without_package_flag_emits_all_packages(tmp_path):
    mdl = tmp_path / "model.mdl"
    mdl.write_text(_PACKAGE_CLI_MDL, encoding="utf-8")
    out = tmp_path / "dist"

    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        result = runner.invoke(
            cli,
            ["compile", str(mdl), "--target", "rust", "--out", str(out)],
        )

    assert result.exit_code == 0, result.output
    assert (out / "pkg-a" / "Cargo.toml").exists()
    assert (out / "pkg-b" / "Cargo.toml").exists()


def test_compile_package_flag_errors_on_missing_package(tmp_path):
    mdl = tmp_path / "model.mdl"
    mdl.write_text(_PACKAGE_CLI_MDL, encoding="utf-8")
    out = tmp_path / "dist"

    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        result = runner.invoke(
            cli,
            ["compile", str(mdl), "--target", "rust", "--out", str(out), "--package", "no-such-package"],
        )

    assert result.exit_code != 0
    assert "no-such-package" in result.output


def test_compile_package_flag_errors_when_no_packages_configured(tmp_path):
    mdl = tmp_path / "customer.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
  }
}
""",
        encoding="utf-8",
    )
    out = tmp_path / "dist"

    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        result = runner.invoke(
            cli,
            ["compile", str(mdl), "--target", "rust", "--out", str(out), "--package", "anything"],
        )

    assert result.exit_code != 0
    assert "anything" in result.output


def test_compile_package_flag_rejected_for_non_rust_target(tmp_path):
    mdl = tmp_path / "model.mdl"
    mdl.write_text(_PACKAGE_CLI_MDL, encoding="utf-8")
    out = tmp_path / "dist"

    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        result = runner.invoke(
            cli,
            ["compile", str(mdl), "--target", "markdown", "--out", str(out), "--package", "pkg-a"],
        )

    assert result.exit_code != 0
    assert "--target rust" in result.output


def test_runtime_command_is_not_registered():
    result = CliRunner().invoke(cli, ["runtime"])

    assert result.exit_code != 0
    assert "No such command 'runtime'" in result.output


def test_validate_prints_migrate_diagnostics_with_literal_brackets_intact(tmp_path):
    """A diagnostic message containing literal `[...]` text (the generate_block
    MIGRATE message points at `[generate]` in modelable.toml) must survive Rich
    console rendering unescaped -- Rich's markup parser otherwise silently
    consumes unrecognized `[...]` tags, corrupting the message (Modelable 3.0
    migration plan M12). M07 turned this diagnostic into a rejection, so the
    same escaping has to hold on the error path."""
    mdl = tmp_path / "workspace.mdl"
    mdl.write_text(
        """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
  }

  generate {
    openapi -> "./generated/api/"
  }
}
""",
        encoding="utf-8",
    )

    result = CliRunner().invoke(cli, ["validate", str(mdl)])

    assert result.exit_code != 0
    assert "[generate]" in result.output


def test_validate_prints_diagnostic_location_without_emoji_substitution(tmp_path):
    """A diagnostic location whose line number reads as a Rich emoji shortcode
    (`workspace.mdl:100:5` contains `:100:`, which Rich renders as an emoji)
    must print verbatim. `rich.markup.escape` neutralizes `[...]` markup but
    not emoji codes, so the location was corrupted -- and on a cp1252 console
    the substituted character raises UnicodeEncodeError and aborts `validate`.
    Needs a relative path: an absolute Windows path's `C:` colon pairs with the
    next colon and shields the line number from Rich's emoji pattern."""
    runner = CliRunner()
    padding = "\n" * 95
    with runner.isolated_filesystem(temp_dir=tmp_path):
        Path("workspace.mdl").write_text(
            f"""{padding}domain customer {{
  owner: "test-team"
  entity Customer @ 1 (additive) {{
    @key customerId: uuid
    @wire(json: "number") amount: int
  }}
}}
""",
            encoding="utf-8",
        )
        result = runner.invoke(cli, ["validate", "workspace.mdl"])

    assert result.exit_code == 0
    assert "workspace.mdl:100:5:" in result.output
    assert "\U0001f4af" not in result.output


def test_validate_collapses_repeated_warnings_into_one_line_with_a_count(tmp_path):
    """One migration warning repeated per annotation buries the rest of the
    output (a real workspace reports it 36 times). Identical messages collapse
    to a single line that keeps every location."""
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        Path("workspace.mdl").write_text(
            """
domain customer {
  owner: "test-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
    @wire(json: "number") amount: int
    @wire(json: "number") discount: int
    @wire(json: "number") refund: int
  }
}
""",
            encoding="utf-8",
        )
        result = runner.invoke(cli, ["validate", "workspace.mdl"])

    assert result.exit_code == 0
    warning_lines = [line for line in result.output.splitlines() if "MIGRATE" in line]
    assert len(warning_lines) == 1
    assert "+2 more" in warning_lines[0]
    assert "workspace.mdl:7:5" in warning_lines[0]
    assert "workspace.mdl:8:5" in warning_lines[0]
