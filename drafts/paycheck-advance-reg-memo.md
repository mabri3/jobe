# Regulatory Review Memo — Zero-Interest $200 Paycheck Advance (Direct Q&A Mode)

**Product facts as stated:** $200 advance, zero interest, repaid from next paycheck. Standard 3-day ACH delivery free; instant debit push $3.99. Checkout shows a default pre-selected $5 "optional tip."

## Executive Conclusion & Ship Blockers

**No — the product does not avoid TILA/Reg Z by being zero-interest.** The advance is "credit" (12 CFR 1026.2(a)(14)) and there is no short-term/small-dollar exclusion in 12 CFR 1026.3. Whether Reg Z disclosure duties attach turns on the $3.99 instant-push fee: it is a "finance charge" under 12 CFR 1026.4(a) unless an exclusion in 1026.4(c) applies, and none of (c)(1)–(8) covers a delivery-method fee. If the fee is a finance charge and the lender meets the creditor regularity test (12 CFR 1026.2(a)(17)(v)), all four conditions of 1026.1(c)(1) are met and closed-end disclosures (1026.17/1026.18) attach.

**Ship blockers:**
1. Pre-selected $5 tip fails the CFPB affirmative-selection expectation for optional add-ons (CFPB Supervision & Examination Manual — Short-Term, Small-Dollar Lending Examination Procedures) and is the FTC's canonical "Preselection" dark pattern (FTC .com Disclosures / Dark Patterns staff report).
2. If the $3.99 fee is a finance charge (it is, on the quoted text), Reg Z closed-end disclosures are required before launch for a regularly-acting creditor.
3. Fee disclosures must be clear and conspicuous adjacent to the cost claim; the free 3-day ACH option must be equally prominent (FTC .com Disclosures guidance).

## Primary Regulatory Analysis (binding law)

### 1. TILA / Reg Z coverage
- **Credit:** "the right to defer payment of debt or to incur debt and defer its payment" — 1026.2(a)(14). Deferral to next paycheck satisfies this; zero interest is irrelevant.
- **Coverage test, 1026.1(c)(1):** credit offered/extended to consumers (i), done regularly (ii), "subject to a finance charge or is payable by a written agreement in more than four installments" (iii), primarily for personal/family/household purposes (iv). Condition (iii) is the hinge: no finance charge and ≤4 installments puts the product outside Reg Z.
- **Exclusions, 1026.3:** enumerated exemptions (business purpose, above-threshold, public utility, securities, home fuel budget, student loans, employer retirement plans, partial mortgage) — no short-term, small-dollar, or paycheck-advance exclusion.
- **Finance charge, 1026.4(a):** "the cost of consumer credit as a dollar amount"; includes "any charge payable directly or indirectly by the consumer … as an incident to or a condition of the extension of credit." Carve-out: "It does not include any charge of a type payable in a comparable cash transaction." Examples in 1026.4(b) include "(b)(2) Service, transaction, activity, and carrying charges" and "(b)(3) Points, loan fees … and similar charges."
- **Exclusions, 1026.4(c)(1)–(8):** application fees; actual unanticipated late payment; overdraft; participation fees in a credit plan; seller's points; forfeited interest; real-estate fees; cash-payment discounts. None is a delivery-method or convenience fee.
- **Commentary:** comment 4(a)-1 ("Charges imposed uniformly in cash and credit transactions are not finance charges") and comment 4(a)-2 ("if the creditor separately imposes a charge on the consumer to cover certain costs … the charge is a finance charge if it otherwise meets the definition"). No Supplement I chunk addresses delivery-method fees; none is cited.
- **Regularity caveat:** 1026.2(a)(17)(i) defines creditor as one who "regularly extends consumer credit that is subject to a finance charge or is payable by written agreement in more than four installments"; (a)(17)(v) sets the regularity test at more than 25 extensions in the preceding calendar year. A launch-year lender below that threshold may not yet be a "creditor," but the test is met quickly at scale.
- **Conclusion:** on the quoted text, the $3.99 is a finance charge (no (c) exclusion; no comparable cash transaction), so for a regularly-acting lender the product is Reg Z credit. A single-repayment advance is closed-end (1026.2(a)(10)) → 1026.17/1026.18 disclosures; a repeatedly offered revolving paycheck line likely fits open-end (1026.2(a)(20)(i)–(iii)).
- **Tip as finance charge:** if the pre-selected tip is effectively unavoidable, a $5 charge "payable directly or indirectly … as an incident to" the advance would also fall within 1026.4(a)'s definition.

### 2. Reg E (12 CFR 1005)
- The push is an EFT: 1005.3(b)(1) — "any transfer of funds … initiated through an electronic terminal, telephone, computer, or magnetic tape for the purpose of ordering, instructing, or authorizing a financial institution to debit or credit a consumer's account," including "(iii) Direct deposits or withdrawals of funds." No exclusion applies (1005.3(c)(1) paper instruments; (c)(3) business wires).
- Obligations attach to the financial institution, not the lender: 1005.3(a) ("Generally, this part applies to financial institutions"); 1005.2(i) defines financial institution as one that "directly or indirectly holds an account belonging to a consumer, or that issues an access device." A lender holding no account and issuing no access device is not a Reg E financial institution.
- Disclosures (1005.7(a)) run to the institution offering the EFT service on the account (the receiving bank). Error resolution (1005.11) likewise binds the account-holding bank: consumer notice within 60 days of the periodic statement (1005.11(b)(1)(i)); 10-business-day investigation, 3-business-day report, 1-business-day correction (1005.11(c)(1)); up to 45 days with 10-business-day provisional credit (1005.11(c)(2)); 20-business-day extension for transfers within 30 days of first deposit (1005.11(c)(3)(i)).
- Repayment debit: recurring repayment debits are preauthorized EFTs — "authorized in advance to recur at substantially regular intervals" (1005.2(k)). The 1005.10 authorization requirements were flagged but not read in this run; confirm before launch.

