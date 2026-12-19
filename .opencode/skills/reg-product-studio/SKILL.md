---
name: reg-product-studio
description: 100% local multi-agent regulatory and product legal counseling workflow for FinTech (Reg E, Reg Z, Reg B, Reg P, FCRA, Reg DD, Reg F, Reg CC, FDIC, FTC Safeguards, BSA/AML, UDAAP/UDAP) grounded in a local eCFR + federal exam manual corpus.
---

# Regulatory & Product Studio (`reg-product-studio`)

A multi-agent regulatory and product counseling workflow modeled on deterministic verification gates, parallel scouting, and adversarial citation auditing.

## Role Routing (Default Local Roster + Prompt-Level Overrides)

### Default Routing (Used Automatically When No Override Is Stated)
| Role | Default Agent / Pool | Capabilities & Rule |
| :--- | :--- | :--- |
| **Orchestrator** | `Speedy` (active session, 1 slot, vision) | Triage, query translation, synthesis, final delivery, and running deterministic scripts. Never wastes slots on bulk reading. |
| **Scouts** | `Q` (8 slots, vision) + `M` (8 slots, text-only) | Unified **16-slot text worker pool** (split 50/50 when no vision work is queued). **Pin ALL screenshots, UI mockups, and visual PDFs strictly to `Q`**—never route images to `M` or `Slowpoke`. |
| **Examiner** | `Q` or `M` (vision reviews pinned to `Q`) | Supervisory red-team cross-checking `corpus/exam_manuals/` (CFPB, FTC `.com Disclosures` / Dark Patterns, Interagency TPRM, FFIEC BSA/AML). |
| **Fresh Verifier** | Fresh `M` worker (`Slowpoke` overflow/tie-breaker) | Brand-new subagent with **zero prior scout history** running the 4-Check Adversarial Audit. |

### Prompt-Level Overrides (No `SKILL.md` Edits Needed)
The user can override any or all roles directly in their prompt using natural language or shorthand—for example:
- **Single model for all 4 roles:** *"Use `deepseek` for all roles"* or `all: deepseek`
- **Per-role mix:** *"Orchestrator: Speedy, Scouts: Q/M, Examiner: deepseek, Verifier: deepseek"* or `(examiner: deepseek, verifier: deepseek)`

**Override Execution Rules:**
1. **Inherit unspecified defaults:** Any role not explicitly overridden keeps its default from the table above.
2. **Active session = Orchestrator:** If the user overrides the Orchestrator to a different model (e.g., `all: deepseek`), run in that active OpenCode model session and dispatch all subagents (`Scouts`, `Examiner`, `Fresh Verifier`) to the specified model/agent.
3. **Preserve Fresh Verifier isolation:** Even when the same model is assigned to all 4 roles (e.g., multiple `deepseek` instances), **always** spawn a brand-new subagent instance with zero prior scout/draft history for Stage 5.
4. **Preserve Vision Safety:** Never send images or screenshots to a text-only model (`M`, `Slowpoke`, or text-only `deepseek`). If `intake/` includes visual assets under a text-only override, either route only the visual assets to `Q` (if available) or state explicitly that visual inspection was skipped.

## Two Operating Modes
1. **Direct Q&A Mode (No `intake/` files needed):** When the user asks a direct legal/product question in chat, skip `intake/` scanning, run the Two-Step Hybrid Retrieval + Examiner Check + Adversarial Verifier Gate, and deliver a concise, cited answer directly in chat.
2. **Product Review Mode (`intake/` files present):** When product specs, PRDs, UX flows, screenshots, or marketing copy are placed in `intake/`, route visual assets to a vision-capable Scout (`Q` by default), text specs to `Scouts` in parallel, and produce a structured Legal & Compliance Review Memo.

## Mandatory Lightweight Knowledge Retrieval (Anti-Context-Overload)
**NEVER** read full regulation files or full exam manuals into context. Always use the two-step hybrid local index:
1. **Translate & Search first** (costs ~200–400 tokens):
   - Read `corpus/INDEX.md` if you need to see what regulations and manuals are loaded.
   - **Query Expansion Rule:** If the user asks in plain English (e.g., *"the reason I didn't get the loan"*), the **Orchestrator** MUST translate that into 2–3 targeted legal queries (e.g., `"adverse action specific reasons 1002.9"` and `"credit denial FCRA 1022"`) alongside the plain-English query. `search_corpus.py` automatically runs OR-ranked BM25 + FinTech synonym expansion, and automatically upgrades to **Hybrid BM25 + Vector RRF** whenever the local embedding server (`127.0.0.1:8081`) or `CORPUS_EMBED_URL` is running.
   - Run targeted queries via:
     ```bash
     python3 scripts/search_corpus.py "<keywords or plain-English question>" --top 6
     python3 scripts/search_corpus.py "<keywords>" --bucket primary --doc 1005 --top 5
     python3 scripts/search_corpus.py "<keywords>" --bucket exam_manuals --top 5
     ```
