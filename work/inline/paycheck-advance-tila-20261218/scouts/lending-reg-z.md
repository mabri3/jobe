# Scout lending-reg-z

## Scope & facts used

**Matter:** paycheck-advance-tila-20261218 (reg-product-studio, matter root /Users/bharris/Programs/RegTest).
**Question (from FROZEN_BASELINE.md):** "Does this avoid TILA/Reg Z, or what are the regulatory triggers?" for a zero-interest $200 paycheck advance; standard 3-day ACH free; instant debit push $3.99; default pre-selected $5 "optional tip" screen at checkout.
**Facts in scope:** F1 zero-interest $200 paycheck advance (earned-wage/payroll advance); F2 standard 3-day ACH delivery = free; F3 instant debit push = $3.99 (expedited funding surcharge); F4 default pre-selected $5 "optional tip" at checkout; F5 user frames it as possibly avoiding TILA/Reg Z.
**Method:** local corpus only, via scripts/search_corpus.py (BM25, --no-expand), full-section reads. No web. No statute text recalled from memory; uncorroborated items tagged [UNVERIFIED — COUNSEL CHECK].
**Pack checklist:** credit/creditor test; charge-by-charge finance-charge/APR/timing analysis; ECOA/Reg B only if triggered; facts that flip classification.

## Findings

### Finding 1 — The $200 advance is "credit," and the platform/bank partner is a "creditor" (coverage)

**Trigger:** any payday/deferred-presentment product marketed as a wage advance.
**Facts used:** F1 ($200 advance, zero interest), F2 (repayment via ACH on a future date), M1 (entity/model), M3 (frequency).

**Authority (coverage + credit definition):**
- 12 C.F.R. § 1026.1(c)(1) (Regulation Z, Truth in Lending Act) [BINDING — primary corpus] — corpus/primary/12_cfr_1026_reg_z_tila/01_subpart_a_general.md:7-28 (chunk id=625) — "this part applies to each individual or business that offers or extends credit ... when four conditions are met: (i) The credit is offered or extended to consumers; (ii) The offering or extension of credit is done regularly; (iii) The credit is subject to a finance charge or is payable by a written agreement in more than four installments; and (iv) The credit is primarily for personal, family, or household purposes."
- 12 C.F.R. § 1026.2(a)(14) (Reg Z, definitions) [BINDING — primary corpus] — corpus/primary/12_cfr_1026_reg_z_tila/01_subpart_a_general.md:61-174 (chunks id=628-630) — "Credit means the right to defer payment of debt or to incur debt and defer its payment."
- 12 C.F.R. Part 1026, Supplement I, comment 2(a)(14)-2 ("Payday loans; deferred presentment") [BINDING — primary corpus] — corpus/primary/12_cfr_1026_reg_z_tila/25_supplement_i_to_part_1026_official_interpretatio.md:179-204 (chunk id=921) — "Credit includes a transaction in which a cash advance is made to a consumer in exchange for the consumer's personal check, or in exchange for the consumer's authorization to debit the consumer's deposit account, and where the parties agree either that the check will not be cashed or deposited, or that the consumer's deposit account will not be debited, until a designated future date. This type of transaction is often referred to as a 'payday loan' or 'payday advance' or 'deferred-presentment loan.' A fee charged in connection with such a transaction may be a finance charge for purposes of § 1026.4, regardless of how the fee is characterized under State law. Where the fee charged constitutes a finance charge under § 1026.4 and the person advancing funds regularly extends consumer credit, that person is a creditor and is required to provide disclosures consistent with the requirements of Regulation Z. (See § 1026.2(a)(17).)"
- 12 C.F.R. § 1026.2(a)(17)(i), (v) (Reg Z, "creditor"/"regularly extends") [BINDING — primary corpus] — corpus/primary/12_cfr_1026_reg_z_tila/01_subpart_a_general.md:61-174 (chunks id=628-630) — "(i) A person who regularly extends consumer credit that is subject to a finance charge or is payable by written agreement in more than four installments (not including a down payment), and to whom the obligation is initially payable ..."; "(v) A person regularly extends consumer credit only if it extended credit ... more than 25 times (or more than 5 times for transactions secured by a dwelling) in the preceding calendar year."