### 3. Reg CC (12 CFR 229) and Reg DD (12 CFR 1030)
- An ACH advance is an electronic payment: available "not later than the business day after the banking day on which the bank received the electronic payment" (229.10(b)(1)); even new accounts must make electronic payments available next business day (229.13(a)(1)(i)); the $275 next-day rule is check-only (229.10(c)(1)(vii)). Marketing a "3-day" delivery window must not imply bank holds inconsistent with 229.10(b)(1).
- Reg DD: account = "a deposit account at a depository institution that is held by or offered to a consumer" (1030.2(a)); disclosures bind depository institutions (1030.4(a)). No lender duty.

## Supervisory / Exam Risk Findings (guidance, not binding law)

- **CFPB Supervision & Examination Manual — Short-Term, Small-Dollar Lending Examination Procedures:** expressly covers advance/early-access products; examiners "should assess other consumer risks, including potentially unfair, deceptive, or abusive acts or practices (UDAAPs)." Fee-disclosure expectation: the examination asks "whether the lender clearly and prominently discloses all fees that the borrower might incur to gain access to loan funds." Optional add-ons: disclose material terms "including costs," obtain "express authorization prior to adding optional products," and "[r]eview methods of obtaining authorization to ensure that customer affirmatively selects product" — a default pre-selected tip fails this.
- **CFPB Supervision & Examination Manual — Unfair, Deceptive, or Abusive Acts or Practices Examination Procedures:** unfairness = substantial injury, not reasonably avoidable, not outweighed by benefits; deception judged by "overall net impression," and "a deceptive act or practice may not be cured by subsequent truthful disclosures"; abuse includes "takes unreasonable advantage." Products that "combine features and terms … [that] increase the difficulty of consumer understanding of the overall costs" are flagged. Binding hook: Dodd-Frank § 1036 (UDAAP); the manual is its supervisory articulation.
- **FTC "Bringing Dark Patterns to Light" staff report:** preselection — "add-on products … are automatically tacked on to a purchase unless the customer notices and opts out"; hidden costs / drip pricing — "a 'convenience fee' that appears only when a shopper reaches the check-out screen"; and the operative instruction: "companies should include any unavoidable and mandatory fees in the upfront, advertised price, and failure to do so has the potential to deceive consumers in violation of the FTC Act. Relatedly, companies must not mislead consumers to believe that fees are mandatory when they are not." The report contains no tip/gratuity-specific language; the analysis is by analogy.
- **FTC ".com Disclosures" staff guidance:** integral cost disclosures "should be placed on the same page and immediately next to the claim"; unexpected fees must be adjacent "with appropriate prominence." Example 13 contrast: an unexpected monthly fee shown only on the checkout page is insufficient, while tax and "reasonable shipping and handling charges, would not be problematic, because consumers expect these charges." The $3.99 instant fee is defensible under that carve-out only if disclosed adjacent to the price claim with the free option equally prominent; de-emphasizing the free 3-day ACH risks drip-pricing characterization.

## Gating Facts to Confirm

1. **Regularity:** will the lender extend more than 25 advances in the preceding calendar year (1026.2(a)(17)(v))? Below it, the lender may not yet be a "creditor"; at/above it, Reg Z attaches if the fee is a finance charge.
2. **Installments:** is repayment a single installment from the next paycheck (≤4 installments)? This is the only off-ramp under 1026.1(c)(1)(iii) if the $3.99 fee were excluded — which the quoted text does not support.
3. **Comparable cash transaction:** is there any cash analogue to the $3.99 instant push that would trigger the 1026.4(a) carve-out? None is apparent.
4. **Tip mechanics:** is the tip genuinely deselectable with equal prominence, and is it never a condition of the advance?
5. **Product shape:** one-off advance vs. repeatedly offered revolving line (closed-end 1026.2(a)(10) vs. open-end 1026.2(a)(20)).
6. **Repayment debit:** is repayment collected by ACH debit from the consumer's account (preauthorized EFT, 1005.2(k))? Confirm 1005.10 authorization requirements.
7. **Lender Reg E status:** does the lender hold consumer accounts or issue access devices (1005.2(i))? If yes, Reg E duties attach directly.
8. **State law:** state payday-lending licensure, fee caps, and disclosure statutes are outside this review and require separate state-specific review.

## Concrete Product/Copy Redlines

1. Remove the default pre-selection on the $5 tip; require an affirmative opt-in tap, and state the tip is not a condition of the advance.
2. Show total price upfront: $200 advance, $0 standard delivery, $3.99 instant delivery, tip optional — on the same screen, adjacent to the cost claim (FTC .com Disclosures).
3. Give the free 3-day ACH option equal visual prominence to the $3.99 instant option.
4. If the lender will be a regularly-acting creditor, add Reg Z closed-end disclosures (1026.17/1026.18) with APR reflecting the $3.99 fee; treat the tip as a finance charge if it is not truly voluntary.
5. Do not market delivery timing in a way that implies bank-side holds inconsistent with Reg CC 229.10(b)(1) next-business-day availability.
6. Document affirmative selection of any optional add-on (CFPB STSDL procedures).
