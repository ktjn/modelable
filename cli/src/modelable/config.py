from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Literal, cast

from modelable.parser.ir import AutoProjectionDecl, AutoProjectionTarget, DomainDef, MdlFile

BUILTIN_DEFAULTS: dict[str, Any] = {
    "auto_projections": [],
    "generate_conversions": True,
}

REGISTRY_POLICY_ACTIONS = frozenset(
    {
        "breaking",
        "consumer_update",
        "data_backfill",
        "event_replay",
        "governance_review",
        "no_action",
        "projection_rebuild",
        "recompile",
        "regenerate",
        "storage_migration",
    }
)
REGISTRY_POLICY_RULES = frozenset({"lifecycle_references", "pii_changes"})
REGISTRY_POLICY_SEVERITIES = frozenset({"off", "warning", "error"})


@dataclass(frozen=True)
class ConfigValue:
    value: Any
    provenance: str

    def as_dict(self) -> dict[str, Any]:
        return {"value": self.value, "provenance": self.provenance}


@dataclass(frozen=True)
class ModelableConfig:
    path: Path | None
    values: dict[str, ConfigValue]

    def overlay_for_target(self, target: str) -> Path | None:
        """Return the workspace-relative overlay configured for a target.

        Legacy intake, confined to migration (M07, D2): the compile path
        rejects a configured overlay, and `refactor.convert_overlay` is the only
        caller that still reads one -- it has to, to translate it into the
        equivalent `mapping` declaration.
        """
        configured = self.values.get(f"targets.{target}.overlay")
        if configured is None:
            return None
        if not isinstance(configured.value, str) or not configured.value:
            raise ValueError(f"[targets.{target}].overlay must be a non-empty workspace-relative path")
        path = Path(configured.value)
        if path.is_absolute():
            raise ValueError(f"[targets.{target}].overlay must be workspace-relative")
        return path

    def generate_targets(self) -> list[str]:
        """Targets a bare `modelable compile` builds, from `[generate].targets` (D7).

        Empty when the table is absent, which keeps `--target` required for a
        workspace that has not declared its generation choices.
        """
        configured = self.values.get("generate.targets")
        if configured is None:
            return []
        assert isinstance(configured.value, list)
        return list(configured.value)

    def generate_out_dirs(self) -> dict[str, Path]:
        """Workspace-relative output directory per target, from `[generate.out]` (D7).

        Carries the destination an inline 2.x `generate { docs -> "./dir/" }`
        block declared, so a migrated workspace writes where it always did.
        """
        configured = self.values.get("generate.out")
        if configured is None:
            return {}
        assert isinstance(configured.value, dict)
        return {target: Path(path) for target, path in configured.value.items()}

    def rust_temporal(self) -> str | None:
        """Return the configured Rust temporal crate (``[targets.rust].temporal``), if any."""
        configured = self.values.get("targets.rust.temporal")
        if configured is None:
            return None
        from modelable.emitters.rust_temporal import validate_backend

        try:
            return validate_backend(configured.value)
        except ValueError as exc:
            raise ValueError(f"rust target temporal: {exc}") from exc

    def rust_temporal_wire(self) -> str | None:
        """Return the configured Rust temporal wire mode (``[targets.rust].temporal_wire``), if any."""
        configured = self.values.get("targets.rust.temporal_wire")
        if configured is None:
            return None
        from modelable.emitters.rust_temporal import validate_temporal_wire

        try:
            return validate_temporal_wire(configured.value)
        except ValueError as exc:
            raise ValueError(f"rust target temporal_wire: {exc}") from exc

    def typescript_legacy_numbers(self) -> bool:
        """Return whether TypeScript legacy numeric mode is enabled in configuration."""
        configured = self.values.get("targets.typescript.legacy_numbers")
        if configured is None:
            return False
        if not isinstance(configured.value, bool):
            raise ValueError("[targets.typescript].legacy_numbers must be a boolean")
        return configured.value

    def mapping_selection_for(self, target: str) -> str | None:
        """Return the project-level named mapping selection for a target
        (``[mappings]`` in modelable.toml, D8's CLI -> project -> unnamed
        MDL mapping -> built-in default precedence). A ``[mappings]`` entry
        selects one declaration by name/version only; it never carries
        representation rules (naming/as/using) -- those belong in an MDL
        `mapping` declaration."""
        configured = self.values.get(f"mappings.{target}")
        if configured is None:
            return None
        if not isinstance(configured.value, str) or not configured.value:
            raise ValueError(
                f'[mappings].{target} must select a mapping by name (e.g. "PublicApi" or "PublicApi@2"); '
                "representation rules (naming, as, using) belong in an MDL `mapping` declaration, not [mappings]"
            )
        return configured.value

    def blocked_registry_actions(self) -> tuple[str, ...]:
        configured = self.values.get("registry.blocked_actions")
        if configured is None:
            return ()
        return tuple(configured.value)

    def registry_policy_severities(self) -> dict[str, str]:
        return {rule: str(self.values[f"registry.policy.{rule}"].value) for rule in sorted(REGISTRY_POLICY_RULES)}

    def explain(self, target: str | None = None) -> dict[str, Any]:
        result = {name: value.as_dict() for name, value in sorted(self.values.items())}
        if target is not None:
            result["target"] = {"value": target, "provenance": "cli"}
        return result


