# Scout udaap-disclosures

## Scope & facts used

Matter: zero-interest $200 paycheck advance checkout. Facts used (text-described only — **no screenshot/mock exists**; all screen/layout observations below are inferences from the text description, and prominence/visual claims are flagged as unverifiable from corpus alone):

- **F1**: zero-interest $200 advance on earned wages (payroll advance).
- **F2**: standard 3-day ACH delivery, free.
- **F3**: instant debit push, $3.99.
- **F4**: checkout shows a DEFAULT PRE-SELECTED $5 "optional tip" screen.
- Unknowns carried as conditions: tip/fee effectively required? (M4); "free"/"instant" vs real net cost/timing; failure/refund paths; entity model (M1); state law (M6); E-SIGN consent flow (M7).

Pack triggers applied: price/timing claims, customer-choice screens, defaults, fees, consent, cancellation, material limits on access/use. Deceptive / unfair / abusive theories kept separate. Corpus method: BM25 search + chunk reads only; no bulk reads.

Label key: **[SUPERVISORY/EXAM]** = CFPB/FTC manual & staff-report material — supervisory/audit focus, **not a statutory mandate**. **[BINDING — primary corpus]** = reg text read in corpus/primary. **[UNVERIFIED — COUNSEL CHECK]** = not substantiated in corpus.

## Findings

### F-A. Pre-selected $5 "optional tip" (F4) matches the FTC "Preselection" dark pattern; corpus has no tip-specific text, so analogies are add-ons and pre-checked boxes

**Trigger**: default pre-selected charge on a checkout screen. **Facts**: F4 — $5 tip shown pre-selected by default; whether it is truly optional (M4) is unknown.

Authorities (all **[SUPERVISORY/EXAM]** — FTC staff report is guidance, not law; verify against FTC Act/ROSCA with counsel):

- corpus/exam_manuals/ftc_dark_patterns_report.md, Page 25 (Preselection): "Preselecting a default that's good for the company, but not the user … add-on products such as trip insurance or an extended warranty are automatically tacked on to a purchase unless the customer notices and opts out"
- corpus/exam_manuals/ftc_dark_patterns_report.md, Page 22 (Sneak-into-Basket): "Tricking a shopper into buying unwanted items by using a pre-checked box"
- corpus/exam_manuals/ftc_dark_patterns_report.md, Page 14 (consent standard): "companies looking to stay on the right side of the law should make sure their procedures for obtaining consent include an affirmative, unambiguous act by the consumer"

**Implication**: a $5 charge that accrues because the user did nothing is the FTC's textbook preselection/pre-checked-box pattern — *if* it actually charges absent an opt-out. The report is staff guidance; the enforceable hooks (FTC Act §5, ROSCA, Dodd-Frank §1036) are **[UNVERIFIED — COUNSEL CHECK]** — their statutory text is not in corpus/primary.

**Conditions/exceptions**: if the tip is default-OFF, or genuinely optional with no impact on advance approval/amount, the pattern weakens sharply. Corpus gap: no tip/gratuity-specific guidance exists (searched "tip gratuity" — zero relevant hits), so treat add-on/pre-checked-box analogies as analogical, not on-point.

**Control / counsel question**: (1) Is the $5 charged when the screen is accepted as-is? (2) Is there any evidence (logs/copy test) that declining or ignoring the tip changes advance availability, amount, or speed? Ask counsel whether pre-selected charges on a consumer-financial-product checkout fall within FTC/CFPB guidance scope for this entity.

### F-B. Deception: "zero-interest" headline plus $3.99/$5 must be judged on net impression, not words in isolation

**Trigger**: price claims (F1 "zero-interest", F2 "free"). **Facts**: headline offer is $200 zero-interest; checkout adds $3.99 instant option and $5 pre-selected tip.

Authorities (**[SUPERVISORY/EXAM]**):

