# Inline Query Log — reg-product-studio (FinTech pack)

Serialized append-only log of direct regulatory questions. Each run keeps its own ID,
frozen evidence slice, and outputs under work/inline/<run-id>/.

---

## RUN paycheck-advance-tila-20261218

**Mode:** Inline Question Mode (direct chat question; intake/ has no substantive files).
**Coordinator:** Speedy (home-qwen4, local). Workers: Q=strata-gpu0, M=strata-gpu1 (local Tailscale). Corpus: local. No cloud/external calls.

### User question (verbatim)
> "We're launching a zero-interest $200 paycheck advance. Standard 3-day ACH delivery is free, instant debit push costs $3.99, and we show a default pre-selected $5 'optional tip' screen at checkout. Does this avoid TILA/Reg Z, or what are the regulatory triggers?"

### Supplied product facts (as stated by user)
- F1. Product: a **zero-interest $200 paycheck advance** (earned-wage / payroll advance).
- F2. Delivery: **standard 3-day ACH is free**.
- F3. **Instant debit push costs $3.99** (expedited/instant funding surcharge).
- F4. Checkout shows a **default pre-selected $5 "optional tip"** screen.
- F5. User's framing: does the "zero-interest + free standard" structure **avoid TILA/Reg Z**, or what triggers apply?

### Facts NOT supplied (missing / unknown — could change conclusions)
- M1. Legal entity & model: bank / credit union / licensed lender / MSB / fintech using a sponsor bank? (Drives Reg Z "creditor" status, BSA/MSB, state licensing, partner-bank approval.)
- M2. Repayment mechanics: is the advance auto-deducted from the next paycheck? Recourse if funds insufficient? Any late/NSF fee? (Drives whether this is "credit" and the finance-charge analysis.)
- M3. Frequency: one-time vs. per-paycheck / recurring. (Drives credit classification, MLA / MAPR / covered-borrower, and pattern/practice.)
- M4. Are the $3.99 instant fee and $5 tip **legally/practically required** or genuinely optional? Is the tip effectively required to get the advance? (Drives finance-charge treatment and UDAAP.)
- M5. Any annual/subscription fee, membership fee, or other charge. (Finance charge / APR.)
- M6. Jurisdiction / state payday-advance or EWA statute. (Outside corpus — flag as gap.)
- M7. E-SIGN consent flow for any required electronic disclosure.
- M8. Eligibility data source: bank/cashflow data used for underwriting? (GLBA/Reg P, FCRA.)

### Trigger matrix (Speedy triage; FinTech pack)
- payments-reg-e — **TRIGGERED** (F2, F3: ACH + instant debit push = EFT rails).
- lending-reg-z — **TRIGGERED, CORE** (F1 paycheck advance / earned-wage access; F3 expedited disbursement fee; F4 tip & default selection -> finance-charge/APR + TILA disclosure timing).
- udaap-disclosures — **TRIGGERED** (F4 default pre-selected tip = preselection/dark pattern; F2/F3 "free" vs "instant" claims; fee visibility at checkout).
- aml-licensing-sponsor — **CONDITIONAL** (money movement in F1-F3; entity/custody facts M1 missing). Cold-pair red-team target.
- privacy-glba-fcra — **CONDITIONAL** (eligibility data M8 unknown). Cold-pair red-team target.

### Assumptions (flagged, not established)
- A1. Assume U.S. federal scope; consumer product. State law not in corpus.
- A2. "Paycheck advance" treated as earned-wage access / payroll advance for issue-spotting; classification TBD by lending-reg-z scout.