def load_config(path: str | Path) -> ModelableConfig:
    config_path = _find_config_path(Path(path))
    values = {name: ConfigValue(value=value, provenance="built-in default") for name, value in BUILTIN_DEFAULTS.items()}
    values["registry.blocked_actions"] = ConfigValue([], "built-in default")
    for rule in REGISTRY_POLICY_RULES:
        values[f"registry.policy.{rule}"] = ConfigValue("off", "built-in default")
    if config_path is None:
        return ModelableConfig(None, values)

    try:
        data = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"cannot read {config_path}: {exc}") from exc

    defaults = data.get("defaults", {})
    if not isinstance(defaults, dict):
        raise ValueError("[defaults] in modelable.toml must be a table")
    for name in BUILTIN_DEFAULTS:
        if name in defaults:
            values[name] = ConfigValue(defaults[name], f"{config_path} [defaults]")

    targets = data.get("targets", {})
    if isinstance(targets, dict):
        for target_name, target_values in targets.items():
            if isinstance(target_values, dict):
                for name, value in target_values.items():
                    values[f"targets.{target_name}.{name}"] = ConfigValue(
                        value, f"{config_path} [targets.{target_name}]"
                    )

    generate = data.get("generate", {})
    if not isinstance(generate, dict):
        raise ValueError("[generate] in modelable.toml must be a table")
    if "targets" in generate or "out" in generate:
        # Imported here, not at module scope: emitters.targets imports config
        # for per-target settings, so a top-level import would cycle.
        from modelable.emitters.targets import list_implemented_codegen_targets

        known = {target.name for target in list_implemented_codegen_targets()}
    if "targets" in generate:
        configured = generate["targets"]
        if not isinstance(configured, list) or not all(isinstance(item, str) for item in configured):
            raise ValueError("[generate].targets must be an array of target names")
        if len(set(configured)) != len(configured):
            raise ValueError("[generate].targets contains duplicate targets")
        unknown = [name for name in configured if name not in known]
        if unknown:
            raise ValueError(
                f"[generate].targets names unsupported target(s): {', '.join(unknown)}; "
                f"supported: {', '.join(sorted(known))}"
            )
        values["generate.targets"] = ConfigValue(configured, f"{config_path} [generate]")
    if "out" in generate:
        out_dirs = generate["out"]
        if not isinstance(out_dirs, dict):
            raise ValueError("[generate.out] in modelable.toml must be a table of target = output directory")
        for target_name, out_path in out_dirs.items():
            if target_name not in known:
                raise ValueError(
                    f"[generate.out] names unsupported target {target_name!r}; supported: {', '.join(sorted(known))}"
                )
            if not isinstance(out_path, str) or not out_path:
                raise ValueError(f"[generate.out].{target_name} must be a non-empty workspace-relative path")
            # Checked under both flavours: a POSIX-rooted path is not absolute
            # to pathlib on Windows, and the same configuration file is shared.
            if PurePosixPath(out_path).is_absolute() or PureWindowsPath(out_path).is_absolute():
                raise ValueError(f"[generate.out].{target_name} must be workspace-relative")
        values["generate.out"] = ConfigValue(dict(out_dirs), f"{config_path} [generate.out]")

    mappings = data.get("mappings", {})
    if not isinstance(mappings, dict):
        raise ValueError("[mappings] in modelable.toml must be a table")
    for target_name, selection in mappings.items():
        if isinstance(selection, dict):
            raise ValueError(
                f"[mappings].{target_name} must select a mapping by name, not a table; "
                "representation rules (naming, as, using) belong in an MDL `mapping` declaration, not [mappings]"
            )
        values[f"mappings.{target_name}"] = ConfigValue(selection, f"{config_path} [mappings]")
    registry = data.get("registry", {})
    if not isinstance(registry, dict):
        raise ValueError("[registry] in modelable.toml must be a table")
    blocked_actions = registry.get("blocked_actions", [])
    if not isinstance(blocked_actions, list) or not all(isinstance(item, str) for item in blocked_actions):
        raise ValueError("[registry].blocked_actions must be an array of action names")
    unknown_actions = sorted(set(blocked_actions) - REGISTRY_POLICY_ACTIONS)
    if unknown_actions:
        raise ValueError(f"unsupported registry blocked action(s): {', '.join(unknown_actions)}")
    if len(set(blocked_actions)) != len(blocked_actions):
        raise ValueError("[registry].blocked_actions contains duplicate actions")
    values["registry.blocked_actions"] = ConfigValue(sorted(blocked_actions), f"{config_path} [registry]")
    policy = registry.get("policy", {})
    if not isinstance(policy, dict):
        raise ValueError("[registry.policy] in modelable.toml must be a table")
    unknown_rules = sorted(set(policy) - REGISTRY_POLICY_RULES)
    if unknown_rules:
        raise ValueError(f"unsupported registry policy rule(s): {', '.join(unknown_rules)}")
    for rule in REGISTRY_POLICY_RULES:
        severity = policy.get(rule, "off")
        if not isinstance(severity, str) or severity not in REGISTRY_POLICY_SEVERITIES:
            raise ValueError(f"unsupported registry policy severity for {rule!r}: {severity!r}")
        values[f"registry.policy.{rule}"] = ConfigValue(severity, f"{config_path} [registry.policy]")
    target_entries = data.get("target", [])
    if not isinstance(target_entries, list):
        raise ValueError("[[target]] entries in modelable.toml must be tables")
    seen_targets: set[str] = set()
    for index, target_values in enumerate(target_entries, start=1):
        if not isinstance(target_values, dict):
            raise ValueError(f"[[target]] entry {index} in modelable.toml must be a table")
        target_name = target_values.get("name")
        if not isinstance(target_name, str) or not target_name:
            raise ValueError(f"[[target]] entry {index} requires a non-empty string 'name'")
        if target_name in seen_targets:
            raise ValueError(f"duplicate [[target]] entry for {target_name!r}")
        seen_targets.add(target_name)
        if "overlay" in target_values:
            values[f"targets.{target_name}.overlay"] = ConfigValue(
                target_values["overlay"], f"{config_path} [[target]] ({target_name})"
            )
        if "temporal" in target_values:
            if target_name != "rust":
                raise ValueError(f"[[target]] 'temporal' is only supported for the rust target, not {target_name!r}")
            values["targets.rust.temporal"] = ConfigValue(
                target_values["temporal"], f"{config_path} [[target]] ({target_name})"
            )
        if "temporal_wire" in target_values:
            if target_name != "rust":
                raise ValueError(
                    f"[[target]] 'temporal_wire' is only supported for the rust target, not {target_name!r}"
                )
            values["targets.rust.temporal_wire"] = ConfigValue(
                target_values["temporal_wire"], f"{config_path} [[target]] ({target_name})"
            )
        if "legacy_numbers" in target_values:
            if target_name != "typescript":
                raise ValueError(
                    f"[[target]] 'legacy_numbers' is only supported for the typescript target, not {target_name!r}"
                )
            values["targets.typescript.legacy_numbers"] = ConfigValue(
                target_values["legacy_numbers"], f"{config_path} [[target]] ({target_name})"
            )
    return ModelableConfig(config_path, values)