- corpus/exam_manuals/cfpb_supervision_exam_manual/pages_1741_1800.md, UDAAP Manual V.3 p1751 (deception test): "It is necessary to evaluate an individual statement, representation, or omission not in isolation, but rather in the context of the entire advertisement, transaction, or course of dealing, to determine whether the overall net impression is misleading or deceptive."
- corpus/exam_manuals/cfpb_supervision_exam_manual/pages_1741_1800.md, UDAAP Manual V.3 p1751: "Acts or practices that may be deceptive include: making misleading cost or price claims"
- corpus/exam_manuals/ftc_dotcom_disclosures.md, Page 10: "A disclosure can only qualify or limit a claim to avoid a misleading impression. It cannot cure a false claim."
- corpus/exam_manuals/ftc_dark_patterns_report.md, Page 9: "companies should include any unavoidable and mandatory fees in the upfront, advertised price, and failure to do so has the potential to deceive consumers in violation of the FTC Act."
- corpus/exam_manuals/ftc_dark_patterns_report.md, Page 6: "Companies are on the hook for the net impression conveyed by the various design elements of their websites, not just the veracity of certain words in isolation."
- corpus/exam_manuals/cfpb_supervision_exam_manual/pages_1741_1800.md, UDAAP Manual V.3 pp1753–1754 ("$0 down" lease example): "The fact that the additional, material costs were disclosed at signing of the lease did not cure the deceptive failure to disclose in the television advertising" — closest corpus analogue: prominent headline claim + less prominent cost disclosure.

**Implication**: if a reasonable consumer's net impression of "zero-interest $200 advance" is "$0 to get $200", then a default-charged $5 tip (and any $3.99 that users feel pushed to pay) can make the headline deceptive even though each fee is separately disclosed. Materiality is presumed for cost information: UDAAP Manual p1752–1753 — "information about the central characteristics of a product or service – such as costs, benefits, or restrictions on the use or availability – is presumed to be material" **[SUPERVISORY/EXAM]**.

**Conditions/exceptions**: if the advance is genuinely free (no charge absent user action) and the tip is optional, "zero-interest" + "free" may be accurate; deception then turns on whether fees are *effectively* required (M4) and on prominence (F-D). Statutory text of FTC Act §5 / Dodd-Frank §1036 is not in corpus — **[UNVERIFIED — COUNSEL CHECK]**.

**Control / counsel question**: run a copy test on net impression ("what do you think the total cost of the $200 advance is?"). Counsel: do the $3.99/$5 disclosures cure or contradict the "zero-interest"/"free" headline?

### F-C. "Free" standard vs "$3.99 instant": optional-speed fees are examinable as access/disbursement fees; drip-pricing risk if they surface late

**Trigger**: timing/price claims at entry and checkout (F2/F3). **Facts**: free = standard 3-business-day ACH; $3.99 = instant debit push.

Authorities (**[SUPERVISORY/EXAM]**):

- corpus/exam_manuals/ftc_dark_patterns_report.md, Pages 8–9 (drip pricing): "firms advertise only part of a product's total price to lure in consumers, and do not mention other mandatory charges until late in the buying process. Drip pricing interferes with consumers' ability to price-compare…"
- corpus/exam_manuals/ftc_dark_patterns_report.md, Page 23 (table): "Drip Pricing — Advertising only part of a product's total price initially and then imposing other mandatory charges late in the buying process … a 'convenience fee' that appears only when a shopper reaches the check-out screen"; Page 30 figure: "an unexpected convenience fee of $4.99 appears only right before you check out."
- corpus/exam_manuals/cfpb_supervision_exam_manual/pages_0661_0720.md, Small-Dollar Lending Procedures p663: "Determine whether the lender clearly and prominently discloses all fees that the borrower might incur to gain access to loan funds." (check-cash/ATM fee examples)

**Implication**: the $3.99 is an access-to-funds fee; the closest corpus analogue (small-dollar/payday procedures) requires it to be clearly and prominently disclosed. Drip-pricing concern applies only if fees are *mandatory/hidden*; here instant is nominally optional, so the exposure is (a) prominence/timing at checkout (F-D), (b) "free" net impression (F-B), and (c) steering — if the flow pressures payment for speed (e.g., only instant shown first, decline path friction). Whether actual ACH delivery is 3 business days and whether "instant" matches real push timing is an operational-facts question; no corpus rule on "instant" claims exists (gap) — evaluated under the general deception test only.

**Conditions/exceptions**: if $3.99 is clearly presented as an optional upgrade beside a genuinely free standard option, and the advance is available without paying, the unfair/deceptive theory is weak. If users cannot get the advance at all without paying (M4), treat as effectively mandatory fee → F-B/F-A theories strengthen, and the CFPB p1760 test "A product's profitability depends significantly on penalty fees or 'back-end' rather than upfront fees" **[SUPERVISORY/EXAM]** becomes relevant.

**Control / counsel question**: verify real delivery times for both rails (operational evidence, not corpus); verify "free" has no other charges (M5); confirm decline-instant path does not degrade the advance.

### F-D. Checkout fee visibility/timing: four-Ps prominence test and "before the consumer chooses" standard

