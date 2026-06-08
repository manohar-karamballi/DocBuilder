"""Resume pipeline orchestration (reviewer ↔ builder loops).

DocBeautifier lives in :mod:`docbuilder.pipeline.doc_beautifier` and is not re-exported here
to avoid circular imports (``gemini`` imports ``pipeline.template_guard`` which loads this package).
"""

from docbuilder.pipeline.orchestrator import (
    AuditEntry,
    GauntletCheckpoint,
    GauntletInterruptedError,
    GauntletOutcome,
    PLACEHOLDER_TEMPLATE_RESUME,
    run_gauntlet_with_hooks,
    run_template_gauntlet_with_hooks,
)
from docbuilder.pipeline.fast_quality import (
    CORE_INTERVIEW_LANES,
    FINAL_FAST_VERIFY_LANES,
    run_fast_quality_with_hooks,
    run_template_fast_quality_with_hooks,
)

__all__ = [
    "AuditEntry",
    "GauntletCheckpoint",
    "GauntletInterruptedError",
    "GauntletOutcome",
    "PLACEHOLDER_TEMPLATE_RESUME",
    "CORE_INTERVIEW_LANES",
    "FINAL_FAST_VERIFY_LANES",
    "run_gauntlet_with_hooks",
    "run_template_gauntlet_with_hooks",
    "run_fast_quality_with_hooks",
    "run_template_fast_quality_with_hooks",
]
