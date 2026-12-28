# RegTest Engineering & Eval Handoff

**Workspace:** `/Users/bharris/Programs/RegTest`
**Updated:** 2026-12-19 (Iteration 3 implemented; evaluation in progress)
**Goal:** Push the 6 `core` FinTech legal/compliance benchmark questions (`evals/fintech_bench.yaml`) above **90/100** while keeping both `regression` baselines (`reg_e_new_account_error_resolution`, `reg_b_fcra_ai_adverse_action`) at **>= 95/100**.

## 1. Environment & Hard Constraints
- **OS / Runtime:** macOS Apple Silicon, `/usr/bin/python3` (3.9.6), Bash 3.2.
- **Zero pip dependencies in `scripts/`:** Python 3.9 stdlib only. Do **not** import `numpy` or `yaml` (`~/Library/Python/3.9` contains an incompatible `x86_64` NumPy wheel).
- **Local Embedding Server (`127.0.0.1:8081`):** `nomic-embed-text` on Metal GPU (`./scripts/start_embed_server.sh --status`, start with `--bg` if stopped). Currently **UP**.
- **Endpoints (`evals/models.yaml`):** All 3 verified **UP & loaded**:
  - `speedy`: configured in `evals/models.yaml` (`qwen4-35b-a3b-q4km`)
  - `q`: configured in `evals/models.yaml` (`qwen4-nvfp4-dflash2-gpu0`)
  - `m`: configured in `evals/models.yaml` (`qwen4-nvfp4-dflash2-gpu1`)
- **Corpus:** 199 files / 9,740 chunks indexed in `corpus/.corpus_index.sqlite` and cataloged in `corpus/INDEX.md` (3,999 chars).
- **Design rules:** Keep Scouts **verbatim-only**, keep Drafters **zero-context**, and keep deterministic retrieval + linting in Python.

## 2. What Changed & Current Architecture
- **`scripts/reg_pipeline.py`:**
  - Configurable CLI token/word budgets (logged under `config` in `*.pipeline.json`) + `finish_reason` logged on every LLM call:
    - Defaults: `--planner-max-tokens 8192`, `--scout-max-tokens 8192`, `--drafter-max-tokens 32768` (`24576` per side in `--parallel-draft`), `--scout-max-words 1000`, `--draft-max-words 2200`.
  - **Retrieval fixes already in place:**
    - `expand_chunk_text` expands full CFR sections up to `22,000` chars (fixing `§ 1006.6` and `§ 1006.34` truncation) and uses a centered `[SECTION WINDOW]` for mega-sections like `47 CFR § 64.1200` (66k chars).
    - Primary USC statute files (`15_usc_7001.md`, `15_usc_1681a.md`, `15_usc_1681m.md`, `15_usc_1681t.md`) expand by `path` instead of `heading`, which **completely eliminated** the recurring `15 U.S.C. § 7001(b)` vs `(c)` miscitation bug.
    - `hybrid_search_ids` matches `(c.doc LIKE ? OR c.path LIKE ?)` and falls back to `doc=None` on 0 hits.
    - `gather_track_raw` round-robins across queries by rank (`max_chars=36000`).
  - **Stage 4b (Zero-Context Adversarial Legal Reviewer):** Runs on `repair` pool (`[m, q]`) before `legal_lint.py` to audit defined-term substitution, temporal/channel triggers, boolean/calendar math, cross-section consistency, and inverted negations.
  - **Repair** receives the full `evidence_packet` (removed `[:18000]` truncation).
- **`scripts/eval_harness.py`:**
  - Wired all 5 new CLI flags into `reg_pipeline.run_pipeline(...)`.
  - `grade_pool` allows up to 6 grades. Iteration 3 uses OpenCode CLI with OpenAI `openai/gpt-6.2-sol#medium` by owner request. The previous grader is available via `--grader neon` when its quota returns. The optional `--auto-update` skill proposal still uses Neon; leave it off for these evaluations.
- **`TODO.md`:** Captures the future **Evidence-Sliced Parallel Drafting + Final Synthesizer** build (do not touch yet; focus on Iteration 3 first).

## 3. Eval Scoreboard History (`core` suite, single-drafter)
- **Zero hangs, zero timeouts, 6/6 `lint=PASS`, 6/6 `finish_reason == "stop"`, 0 planner fallbacks.**
- Note: `--parallel-draft` A/B on `reg_f` scored `44` vs `58` (single) because both sides currently get the same full evidence packet and contradict each other; keep single-drafter as default.