**Trigger**: fee prominence at checkout relative to headline offer and CTA. **Facts**: F3 $3.99 and F4 $5 both land on the checkout screen against a $200 zero-interest headline. **No screenshot exists — actual prominence is unverified; this finding states the standard, not a verdict.**

Authorities (**[SUPERVISORY/EXAM]**):

- corpus/exam_manuals/cfpb_supervision_exam_manual/pages_1741_1800.md, UDAAP Manual V.3 p1752 (FTC "four Ps"): "Is the statement prominent enough for the consumer to notice? … easy-to-understand format that does not contradict other information … location where consumers can be expected to look … close proximity to the claim it qualifies?"
- corpus/exam_manuals/ftc_dotcom_disclosures.md, Page 3: "Required disclosures must be clear and conspicuous … consider its placement in the ad and its proximity to the relevant claim. The closer the disclosure is to the claim to which it relates, the better."
- corpus/exam_manuals/cfpb_supervision_exam_manual/pages_1741_1800.md, UDAAP Manual V.3 p1761: "Through a review of marketing materials, customer agreements, and other disclosures, determine whether, before the consumer chooses to obtain the product or service … All materials clearly and prominently disclose the fees, penalties, and other charges that may be imposed and the reason for the imposition."
- corpus/exam_manuals/cfpb_supervision_exam_manual/pages_1741_1800.md, UDAAP Manual V.3 p1762: "The customer's attention is drawn to key terms, including limitations and conditions, that are important to enable the consumer to make an informed decision."
- corpus/exam_manuals/ftc_dotcom_disclosures.md, Page 11: "Simply making the disclosure available somewhere in the ad, where some consumers might find it, does not meet the clear and conspicuous standard."

**Implication**: examiners would ask whether $3.99 and the $5 tip are presented *before* the "get my advance" CTA, proximate to the offer, and not visually subordinated to it. The four Ps are the examiners' screen-by-screen test.

**Conditions/exceptions**: text-described-only screen; cannot verify layout, contrast, button hierarchy, or scroll behavior from corpus. Recommend visual/copy review when a mock exists.

**Control**: screenshot audit against the four Ps + UDAAP p1761–62 checklist; confirm fee text appears before/at the CTA, not only in terms links.

### F-E. CFPB examination lens on optional add-ons/tips: opt-in evidence, charging without completed authorization, "optional" disclosure

**Trigger**: add-on/optional charge on a financial-product checkout (F4 tip).

Authorities (**[SUPERVISORY/EXAM]**):

- corpus/exam_manuals/cfpb_supervision_exam_manual/pages_0241_0300.md, Credit Card Add-on Procedures p279: deceptive practices include "Fail to disclose that the products were optional or representing that the products were an 'additional feature' of the account."
- corpus/exam_manuals/cfpb_supervision_exam_manual/pages_0241_0300.md, p280: "consumers verbally agreed to enrollment but never returned the authorization form. These consumers were still charged for the product despite not completing the second step" — charged-but-not-benefitting pattern.
- corpus/exam_manuals/cfpb_supervision_exam_manual/pages_0661_0720.md, Small-Dollar Lending Procedures p663: "Determine whether the lender receives and documents the consumer's express authorization prior to adding optional products or services… Review methods of obtaining authorization to ensure that customer affirmatively selects product."
- corpus/exam_manuals/cfpb_supervision_exam_manual/pages_1741_1800.md, UDAAP Manual V.3 p1759: "The entity conducts prior UDAAP reviews of advertising and promotional materials… evaluates initial and subsequent disclosures… reviews new products and changes in the terms and conditions of existing products for potential UDAAP concerns."
- corpus/exam_manuals/cfpb_supervision_exam_manual/pages_0241_0300.md, p282: "Were UDAAP reviews done of other types of products, such as 'add on' products…"

**Implication**: examiners would treat the tip as an optional add-on: (1) documented affirmative opt-in before charge; (2) no charging without completed consent step; (3) honest "optional" labeling (no implication it is part of the advance); (4) complaint/refund handling for tip disputes; (5) UDAAP review of the checkout design before launch.

**Conditions/exceptions**: add-on procedures are credit-card-specific; the transferable principle (express authorization + clear optionality) appears in the general UDAAP procedures and small-dollar procedures too.

**Control**: capture opt-in event logs (timestamp, screen state); test refund path for wrongly-charged tips; confirm decline-without-consequence.

### F-F. Abusive theory (separate from deception): materially interfering with cost understanding / taking unreasonable advantage

**Trigger**: default charge + cost complexity on a checkout.