**Implication:** comment 2(a)(14)-2 is on all fours: an advance against a future-dated check/authorized deposit-account debit is credit under § 1026.2(a)(14) even if the platform calls it a "wage advance" or "earned-wage access." Conditions (i) and (iv) of § 1026.1(c)(1) are met on these facts (consumers, personal purpose). Condition (ii) "regularly" turns on M3 (frequency: >25 extensions in the preceding calendar year, § 1026.2(a)(17)(v)). Condition (iii) is analyzed in Finding 2. Creditor status attaches to whoever "regularly extends" and to whom the obligation is initially payable — the platform and/or its bank partner (M1). Note the commentary expressly rejects relabeling fees under State law as a way to escape § 1026.4.

**Conditions/exceptions:** if the advance is extended by an employer as part of a wage-payment arrangement rather than by a creditor (M1), the credit analysis could change — no corpus authority supports that exception; do not assume it. A person below the 25-times threshold is not a TILA "creditor" for the year, but § 1026.2(a)(17)(v) applies the current-year numbers if the prior year was not met, and Reg B (Finding 7) has no numeric threshold.

**Checkable control / counsel question:** Confirm M1 (which entity extends credit and sets terms; is there a bank partner; is the product employer-facilitated EWA) and M3 (extension count in the last two calendar years). Control: count extensions per 12-month period and identify the obligee on the face of the advance agreement.

---

### Finding 2 — Zero interest does NOT avoid TILA/Reg Z (F5 fails)

**Trigger:** F5 "zero-interest escape" theory.
**Facts used:** F1 (zero interest), F2 (single ACH repayment), F3/F4 (fees).

**Authority:**
- 12 C.F.R. § 1026.1(c)(1)(iii) [BINDING — primary corpus] — corpus/primary/12_cfr_1026_reg_z_tila/01_subpart_a_general.md:7-28 (id=625) — "The credit is subject to a finance charge or is payable by a written agreement in more than four installments" (quoted in Finding 1).
- 12 C.F.R. Part 1026, Supplement I, comment 2(a)(14)-2 [BINDING — primary corpus] — 25_supplement_i_to_part_1026_official_interpretatio.md:179-204 (id=921) — "A fee charged in connection with such a transaction may be a finance charge for purposes of § 1026.4, regardless of how the fee is characterized under State law."
- 12 C.F.R. § 1026.3 (Reg Z, exempt transactions) [BINDING — primary corpus] — corpus/primary/12_cfr_1026_reg_z_tila/01_subpart_a_general.md:178-252 (id=632 range 225-252) — exemptions are limited to business/commercial/agricultural credit, securities/commodities accounts, public-utility credit, home-fuel budget plans, Title IV student loans, employer retirement plans, and certain mortgage partial exemptions; no small-dollar or zero-interest exemption applies to a $200 consumer advance.

**Implication:** coverage requires (iii) finance charge OR >4 installments. Repayment is a single ACH debit on the next payday = one installment (M2), so the installment prong is not met. Coverage therefore turns entirely on whether F3/F4 are finance charges. If either is, Reg Z applies in full despite 0% interest — there is no zero-interest exemption in the corpus. If the platform strips all charges (no $3.99, no tip, no other fee) and repayment stays ≤4 installments, § 1026.1(c)(1)(iii) fails and Reg Z coverage fails — but Reg B still applies (Finding 7), and the exam manual treats fee-free "free" marketing as a review trigger (pages_0601_0660.md:2243-2279, below).

**Conditions/exceptions:** if repayment is ever structured as >4 installments (M2), coverage attaches regardless of fees. If the platform is below the creditor threshold (M3), Reg Z does not attach for that year.

**Checkable control / counsel question:** Repayment-schedule term (number of installments) and a fee inventory. Control: confirm the legal obligation is one deferred payment, ≤4 installments, and that every dollar the consumer pays beyond $200 principal is categorized (fee/tip/interest/late).

---

### Finding 3 — The $3.99 instant-push fee is a finance charge under § 1026.4 (strong corpus support)

**Trigger:** F3 ($3.99 surcharge for instant debit push; free 3-day ACH alternative).
**Facts used:** F2, F3, M4 (optionality), M5 (other fees).

