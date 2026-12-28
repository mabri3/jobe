# RegTest Agent Instructions

Read this file before drafting compliance rules, prompts, evaluation harnesses, or pipeline changes in `RegTest`.

## 1. Mandatory Prompting & Drafting References
Before drafting or modifying any prompt, system instruction, or rule-drafting workflow, consult both living guides in `work/hillclimb/references/`:
- **`work/hillclimb/references/UNIVERSAL_DRAFTING_STANDARD.md`** — Model-agnostic drafting standard for **all** drafters (single-issue decomposition, subsection-level authority slicing, ultra-lean `[SYSTEM]` + Markdown `[USER]` wire format, low temperature, anti-volunteering scope discipline, full-root repair completeness).
- **`work/hillclimb/references/NEUTRINO_2_PROMPTING_GUIDE.md`** — `Neutrino-2` runtime profile, token budgets, `reasoning_content` health checks (`health.json`), and empirical findings.

Keep both guides up to date whenever new evaluation runs surface verified prompting or harness findings.

## 2. Architecture & Coordination
- **North Star:** Read `NORTH_STAR.md` for the core thesis and evaluation philosophy.
- **Active Hillclimb Handoff Board:** Read `work/hillclimb/rubric-v2/qualification/AGENT-HANDOFF.md` before running or modifying any qualification/holdout harness.
- **No Unapproved Live Inference:** Exhaust offline unit tests, linters, and replays before running live inference; never launch live inference runs without explicit user approval.
- **Immutability of Frozen Specs & Receipts:** Never alter frozen policies, specifications, or historical receipts (`policy8.py`..`policy11.py`, `sol-high-*`, `holdout-*`, etc.). Version new revisions cleanly.