Authorities (**[SUPERVISORY/EXAM]** — manual summaries of Dodd-Frank §1036 standards; statutory text **[UNVERIFIED — COUNSEL CHECK]**):

- corpus/exam_manuals/cfpb_supervision_exam_manual/pages_0601_0660.md, Small-Dollar Lending Procedures p656: "An abusive act or practice: (1) materially interferes with the ability of a consumer to understand a term or condition… or (2) takes unreasonable advantage of – a lack of understanding… of the material risks, costs, or conditions…"
- corpus/exam_manuals/cfpb_supervision_exam_manual/pages_1741_1800.md, UDAAP Manual V.3 p1747: "it is unlawful for any provider of consumer financial products or services… to engage in any unfair, deceptive or abusive act or practice" (manual restatement of Dodd-Frank Title X §1036; footnote 1 cites "Dodd-Frank Act, Title X, Subtitle C, Sec. 1036" — statutory text itself not in corpus).

**Implication**: if the pre-selected tip causes consumers to misread what the advance costs (or the flow exploits their lack of understanding of costs/conditions), the abusive prongs 1–2 are the examiners' framing even where a pure deception case is arguable. Unfairness prongs (substantial injury, not reasonably avoidable, not outweighed by benefits — UDAAP p1747–1749 **[SUPERVISORY/EXAM]**) fit a default-charged tip consumers cannot practically avoid.

**Conditions/exceptions**: abuse findings are fact-heavy ("particular facts in a case are crucial", UDAAP p1763); a clearly optional, default-off tip with no influence on the advance is much weaker.

**Control / counsel question**: does any consumer research show users believe the $5 is part of the cost of the advance?

### F-G. E-SIGN: corpus supports the consent architecture via CFPB manual + two binding reg cross-references, but not the statute itself

**Trigger**: legally required disclosures delivered electronically (terms, receipts, notices for F1–F4).

Authorities:

- corpus/exam_manuals/cfpb_supervision_exam_manual/pages_0661_0720.md, Consumer Leasing Manual p674 **[SUPERVISORY/EXAM]**: "The E-Sign Act does not mandate that institutions or consumers use or accept electronic records or signatures. It permits institutions to satisfy any statutory or regulatory requirements by providing the information electronically after obtaining the consumer's affirmative consent." Pre-consent information required: paper/non-electronic option; right to withdraw consent and consequences "including fees"; scope of consent; withdrawal/contact-update procedures; "the methods by which a consumer may obtain, after consent and upon request, a paper copy of an electronic record… and whether any fee will be charged." Consent must be given "in a manner that 'reasonably demonstrates that the consumer can access information in the electronic form…'"; hardware/software changes require notice and free withdrawal.
- corpus/exam_manuals/cfpb_supervision_exam_manual/pages_1561_1620.md, Interagency TILA Procedures p1600 **[SUPERVISORY/EXAM]**: same five-item pre-consent list, citing "15 U.S.C. 7001(c)(1)(B)".
- corpus/primary/12_cfr_1002_reg_b_ecoa/01_subpart_a_general.md, § 1002.4(d)(2) **[BINDING — primary corpus]**: written ECOA disclosures "may be provided to the applicant in electronic form, subject to compliance with the consumer consent and other applicable provisions of the Electronic Signatures in Global and National Commerce Act (E-Sign Act) (15 U.S.C. 7001 et seq.)", with listed exceptions "without regard to the consumer consent" when accompanying an electronic application.
- corpus/primary/12_cfr_1005_reg_e_efta/01_subpart_a_general.md, § 1005.19(e) **[BINDING — primary corpus]**: prepaid account agreements may be provided electronically "without regard to the consumer notice and consent requirements of section 101(c) of the [E-Sign Act]" (prepaid-specific carve-out; shows E-SIGN consent is the default rule regulators cross-reference).

**Implication**: if the advance's required disclosures are e-delivered, the corpus-supported checklist is: affirmative consent + the five pre-consent disclosures + demonstrated-access consent mechanism + withdrawal path + retention. **Caveat**: the E-SIGN statute text (15 U.S.C. 7001 et seq.) is NOT in corpus/primary (searched; only incidental reg references) — the full §101(c) requirements are **[UNVERIFIED — COUNSEL CHECK]**; the manual summaries above are the only in-corpus substantiation. Whether any paycheck-advance disclosure is "legally required written disclosure" at all depends on the TILA/Reg Z trigger analysis (separate scout lane) — conditional here.

**Control / counsel question**: does the checkout capture an E-SIGN-compliant consent event with the five pre-consent items before e-delivery? Retention of consent evidence? Counsel: confirm §101(c) text against the statute.

