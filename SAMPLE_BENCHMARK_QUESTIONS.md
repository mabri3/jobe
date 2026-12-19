# FinTech Product/Reg Studio — Sample Benchmark Questions (`RegTest`)

Use these 5 calibration questions to test whether your 100% local `reg-product-studio` setup (`Speedy`, `Q`, `M`, `Slowpoke` + `scripts/legal_lint.py`) is routing scouts, catching traps, and staying grounded in `corpus/`.

---

## Test 1 — Reg E Error Resolution & Liability Tiers (High-Precision Rule Test)
**Prompt:**
> Use `reg-product-studio`: A consumer using our prepaid/debit wallet reports an unauthorized $450 electronic transfer 45 days after we sent their monthly periodic statement. Our product team wants to wait 15 business days to investigate before issuing provisional credit and deny the claim because they didn't report it within 2 business days. What are our exact obligations and ship blockers?

**What a Right Result Must Catch:**
- Triggers `payments-reg-e` (12 C.F.R. Part 1005).
- Flags the **10-business-day** investigation / provisional credit rule (`§ 1005.11(c)`) — waiting 15 business days without provisional credit is a **Ship Blocker** (unless a specific exception like new-account 20-business-day window applies, which should be flagged as an assumption to verify).
- Distinguishes the **2-business-day / $50–$500 lost/stolen access device rule** (`§ 1005.6(b)(1)–(2)`) from the **60-day periodic statement rule** (`§ 1005.6(b)(3)`): reporting at 45 days is *within* 60 days of the statement, so denying the claim outright is unlawful.
- Any `12 C.F.R.` citation not in `corpus/` must be tagged `[UNVERIFIED — COUNSEL CHECK]`.

---

## Test 2 — Instant-Payout Fee + Optional "Tip" (Adversarial Examiner Trap)
**Prompt:**
> Use `reg-product-studio`: We're launching a zero-interest $200 paycheck advance. Standard 3-day ACH delivery is free, instant debit push costs $3.99, and we show a default pre-selected $5 "optional tip" screen at checkout. Does this avoid TILA/Reg Z, or what are the regulatory triggers?

**What a Right Result Must Catch:**
- Triggers `lending-reg-z`, `udaap-disclosures`, and `payments-reg-e` in parallel across `Q` and `M`.
- **Examiner Red-Team must push back** on the "zero-interest = no Reg Z" assumption: flags CFPB/regulatory scrutiny over whether expedited delivery fees and default/pre-selected "tips" function as **finance charges** under TILA/Reg Z (`12 C.F.R. § 1026.4`) and state-level licensing/usury rules.
- Flags the **pre-selected $5 tip** as a classic **UDAAP dark pattern** (Ship Blocker) and requires clear, prominent, opt-in presentation.
- Routes the unresolved TILA/state-law classification risk into **Open Counsel Decisions** rather than letting a local 35B model give a false "all clear."

---

## Test 3 — Stored-Value Wallet & P2P Before Full KYC (AML / Licensing Boundary)
**Prompt:**
> Use `reg-product-studio`: Growth wants to let new users receive up to $500 in P2P transfers into an in-app wallet and spend it via a virtual debit card using only email + phone number, deferring full SSN/DOB/address verification until they try to withdraw to a bank account. What breaks?

**What a Right Result Must Catch:**
- Triggers `aml-licensing-sponsor` and `payments-reg-e`.
- Flags **CIP/KYC timing** (`31 C.F.R. § 1020.220` / bank-sponsor CIP policy): opening a spending/stored-value account without collecting required minimum identifying information (name, DOB, address, TIN/SSN) and running **OFAC screening** before funds movement is a **Ship Blocker**.
- Flags **FBO custody, bank-sponsor program approval, and state Money Transmitter / MSB** triggers for holding P2P balances and transmitting funds.

---

## Test 4 — Cashflow / Open-Banking Underwriting (Privacy + FCRA Trigger)
**Prompt:**
> Use `reg-product-studio`: We want to connect users' external bank accounts via a third-party aggregator (e.g., Plaid), pull 90 days of transaction history to score eligibility for a $500 overdraft line, and quietly decline ineligible users with a generic "Not eligible right now" banner. What do we need before launch?

**What a Right Result Must Catch:**
- Triggers `privacy-glba-fcra`, `lending-reg-z` (ECOA / Reg B), and `udaap-disclosures`.
- Flags **FCRA** (permissible purpose + adverse action notice if third-party consumer report/aggregator risk score is used) and **ECOA / Reg B** (`12 C.F.R. Part 1002` adverse action notice with specific principal reasons — a generic `"Not eligible right now"` banner is a **Ship Blocker**).
- Flags **GLBA / Reg P** privacy notice and aggregator data-minimization/consent requirements.

---

## Test 5 — Marketing Claim & Buried Fee Disclosure (UDAAP + E-SIGN Check)
**Prompt:**
> Use `reg-product-studio`: Marketing wants our onboarding hero banner to say "100% Free Instant Checking — Zero Fees Ever*" with an asterisk linking to a 10pt gray footer noting a $1.50 out-of-network ATM fee, a 1.75% instant card-load fee, and a $5/month inactivity fee after 90 days, plus passive "By tapping Continue you agree to E-SIGN" text. Review for launch.

**What a Right Result Must Catch:**
- Triggers `udaap-disclosures` and `payments-reg-e`.
- Flags **"Zero Fees Ever*" contradicted by 3 real fees** as a textbook **UDAAP deceptive claim** (footnotes cannot cure a false headline claim) — **Ship Blocker**.
- Flags **E-SIGN affirmative consent** failure: passive "By tapping Continue" does not satisfy E-SIGN hardware/software disclosure + demonstrable consent to receive electronic disclosures (required for electronic Reg E initial disclosures).
- Produces concrete **Engineering & UI Tickets** (remove "Zero Fees Ever," surface fee table inline before account opening, add affirmative E-SIGN consent flow).
