# RegTest Local Pipeline Specification (`LOCAL_PIPELINE_SPEC.md`)

**Version:** 2.0 (Revised following independent staff-engineer review)  
**Scope:** Production architecture for RegTest's 100% local FinTech regulatory compliance engine, replacing the legacy 4-scout pipeline behind a feature-flagged compatibility adapter and wiring into the RegTest UI.  
**Core Invariant:** **Zero cloud/frontier API calls inside the drafting, review, or repair loop.** All production inference runs locally against OpenAI-compatible endpoints (`llama-server` / `Neutrino-2` pool). Zero hardcoded regulation numbers or case-specific patches in prompts, synonym tables, or routing logic.  
**Runtime Requirement:** Python **3.12+**.

---

## 1. Observed Qualification Findings (Benchmark Baseline)

Across 24 controlled qualification rounds on 10 multi-issue FinTech compliance questions (5 development + 5 unseen spanning Reg E, Reg B, Reg F, Reg Z, Reg DD) graded blind by paired Sol High v9 (`RULES-9.md`, `north_star.py`):

| Run | Loop Architecture | Cloud Calls in Loop | Overall Completeness | Paired Checks | `dev_5` | `unseen_5` | Safe Cases | Rework | Fake Cites | Lint Hits |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **R19** | Sol-guided repair (baseline) | 30 | 75.0% (30/40) | 14/20 | 80.0% | 70.0% | 6/10 | 1 | 0 | 3 |
| **R21** | 100% local + authority-blind assembly auto-patch | 0 | 60.0% (24/40) | 11/20 | 70.0% | 50.0% | 5/10 | 1 | 0 | 0 |
| **R22** | **100% local + grounded sub-issue repair only** | **0** | **72.5% (29/40)** | **14/20** | **80.0%** | **65.0%** | **5/10** | **0** | **0** | **0** |
| **R23** | R22 + authority-blind contradiction auto-patch | 0 | 60.0% (24/40) | 11/20 | 55.0% | 65.0% | 3/10 | 3 | 0 | 0 |
| **R24** | R22 + Spotter → Isolated Grounded Verifier | 0 | 72.5% (29/40) | 14/20 | 80.0% | 65.0% | 5/10 | 1 | 0 | 0 |

### Observed Qualification Findings (Design Constraints)
1. **Small focused contexts outperform monolithic packets:** Local `Neutrino-2` accuracy is highest on `< 15k`-char subsection-sliced contexts and degrades above `30k` chars.
2. **Authority-blind checks must never auto-rewrite:** Both R21 (titles-only assembly check) and R23 (memo-only contradiction check) misread valid statutory definitions/exceptions as contradictions and regressed clean memos (`H01`, `H06`).
3. **Isolated grounded verification protected clean memos but has not yet shown net positive repair value:** R24 preserved all 5 previously safe R22 memos (model-classified `19/20` false alarms, slices ranging `1.3k–39.4k` chars), while its single applied repair on `H03` fixed the `¶20` contradiction yet worsened `H03`'s overall effort bucket (`targeted_fix -> rework`). Therefore, **Stage 5 ships advisory-only by default** until a dedicated evaluation proves positive repair value.
4. **Plain-text blocks + quote-safe `LINE <N>:` patches eliminated JSON parse failures:** Structured plain-text `VERDICT:`/`FINDING` outputs and `LINE <N>:` edits at `max_tokens=32768, temp=0.2` produced `0` truncations, `0` parse failures, and `0` lint errors across R21–R24.

---

## 2. Redesigned Hierarchical Authority Schema (All 23 Primary Collections + Manuals)

`corpus/.corpus_index.sqlite` currently indexes **199 Markdown files** (`9,740` chunks + `9,740` FTS5 rows + `9,740` dense vectors) spanning **21 CFR collections across 5 titles**, **2 USC collections (`15_usc_esign`, `15_usc_fcra`)**, and **11 exam manuals**.