**Authority:**
- 12 C.F.R. § 1026.4(a) (Reg Z, finance charge) [BINDING — primary corpus] — corpus/primary/12_cfr_1026_reg_z_tila/01_subpart_a_general.md:253-383 (ids 633-635) — "The finance charge is the cost of consumer credit as a dollar amount. It includes any charge payable directly or indirectly by the consumer and imposed directly or indirectly by the creditor as an incident to or a condition of the extension of credit. It does not include any charge of a type payable in a comparable cash transaction."
- 12 C.F.R. § 1026.4(b)(3) [BINDING — primary corpus] — same file — "Points, loan fees, assumption fees, finder's fees, and similar charges." (examples of finance charges)
- 12 C.F.R. § 1026.4(c)(1) [BINDING — primary corpus] — same file — "Application fees charged to all applicants for credit, whether or not credit is actually extended." (exclusion — does NOT fit F3: the fee is charged only to consumers who elect instant funding; the free ACH option exists, so it is not charged to all applicants)
- 12 C.F.R. Part 1026, Supplement I, comment 4(a)-2.ii, 4(a)-2.iii [BINDING — primary corpus] — 25_supplement_i_to_part_1026_official_interpretatio.md:635-670 (id=940) — "Costs of doing business. Charges absorbed by the creditor as a cost of doing business are not finance charges ... However, if the creditor separately imposes a charge on the consumer to cover certain costs, the charge is a finance charge if it otherwise meets the definition."; "If the charge in a credit transaction exceeds the charge imposed in a comparable cash transaction, only the difference is a finance charge."
- 12 C.F.R. Part 1026, Supplement I, comment 4(b)-1 [BINDING — primary corpus] — 25_supplement_i_to_part_1026_official_interpretatio.md:723-748 (id=943) — "Charges or fees shown as examples of finance charges in § 1026.4(b) may be excludable under § 1026.4(c), (d), or (e)." (exclusions are the only escape routes; none fits F3)

**Implication:** the $3.99 is imposed "as an incident to or a condition of the extension of credit" (the condition of faster funding). The comparable-cash test does not exclude it: the platform's own free alternative is $0, so the entire $3.99 is the "difference" under comment 4(a)-2.iii. The "we merely pass through the instant-push cost" defense fails under comment 4(a)-2.ii (separately imposed charges are finance charges if they otherwise meet the definition). No § 1026.4(c)-(e) exclusion applies: not an application fee (c)(1) — not charged to all applicants; not a late/delinquency charge (c)(2); not a plan-participation fee (c)(4) — one-time, not periodic, and this is closed-end (Finding 5). Treat as finance charge. (Bona fide/reasonable concept: the corpus contains no general bona fide-and-reasonable fee exclusion; it appears only in the mortgage partial exemption, § 1026.3(h)(5)(i)(C)-(D) — "A bona fide and reasonable application fee" / "A bona fide and reasonable fee for housing counseling services" (01_subpart_a_general.md:178-252, id=632). Do not extend it to F3.)

**Conditions/exceptions:** if the platform charged $3.99 to every applicant regardless of delivery method and whether or not credit was extended, (c)(1) could apply — facts (M4) say otherwise. If the "instant push" were genuinely a separate cash-like service priced identically in a comparable cash transaction, the difference rule could reduce (not eliminate) the finance charge.

**Checkable control / counsel question:** Confirm M4/M5: is $3.99 charged only on the instant option; is any comparable cash product priced the same; is the fee retained by the platform or passed to a third party (§ 1026.4(a)(1) third-party rules — same file). Control: fee schedule + delivery-method pricing matrix.

---

### Finding 4 — The default pre-selected $5 "tip" is presumptively a finance charge; no corpus exclusion exists for tips

**Trigger:** F4 ($5 tip pre-checked at checkout).
**Facts used:** F4, M4 (optionality), M5.