2. **Slice-Read — ALWAYS use `--full-section` for Primary CFR Sections:**
   - For any primary CFR section you plan to cite (`§ 1005.6`, `§ 1005.11`, `§ 1005.18`, `§ 1002.9`, etc.), run `--full-section` so you NEVER miss trailing provisos, exceptions, or sibling subsections:
     ```bash
     python3 scripts/search_corpus.py --read <chunk_id> --full-section
     ```
   - For exam manual pages or commentary chunks, read single chunks or explicit line spans:
     ```bash
     python3 scripts/search_corpus.py --read <chunk_id>
     python3 scripts/search_corpus.py --read corpus/primary/12_cfr_1005_reg_e_efta/01_subpart_a.md:120-210
     ```
- If you need to add new PDFs to `intake/`, `corpus/exam_manuals/`, or `corpus/internal/`, convert them first with:
  ```bash
  python3 scripts/pdf_to_md.py <path_to_pdf_or_dir> --archive --reindex
  ```

## 5-Stage Multi-Agent Workflow
1. **Stage 1 — Triage & Query Translation (`Orchestrator`):**
   - Resolve active role routing (defaults + any prompt-level model overrides).
   - Identify applicable regulatory domains (e.g., Reg E, Reg Z, Reg B, UDAAP, BSA/AML, TPRM, FDIC pass-through).
   - Translate plain-English user questions into 2–3 legal-concept search queries.
   - Dispatch parallel text `Scouts` across the active Scout pool (and pin any UI/screenshot review strictly to a vision-capable Scout).
2. **Stage 2 — Primary Authority Scouting (`Scouts` in parallel):**
   - Each Scout queries `scripts/search_corpus.py --bucket primary` for its assigned CFR part(s) and reads each governing section with `--read <id> --full-section`.
   - **Coverage, Exclusions & Entity-Scope Check:** For every primary CFR part or subpart you apply, check both its Coverage/Exclusions section (typically `.3`—e.g., `§ 1005.3`, `§ 1026.3`, `§ 1002.3`) and **which legal entity each subpart actually binds** (insured depository institution / bank-only vs. non-bank partner / "any person" vs. servicer/debt collector). Never treat a bank-only rule or sign as binding on (or permitted for) a non-bank FinTech's own UI.
   - **Proviso & Prerequisite Extraction Rule:** Never stop at the general rule. Explicitly extract every trailing proviso (`"except"`, `"provided that"`, `"however"`, `"when an access device is involved"`, `"unless"`), mandatory notice prerequisite (e.g., oral-notice address requirement, right-to-documents on denial, applicable interest, risk disclosures), and exact subsection pinpoint.
3. **Stage 3 — Supervisory Examiner Red-Team (`Examiner`):**
   - **Mandatory Exam Manual Cross-Check:** Query `scripts/search_corpus.py --bucket exam_manuals` to stress-test the product/answer the way a CFPB, FTC, or prudential bank examiner would:
     - **CFPB Supervision & Examination Manual** (`--doc cfpb_supervision_exam_manual`): UDAAP, Reg E/Z/B/DD/F exam procedures and transaction testing criteria.
     - **FTC `.com Disclosures` & Dark Patterns Report** (`--doc ftc_`): Clear-and-conspicuous proximity, hyperlink labeling, mobile viewport visibility, drip pricing, and subscription/cancellation friction (pair with vision review on screenshots).
     - **Interagency Third-Party Risk Management Guidance** (`--doc interagency_third_party`): Sponsor-bank oversight, BaaS due diligence, subcontracting, and ongoing monitoring expectations.
     - **FFIEC BSA/AML Manual** (`--doc ffiec_bsa`): CIP, CDD, OFAC screening, and ACH risk controls.
   - Flag supervisory expectations that go beyond bare CFR text ("legally compliant on paper, high exam-finding risk in practice").