| Case | Old OpenCode | Direct Run 1 (`20261219T204844`) | Direct Run 2 (`20261219T224521`, Iter 1+2) |
| --- | :---: | :---: | :---: |
| `bsa_aml_tprm_baas` | 20m TIMEOUT | **73** | 68 |
| `fdic_328_reg_dd_mmf` | 77 | **72** | 67 |
| `reg_f_digital_collections` | 68 | **70** | 54 |
| `reg_p_fcra_data_sharing` | 20m TIMEOUT | 62 | **64** |
| `reg_z_bnpl_pay_in_4` | 73 | 60 | **62** |
| `reg_cc_mobile_rdc_hold` | 65 | 58 | **65** *(74 in solo smoke test `20261219T223654`)* |
| **Mean** | — *(2 timeouts)* | **65.8** *(13m16s)* | **63.3** *(21m04s)* |

## 4. Exact Root Causes Diagnosed (Why Mean Is ~65 Instead of 90+)
1. **Scout bloat hurt Run 2 (`--scout-max-words 1800`):** Inflated `evidence_chars` from ~39k → **67–79k**, triggering 300s Scout timeout retries under 3 workers (`sc=361–406s`) and drowning the Drafter/Reviewer in noise. **Revert `--scout-max-words` default back to `1000` (or `1200`).**
2. **Fuzzy BM25/vector search alone keeps missing short, decisive CFR sections:**
   - Even with 79k chars of evidence on `reg_f`, `§ 1006.6`, `§ 1006.14`, `§ 1006.42`, and `§ 1006.100` were missed (causing the 70 → 54 drop).
   - Across the suite, obvious sections in the corpus were missed: `§ 229.11`/`§ 229.17`/`§ 229.19`/`§ 229.21`, `§ 328.101`/`§ 328.102(b)(5)(iv)`/`§ 330.1(o)`/`17 CFR § 230.482`/`12 CFR § 337.6`, `§ 1016.4`/`§ 1016.8`/`§ 1016.10`/`§ 1022.22–27`, `§ 1026.2`/`§ 1026.4`/`§ 1005.12(a)`.
3. **Why TOC-Guided Exact Section Retrieval solves #2 cleanly:**
   - Verified in `corpus/.corpus_index.sqlite`: every primary CFR part has clean `§` section headings (`12_cfr_1006_reg_f_fdcpa`: 15 sections; `12_cfr_1016_reg_p_glba_privacy`: 17 sections; `12_cfr_328_fdic_signage_advertising`: 19 sections; `31_cfr_1020_bsa_banks_cip`: 24 sections; `12_cfr_229_reg_cc_funds_avail`: 39 sections; `12_cfr_1026_reg_z_tila`: 59 sections).
   - SQLite query (5ms):
     ```sql
     SELECT heading, MIN(id) as mid FROM chunks
     WHERE bucket='primary' AND doc=? AND heading LIKE '%§%'
       AND LOWER(path) NOT LIKE '%supplement%' AND LOWER(path) NOT LIKE '%appendix%'
     GROUP BY heading ORDER BY mid
     ```

## 5. Original Iteration 3 plan
1. **Revert `DEFAULT_SCOUT_MAX_WORDS` from `1800` → `1000`** in `scripts/reg_pipeline.py` to keep `evidence_chars` crisp (~35–40k) and eliminate 300s Scout timeouts under `--workers 3`.
2. **Implement TOC-Guided Exact Section Retrieval in `scripts/reg_pipeline.py`:**
   - Have Stage 1a (Planner) also output `"primary_docs": ["<exact catalog slugs>"]` (1–4 primary CFR/USC docs from `INDEX.md`).
   - Run a 5ms SQLite TOC query to list all `§` section headings for those `primary_docs`.
   - Add a fast Stage 1b JSON call (`speedy`/`q`) that picks the **exact 8–14 controlling CFR sections** (e.g., `§ 1006.2`, `§ 1006.6`, `§ 1006.14`, `§ 1006.18`, `§ 1006.22`, `§ 1006.34`, `§ 1006.38`, `§ 1006.42`, `§ 1006.100`) and fetches their verbatim text directly from SQLite (using `expand_chunk_text` with the 22k cap / window) into Track 1 (Definitions/Scope/Exclusions) and Track 2 (Substantive Rules/Delivery/Retention) — **guaranteed 0 missed primary CFR sections**, while hybrid search fills in Supplement I / Appendix E Commentary, Exam Manuals (Track 3), and Cross-Regime / Recent Rulemakings (Track 4).
   - Record `"selected_sections"` in `*.pipeline.json` for observability.
3. **Verify:**
   - `/usr/bin/python3 -m py_compile scripts/reg_pipeline.py scripts/eval_harness.py` + quick self-check verifying TOC lookup & section fetch.
   - Smoke-test `reg_f_digital_collections` and `reg_cc_mobile_rdc_hold` (expecting both to jump to 80–90+ with zero missed primary CFR sections).
   - Run full `core` suite (`python3 scripts/eval_harness.py --suite core --workers 3`), then verify both `regression` baselines (`python3 scripts/eval_harness.py --suite regression --workers 2`) remain `>= 95/100`.