**Authority:**
- 12 C.F.R. § 1026.4(a) [BINDING — primary corpus] — 01_subpart_a_general.md:253-383 (ids 633-635) — quote in Finding 3 (charge imposed by creditor as incident to/condition of credit; comparable-cash exclusion inapplicable: no tip is charged in the comparable free transaction).
- 12 C.F.R. § 1026.4(c)-(e) (exclusive exclusion list) [BINDING — primary corpus] — same file — contains no tip/gratuity/checkout-add-on exclusion; § 1026.4(d) (voluntary insurance/debt-cancellation exclusions) requires written disclosure plus "The consumer signs or initials an affirmative written request" ((d)(1)(iii), (d)(3)(iv)) — the closest corpus analogue for excluding a voluntary charge, and a default pre-check fails that pattern.
- 12 C.F.R. Part 1026, Supplement I, comment 4(b)-1 [BINDING — primary corpus] — 25_supplement_i_to_part_1026_official_interpretatio.md:723-748 (id=943) — exclusions under (c)-(e) are the only route out of (b)-type charges.
- 12 C.F.R. § 1026.2(a)(23) ("prepaid finance charge") [BINDING — primary corpus] — 01_subpart_a_general.md:61-174 (ids 628-630) — "any finance charge paid separately in cash or by check before or at consummation of a transaction, or withheld from the proceeds of the credit at any time."
- CFPB Supervision and Examination Manual, Short-Term, Small-Dollar Lending procedures, "Other Risks to Consumers" [SUPERVISORY/EXAM] — corpus/exam_manuals/cfpb_supervision_exam_manual/pages_0601_0660.md:2243-2279 (id=2775) — "Determine whether the promotional materials clearly and prominently disclose any material limitations, conditions, or restrictions on the offer. This is of particular importance when the lender uses terms such as 'rewards,' 'discounts,' or 'free.' ... If the cross-marketed product is mandatory, under the TILA, it may need to be disclosed in the APR."

**Implication:** [UNVERIFIED — COUNSEL CHECK] for the final label — the corpus contains no official commentary on tips/gratuities or checkout defaults under Reg Z (see Corpus gaps) — but the structure is clear: a charge the consumer pays to the creditor in connection with the advance is captured by § 1026.4(a) unless an exclusion in (c)-(e) applies, and none does. If the tip is collected, include it in the finance charge: total $8.99 ($3.99 + $5) exceeds the § 1026.18(e) APR de-minimis threshold (Finding 6), so APR disclosure becomes mandatory; if the tip is deducted from proceeds it is also a prepaid finance charge (§ 1026.2(a)(23)) affecting amount financed (§ 1026.18(b)(3)). Default pre-selection also raises UDAAP/dark-pattern exposure — the sibling scout (scouts/udaap-disclosures.md) owns that analysis; the STLD exam procedures above are the supervisory hook ("free"/"rewards" prominence; mandatory-vs-optional cross-marketed products and APR inclusion).

**Conditions/exceptions:** if the consumer affirmatively declines the tip and it is never charged, it is not part of that transaction's finance charge. If the platform can show the $5 is a true voluntary payment unconnected to the credit (e.g., paid to a third party the creditor does not require — § 1026.4(a)(1)), the analysis changes; facts say it is collected at checkout by the platform. Counsel question: is there any basis (e.g., a gratuity safe harbor outside the corpus) to treat a checkout tip as outside § 1026.4? None found locally.

**Checkable control / counsel question:** Confirm M4: is the tip default-checked, can it be unchecked, is it deducted from proceeds or added, and is it shared with any third party. Control: checkout-flow capture showing pre-check state and disclosure placement relative to § 1026.17(a)(1) segregation.

---

### Finding 5 — Classification: closed-end by default; open-end only if a replenishing, balance-carrying line exists

**Trigger:** product architecture decision (M1/M2/M3).
**Facts used:** F1-F4, M2 (repayment/recourse), M3 (frequency).

**Authority:**
- 12 C.F.R. § 1026.2(a)(10), (a)(20) [BINDING — primary corpus] — 01_subpart_a_general.md:61-174 (ids 628-630) — "(10) Closed-end credit means consumer credit other than 'open-end credit' ..."; "(20) Open-end credit means consumer credit extended by a creditor under a plan in which: (i) The creditor reasonably contemplates repeated transactions; (ii) The creditor may impose a finance charge from time to time on an outstanding unpaid balance; and (iii) The amount of credit that may be extended to the consumer during the term of the plan (up to any limit set by the creditor) is generally made available to the extent that any outstanding balance is repaid."
- 12 C.F.R. Part 1026, Supplement I, comment 4(a)-3 ("Repeated transactions") [BINDING — primary corpus] — 25_supplement_i_to_part_1026_official_interpretatio.md:321-326 (id=927) — "the creditor must reasonably contemplate repeated transactions. This means that the credit plan must be usable from time to time and the creditor must legitimately expect that there will be repeat business rather than a one-time credit extension."
- 12 C.F.R. § 1026.17(c)(6)(i) [BINDING — primary corpus] — corpus/primary/12_cfr_1026_reg_z_tila/03_subpart_c_closed_end_credit.md:7-84 (id=684) — "A series of advances under an agreement to extend credit up to a certain amount may be considered as one transaction."
- CFPB Supervision and Examination Manual, STLD procedures, Module 3 [SUPERVISORY/EXAM] — corpus/exam_manuals/cfpb_supervision_exam_manual/pages_0661_0720.md:128-264 (ids 2782-2785) — "Determine whether the loans being offered are closed-end or open-end. ... Assess compliance, as applicable, with the open- or closed-end TILA requirements ..."; also the STLD background describes bank "advance" products where "Once repaid, the line is replenished, and consumers are able to obtain additional funds without further application" (pages_0601_0660.md:2085-2115).

