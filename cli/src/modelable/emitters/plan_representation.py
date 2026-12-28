"""Read a target's resolved per-field representation out of a plan (C23/C24).

One plan document is read by every target, so a field's resolved name or
encoding lives in the per-target `target_representations` sidecar rather than in
the plan's generic `fields` entries, where it would corrupt the document for
every other consumer. This is the one reader of that sidecar, shared by every
plan-based emitter instead of each re-deriving the lookup.

`json` is the mapping target block that covers every JSON-shaped language
target: a mapping's target vocabulary is its own, not the codegen target list.
"""

from __future__ import annotations

from modelable.planner.protocol import PlanDocument

JSON_REPRESENTATION_TARGET = "json"


def plan_representation(plan: PlanDocument, target: str = JSON_REPRESENTATION_TARGET) -> dict[str, dict[str, str]]:
    """Return `{field: {option: value}}` for one target, empty when absent.

    Only options a mapping explicitly stated are present, since that is all the
    plan carries -- a built-in default stays the emitter's own business.
    """
    entries = plan.get("target_representations")
    if not isinstance(entries, list):
        return {}
    entry = next((item for item in entries if isinstance(item, dict) and item.get("target") == target), None)
    fields = entry.get("fields") if entry is not None else None
    if not isinstance(fields, list):
        return {}
    resolved: dict[str, dict[str, str]] = {}
    for field in fields:
        if not isinstance(field, dict) or not isinstance(field.get("field"), str):
            continue
        options = {key: value for key, value in field.items() if key != "field" and isinstance(value, str) and value}
        if options:
            resolved[str(field["field"])] = options
    return resolved


def plan_field_encoding(plan: PlanDocument, field_name: str, fallback: str | None = None) -> str | None:
    """A field's resolved JSON encoding, preferring the mapping over `fallback`.

    `fallback` is the legacy `@wire(json: ...)` encoding the plan's own facts
    carry; a mapping's resolved `using` wins, matching the precedence the direct
    model paths apply (T07/T08/T10/T12, C22).
    """
    using = plan_representation(plan).get(field_name, {}).get("using")
    return using if using is not None else fallback
