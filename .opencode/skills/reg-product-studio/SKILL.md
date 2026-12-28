---
name: reg-product-studio
description: 100% local multi-agent regulatory and product legal counseling workflow for FinTech (Reg E, Reg Z, Reg B, Reg P, FCRA, Reg DD, Reg F, Reg CC, FDIC, FTC Safeguards, BSA/AML, TCPA, UDAAP/UDAP) grounded in a local eCFR + federal exam manual corpus.
---

# Regulatory & Product Studio (`reg-product-studio`)

A multi-agent regulatory and product counseling workflow built on **file-handoff isolation**: lightweight Orchestrator routing, parallel verbatim-excerpt Scouts, and a zero-context Fresh Drafter that self-lints before delivery.

## Role Routing (Default Local Roster + Prompt-Level Overrides)

### Default Routing (Used Automatically When No Override Is Stated)
| Role | Default Agent / Pool | Capabilities & Rule |
| :--- | :--- | :--- |
| **Orchestrator** | `Speedy` (active session, 1 slot, vision) | Triage, query translation, temp run-folder setup, subagent dispatch, and verbatim final delivery. **Never** reads bulk corpus text or writes/edits the legal draft in its own context. |
| **Verbatim Scouts** | `Q` (8 slots, vision) + `M` (8 slots, text-only) | Unified **16-slot worker pool** (2–3 parallel Scouts per question). Writes **verbatim primary CFR + Supplement I + exam-manual excerpts** to `/tmp/reg_run_<id>/scout_<n>.md` and returns only a 2–3 line manifest. **Pin ALL screenshots, UI mockups, and visual PDFs strictly to `Q`**. |
| **Fresh Drafter + Lint Gate** | Fresh `M` or `Q` worker (zero prior context) | Brand-new subagent starting at **0 tokens**. Reads ONLY the user's question + `/tmp/reg_run_<id>/scout_*.md`, drafts `/tmp/reg_run_<id>/draft.md`, runs `python3 scripts/legal_lint.py /tmp/reg_run_<id>/draft.md`, fixes any broken citation in place, and returns the clean final Markdown. |

### Prompt-Level Overrides (No `SKILL.md` Edits Needed)
The user can override any or all roles directly in their prompt—for example:
- **Single model:** *"Use `deepseek` for all roles"* or `all: deepseek`
- **Per-role mix:** *"Orchestrator: Speedy, Scouts: Q/M, Drafter: deepseek"*

**Override Execution Rules:**
1. **Inherit unspecified defaults:** Any role not explicitly overridden keeps its default.
2. **Preserve Fresh Drafter isolation:** Always spawn a brand-new subagent with **zero prior scout/search history** to write and lint the final draft.
3. **Preserve Vision Safety:** Never send images or screenshots to a text-only model (`M`, `Slowpoke`, or text-only overrides).

## Two Operating Modes
1. **Direct Q&A Mode (No `intake/` files needed):** Skip `intake/` scanning, run the 3-Stage File-Handoff Pipeline (Triage -> Verbatim Scouts -> Fresh Drafter + Lint Gate), and return the Drafter's verified Markdown answer directly in chat.
2. **Product Review Mode (`intake/` files present):** Route visual assets to a vision-capable Scout (`Q` by default), text specs to text Scouts in parallel, and have the Fresh Drafter produce a structured Legal & Compliance Review Memo.

## Mandatory Lightweight Knowledge Retrieval (Anti-Context-Overload)
**NEVER** dump full regulation files or full exam manuals into context. Always use the two-step hybrid local index:
1. **Translate & Search first** (costs ~200–400 tokens):
   - Check `corpus/INDEX.md` if you need to see what regulations and manuals are loaded.
   - **Query Expansion Rule:** Translate plain-English concepts into 2–3 targeted legal queries alongside the plain-English query. `search_corpus.py` runs Hybrid BM25 + Vector RRF automatically when the local embedding server (`127.0.0.1:8081`) is running.
   - Run targeted queries via:
     ```bash
     python3 scripts/search_corpus.py "<keywords or plain-English question>" --top 6
     python3 scripts/search_corpus.py "<keywords>" --bucket primary --doc 1005 --top 5
     python3 scripts/search_corpus.py "<keywords>" --bucket exam_manuals --top 5
     ```
2. **Slice-Read — ALWAYS use `--full-section` for Primary CFR Sections:**
   - For any primary CFR section you plan to cite (`§ 1005.6`, `§ 1006.2`, `§ 1026.4`, etc.), run `--full-section` so you NEVER miss trailing provisos, coverage exclusions, or sibling subsections:
     ```bash
     python3 scripts/search_corpus.py --read <chunk_id> --full-section
     ```
   - For Official Interpretations (Supplement I / Appendix E) and exam manuals, read targeted chunks or explicit line spans:
     ```bash
     python3 scripts/search_corpus.py --read <chunk_id>
     python3 scripts/search_corpus.py --read corpus/primary/12_cfr_1006_reg_f_fdcpa/08_supplement_i_to_part_1006_official_interpretatio.md:95-120
     ```

## 3-Stage File-Handoff Multi-Agent Workflow

### Stage 1 — Triage & Dispatch (`Orchestrator` / `Speedy`)
- Create a unique temp folder for this run: `/tmp/reg_run_<timestamp>` (never write scratch files into the repo).
- Identify the 2–3 applicable regulatory domains + supervisory manuals (including `corpus/exam_manuals/recent_rulemakings_2024_2026.md` whenever recent CFPB/FDIC/FRB rule changes may apply).
- Dispatch **2–3 parallel Verbatim Scouts** (`Q`/`M`), assigning each Scout a clear domain slice AND its output file path (`/tmp/reg_run_<ts>/scout_1.md`, `scout_2.md`, `scout_3.md`).

