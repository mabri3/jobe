# RegTest Future Build TODO

## Evidence-Sliced Parallel Drafting + Final Synthesizer
Replace the current `--parallel-draft` (which passes the full 4-scout evidence packet to both Drafter A and Drafter B and lets them write blind to each other) with a 2-stage sliced design:

1. **Evidence-Sliced Parallel Drafters (`q` and `m` in parallel):**
   - **Drafter 1 (`q`):** Writes Primary Regulatory Analysis (Coverage, Definitions, Exclusions & Substantive Rules) using **only Scouts 1 + 2** (~15–20k chars, zero exam-manual clutter).
   - **Drafter 2 (`m`):** Writes Supervisory/Exam Risks & Cross-Regime Overlaps (E-SIGN, TCPA, SEC Rule 482, TPRM, etc.) using **only Scouts 3 + 4** (~15–20k chars, zero primary-CFR clutter).
2. **Unified Synthesizer / Consistency Pass (`q` or `m`):**
   - Reads **only the two concise drafted sections** (~2,000 words total, not the raw evidence packets) to write `Executive Conclusion & Ship Blockers`, `Gating Facts to Confirm`, and `Concrete Product & Copy Redlines`, resolving any conflict between Drafter 1 and Drafter 2 before `legal_lint.py`.

## Deterministic Subsection-Level SQL/RAG Retrieval (Upgrade Existing `.corpus_index.sqlite`)
**When to upgrade:** Run **after** Revision 14 (`holdout-14`) validates all 4 deterministic slicing rules empirically and **before** promoting Revision 14 into production `scripts/reg_pipeline.py` or running the next end-to-end production pipeline eval. Do **not** build before Revision 14—`holdout14.py` slices frozen packets and does not read `.corpus_index.sqlite`.

**Current baseline (already built):** `corpus/.corpus_index.sqlite` (`chunks`, `chunks_fts`, `chunk_vectors`), whole-section/12k-window lookup in `scripts/reg_pipeline.py` (`section_toc()`, `expand_chunk_text()`, `authority_text()`), and runtime outline parsing in `scripts/legal_lint.py` (`paragraph_paths()`, `slice_top_letter_paragraph()`).

**Remaining delta to implement in `search_corpus.py --build` + `reg_pipeline.py`:**
1. **Add `subsections` table in `.corpus_index.sqlite`:** Populate at `--build` time using monotonic top-level paragraph parsing (`a`..`z`, never letting nested Roman `(i)`/`(v)` masquerade as top-level subsections) with `(doc, title, section, top_level_letter, heading, is_local_definition, is_prerequisite_scope, start_line, end_line, body)`.
2. **Key Supplement I commentary by `(section, top_level_letter)`:** Store `(section, top_level_letter)` metadata on Supplement I / official interpretation rows so requesting `§ 1005.17(f)` deterministically pulls `comment 17(f)` instead of fuzzy hybrid hits or part-wide `X.2` commentary bloat.
3. **Auto-attach local definitions AND prerequisite `(a)` scope/conditions in `authority_text()`:** Whenever a substantive section is queried at the subsection level, deterministically include that section's own `is_local_definition = 1` or `is_prerequisite_scope = 1` primary CFR row(s) (e.g., `§ 1006.34(b)` *Definitions* when fetching `§ 1006.34(c)`, and `§ 1005.6(a)` *Conditions for liability* when fetching `§ 1005.6(b)`).
4. **Clean responsibility split:** Keep the model responsible for intake decomposition and legal reasoning; let `.corpus_index.sqlite` + `authority_text()` guarantee exact subsection boundaries, paired commentary, and complete local definitions/prerequisites.

## Parked Hardening & Architecture Items (Dec 28 Full-System Review)
Items triaged out of the Dec 28 hardening batch so we keep core safety/completeness work focused without premature refactors or unnecessary gates:

1. **Untrack `corpus/.search_trace.jsonl` & Harden LAN Transport (`P2-2`)**
   - **Why parked:** Pure repository hygiene; does not affect local pipeline accuracy or safety while the repo is private and single-user.
   - **When to do:** Before sharing the repo with any external collaborator, pushing to a public/org remote, or running client-confidential questions through the repo tree (`git rm --cached corpus/.search_trace.jsonl` and add to `.gitignore`).
2. **Per-Case Exception Isolation in Eval Batch Runners (`P2-3`)**
   - **Why parked:** Eval runners have completed cleanly in recent runs; wrapping per-case execution in `try/except` with partial-summary persistence is a nice resilience improvement, not a pipeline correctness fix.
   - **When to do:** Next time we build or update a multi-case eval runner script (`evals/run_phase3_local.py` or a new verification runner).
3. **Fix Empty-Grade Guard & Survivorship Bias in `north_star.py` (`P0-6`)**
   - **Why parked:** `work/hillclimb/rubric-v2/qualification/north_star.py` is inside the frozen qualification directory, which must not be mutated during rubric-v2 hill-climbing so historical comparisons stay apples-to-apples.
   - **When to do:** When we cut `rubric-v3` or unlock a new qualification harness version (make `score_case([], [])` fail closed and include `incomplete`/`evidence_blocked` cases in the denominator).
4. **Local UI Security Hardening (`P2-1`: Host/Origin Checks, Auth Token, Request Body Cap)**
   - **Why parked:** `scripts/regtest_ui.py` currently binds strictly to `127.0.0.1` for single-user local development; adding auth tokens now adds friction without a real threat model yet.
   - **When to do:** Before ever binding the UI to a LAN interface (`0.0.0.0` / Tailscale) or allowing another user/browser session on the network to reach it.
5. **Refactor `run_local_pipeline()` into Stage Modules (`P2-5`)**
   - **Why parked:** Splitting the ~1,100-line orchestrator while we are still iterating on Stage 2/4/5 behavior increases merge/regression risk without improving memo quality.
   - **When to do:** Right after the 5-case verification suite hits our target safety bar (`>= 4/5` or `5/5 SAFE`) and pipeline behavior stabilizes.
6. **Appendix / Model-Form Indexing (`P1-3`) & Unified Executive Decision Table (`P1-7`)**
   - **Why parked:** Worthwhile quality upgrades (indexing CFR appendices/model forms alongside `§` sections, and optionally adding a short top-level synthesis pass for multi-slice memos), but neither is needed to close current safety failures and both change corpus schema or memo structure.
   - **When to do:** In the next capability sprint after current safety/consistency hardening is verified on the 5-case suite.