## 6. Iteration 3 engineering and verification

- Stage 1a validates up to four distinct primary slugs against the catalog. Stage 1b selects title-qualified CFR IDs from non-reserved headings. `selected_sections` in each pipeline trace records the exact source, track, line span and window status. An invalid selection falls back to hybrid retrieval, recorded in `stages.section_selector`. Section selection and later Scout quotation are separate checks.
- Selected text stays outside the hybrid budget. Expansion includes intervening figure/notice headings up to the next section. Hybrid search still supplies commentary, USC statutes, manuals, cross-regime sources and recent rules. A source comparison of all 424 selectable CFR headings matched 401 full sections and 23 windows.
- Offline verification: `/usr/bin/python3 -m py_compile scripts/reg_pipeline.py scripts/eval_harness.py` and `/usr/bin/python3 -S -m unittest discover -s tests -v`. The tests use the local corpus and require no live model or embedding server.
- Grading: the CLI starts a fresh read-only grader over copies of `corpus/primary` and `corpus/exam_manuals`. `grader.json` identifies the requested grader for resume. Each `*.sol.json` records the model, session and final message verified against the OpenCode export. Keep different graders in separate run folders.
- [First smoke drafts](evals/runs/20261219T232355.087217Z/): both passed lint, with no Scout retries. Reg F selected 11 sections (52,297 evidence characters); Reg CC selected 13 (41,949). Neon produced no grades before the switch. Sol gave Reg F 70 and Reg CC 66. [Same-grader comparison](evals/runs/20261219T224521.526980Z-sol-comparison/scoreboard.md) on byte-identical copies of the Iteration 2 drafts: 44 and 58. The original comparison sessions were interrupted during tool use; the two clean retries completed.
- Git checkpoints on `main`: `5c127e8` preserves the initial smoke pipeline; `970d60b` replaces topic-specific prompt examples with general applicability and authority checks and preserves the lead-in of numbered commentary. Commit verified revisions between runs. This is a public remote: keep actual model endpoint addresses, full local handoff and raw grader sessions private. Use `evals/models.example.yaml` to configure a new checkout.

- [Second smoke run](evals/runs/20261219T235223.488685Z/scoreboard.md) on `970d60b`: Sol scored Reg F 81 and Reg CC 57. Lint passed, both selectors worked, no calls retried, and the two primary Scouts referenced every selected section number in their own track (11 and 12). Both drafts and post-review answers still used the wrong scope in the mobile deposit case. The section text said “this subpart”; the heading was absent from the packet. The first definition window also ended before the definition of electronic check. The broader communication law was absent from Reg F's plan. Packet lengths were 59,555 and 44,907 characters. One evaluation per revision is exploratory.
- Pushed `503f0a8` (source checks), `a0a1bf7` (macOS PDFKit for pip-free imports; no change to scoring corpus) and `f951b53` (repeatable `--only`, [results](evals/RESULTS.md)). Smoke command: `/usr/bin/python3 -S scripts/eval_harness.py --workers 2 --only reg_f_digital_collections --only reg_cc_mobile_rdc_hold`.
- Pushed `669d905`: retain parent headings, include a bounded continuation for definition lists, show single-section previews in planning and prioritize interpretation headings containing exact multiword phrases from the question. All 424 CFR section parents were compared against original source Markdown. 360 had parent subparts; 3 definitions continued past the first window. Fourteen offline tests passed. Keep changes generic, with no scenario-specific choices, thresholds or legal answers in code or prompts. The owner requested main-branch push checkpoints between iterations. Run ID and score entries belong in evals/RESULTS.md; keep this local handoff private.

### Iteration 3 follow-up: evidence and coverage

