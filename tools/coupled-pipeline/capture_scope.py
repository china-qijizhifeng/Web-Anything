"""Shared, dependency-free route scope rules for capture audit, wave planning, and P0/P1 verification.

Re-exports the canonical Core vs Boundary classifier from `src/webanything/route_scope.py`
so scripts under `tools/coupled-pipeline/` work both inside and outside an installed venv.
"""

from __future__ import annotations

from pathlib import Path
import sys

_SRC_DIR = Path(__file__).resolve().parents[2] / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from webanything.route_scope import (  # noqa: E402, F401
    DEFAULT_NON_C_END_HOSTS,
    DEFAULT_NON_C_END_PREFIXES,
    EXTERNAL_AUTH_PREFIXES,
    SAAS_LEGAL_HELP_HOSTS,
    SAAS_LEGAL_HELP_PREFIXES,
    SAAS_MARKETING_HOSTS,
    SAAS_MARKETING_PREFIXES,
    classify_route_scope,
    is_boundary_route,
    is_non_c_end_family,
    summarize_route_scopes,
)
