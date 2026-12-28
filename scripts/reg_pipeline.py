#!/usr/bin/env python3
"""RegTest production CLI entrypoint (default: 100% local 6-stage engine, schema_version 2.0).

Legacy 4-scout modules are archived in `scripts/legacy/`. This thin entrypoint aliases
`scripts/legacy/legacy_4scout_pipeline.py` so `--engine legacy` and legacy unit tests
(including monkeypatches on `scripts.reg_pipeline`) continue to work with zero breakage.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT / "scripts"), str(ROOT / "scripts" / "legacy")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import legacy_4scout_pipeline as _legacy  # noqa: E402

if __name__ == "__main__":
    sys.exit(_legacy.main())
else:
    sys.modules[__name__] = _legacy
