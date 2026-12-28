# Archived Legacy 4-Scout Pipeline (`scripts/legacy/`)

Archived in **Phase 4** following Phase 3 sign-off (`evals/runs/phase3_20261228T022009Z`: 85.0% completeness, 17/20 paired checks, 90.0% unseen completeness, 0 fabricated citations).

These modules are retained solely for backward-compatible `--engine legacy` fallback and legacy unit tests:
- `legacy_4scout_pipeline.py` (original 4-scout orchestrator)
- `evidence_grounding.py` (verbatim scout passage grounding)
- `targeted_review.py` (patch/split review helpers)
- `atomic_review.py` (experimental atomic issue review)

All production CLI runs (`scripts/reg_pipeline.py`), evaluations (`scripts/eval_harness.py`), and the local web UI (`scripts/regtest_ui.py`) now default to the 100% local 6-stage engine in `scripts/local_pipeline.py` (`schema_version: "2.0"`).
