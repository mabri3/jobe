# RegTest — Local FinTech Regulatory & Product Studio

A 100% local multi-agent regulatory research and product counseling workspace for OpenCode (`Speedy`, `Q`, `M`, `Slowpoke`), grounded in official eCFR regulations, federal examination manuals, and a hybrid keyword + semantic search index.

## Repository Map

- `corpus/primary/` — 13 FinTech eCFR parts (130 subpart-split Markdown files: Reg E, Z, B, P, V/FCRA, DD, F, CC, FDIC Part 330, FTC Safeguards, BSA Parts 1010/1020/1022)
- `corpus/exam_manuals/` — Federal supervisory & exam manuals (CFPB Supervision & Examination Manual, Interagency Third-Party Risk Management Guidance, FTC `.com Disclosures`, FTC Dark Patterns Report, FFIEC BSA/AML CIP/CDD/OFAC/ACH)
- `corpus/internal/` — Drop your own company policies, bank-partner requirements, or prior legal memos here
- `corpus/INDEX.md` — Compact (~2 KB) catalog of every indexed regulation and manual
- `corpus/.corpus_index.sqlite` — Lightweight SQLite FTS5 + `float16` vector index (4,142 chunks)
- `intake/` — Drop product specs, PRDs, UX flows, marketing copy, or screenshots here for full product reviews
- `scripts/` — Local tooling for fetching regulations, converting PDFs, hybrid searching, and deterministic citation linting
- `.opencode/skills/reg-product-studio/SKILL.md` — Project-local OpenCode skill (auto-discovered when launching OpenCode inside `RegTest`)
- `.local_embed/` — Self-contained Apple Silicon `llama-server` + `nomic-embed-text-v1.5.Q8_0.gguf` (146 MB)
- `SAMPLE_BENCHMARK_QUESTIONS.md` — 5 FinTech calibration prompts with grading rubrics

## Quick Start: Two Ways to Use It

### 1. Direct Q&A Mode (No `intake/` Files Needed)
Use this for fast regulatory questions or ad-hoc product counseling:
1. *(Optional, recommended for semantic recall)* Start the local embedding server in a background terminal tab:
   ```bash
   ./scripts/start_embed_server.sh
   ```
2. Launch OpenCode inside `/Users/bharris/Programs/RegTest` and invoke `reg-product-studio`.
3. Ask your question directly in chat (plain English or legal terms). `Speedy` translates your question into targeted queries, dispatches parallel scouts across `Q` + `M`, runs an Examiner red-team check against `corpus/exam_manuals/`, verifies citations, and answers in chat.

### 2. Full Product / UX Review Mode (`intake/`)
Use this when reviewing a PRD, feature flow, onboarding screens, fee disclosures, or marketing copy:
1. Drop your files (`.md`, `.txt`, `.png`, `.jpg`, `.pdf`) into `intake/`.
   - If you drop a large text-heavy PDF into `intake/`, convert it to Markdown first so agents don't overload context:
     ```bash
     python3 scripts/pdf_to_md.py intake/your_spec.pdf --out intake
     ```
   - Keep UI screenshots and visual disclosure mockups as images—`Speedy` will pin them exclusively to `Q` (vision) and cross-check them against FTC `.com Disclosures` and the Dark Patterns Report.
2. Invoke `reg-product-studio` in OpenCode and ask for a full regulatory & product review of `intake/`.
3. The workflow runs all 5 stages and enforces the deterministic Objective Gate (`scripts/legal_lint.py`) before delivering the final memo.

## Hybrid Search: Option 1 vs. Option 2

Your corpus has 168 Markdown files (~4,142 section chunks). Agents never bulk-read regulation files; they run a two-step lookup through `scripts/search_corpus.py`:

- **Option 1 — Always-On (Zero Extra RAM/Setup):** Stopword stripping + OR-ranked SQLite FTS5 BM25 + a built-in FinTech plain-English → legal synonym map + `Speedy` query translation. Works even when the embedding server is off.
- **Option 2 — True Hybrid Semantic + Keyword (Reciprocal Rank Fusion):** When `./scripts/start_embed_server.sh` is running on port `8081` (~200 MB RAM on Apple Silicon Metal), `search_corpus.py` automatically embeds the query via `nomic-embed-text-v1.5`, fuses dense vector cosine similarity with BM25 via RRF, and gracefully falls back to Option 1 if port `8081` is offline.