**Implication:** on the stated facts each advance is a single deferred payment repaid in full at the next payday with no carried balance and no finance charge on an outstanding balance → § 1026.2(a)(20)(ii) fails → closed-end (§ 1026.2(a)(10)), Subpart C disclosures. Repeat use across advances does not convert it to open-end by itself (comment 4(a)-3 speaks to plans, and (a)(20)(ii) still fails). Flip facts: a replenishing line where an outstanding balance can persist and fees can be imposed on it from time to time → open-end (Subpart B: account-opening § 1026.6, periodic statements § 1026.7, change-in-terms § 1026.9); or a written agreement to extend credit up to an amount with series-of-advances treatment (§ 1026.17(c)(6)(i)).

**Conditions/exceptions:** rollover/renewal structures (STLD "sustained use" module) may be refinances requiring new Reg Z disclosures (pages_0661_0720.md:128-264: "If a sequential transaction is considered a refinance, determine whether the lender provides loan disclosures as required by Regulation Z.").

**Checkable control / counsel question:** Confirm M2: can a balance remain outstanding across advances? Is there a stated credit line? Does the product renew/roll over? Control: product spec + loan agreement terms on outstanding balances and renewals.

---

### Finding 6 — Disclosure timing and content: before consummation; APR de-minimis is the pivotal math

**Trigger:** closed-end coverage (Findings 1-3).
**Facts used:** F1-F4, M7 (E-SIGN).

**Authority:**
- 12 C.F.R. § 1026.17(b) [BINDING — primary corpus] — 03_subpart_c_closed_end_credit.md:7-84 (id=684) — "The creditor shall make disclosures before consummation of the transaction."
- 12 C.F.R. § 1026.2(a)(13) ("consummation") [BINDING — primary corpus] — 01_subpart_a_general.md:61-174 (ids 628-630) — "the time that a consumer becomes contractually obligated on a credit transaction."
- 12 C.F.R. § 1026.17(a)(1) [BINDING — primary corpus] — 03_subpart_c:7-84 (id=684) — disclosures "may be provided to the consumer in electronic form, subject to compliance with the consumer consent and other applicable provisions of the Electronic Signatures in Global and National Commerce Act (E-Sign Act) (15 U.S.C. 7001 et seq.)"; "The disclosures shall be grouped together, shall be segregated from everything else, and shall not contain any information not directly related to the disclosures..."
- 12 C.F.R. § 1026.18(b)-(e), (d)(2), (h) [BINDING — primary corpus] — 03_subpart_c:85-142 (id=685) — amount financed = principal/loan amount plus non-finance-charge amounts "Subtracting any prepaid finance charge" (b)(3); itemization (c); finance charge "the dollar amount the credit will cost you" (d); "(e) Annual percentage rate. ... For any transaction involving a finance charge of $5 or less on an amount financed of $75 or less, or a finance charge of $7.50 or less on an amount financed of more than $75, the creditor need not disclose the annual percentage rate."; accuracy tolerance (d)(2): for amount financed ≤ $1,000, finance charge accurate if "not more than $5 above or below"; total of payments not required for single-payment transactions (h).
- 12 C.F.R. § 1026.22 (Determination of annual percentage rate) [BINDING — primary corpus] — 03_subpart_c_closed_end_credit.md (§ 1026.22; chunk id=705 per index) — APR determination rules; computation rules in Appendix J (corpus/primary/12_cfr_1026_reg_z_tila/17_appendix_j_to_part_1026_annual_percentage_rate_c.md).