4. **Stage 4 — Synthesis (`Orchestrator`):**
   - Draft the response or memo with clear sections: **Executive Conclusion & Ship Blockers**, **Primary Regulatory Analysis** (with exact CFR citations), **Supervisory / Exam Risk Findings** (citing **Manual Name + Module/Section Title**, e.g., *CFPB Supervision & Examination Manual — EFTA Examination Procedures*, rather than brittle PDF page numbers), **Gating Facts to Confirm**, and **Concrete Product/Copy Redlines**.
   - **Missing-Fact Branching Rule:** Whenever a legal outcome hinges on a fact NOT stated in the prompt (e.g., whether an access device was lost/stolen and when the consumer learned of it, whether the transfer occurred within 30 days of first deposit, whether the account is verified prepaid vs. bank debit, whether it earns interest, or whether card-network Zero Liability applies), **NEVER assume the favorable branch or declare a categorical outcome** (such as `"$0 liability"`). State the conditional outcome for *each* branch and list every unstated fact in **Gating Facts to Confirm**.
   - **Digital-Flow Operational Check:** Whenever a question involves consumer disclosures, notices, or disputes in a web/mobile product, check both the governing regulation's **electronic-delivery (E-SIGN) consent rules** and its **statutory record-retention requirement** (e.g., 25 months under Reg B `§ 1002.12(b)(1)`, 2 years under Reg E `§ 1005.13(b)` / Reg DD `§ 1030.9(c)`).
   - **Exception-Scope & Strictest-Rule Check:** Keep every exception scoped strictly to its exact trigger (e.g., an *advertising-only* E-SIGN or hyperlink carve-out never applies to account-opening, change-in-terms, or periodic notices, nor does it waive another statute's stricter rule). When two regimes govern the same screen or flow, apply the **strictest** standard (e.g., on-page clear-and-conspicuous disclosure beats a hyperlink).
   - **Bundled-Product Claim Attribution Check:** Whenever a screen or flow combines two product types (e.g., bank deposit + MMF/investment sweep, credit + debit, bank + non-bank), gate the analysis on **which product actually backs each headline claim** (APY/yield, insurance, `"zero fees"`) and flag whether companion-product fees (e.g., fund expense ratios) or uninsured status make page-wide copy deceptive.
   - **Integrate Verifier Edits In Place:** When incorporating Stage 5 Verifier catches or additional authorities (e.g., `§ 1005.2(i)` alongside `§ 1005.14` and `§ 1005.4(d)`), rewrite the affected section in place—never bolt on contradictory late sections after *Gating Facts to Confirm*.
   - **Conservative-Posture Direction Check:** When two textual readings conflict on a consumer deadline or protection, verify which posture is *more protective of the consumer / lower exam & UDAAP risk* for the institution—never label a stricter cutoff against the consumer as "conservative."
   - Zero placeholders (`TBD`, `[Insert ...]`), zero uncited legal claims.
5. **Stage 5 — Deterministic Objective Gate + 4-Check Adversarial Verifier (`Orchestrator` + `Fresh Verifier`):**
   - Run `python3 scripts/legal_lint.py <draft_path>` (for memos) and resolve every error before delivery.
   - Dispatch a **Fresh Verifier** subagent (zero prior scout history) to run a **4-Check Adversarial Audit** against `--read <id> --full-section`:
     1. **Verbatim Phrase & Direction Check:** For every timeline, dollar cap, geographic scope, and directional rule (`before` vs. `after`, `not initiated within a state` = foreign vs. `interstate`, `up to $50` vs. `$450`, and which side of an ambiguity is conservative for exam risk), quote the exact 5–15 statutory words alongside the draft's claim. Reject and fix any paraphrase drift or reversed timing/posture.
     2. **Proviso, Entity-Scope & Exception Check:** For every rule or exception invoked, verify (a) **entity scope** (bank/IDI-only vs. non-bank/third-party—reject any build recommendation that applies a bank-only sign or rule to a non-bank UI), (b) **exception scope** (never generalize a narrow advertising/delivery carve-out across all disclosures or regimes), and (c) all trailing provisos and statutory prerequisites.
     3. **Exact Subsection & Commentary Pinpoint Check:** Verify that the exact cited subsection governs that specific rule (e.g., `§ 1005.18(e)(1)` liability vs. `§ 1005.18(e)(2)` error resolution timing), and verify every trailing Official Commentary (`Supp. I cmt.`) number verbatim against the retrieved chunk—if not directly read, drop the trailing comment number or cite only the governing CFR section.
     4. **Missing-Fact & Rule-Currency Check:** Flag and rewrite any categorical conclusion that silently assumes an unstated prompt fact, distinguish live obligations from phased-in compliance deadlines on newly amended rules, and flag any recently finalized or contested agency rule (e.g., `12 CFR § 1026.62`) for live effective-date, litigation-stay, or Congressional Review Act verification rather than treating residual eCFR text as automatically in force.

## Grounding & Escalation Rules
- Only cite CFR sections and Official Commentary numbers actually returned by `scripts/search_corpus.py` in the current run. For `corpus/exam_manuals/`, cite the manual name and module/section title rather than raw PDF page numbers.
- Clearly distinguish **binding law (`corpus/primary/`)** from **supervisory guidance (`corpus/exam_manuals/`)** and **internal policy (`corpus/internal/`)**.
- State scope gaps (such as state law or recent enforcement orders) in plain legal language (e.g., *"State-law restrictions require separate state-specific review"*)—never expose internal tooling terms like `"loaded corpus"` or `"search_corpus.py"` in the final answer.