- `669d905`, [third smoke](evals/runs/20261220T000132.930630Z/scoreboard.md): Reg F 70, Reg CC 49. Both had 12 selected sections and zero retries. Every selected number appeared in its assigned Scout output. Reg F passed lint; Reg CC passed after one repair. All 17 pipeline calls ended with stop. Reg F had 53,754 evidence characters; Reg CC had 48,887. Verified both Sol receipts and grade texts against the saved CLI logs. The end-to-end run took 299 seconds.
- In Reg CC the actual quotations included the missing definition, subpart headings, specific commentary and the conflicting general/limited scope language. The first draft applied an extension across subparts. The reviewer rejected that rationale but kept its conclusion based on the absence of an express exclusion. Reg F omitted the purpose clause and a complete alternative while converting defense procedures into permission requirements. Coverage remains unproved.
- `196bfac` protects cached Sol grades from missing or mismatched receipts, changed final text and missing lint; it adds a grading-input fingerprint to new receipts. Older logs cannot verify the entire input. `94b1427` changed review instructions; the [review-only comparison](evals/runs/20261220T000831.354120Z-review-only/scoreboard.md) scored 64 and 43 using the same pre-review drafts and Scout outputs. `8c44ffa` reverted that prompt and restored the original request order. Short, ungraded, draft-blind scope checks with full and reduced evidence still made material reasoning errors. Those checks do not establish model limits or count as smoke runs. The independent goal review covered a supplied summary only and reaffirmed the original suite criteria.
- `8c44ffa` also recovers missing purpose-limited lists from complete, selected paragraphs. `e63847c` budgets complete quotation blocks across tracks and saves the final Drafter input as `*_scratch/evidence.md`. Six historical packet reconstructions were 39,944–39,992 characters with no lost previously referenced selected numbers. This is a target: an indivisible oversize block can exceed it. The Scout setting of 1,000 words remains a prompt target. Seventeen offline checks passed. Code and results through this checkpoint have been pushed on main.
- [Fourth smoke run](evals/runs/20261220T001732.943473Z/scoreboard.md) on `e63847c` finished in 283.9 seconds. Reg F 63, Reg CC 64. Verified two OpenAI Sol medium grades, both lint PASS, all 16 local calls stopped, no retries or selector fallbacks. Both had 12 selections, present by section number in each assigned Scout and in packed text. Reg F shrank from 61,076 to 39,944 characters. Reg CC shrank from 47,119 to 39,955. The Reg F Scout had the numeric rule but packing discarded both presumptions and the unit of counting. The Reg CC Scout had the day definitions; packing omitted both. The mobile-image scope caveat survived packing, but the final memo applied a mandatory deadline despite unresolved scope.
- The subsequent packing fix prioritizes operative rules and definitions ahead of term overlap. Confirmed all five dropped blocks in a reconstruction of the fourth smoke. Eight saved packet reconstructions measured 39,838–39,995 characters with no lost previously represented section numbers or sampled condition strings. Eighteen offline tests passed. The new ordering has no live grade. No cases in the full core or regression suites were started; the smoke condition is unmet. Pause further live runs before a change in reasoning strategy. Keep drafting/review local absent owner approval to change that boundary. The only approved external evaluation is via OpenAI in OpenCode, never OpenCode Go.

### Reviewer comparison on saved cases

The owner approved PaidFish and one Sol Medium comparison on the two public smoke cases. Keep production inference local. The two requested reviewers are `deepseek/deepseek-flash` (PaidFish's model with default effort) and `openai/gpt-6.2-sol#medium` through OpenCode. Each receives the same benchmark question, saved pre-review draft from `20261220T001732.943473Z`, and the same four saved Scout outputs repacked by `f6b25b2` (39,986 characters Reg F; 39,995 Reg CC). Both use the pipeline reviewer instructions with tools and delegation disabled. One pass each, no repair; lint the returned text and grade in isolated Sol Medium sessions with the normal rubric. This compares reviewers to each other. The prior 63 / 64 was obtained under different evidence, so a change from that score cannot be assigned to the reviewer alone. The two cases are diagnostic and cannot establish the suite targets.

The full Reg F § 1006.14 source included paragraph (a), but no saved Scout quoted its general standard or the commentary on cumulative contacts. The Reg CC Scout quoted § 229.2(k)(1), while the revised packer dropped that block. The recorded § 229.2 continuation at lines 305–325 supplied the § 229.2(ggg) definition at line 317 to the Scout. The Scout omitted it. The restriction on the scope of § 229.30(a), the RDC commentary and the rulemaking tracker caveat survived packing.

[PaidFish scoreboard](evals/runs/20261220T003113.404647Z-review-comparison/paidfish/scoreboard.md) 85 / 88, 84.16s / 54.10s review. [Sol Medium scoreboard](evals/runs/20261220T003113.404647Z-review-comparison/sol/scoreboard.md) 89 / 96, 66.12s / 52.09s review. All lint PASS without repairs. 149.31s total including grading. Verified all four reviewer and four independent grader exports, prompt hashes, stored text and lint results against the scheduled cases. Both corrected the core mobile-deposit scope error and both missed important cross-channel and E-SIGN controls. The Reg F cross-regime Scout quoted § 7001(c)(1)(B)(i)–(iv), (C) and (D); only (B)(iii) survived packing. The packer also dropped the contact time and stop-medium provisions, and the Scout omitted the general anti-harassment standard. Look for lost parent and sibling tests in other laws as well. No further remote review authorized, no default change and no new full pipeline results. The earlier pair used a different evidence packet; local review remains untested with this corrected packet.
