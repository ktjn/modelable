from __future__ import annotations

import sys
from pathlib import Path

SCENARIOS = Path(__file__).parents[2] / "samples" / "scenarios"
SERVER_CMD = [sys.executable, "-m", "modelable.lsp"]


def legacy_intake_errors(workspace: object) -> list[object]:
    """Errors a workspace carrying retired 2.x syntax must still not have.

    Modelable 3.0 rejects `@wire` and the other retired forms, but the grammar
    and every validation rule behind them stay in place so `modelable migrate`
    can read and convert such a workspace -- "confine legacy intake to
    migration" (M07). A test that deliberately exercises an annotation's own
    behaviour therefore asserts on *blocking* errors, the same distinction
    `refactor._legacy_intake.blocking_errors` draws in production code.
    """
    from modelable.refactor._legacy_intake import blocking_errors

    return list(blocking_errors(getattr(workspace, "errors", [])))
