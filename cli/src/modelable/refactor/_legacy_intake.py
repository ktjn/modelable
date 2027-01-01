"""Let `refactor/`'s tools read a workspace that still uses a retired 2.x form
(Modelable 3.0 migration plan M07, "confine legacy intake to migration").

M07 rejects a retired form whose replacement exists, so `load_workspace`
reports a located `MIGRATE` error for it. A converter must still be able to
read exactly such a workspace -- it is the only kind it has anything to do --
so every gate under `refactor/` asks for *blocking* errors rather than all of
them, and the `MIGRATE` code is what separates the two.

This is the one place that distinction lives. A genuine validation error still
stops a conversion; a retired form, including one this particular converter
does not handle, does not.
"""

from __future__ import annotations

from collections.abc import Iterable

from modelable.diagnostics.model import Diagnostic

MIGRATION_DIAGNOSTIC_CODE = "MIGRATE"


def blocking_errors(diagnostics: Iterable[Diagnostic]) -> list[Diagnostic]:
    """Every error a conversion must stop for, excluding retired-form rejections."""
    return [
        diagnostic
        for diagnostic in diagnostics
        if diagnostic.severity == "error" and diagnostic.code != MIGRATION_DIAGNOSTIC_CODE
    ]