**Implication:** timing — disclosures must precede the moment the consumer becomes contractually obligated (checkout confirmation with the pre-selected tip). A checkout screen that mixes the tip checkbox with the advance confirmation risks both § 1026.17(a)(1) segregation ("segregated from everything else") and § 1026.17(b) timing. Content math: $3.99 alone on a $200 advance → amount financed $196.01 (> $75) and finance charge ≤ $7.50 → APR disclosure excused by § 1026.18(e), but finance charge/amount-financed/total-of-payments items still apply; add the $5 tip ($8.99 total) → de-minimis exceeded → APR disclosure mandatory, and the APR on a 2-week $200 loan with ~$9 of charges is in the thousands of percent (illustrative; compute per § 1026.22/Appendix J). If fees/tip are withheld from proceeds they are prepaid finance charges (§ 1026.2(a)(23)) reducing amount financed. E-SIGN consent (M7) governs electronic delivery (§ 1026.17(a)(1); Reg B analogue § 1002.4(d)(2)).

**Conditions/exceptions:** § 1026.18(d)(2) $5 tolerance for ≤$1,000 amount financed; single-payment transactions need no total-of-payments disclosure ((h)). If advertising states rate/amount terms, § 1026.24 (Advertising; 03_subpart_c) triggers additional disclosures — not analyzed here (flag for advertising scout).

**Checkable control / counsel question:** Confirm M7 (E-SIGN consent flow) and capture the checkout sequence: when is the consumer contractually obligated vs. when disclosures appear. Control: disclosure-timestamp log vs. obligation timestamp; APR computation worksheet under Appendix J.

---

### Finding 7 — ECOA/Reg B IS triggered (no finance-charge requirement), and survives the zero-interest theory

**Trigger:** extension of credit to natural persons for personal use — satisfied on these facts.
**Facts used:** F1-F4, M1 (entity), M8 (eligibility data).

**Authority:**
- 12 C.F.R. § 1002.2(j) (Reg B, "credit") [BINDING — primary corpus] — corpus/primary/12_cfr_1002_reg_b_ecoa/01_subpart_a_general.md:13-84 (ids 6-7) — "Credit means the right granted by a creditor to an applicant to defer payment of a debt, incur debt and defer its payment, or purchase property or services and defer payment therefor."
- 12 C.F.R. § 1002.2(l) (Reg B, "creditor") [BINDING — primary corpus] — same file — "a person who, in the ordinary course of business, regularly participates in a credit decision, including setting the terms of the credit"; for §§ 1002.4(a)-(b) the term also includes "a person who, in the ordinary course of business, regularly refers applicants or prospective applicants to creditors, or selects or offers to select creditors."
- 12 C.F.R. § 1002.4(a)-(b) [BINDING — primary corpus] — corpus/primary/12_cfr_1002_reg_b_ecoa/01_subpart_a_general.md:161-174 (id=10) — "A creditor shall not discriminate against an applicant on a prohibited basis regarding any aspect of a credit transaction."; discouragement clause for statements that would cause a reasonable person to believe credit would be denied/less favorable on a prohibited basis.
- 12 C.F.R. § 1002.9(a)(1), (b)(1) [BINDING — primary corpus] — corpus/primary/12_cfr_1002_reg_b_ecoa/01_subpart_a_general.md:353-388 (id=20) — notify applicant of action taken "within 30 days after receiving a completed application"; adverse-action notice content + ECOA notice (prohibited bases: race, color, religion, national origin, sex, marital status, age, public-assistance income, good-faith CCPA exercise).
- 12 C.F.R. § 1002.6 (evaluation of applications) [BINDING — primary corpus] — corpus/primary/12_cfr_1002_reg_b_ecoa/01_subpart_a_general.md:243-274 (id=14) — information may be considered "so long as the information is not used to discriminate against an applicant on a prohibited basis."
- CFPB Supervision and Examination Manual, STLD procedures [SUPERVISORY/EXAM] — corpus/exam_manuals/cfpb_supervision_exam_manual/pages_0601_0660.md:2085-2115 — "The Equal Credit Opportunity Act (ECOA) and its implementing regulation, Regulation B, set forth requirements for accepting applications and providing notice of any adverse action, and they prohibit discrimination against any borrower with respect to any aspect of a credit transaction."