A flat `(section, single_letter)` schema with `.2` definition assumptions fails across this corpus because:
- **Title collisions exist:** Both `12 CFR Part 1022` (Reg V) and `31 CFR Part 1022` (BSA MSB) exist.
- **Definitions are not always `.2`:** Definitions live in `§ 1016.3`, `§ 1022.3`, `§ 328.1`, `§ 330.1`, `§ 1010.100`, while `§ 21.2` (security officers) and `§ 328.2` (official signs) are not definitions.
- **Multi-letter and statutory identifiers exist:** `§ 229.2`, `§ 1002.2`, and `§ 1010.100` use `(aa)`+; FCRA uses `15 U.S.C. § 1681a`, `§ 1681m`, `§ 1681s-3`; E-SIGN uses `15 U.S.C. § 7001`.
- **Interpretations are not only Supplement I:** Reg CC uses **Appendix E** commentary and **Appendix F** interpretations.
- **Prefix SQL matching corrupts lookups:** `LIKE '§ 1020.2%'` matches `§ 1020.200`; `LIKE '%1005.1%'` matches `Section 1005.10`.

### Canonical Authority Table (`authorities`)
Build into a temporary SQLite file (`.corpus_index.sqlite.tmp`), validate row counts and boundary invariants across all 23 primary collections, and **atomically rename/swap** into `corpus/.corpus_index.sqlite` (never deleting the active DB before rebuild succeeds).

```sql
CREATE TABLE authorities (
    authority_id          TEXT PRIMARY KEY, -- e.g. "12cfr:1005.17(b)", "15usc:1681m(a)", "12cfr:1005.17#supp-i:17(b)-7"
    source_type           TEXT NOT NULL,    -- 'statute' | 'regulation' | 'official_interpretation' | 'exam_manual' | 'internal_policy'
    title                 TEXT NOT NULL,    -- '12', '15', '16', '17', '31', '47', or '' for manuals
    part                  TEXT NOT NULL,    -- '1005', '229', '1681', etc.
    section               TEXT NOT NULL,    -- exact section token: '1005.17', '1681s-3', '7001'
    paragraph_path        TEXT NOT NULL,    -- '', '(a)', '(aa)', '(b)(1)(iv)', '17(b)-7'
    parent_id             TEXT,             -- FK -> authorities.authority_id
    interpretation_of_id  TEXT,             -- FK -> primary authority_id (supports 1:many section/paragraph/comment links)
    heading               TEXT NOT NULL,
    document_path         TEXT NOT NULL,
    start_line            INTEGER NOT NULL,
    end_line              INTEGER NOT NULL,
    effective_date        TEXT,
    source_hash           TEXT NOT NULL,    -- SHA-256 of body
    is_local_definition   INTEGER NOT NULL DEFAULT 0, -- derived from heading/body ('Definitions'), NOT hardcoded '.2'
    is_prerequisite_scope INTEGER NOT NULL DEFAULT 0, -- derived from heading ('Conditions', 'Scope', 'Coverage', 'Applicability', 'General rule')
    body                  TEXT NOT NULL
);
```

### Explicit 4-Tier Authority Hierarchy
1. **Statutes & Regulations (`statute`, `regulation`):** Controlling legal requirements, subject to scope/applicability.
2. **Official Interpretations (`official_interpretation`):** Linked interpretive authority (`Supplement I`, Reg CC `Appendix E`/`F`) queried via `interpretation_of_id` (plus exact span boundaries, never heading-only matches).
3. **Exam Manuals & Supervisory Guidance (`exam_manual`):** Retrieved in a separate track/bucket and clearly labeled as supervisory expectations—never conflated with binding CFR mandates.
4. **Internal Policies (`internal_policy`):** Institutional controls, clearly distinguished from law.

---

## 3. End-to-End 6-Stage Local Pipeline

### Stage 1: Candidate Discovery → Controlling-Authority Selection (Zero Hardcoded CFR Aliases)
1. **Candidate Discovery (BM25 + Hybrid Vectors, No Hardcoded CFR Synonyms):**
   - Remove hardcoded CFR section numbers from `search_corpus.py`'s `SYNONYMS` table (which violated our zero-hardcoding invariant and degraded `H01` by ranking `§ 1016.8`/`§ 1016.9` ahead of `§ 1005.17`).
   - Run **raw BM25** (and **Hybrid RRF** with local dense embeddings when `CORPUS_EMBED_URL` is available; tested independently in CI) across `statute` + `regulation` (`top_k = 8`) and optionally `exam_manual` (`top_k = 3`).
2. **Controlling-Authority Selection (Noise Filter):**
   - Verified unfiltered Top-5 + 1-hop packets reach `64k–596k` chars across 6–8 sections (`scripts/test_live_retrieval.py`), exceeding the `60k` budget on every case.
   - Insert a lightweight local **Controlling-Authority Selector** (`temp=0.0`, `max_tokens=2048`) that sees **only** the client question + candidate `(authority_id | heading | 1-line preview)` rows and selects the `1–4` truly controlling authorities (plus flags any needed authority absent from the candidates).