def apply_config_defaults(mdl: MdlFile, config: ModelableConfig) -> None:
    """Lower configured auto-projection defaults into ordinary planner input."""
    configured_targets = config.values["auto_projections"].value
    if not configured_targets:
        return
    if not isinstance(configured_targets, list) or not all(isinstance(item, str) for item in configured_targets):
        raise ValueError("defaults.auto_projections must be an array of db, request, reply, or event")
    allowed = {"db", "request", "reply", "event"}
    unknown = sorted(set(configured_targets) - allowed)
    if unknown:
        raise ValueError(f"defaults.auto_projections contains unsupported target(s): {', '.join(unknown)}")

    for domain in mdl.domains:
        _apply_domain_defaults(domain, configured_targets)


def _apply_domain_defaults(domain: DomainDef, configured_targets: list[str]) -> None:
    declared = {(decl.model, decl.version) for decl in domain.auto_projections}
    for model_name, versions in domain.models.items():
        for version in versions:
            if (model_name, version.version) in declared:
                continue
            domain.auto_projections.append(
                AutoProjectionDecl(
                    model=model_name,
                    version=version.version,
                    targets=[
                        AutoProjectionTarget(kind=cast(Literal["db", "request", "reply", "event"], target))
                        for target in configured_targets
                    ],
                )
            )


def _find_config_path(path: Path) -> Path | None:
    root = path if path.is_dir() else path.parent
    candidate = root / "modelable.toml"
    return candidate if candidate.exists() else None