**Implication:** Reg B's credit definition has no finance-charge element — the F5 "zero-interest escape" theory does not escape Reg B even if every fee were successfully excluded from § 1026.4. Obligations: non-discrimination in all aspects (including checkout presentation and the tip default — "any aspect of a credit transaction"), anti-discouragement in marketing, application/notice handling if any application process exists (instant-approval products may have few completed applications, but incomplete applications and counteroffers are covered, § 1002.9(a)(1)(ii), (iv)), and record retention (§ 1002.12, heading verified in corpus). If the platform is a lead generator/referrer for a bank partner, § 1002.2(l) pulls the referrer into §§ 1002.4(a)-(b) for marketing statements.

**Conditions/exceptions:** business-purpose advances are outside Reg B consumer-credit coverage (§ 1002.2(g)/(h)) — facts say personal use. M8 (eligibility data source: payroll/employer data) implicates § 1002.6 evaluation rules and potential ECOA issues around income source.

**Checkable control / counsel question:** Confirm M1 (creditor vs. referrer roles), M8 (what eligibility data is used and from whom). Control: application-flow map (is there an "application"?), adverse-action decision log, marketing-claim review against § 1002.4(b).

---

### Finding 8 — Adjacent regimes flagged (out of core scope; hand off)

- **Reg E / repayment authorization:** 12 C.F.R. Part 1005, Supplement I, comment on § 1005.10(e) ("General rule for loan payments") [BINDING — primary corpus, Reg E — outside this scout's TILA scope] — corpus/primary/12_cfr_1005_reg_e_efta/06_supplement_i_to_part_1005_official_interpretatio.md:485-500 (id=246) — "Creditors may not require repayment of loans by electronic means on a preauthorized, recurring basis." (exception for certain overdraft credit plans, § 1005.10(e)(1)). The STLD manual repeats this: Regulation E "prohibits lenders from requiring, as a condition of loan approval, a customer's authorization for loan repayment through a recurring electronic funds transfer (EFT), except in limited circumstances" (pages_0601_0660.md:2085-2115 [SUPERVISORY/EXAM]). Relevant to M2 (payday ACH debit repayment) — route to Reg E scout.
- **State law:** 12 C.F.R. § 1026.28(a)(1) [BINDING — primary corpus] — corpus/primary/12_cfr_1026_reg_z_tila/04_subpart_d_miscellaneous.md:39-45 — "State law requirements that are inconsistent with the requirements contained in chapter 1 (General Provisions), chapter 2 (Credit Transactions), or chapter 3 (Credit Advertising) ... are preempted to the extent of the inconsistency." State exemption procedure: Appendix A/B (corpus/primary/12_cfr_1026_reg_z_tila/08_appendix_a_to_part_1026_effect_on_state_laws.md; 09_appendix_b_to_part_1026_state_exemptions.md). M6: state payday/EWA licensing, fee caps, and rate limits are NOT in the corpus — see Corpus gaps.
- **UDAAP:** FTC Act § 5 and the UDAAP provisions of the Consumer Financial Protection Act are not in the primary corpus. The CFPB exam manual states the deception/unfairness/abusiveness standards [SUPERVISORY/EXAM] — corpus/exam_manuals/cfpb_supervision_exam_manual/pages_0601_0660.md:2085-2160 ("An act or practice is unfair when: (1) it causes or is likely to cause substantial injury to consumers; (2) the injury is not reasonably avoidable by consumers; and (3) the injury is not outweighed by countervailing benefits to consumers or to competition."). Default pre-selected tips and "free" framing are UDAAP-relevant; sibling scout owns (scouts/udaap-disclosures.md). FTC Act § 5 itself: [UNVERIFIED — COUNSEL CHECK].
- **Advertising:** § 1026.24 (Reg Z advertising; 03_subpart_c heading verified) — if marketing states specific terms ("no interest," "$3.99," "free"), additional disclosure duties may attach; flag for advertising scout.
- **MLA/MAPR:** no corpus text; if military members are eligible, 12 C.F.R. Part 1044 / 30-day MAPR cap analysis is [UNVERIFIED — COUNSEL CHECK] (Corpus gaps).

## Conditions & open questions (facts M1-M8)

- **M1 entity/model:** Which entity extends credit and sets terms (platform vs. bank partner)? Is this employer-facilitated earned-wage access (would change the credit analysis — no corpus authority located)? Drives Findings 1, 7 (creditor/referrer roles under § 1026.2(a)(17), § 1002.2(l)).
- **M2 repayment/recourse:** Single deferred ACH debit assumed (1 installment). Confirm: installment count (≤4?), recourse/collection practices, rollover/renewal behavior (sustained use → refinance-disclosure question, STLD Module 3), Reg E preauthorized-repayment issue (Finding 8).
- **M3 frequency:** Extensions per calendar year vs. the 25-times threshold (§ 1026.2(a)(17)(v)). Below threshold → no TILA creditor status that year (Reg B unaffected).
- **M4 fee/tip optionality:** Is $3.99 charged only to instant-electors? Is the tip default-checked and removable? Deducted from proceeds or added? Third-party involvement (§ 1026.4(a)(1))? Drives Findings 3-4, 6.
- **M5 other fees:** Late/NSF/delinquency charges (§ 1026.4(c)(2) exclusion — actual, unanticipated); membership/participation fees (§ 1026.4(c)(4) — periodic plan fees); any fee inventory.
- **M6 state law:** State payday/EWA licensing, fee caps, rate limits — absent from corpus; § 1026.28/29 + Appendices A/B are the federal interface only.
- **M7 E-SIGN:** Consent flow for electronic disclosures (§ 1026.17(a)(1); § 1002.4(d)(2)); E-SIGN statutory text not in corpus — [UNVERIFIED — COUNSEL CHECK] for consent mechanics.
- **M8 eligibility data source:** Payroll/employer data used for eligibility → ECOA § 1002.6 evaluation rules; potential public-assistance-income discrimination issues (§ 1002.9(b)(1) basis list).
- **Classification flips:** (a) carried balance + fees on balance → open-end (Finding 5); (b) >4 installments → Reg Z coverage without any fee (Finding 2); (c) all charges stripped + ≤4 installments → no Reg Z coverage, but Reg B remains (Findings 2, 7); (d) below 25 extensions/year → no TILA creditor (Finding 1); (e) business-purpose use → outside both (Finding 7).

## Corpus gaps

1. **Earned-wage access:** no primary text or commentary on EWA/wage-access products anywhere in the corpus; the only EWA-adjacent text is the STLD exam manual's description of bank "advance" products (pages_0601_0660.md:1999-2041 [SUPERVISORY/EXAM]).
2. **Tips/gratuities/checkout defaults:** no Reg Z or Reg B official commentary on tips, gratuities, or pre-selected checkout add-ons; only exam-manual dark-pattern material (default settings) exists in the exam bucket. The $5-tip finance-charge label in Finding 4 is therefore [UNVERIFIED — COUNSEL CHECK].
3. **Expedited-funding fees for credit:** no commentary on expedited-delivery surcharges as finance charges for non-card credit; the closest analogues read are expedited-card-delivery commentary (ids 965, 996) and the general § 1026.4(a) text. Finding 3 rests on § 1026.4(a)/(b)(3) + comments 4(a)-2, 4(b)-1, not on a directly on-point authority.
4. **Bona fide/reasonable standard:** appears in the corpus only for mortgage partial exemptions (§ 1026.3(h)(5)(i)(C)-(D)); no general non-mortgage bona fide/reasonable fee exclusion exists locally.
5. **MLA/MAPR:** no primary text (only SCRA-servicing hits). Military-member eligibility analysis is out of corpus.
6. **FTC Act § 5 / CFPA UDAAP statutory text:** absent; UDAAP standards available only via the CFPB exam manual [SUPERVISORY/EXAM].
7. **Withdrawn 2020 payday-lending rule:** no text in corpus; any reliance on its withdrawal/reinstatement history is [UNVERIFIED — COUNSEL CHECK].
8. **E-SIGN statute (15 U.S.C. 7001 et seq.):** referenced in § 1026.17(a)(1) and § 1002.4(d)(2) but the statute itself is not in the corpus; consent mechanics unverified.
9. **State payday/EWA statutes:** absent; only the federal preemption interface (§ 1026.28, Appendices A/B) is present.
10. **Reg E core sections:** § 1005.10 regulation text not read in this pass (only Supplement I comment id=246); Reg E analysis deferred to the Reg E scout.