### Search & Read Commands
```bash
# Plain-English or legal query across the entire corpus
python3 scripts/search_corpus.py "the reason I didn't get the loan" --top 5

# Restrict to primary regulations (eCFR) or exam manuals
python3 scripts/search_corpus.py "provisional credit 10 business days" --bucket primary --doc 1005 --top 5
python3 scripts/search_corpus.py "clear and conspicuous hyperlink proximity" --bucket exam_manuals --top 5

# Read only the exact matching section chunk (by ID or line range)
python3 scripts/search_corpus.py --read 20
python3 scripts/search_corpus.py --read corpus/primary/12_cfr_1002_reg_b_ecoa/01_subpart_a_general.md:353-388
```

## When to Use Each Script

| Task | Command | When to Run It |
| :--- | :--- | :--- |
| **Start local embedding server** | `./scripts/start_embed_server.sh` | Leave running in a terminal tab whenever you want Option 2 Hybrid vector search active (uses Metal GPU). |
| **Refresh all 13 FinTech eCFR parts** | `python3 scripts/fetch_ecfr.py --preset fintech` | Monthly/quarterly, or after a major CFPB/FinCEN final rule takes effect. Follow with a `--build` reindex. |
| **Add a new eCFR part** | `python3 scripts/fetch_ecfr.py 12:1024` | Anytime you need another CFR Title:Part (e.g., RESPA `12:1024`). |
| **Convert PDFs to Markdown** | `python3 scripts/pdf_to_md.py corpus/internal --archive --reindex` | Anytime you drop new PDFs (policies, exam manuals, bank partner docs, enforcement orders) into `corpus/`. Moves originals to `_raw_pdfs/` and rebuilds the index. |
| **Rebuild BM25-only index** | `python3 scripts/search_corpus.py --build` | Fast (~1 sec) index rebuild after editing/adding Markdown files without running the embedding server. |
| **Rebuild Hybrid (BM25 + Vector) index** | `./scripts/start_embed_server.sh` then `python3 scripts/search_corpus.py --build --embed-url "$CORPUS_EMBED_URL"` | After adding new regulations/manuals when you want vectors updated too (takes ~15–20 sec on Apple Silicon Metal). |
| **Run Objective Gate citation linter** | `python3 scripts/legal_lint.py path/to/memo.md` | Automatically run by Stage 5 of `reg-product-studio` (or run manually) to catch placeholders, missing CFR citations, or malformed sections. |

## Hardware & Agent Routing Reference (Default + Chat Overrides)

Configured in `.opencode/skills/reg-product-studio/SKILL.md`. By default, `reg-product-studio` uses your local Qwen4 pool:
- **Orchestrator (`Speedy`, 1 slot, vision):** Triage, query translation, synthesis, and running deterministic scripts.
- **Scouts (`Q` 8 slots vision + `M` 8 slots text-only):** Unified **16-slot text worker pool**; all screenshots/UI mockups pinned strictly to `Q`.
- **Examiner (`Q` or `M`):** Supervisory red-team cross-checking `corpus/exam_manuals/`.
- **Fresh Verifier (fresh `M`, `Slowpoke` overflow):** Zero-history 4-Check Adversarial Audit.

**Overriding Models Directly in Chat (No `SKILL.md` Edits Needed):**
- **All 4 roles on one model:** `Use reg-product-studio (all: deepseek): <your question>` *(select `deepseek` as your active OpenCode session model if you want it as Orchestrator too)*
- **Mix and match per role:** `Use reg-product-studio (examiner: deepseek, verifier: deepseek): <your question>` *(any role you omit inherits its default)*

## Observability & Eval Logs

- `corpus/.search_trace.jsonl` — Logs every `search_corpus.py` query, mode (`hybrid-rrf` vs. `bm25-only`), and `bm25_rank` / `vec_rank` hits.
- `corpus/.lint_trace.jsonl` — Logs every `legal_lint.py` run (including `Speedy`'s `--stdin` self-lint checks); `eval_harness.py` surfaces caught self-fixes right in `evals/runs/<timestamp>/scoreboard.md` (e.g., `PASS (1 self-fix)`).

## First Calibration Test

Pick any prompt from `SAMPLE_BENCHMARK_QUESTIONS.md` (for example, Prompt 1 on Reg E unauthorized EFT error resolution + provisional credit timelines) and run it through OpenCode with `reg-product-studio` to verify end-to-end retrieval, Examiner cross-checks, and citation linting.