### F-H. Conditional: negative-option/ROSCA and cancellation-friction angles only if continuity/refund friction exists

**Trigger**: if the tip/fee ever recurs, or if dispute/refund paths are friction-laden.

Authorities (**[SUPERVISORY/EXAM]**):

- corpus/exam_manuals/ftc_dark_patterns_report.md, Page 11: "ROSCA prohibits charging for goods and services sold over the internet using a negative option feature unless the seller (1) clearly and conspicuously discloses all material terms of the transaction before obtaining the consumer's billing information; (2) obtains a consumer's express informed consent…; and (3) provides simple mechanisms for a consumer to stop recurring charges."
- corpus/exam_manuals/ftc_dark_patterns_report.md, Page 14: "negative option sellers should provide cancellation mechanisms that are at least as easy to use as the method the consumer used to buy the product"; sludge = "a high friction experience that, by its nature, causes people to become fatigued and give up… also a dark pattern, an unfair practice under the FTC Act, and a ROSCA violation".
- corpus/exam_manuals/ftc_dark_patterns_report.md, Page 12 (Health Formulas): "advertising 'free' trial offers… but then automatically charging… unless they took action to cancel. According to the complaint, the free trial was prominently displayed, while the monthly charges were buried in the middle of smaller, dense font."

**Implication**: with the facts given (one-time advance, no stated subscription), ROSCA/forced-continuity findings are **conditional only**. They activate if: tip converts to recurring enrollment, advance is bundled with a subscription, or refund/dispute flows require multi-screen friction (ABCMouse analogue).

**Control**: confirm no continuity enrollment in checkout data model; test refund path for a failed/declined advance.

## Conditions & open questions

1. **M4 (tip/fee effectively required?)** is the pivot fact. If declining the $5 tip (or the $3.99) affects advance approval, amount, or speed, findings F-A/F-B/F-F strengthen materially; if the advance is identical without them, the deceptive/unfair case weakens to a prominence question (F-D).
2. **"Free"/"instant" accuracy**: verify real ACH timing (3 business days?) and real push timing, and that no other charges exist (M5). No corpus rule specifically governs "instant" claims — general deception test applies only.
3. **Entity model (M1)**: UDAAP applies to "any provider of consumer financial products or services" per UDAAP Manual p1747 **[SUPERVISORY/EXAM]**; whether the advance is a credit product, an earned-wage-access service, or a bank-partner product changes which exam manual applies (small-dollar lending procedures vs UDAAP procedures vs state law). **[UNVERIFIED — COUNSEL CHECK]** — corpus contains no earned-wage/paycheck-advance-specific examination guidance (searched).
4. **State law (M6)**: corpus has no state-law materials for earned-wage advances, tip regulation, or state UDAP analogues. Corpus gap; counsel check.
5. **TILA/Reg Z overlap**: whether "zero-interest" + fees triggers finance-charge/APR characterization is out of this pack's scope (other scout); noted because UDAAP p1754 references Reg Z advertising rules for dwelling-secured credit and says "Similar practices could be identified as deceptive in other product lines."
6. **No screenshot/mock exists**: every prominence, hierarchy, and layout statement above is a standard, not a finding about the actual screen.

## Corpus gaps

- **No tip/gratuity-specific guidance** anywhere in corpus (searched "tip gratuity", "tip": only TILA "Total Interest Percentage" hits). Findings F-A/F-E use add-on, pre-checked-box, and preselection analogies — flag as analogical.
- **No "instant" claim-specific rule** in corpus; timing claims judged only under general deception/net-impression standards.
- **E-SIGN statute (15 U.S.C. 7001 et seq.) not in corpus/primary**; only CFPB manual summaries (p674, p1600) and incidental reg cross-references (Reg B §1002.4(d)(2), Reg E §1005.19(e)). Full §101(c) requirements → **[UNVERIFIED — COUNSEL CHECK]**.
- **FTC Act §5 and Dodd-Frank §1036 statutory texts not in corpus/primary**; CFPB/FTC manual material is supervisory/guidance, not statutory mandate. → **[UNVERIFIED — COUNSEL CHECK]**.
- **No state-law materials** (earned-wage advance statutes, tip laws, state UDAP).
- **No earned-wage/paycheck-advance-specific examination guidance** in the CFPB manual slice (closest: Small-Dollar Lending procedures pp654–663 describing bank "advance" products — direct deposit advance / early access advance).
- **No screenshot/mock**: visual prominence cannot be verified; findings state standards and tests, not layout verdicts.