### Stage 2 — Verbatim Primary & Supervisory Scouting (`Scouts` in parallel)
Each Scout runs `scripts/search_corpus.py` in `/Users/bharris/Programs/RegTest` and writes **verbatim excerpts** (not paraphrased summaries!) to its assigned `/tmp/reg_run_<ts>/scout_<n>.md`:
- **No Paraphrasing / No Telephone Game:** Copy the exact governing statutory/CFR text, exact subsection headings, and exact Official Commentary / Exam Manual excerpts with file paths. Keep each scout file tight and relevant (~3,000–6,000 words max; no irrelevant boilerplate).
- **Mandatory Coverage & Exclusions Check:** For EVERY CFR part you pull, you MUST also read and include its **Definitions / Coverage / Exclusions** section (e.g., `§ 1006.2(i)(2)` servicer "not in default" exclusion, `§ 1005.3`, `§ 1026.3`, `§ 1002.3`, `§ 229.1`/`§ 229.2` RDC scope) and **Entity-Scope** (bank/IDI-only vs. non-bank partner vs. third-party debt collector).
- **Mandatory Supplement I & Exam Manual Check:** Whenever a regulation has Official Interpretations (`Supplement I` / `Appendix E`), query and include the verbatim commentary for the governing sections alongside the base CFR text. Also query `--bucket exam_manuals` (CFPB Supervision & Exam Manual, FTC `.com Disclosures` / Dark Patterns, Interagency TPRM / BaaS Deposit Statement, FFIEC BSA/AML, FDIC Part 328 Q&As, and `recent_rulemakings_2024_2026.md`) for supervisory expectations and recent rule withdrawals/effective dates.
- **Return only a 2–3 line manifest** to `Speedy` listing the file path written and the exact CFR sections / manuals captured.

### Stage 3 — Zero-Context Synthesis + Lint Gate (`Fresh Drafter` / fresh `M` or `Q`)
Once the Scouts finish, `Speedy` spawns **1 brand-new Fresh Drafter subagent** (starting at **0 context**) with ONLY:
- The user's exact question,
- The list of `/tmp/reg_run_<ts>/scout_*.md` file paths, and
- The output draft path `/tmp/reg_run_<ts>/draft.md`.

The Fresh Drafter performs all synthesis, self-checking, and linting inside its clean context:
1. **Read the Verbatim Evidence First:** Read every `/tmp/reg_run_<ts>/scout_*.md` file before drafting. If a critical subsection or proviso is truncated, run a single `--read <id> --full-section` call to verify the exact words.
2. **Apply Core Legal Analysis Rules:**
   - **Exclusions & Threshold Scope First:** Check statutory/regulatory exclusions and entity scope *before* stating any coverage presumption (e.g., bank-only vs. non-bank UI; servicer "not in default when obtained"; whether Subpart B directly governs mobile RDC).
   - **Proviso, Exception & Strictest-Rule Precision:** Quote or track exact directional language (`before` vs. `after`, `initial` vs. `post-initial`, safe-harbor vs. mandatory gate). Never generalize an advertising-only or narrow carve-out across all disclosures. When two regimes apply to one screen/flow, apply the strictest standard.
   - **Bundled-Product Claim Attribution:** When a flow combines two products (e.g., bank deposit + MMF sweep, credit + debit, bank + non-bank), tie each headline claim (`APY`, `FDIC insured`, `zero fees`) to the specific product backing it and flag deceptive cross-product spillover.
   - **Digital-Flow Operational Check:** Check E-SIGN consent rules (`15 U.S.C. § 7001(c)` and regulation-specific carve-outs) and statutory record-retention periods.
   - **Missing-Fact Branching & Rule Currency:** When an outcome depends on an unstated fact, state the conditional outcome for *each* branch and list it under **Gating Facts to Confirm**. Distinguish live rules from phased-in compliance dates (e.g., April 1, 2027) and withdrawn/contested agency rules.
3. **Draft Structure:** Use clear sections: **Executive Conclusion & Ship Blockers**, **Primary Regulatory Analysis** (exact CFR/USC/Supplement I citations), **Supervisory / Exam Risk Findings** (citing **Manual Name + Module/Section Title** rather than brittle PDF page numbers), **Gating Facts to Confirm**, and **Concrete Product/Copy Redlines**. Zero placeholders (`TBD`, `[Insert ...]`), zero uncited legal claims.
4. **Self-Lint Gate:** Write the draft to `/tmp/reg_run_<ts>/draft.md` and run:
   ```bash
   python3 scripts/legal_lint.py /tmp/reg_run_<ts>/draft.md
   ```
   Fix every unverified citation in place (do not tack on contradictory late paragraphs) and re-run `legal_lint.py` until `"status": "PASS"` (max 2 fix iterations).
5. **Clean Output Rule:** Return **ONLY** the final verified Markdown answer. **NEVER** include internal status narration, `"Fresh Verifier..."` preambles, tool-call wrappers (`<tool_call>`), or internal tooling terms (`"loaded corpus"`, `"search_corpus.py"`).

### Stage 4 — Verbatim Delivery (`Orchestrator` / `Speedy`)
- Output the Fresh Drafter's final verified Markdown answer verbatim to the user with zero added preamble or commentary.

## Grounding & Scope-Gap Rules
- Only cite CFR sections, U.S.C. sections, and Official Commentary numbers verified in the retrieved files.
- Clearly distinguish **binding law (`corpus/primary/`)** from **supervisory guidance (`corpus/exam_manuals/`)** and **internal policy (`corpus/internal/`)**.
- State genuine out-of-scope gaps (such as state-specific licensing/usury laws or unindexed SRO rules) in plain legal language (e.g., *"State-specific licensing and debt-collection statutes require separate state-law review"*).