3. **Bounded Multi-Section 1-Hop Expansion:**
   - Run 1-hop cross-reference expansion across **every selected controlling authority** (not just rank #1) using a `visited` set, exact `(title, section)` resolution, a hard cap (`<= 2` additions per controlling section), and recording any unresolvable statutory/cross-part references into `unresolved_dependencies[]`.
4. **Deterministic Companion Loading:**
   - For each controlling authority, load its **full** primary section text, its **full** linked `official_interpretation` span (`Supplement I` / `Appendix E` / `F`), and the part's scoped definitions section **only** via `is_local_definition = 1` metadata (never blindly assuming `.2`).

### Stage 1.5: Mandatory Evidence-Sufficiency Gate (Pre-Drafting)
Before any drafting call runs:
- Verify every selected controlling authority loaded full primary text, and—where the corpus has linked official commentary (`Supplement I` / `Appendix E` / `Appendix F`)—full non-heading-only commentary (distinguishing authorities that legitimately have no linked interpretation from failed commentary retrieval).
- Verify total packet size is within configured context budgets (`<= 60k` chars total before subsection slicing; `<= 25k` chars per sub-issue slice).
- If a controlling authority named by the question or selector is absent from `corpus/.corpus_index.sqlite`, explicitly record it in `unresolved_dependencies[]` and mark affected sub-issues `evidence_blocked` rather than letting the drafter guess.

### Stage 2: Intake Decomposition & Deterministic Slicing (`SPLIT-18.md`)
- **Parameters:** `temp = 0.0`, `reasoning_effort = "medium"`, `max_tokens = 4096`, `MAX_ISSUES = 6`.
- **Fail-Closed Validation:**
  - If `parse_plan()` cannot parse valid JSON or valid subsection paths, record `plan_fallback = true` explicitly in `review_coverage[]` (never silently dumping a giant unbudgeted packet).
  - Reject invalid subsection letters instead of silently widening to the entire section; validate multi-letter `(aa)` paths and USC subsections against the `authorities` table.
  - Auto-attach `is_local_definition = 1` and `is_prerequisite_scope = 1` primary rows; enforce per-slice char budget (`<= 25k` chars).

### Stage 3: Parallel Sub-Issue Drafting & Provenance-Preserving Assembly (`DRAFT-17.md`)
- **Parameters:** `temp = 0.2`, `reasoning_effort = "xhigh"`, `max_tokens = 32768`, barrier-free fan-out across `ResilientEndpointPool`.
- **Assembly Safeguards:**
  - Preserve per-issue provenance (`issue_id`, `line_range`, `authority_ids`).
  - Only strip a `## Unavailable Authorities / Limitations` bullet when the exact **subsection** (not merely the parent section) is present in the supplied packet.

### Stage 4: Fail-Closed Grounded Sub-Issue Review & Selective Repair (`REVIEW-21.md`)
- **Parameters:** `temp = 0.2`, `reasoning_effort = "high"`, `max_tokens = 32768`.
- **Fail-Closed Parser Rules (Fixing R21/R24 Parser Gaps):**
  - A review reply stating `VERDICT: NEEDS_FIX` with zero parseable `FINDING` blocks, or an unparseable/truncated reply, MUST return `verdict = "indeterminate"` (flagging `disposition = "incomplete"`), **never** silently `"clean"`.
- **Selective Auto-Repair (`LINE <N>:` Quote-Safe Edits):**
  - Triggers ONLY on grounded sub-issue `unsafe` findings or deterministic lint errors.
  - **Repair Safeguards (Preserved from Legacy `targeted_review.py`):**
    1. Restrict edits to authorized line numbers + draft hash check (no stale edits).
    2. Compare **individual lint errors** (not just lint count equality) so a patch cannot fix one lint error while introducing a new one.
    3. Re-verify modified lines against the sub-issue's sliced authority text; roll back cleanly if verification fails or returns `indeterminate`.

### Stage 5: Contradiction Spotter → Isolated Grounded Verifier (`VERIFY-24.md`) — Advisory by Default
- **Default Mode:** **Read-only advisory** (`stage5_auto_patch = false`) until a dedicated evaluation demonstrates net positive repair value without effort-bucket regressions.
- **Fail-Closed Verifier Rules:**
  - Any unparseable reply or `VERDICT: GENUINE` missing `PROBLEM`/`FIX` MUST return `verdict = "indeterminate"` (surfaced to counsel), **never** silently `"false_alarm"`.
  - Missing `¶N` paragraph references or missing section citations MUST NOT silently expand to the whole memo or all substantive sections; enforce a hard `<= 20k`-char verifier slice cap and mark over-budget candidates `indeterminate`.

### Stage 6: Deterministic Citation Lint & Versioned UI Output Contract
- Separate **citation existence** (`legal_lint.py` + `policy17.check` commentary-hyphen rule) from **substantive support**, **evidence completeness**, and **counsel disposition**.
- **Versioned UI JSON Schema (`schema_version = "2.0"`):**
  ```json
  {
    "schema_version": "2.0",
    "run_id": "uuid",
    "corpus_version": "sha256-of-sqlite",
    "prompt_versions": {"split": "v18", "draft": "v17", "review": "v21", "verify": "v24"},
    "disposition": "ready_for_counsel | needs_review | evidence_blocked | incomplete | failed",
    "memo_markdown": "...",
    "evidence": [
      {"authority_id": "12cfr:1005.8(a)", "source_type": "regulation", "document_path": "...", "start_line": 1, "end_line": 42, "excerpt": "..."}
    ],
    "unresolved_dependencies": [],
    "missing_facts": [],
    "review_coverage": [{"stage": "sub_issue_1", "status": "completed | truncated | skipped | failed | indeterminate"}],
    "repairs": [{"line": 20, "original": "...", "replacement": "...", "reason": "...", "accepted": true, "verified": true}],
    "advisory_notes": [],
    "lint_errors": [],
    "retrieval_diagnostics": {"mode": "bm25 | hybrid", "candidates": [], "selected": [], "hop_added": [], "fallback": false},
    "timings_s": {}
  }
  ```

---

## 4. Security, Pool Config & Privacy

- **Pool Configuration:** `NEUTRINO_POOL="url|slots|api_key,..."` (the optional 3rd pipe-delimited field is the **Bearer API key**, not a model name; model ID is auto-discovered from `/v1/models` or set via env/config). Never commit private IPs or API keys to Git.
- **Query Privacy:** Disable raw client-question logging in `corpus/.search_trace.jsonl` by default (`CORPUS_TRACE=0` default; opt-in via `--trace` for debugging only).
- **Prompt Assets:** Production prompts live in versioned `prompts/` inside the main app (not runtime-imported from `work/hillclimb/rubric-v2/qualification/`).

---

## 5. Phased Legacy Migration & Acceptance Gates

Do **not** delete legacy modules in one shot (`eval_harness.py` and existing test suites still import `reg_pipeline.py`).

| Phase | Action |
|---|---|
| **Phase 1 (Retrieval & Schema)** | Implement hierarchical `authorities` table + atomic temp-DB swap in `search_corpus.py --build`; remove hardcoded CFR synonyms; pass expanded Phase 1 exit tests (`python3.12 scripts/test_live_retrieval.py` at `100%` recall / `>= 95%` substantive commentary length / `0` boundary regressions, plus all-23-collection coverage, USC retrieval, Reg CC Appendix E/F linkage, hybrid retrieval, and multi-section 1-hop expansion from every selected authority). |
| **Phase 2 (Local Engine + Adapter)** | Build `scripts/local_pipeline.py` (preserving exact-source provenance from `evidence_grounding.py`, draft-hash/authorized-edit guards from `targeted_review.py`, and exact-citation lookup from `atomic_review.py`). Expose behind `--engine local` feature flag in `reg_pipeline.py` / `eval_harness.py`. |
| **Phase 3 (End-to-End Parity Gate)** | Run all 10 raw holdout questions end-to-end from SQLite (no pre-loaded CFR numbers) and verify separate pass gates: completeness `>= 72.5%`, safe cases `>= 5/10`, `0` fake citations, `0` lint, `100%` evidence coverage on answered sub-issues, zero regressions on existing test suites. |
| **Phase 4 (UI Cutover & Cleanup)** | Wire RegTest UI to the `schema_version: "2.0"` output contract, flip default engine to `local`, then archive legacy 4-scout code paths. |
