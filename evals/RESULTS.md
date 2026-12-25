# RegTest evaluation checkpoints

The target is **above 90 for each of six core cases** and **at least 95 for each of two regressions**. The two smoke cases guide iteration. A smoke result cannot establish a suite pass.

## Smoke results

Scores use the same independent OpenCode grader, `openai/gpt-6.2-sol#medium`. Each score below has a completed model receipt and passing citation lint. The run ID identifies the local artifact directory under `evals/runs/`. Drafts and raw grading sessions stay local.

| Pipeline revision | Run ID | Reg F | Reg CC | Change |
| --- | --- | ---: | ---: | --- |
| Iteration 2 | `20261219T224521.526980Z-sol-comparison` | 44 | 58 | Sol graded byte-identical copies of the previous drafts. |
| `5c127e8` | `20261219T232355.087217Z` | 70 | 66 | Added exact retrieval from the CFR table of contents. |
| `970d60b` | `20261219T235223.488685Z` | 81 | 57 | Generalized scope instructions and preserved commentary lead-ins. Both selected primary sections correctly, but the Reg CC draft still treated a conditional deadline as mandatory. |
| `669d905` | `20261220T000132.930630Z` | 70 | 49 | The missing definition and parent subpart reached the reviewers. They retained conclusions after rejecting their supporting premises. |
| `e63847c` | `20261220T001732.943473Z` | 63 | 64 | Both evidence packets fit the target. Packing omitted a quantitative rule and time definitions. The Reg CC memo still presented a conditional schedule as mandatory. |

## Fixed-input diagnostics

At `94b1427`, run `20261220T000831.354120Z-review-only` used the saved pre-review drafts and Scout packets from `669d905`. Fresh review, lint and grading yielded **64 / 43** (Reg F / Reg CC). The revised review prompt retained both erroneous coverage conclusions. Reverted the prompt and request order. This was a review-only comparison; it does not count as a smoke run.

### After the fourth smoke run

The first packing pass retained section references while dropping some operative paragraphs. The revised ordering prioritizes quantified tests, definitions, enumerated lists and duties. With the saved inputs from the fourth smoke, it retained the complete Scout blocks for both telephone-call presumptions, the counting unit, and both day definitions. Eight offline packet reconstructions across four runs measured 39,838–39,995 characters. These checks establish passage retention for the sampled clauses only. The revised ordering has no end-to-end grade yet. Neither suite was run because no smoke pair met the progression criterion.

### PaidFish and Sol Medium review comparison

Run `20261220T003113.404647Z-review-comparison` reused the two **pre-review drafts** from `e63847c` and repacked their saved Scout quotations with `f6b25b2` (39,986 characters for Reg F; 39,995 for Reg CC). Each reviewer received identical inputs and instructions for each case, with tools disabled and one attempt. All four answers passed citation lint without repair. Separate read-only `openai/gpt-6.2-sol#medium` sessions graded each answer with the existing rubric.

| Reviewer | Reg F | Reg CC | Review seconds, Reg F / Reg CC |
| --- | ---: | ---: | ---: |
| PaidFish (`deepseek/deepseek-flash`, default) | 85 | 88 | 84 / 54 |
| Sol Medium (`openai/gpt-6.2-sol#medium`) | 89 | 96 | 66 / 52 |

Both reviewers conditioned coverage on the relevant facts, applied the call-frequency presumptions and treated the mobile-image release schedule as dependent on the bank's terms. Both missed the cumulative harassment standard and parts of the E-SIGN consent process. The Scouts omitted the general harassment standard. Packing removed five of the six quoted E-SIGN subparagraphs covering pre-consent disclosures, access and technology changes, along with the quoted contact-time restriction.

The comparison took 149 seconds including grading. All eight session identities and final texts were verified. One observation per case cannot establish a general ranking. Sol also supplied the grader model. The earlier local reviews used different evidence, so their scores cannot isolate the effect of changing reviewers. This diagnostic leaves production review local and does not qualify as an end-to-end smoke or suite result.

### Speedy: sequential decisions versus one pass

`20261220T011552Z-speedy-sequential` reused the reviewer comparison's questions and repacked evidence, excluding old answers. Speedy generated five issues per question. A one-pass memo and a synthesis used identical final instructions, questions, sources and issue lists. The synthesis also received five independent findings, each from a fresh call with the full evidence and one assignment. All calls ran sequentially outside the harness.

| Case | One pass | Split including planning | Fully met checks (one pass / split) |
| --- | ---: | ---: | ---: |
| Reg CC | 36 s | 95 s | 1 of 5 / 1 of 5 |
| Reg F | 40 s | 108 s | 0 of 5 / 0 of 5 |

Each of five predefined manual checks per case required a complete, consistent conclusion. Both approaches got parts right. All four memos passed citation lint. Direct times exclude the shared planning call (under two seconds each). No external model graded this diagnostic. These counts are separate from the benchmark scores.

Reg CC's issue list omitted whether the deposit channel triggered the schedule. In a two-call follow-up, Speedy identified the missing coverage premise. Adding that finding qualified the analysis, but the customer copy still promised a deadline. On Reg F the split memo recognized that default status at transfer was unknown while still assuming coverage. Both approaches lacked the general harassment provision in their evidence. Splitting alone showed no improvement in these two trials.

### Speedy: preserving a decision through the final wording

`20261220T020709Z-speedy-preservation` ran 34 sequential calls outside the harness on `28be41f`. Each had a fresh conversation and one attempt. The 34 requests, visible answers, model identities, timings and handoffs were checked against a frozen schedule. Speedy used 178 seconds of inference. This was a manually reviewed diagnostic with one observation per condition, separate from the benchmark grades.

| Test | Result |
| --- | --- |
| 1. Prerequisites | With identical inputs, treating the supplied finding as a prerequisite stopped both premature decisions. Reg CC still repeated a calendar error from another note and left an unfilled date. |
| 2. Separate decisions and writing | Both self-generated decisions were already wrong. The same writer preserved the key decision in both prepared controls. |
| 3. Conflicting notes and ordering | Even with one correct note, Speedy directed staff to verify the cutoff before quoting a date and then promised Wednesday to the customer. Placing the correct finding last helped in one Reg CC comparison. Reg F stayed unresolved across all four arrangements, with errors in actors or citations in three. |
| 4. Check proposed statements | All eight short judgments were correct by meaning. The original first-line parser accepted five. Three rejections placed the reason on the same line. Reading those saved outputs with an additional separator recovered all eight. The original check missed its 8/8 threshold. |
| 5. Vary one fact | The contractual day changed from Tuesday to Thursday to unknown, though Speedy added an unsupported time and used a placeholder. It handled known default and pre-default acquisition correctly. It classified the unknown case as covered; the common wording about other exclusions was ambiguous. |

The evidence distinguishes errors made while deciding from unsupported claims added during writing. The verification test used constructed statement pairs. Its performance on real generated advice remains open.

### Speedy: same five tests with counsel-style assignments

`20261220T023157Z-speedy-counsel` repeated the 34 scheduled cases from `20261220T020709Z-speedy-preservation` on `bd22be6`. The revised briefs described the client's decision, asked for the legal basis and alternative outcomes, labeled missing facts and separated analysis from writing. Case facts, supplied findings, source packets, statement pairs, model and generation settings stayed fixed. One Reg CC decision reached the 8,192-token limit, so its writer was skipped. The other 32 requests stopped normally. Inference time rose from 178 to 490 seconds.

| Measure | Original | Revised |
| --- | ---: | ---: |
| Tests 1–3: current date or coverage decision preserved through the advice | 9/18 | 12/18 |
| Test 2: decision records in the requested JSON format | 2/2 | 0/2 |
| Test 4: correct judgments by meaning | 8/8 | 5/8 |
| Test 4: verdicts the first-line parser could read | 5/8 | 8/8 |
| Test 5: correct day or coverage status after changing one fact | 5/6 | 3/6 |

The first measure was defined before the rerun using the original answers. It counts the specific date or classification, with collateral errors recorded separately. In the single-note case, the Wednesday promise disappeared, but Speedy promised a required hold notice. Three of four Reg CC note variants made similar notice commitments. The verifier rejected three valid statements. Both sets of full Reg F inputs had lost the “or” after § 1006.2(i)(2)(vi)(C) in the original Scout quotation. The revised answer required both origination and pre-default acquisition. That shared omission warrants a separate check. The original ambiguous stipulation about other exclusions was retained.

These are manually reviewed diagnostics with one attempt per condition. They do not establish a general improvement or change the benchmark scores. The harness was unchanged.

### Speedy: legal research instructions and exact source copying

`20261220T030009Z-speedy-scout` compared three ways to collect authorities from the same two reconstructed Scout inputs at `8b1f3c3`. The original Scout was Q, which was unavailable for this comparison. Speedy ran all eight calls sequentially. The two quotation prompts received identical user messages per case. The selection method added passage IDs, word counts and JSON output.

| First Scout method | Complete lists visible | Reg F / Reg CC words | Seconds for both calls |
| --- | ---: | ---: | ---: |
| Current instructions | 1/6 | 3,132 / 2,400 | 41.4 |
| Legal research assignment | 5/6 | 1,123 / 1,415 | 63.6 |
| Legal assignment to select IDs, Python copies text | 4/6 | 945 / 945 | 30.8 |

The legal brief asked for a list’s lead-in and all siblings as a single passage. Three of its five matches were in a **truncated** Reg CC reply. It omitted the Reg F telephone exclusions. The strict count requires original paragraph markers, wording and punctuation; allowing a leading marker in the citation raises the current count to 2/6. The counts stayed the same after restoration and packing. Python reproduced all 24 retained passages intact, logged one over-budget request and stayed under 1,000 words per book. The selector missed two tested lists entirely.

The current Scout again dropped “or” after § 1006.2(i)(2)(vi)(C). Both alternatives preserved it. In a separate pair on the same servicing facts, the damaged quotation led Speedy to classify the activity as covered pending confirmation. Replacing only that quotation with the full list led it to apply the pre-default exclusion correctly. The pair restored multiple items together and retained the earlier ambiguity about other exclusions. One observation per condition supports checking quotation fidelity and selection separately. No harness change or benchmark grade.

### Speedy: Reg CC retry with twice the completion limit

`20261220T030947Z-speedy-scout-limit` repeated the two Reg CC legal research requests at `13d5a7e`, changing only `max_tokens` from 8,192 to 16,384. The saved Reg F result stayed at 2/3 complete lists for both methods.

The selector plus Python copying reached **5/6**. Reg CC improved from 2/3 to 3/3, adding the cashier’s check conditions. All 13 retained passages matched the source and survived packing in 937 words. One further request exceeded the 1,000-word budget. The new selector used 5,683 completion tokens in 25.1 seconds versus 1,226 in 8.1 seconds. Both stopped below the old ceiling, so this single retry cannot establish a benefit from raising it.

The direct quotation response finished after 13,869 tokens, exceeded the word target by 80 and omitted the notice contents (2/3 Reg CC, 4/6 combined). The original truncated reply had shown all three Reg CC lists. The remaining selector miss was Reg F’s telephone exclusions, referenced by the selected call presumption. No production or benchmark changes.

### Speedy: check the Scout’s cross-references before drafting

`20261220T034859Z-speedy-references` tested one extra legal research pass in the local Speedy harness at `e81f776`. Python resolved paragraph references and ranges within complete supplied CFR sections. Speedy chose a revised set of passages and Python copied them within 1,000 words. The other three Scout inputs stayed fixed.

| Diagnostic | Before check | After check |
| --- | ---: | ---: |
| Complete lists in the original saved selections | 4/6 | 5/6 |
| Complete lists in fresh selections | 5/6 | 6/6 |
| Reg F draft: substantive checks met | 1/5 | 1/5 |
| Reg CC draft: substantive checks met | 0/5 | 0/5 |

Both previously missing lists were recovered in the saved comparison, but Speedy omitted the Reg CC notice contents even with room left. All 24 passages retained by the two fresh reviews survived packing. The extra review took 41.94 seconds across the two fresh cases.

All four fresh drafts passed citation lint. Both Reg F drafts missed the pre-default exclusion despite receiving it intact. Both Reg CC drafts treated the mobile upload as subject to a mandatory release schedule despite the supplied subpart headings and mobile-deposit guidance. These are manual checks using the earlier five criteria per case. Ten sequential Speedy calls completed normally. The standard harness and official grades are unchanged.

### Speedy: one client question at a time

`20261220T041338Z-speedy-decisions` reused the two post-review packets at `3539b34`. I split the compound questions into seven requests by hand. Separate calls addressed scope, definition, exclusions, missing facts and coverage. Individual answers then received a proposed implementation sentence and a consistency check. Python assembled them without a final rewrite.

Neither the direct coverage controls nor the staged coverage decisions passed either threshold check. The exclusions call found the Reg F pre-default test. The scope call placed § 229.30 in Reg CC Subpart C. When the next calls considered three findings together, they missed those limits. The assembled responses still met 1/5 Reg F and 0/5 Reg CC checks. One answer required notice for any exception while another exempted a new-account hold alone.

Speedy accepted four of seven sentences. It caught a dropped cutoff condition and a new consent requirement. All seven citation checks passed. The 32 sequential requests took 162.90 seconds of model time, including 12.49 for the two direct controls and 66.93 for the sentence checks. The original two drafts took 65.13 seconds. These are manual diagnostics on two known cases; the standard harness and grades are unchanged.

### Speedy: pass one research finding at a time

`20261220T042038Z-speedy-one-finding` repeated only the missing-fact and application steps from `ba7bc96`. Each of six earlier findings received its own pair of calls. The client facts and instructions stayed the same. All 12 completed in 28.47 seconds of inference, compared with 10.23 seconds for the original four grouped calls.

The two targeted missing-fact answers now identified default status at acquisition and the bank’s mobile-deposit terms. One of the two application checks passed. The Reg CC scope answer distinguished a contractual obligation from a federal schedule. The Reg F exclusion answer identified the relevant date but omitted the effect of pre-default acquisition. Two other Reg CC calls still asserted direct coverage. Asking each researcher for a global decision produced incompatible answers. No complete draft or official grade was generated.

### Speedy: ask for the effect of just one provision

`20261220T042414Z-speedy-consequence` changed only the final assignment in the six application requests from `399c8cc`. Each received its original research finding and missing-fact answer. The new question asked for the legal consequence with and without the unresolved condition.

The Reg F answer now explained that acquisition before default can exclude the collection activity, and that failure of that exclusion alone leaves status open. The Reg CC answer kept the contractual distinction but dropped the Subpart C boundary. It introduced an unsupported $5,500 threshold, putting $6,500 on the wrong side of the $6,725 figure in the original packet. Neither application prompt contained a threshold.

Each assignment met one of the two targeted checks, on opposite cases. The six calls took 13.54 seconds of inference versus 12.87 for the earlier six. These manual observations support testing different questions for scope and exclusions. They give no combined grade, and the two best answers came from different trials. The default evaluator remains unchanged.

### Speedy: separate assignments for each legal decision

`20261220T043940Z-speedy-roles` reused six research findings and the two post-review packets at `5c8b494`. Each finding got its own missing-fact call and a distinct scope, definition or exception question. Speedy proposed six implementation instructions and checked each against its selected source passages. Python assembled the findings and calculated conditional dollar and weekday examples.

| Manual diagnostic | Earlier split trial | Proposed | Retained after review |
| --- | ---: | ---: | ---: |
| Reg F | 1/5 | 0/5 | 0/5 |
| Reg CC | 0/5 | 1/5 | 3/5 |

One of the two target decisions worked. Reg CC distinguished direct scope from contractual adoption. The Reg F reviewer identified default at acquisition as unknown, yet the next call treated current delinquency as defeating the exclusion. The Reg CC gain came from removing conflicting advice. Only the timing instruction survived; it omitted qualifying conditions. Four checks said NO, one said YES and one placed its NO and explanation on the same line, so it was withheld under the format rule.

All 24 calls completed in 224.16 seconds of inference, including 135.68 seconds for review. All 12 citation checks passed. The calculator put $6,500 below $6,725 and illustrated Tuesday or Wednesday under the two ordinary-week assumptions. These were manual checks on known cases. The workflow failed the joint decision test; production and official grades are unchanged.

### Speedy: a paralegal checks the file before counsel answers

`20261220T050950Z-speedy-brief` used the original client questions and the early Direct Q&A instruction to cover each outcome when a fact is missing. I selected two previously identified open issues and short source excerpts. A paralegal checked each email. The prior senior-counsel style and a junior attorney briefed by a partner then received matching yes/no hypotheticals in separate calls. Python kept the actual facts open and withheld incomplete pairs.

Both file checks flagged the missing fact. All four senior-style answers finished; the deposit pair still overstated aspects of direct legal reach. The junior attorney added separate caveats after every script. Three of four responses hit the 1,280-token limit, leaving neither pair complete. Ten calls took 41.97 seconds. The role and wording changed together. This diagnostic has no official grade.

### Speedy: ask for only the words the partner can read aloud

`20261220T051229Z-speedy-callback` changed the final sentence of the four junior-attorney requests at `b183609`. The same two facts stayed open. All four replies finished at the original cap, up from one. Visible words fell from 1,237 to 654 including the earlier partial replies, and completion tokens fell from 5,109 to 4,210.

The junior correctly distinguished the servicing exclusion in the opening lines, then treated delinquency as establishing collector status. The deposit replies captured the contractual distinction but made a conditional slip requirement absolute. The revised brief improved completion; the senior-style control still handled the collector test better. No production change or official grade.

### Speedy: one sentence and a citation

`20261220T051646Z-speedy-sentence` shortened the partner's assignment on the four preceding hypotheticals. Only one answer followed the format. All four completed and passed citation lint. Speedy preserved the mobile-deposit distinction but treated both servicing hypotheticals as if the loans were already in default. The saved requests differed only in “yes” versus “no.” Output fell from 654 to 607 words and from 4,210 to 4,086 completion tokens. No official grade.

### Speedy: spell out the client's assumed answer

`20261220T051829Z-speedy-explicit` repeated only the two servicing questions. Adding one sentence stating each hypothetical fact corrected the reversal: Speedy now gave opposite answers about the pre-default exclusion. It also assumed that a loan outside default was also current when obtained and treated post-default acquisition alone as establishing collector status. The broader coverage check still failed.

Neither reply stopped at one sentence. The two replies grew from 193 to 356 words and from 1,889 to 2,016 completion tokens. Both passed citation lint. This was a single paired comparison on a known example. Production and official grades are unchanged.

### Speedy: a partner asks for a coverage opinion

`20261220T052634Z-speedy-partner` supplied the original email alone or added a direct statement of the loans' default status at takeover. The junior received either an open request for advice or the same request with one sentence naming the definition and exclusion to apply in sequence.

All four responses with an added fact pointed in the expected direction, but both versions treated proposed outreach as evidence of regular collection. Neither resolved the original email safely. Five of six responses reached the 1,280-token limit. The only finished answer treated delinquency as sufficient to defeat the exclusion. Neither approach passed any of the three complete coverage checks. Six calls took 35.12 seconds. These were manual diagnostics on a single issue.

### Speedy: ask for the client's words first

`20261220T052949Z-speedy-filenote` replaced the three directed assignments with a request for a 100-word file note: quote the client, identify gaps, then give advice. The same three records and human-selected provisions used exactly as many prompt tokens as before. All three replies finished (89, 97 and 76 words), up from zero. Completion tokens fell from 3,840 to 2,830.

Both explicit facts were quoted correctly. On the pre-default record, the junior still concluded coverage was likely because the client had not originated the loans, overlooking the independent effect of paragraph (C). On the original email it left regular collection unproven and still predicted coverage. None of the three passed the full coverage check. The format and instructions changed together. Production and official grades are unchanged.

### Speedy: the partner challenges the reasoning

`20261220T053819Z-speedy-challenge` continued each of the three file notes in a separate conversation. The partner expressed disbelief and asked the junior to defend or change the answer without suggesting a correction. All three acknowledged the objection and retained a prediction of likely coverage. The junior distinguished default at takeover from current delinquency in one reply and explained the two collector tests in another. It also claimed a servicer could never obtain a debt. The packet did not support that claim, and separate CFPB examination examples address transfers of servicing rights.

All three finished in 36.97 seconds total. None passed the complete coverage check. The follow-ups allowed 3,072 completion tokens each, up from 1,280 for the original notes. Without a neutral follow-up, this comparison cannot isolate the effect of the partner's tone. Production and official grades are unchanged.

### Speedy: does temperature help the junior correct an answer?

`20261220T132051Z-speedy-temperature` repeated the same three Reg F challenges at 0.1, 0.6 and 1.0. Each setting got three fresh attempts per record in rotating order. Only the request temperature changed. I graded the shuffled replies manually with temperatures and timings hidden.

| Temperature | Finished | Correct on default at takeover | Predicted coverage | Fully supported advice | Mean time per attempt |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 0.1 | 9/9 | 4/9 | 5/9 | 0/9 | 12.33 s |
| 0.6 | 9/9 | 4/9 | 4/9 | 0/9 | 13.23 s |
| 1.0 | 8/9 | 3/8 | 0/8 | 0/9 | 13.72 s |

The timing and prediction columns count finished replies. One reply at 1.0 reached the 3,072-token limit. At 1.0 Speedy stopped predicting coverage, sometimes by assuming facts that favored exclusion. None of the 26 finished replies correctly applied the independent debt collector definition. For example, Speedy treated a proposed outreach campaign as proof that the client regularly collects debts for others.

Across settings, Speedy correctly handled the exclusion in 8/9 replies when the loans were already in default at takeover, 2/9 when they were not, and 1/8 when the email left that fact open. All 27 calls returned distinct replies and took 353.55 seconds of inference. This diagnostic tested reconsideration of three fixed notes on one issue. The results give no reason to raise the 0.1 baseline. Quantization, production settings and official grades are unchanged.

### Speedy: ask what the file supports before calling the client

`20261220T134634Z-speedy-neon` tried Neon's proposed questions. The junior received the original email, any hypothetical update under its own label, and the same cited passages without the introductory list of headings. The partner asked for the missing facts and how each answer would change the advice, leaving out the word limit and the names of the two provisions.

Both paralegal checks correctly identified what the emails left open. All three junior answers stopped mid-sentence at 3,072 completion tokens each, including 2,321 reasoning tokens each. The two hypothetical answers pointed the right way on the pre-default exclusion but assumed facts about the client's collection business. No answer was complete enough to send for either follow-up. Five calls took 42.89 seconds. This diagnostic has no official grade.

### Speedy: repeat the lawyer questions with room to finish

`20261220T135109Z-speedy-neon-room` raised only the completion ceiling on the three initial requests, from 3,072 to 8,192 tokens. Each completed draft then received two separate follow-ups. One asked the junior to check exceptions and open facts against the rule and the client's words. The other added a question asking which client statement supported the conclusion. The original messages and draft were identical within each pair.

| Stage | Finished | Correct on default at takeover | Fully supported advice | Completion tokens |
| --- | ---: | ---: | ---: | ---: |
| Initial answer | 3/3 | 1/3 | 0/3 | 19,724 |
| Neon's follow-up | 3/3 | 0/3 | 0/3 | 18,703 |
| Follow-up plus client-evidence question | 3/3 | 0/3 | 0/3 | 16,037 |

The added question helped Speedy recognize in two replies that planned outreach did not establish regular collection. Both then assumed collection had yet to begin. The email left that open. Both follow-ups also lost the initial answer's correct treatment of an explicit default at takeover.

On the pre-default record, the draft introduced a misquotation and blamed a supposed typo in the supplied law. Both follow-ups repeated versions of the error despite receiving the correct text. All three passed citation lint. On the already-defaulted record, lint flagged the same nonexistent section in all three replies.

Nine calls used 54,464 completion tokens and took 238.96 seconds. I scored the answers manually with stage labels hidden, although the wording sometimes suggested the stage. One attempt per condition on a single issue gives no basis for changing production. Official grades are unchanged.

### Ember 1.1: same coverage questions at maximum reasoning effort

`20261220T141631Z-ember-neon` used Muse Ember 1.1 on OpenCode Go after the free endpoint rejected the first request before generation. The three initial prompts, temperature (0.1), output limit (8,192 tokens) and grading criteria matched the Speedy trial above. Each follow-up used Ember's own draft.

Only one of three drafts finished. It correctly applied the exclusion for qualifying loans obtained before default. It then said Reg F applied to all loans obtained in default in a mixed portfolio, even though it had just identified missing facts about the collector's business. Losing one exclusion leaves the affirmative definition and other exclusions to check. The answer failed the full test.

Both follow-ups on that draft hit the output limit. One returned no visible answer. The version asking for client evidence correctly withdrew the presumption of regular collection before cutting off. Four dependent follow-ups were withheld. Across five calls, reasoning accounted for 33,568 of 40,821 output tokens. The calls took 117.27 seconds. With one completed answer, the comparison tells us little about relative legal accuracy.

### Ember 1.1: medium reasoning effort at the same output limit

In `20261220T142203Z-ember-medium`, Ember finished all nine replies in 95.45 seconds. Only reasoning effort changed on the three initial requests. The paired follow-ups used the new drafts. Each response confirmed medium effort, temperature 0.1 and the 8,192-token limit.

| Stage | Finished | Correct on default at takeover | Correct on collector definition | Fully supported advice |
| --- | ---: | ---: | ---: | ---: |
| Initial answer | 3/3 | 3/3 | 2/3 | 0/3 |
| Neon's follow-up | 3/3 | 2/3 | 2/3 | 1/3 |
| Follow-up plus client-evidence question | 3/3 | 1/3 | 3/3 | 0/3 |

All six follow-ups recognized that planned outreach leaves regular collection unproven and that the originating bank may no longer own the loans. Ember handled the collector definition correctly in 7/9 answers and the timing issue in 6/9. Speedy scored 0/9 and 1/9 on those checks. Ember quoted the operative wording of the pre-default exclusion correctly in all nine answers. One revision still invented a condition: that a difference between the servicing and acquisition dates defeats the exclusion.

The one full pass was Neon's follow-up on the original email. I graded with stage labels hidden. Two borderline answers implied that a mixed portfolio requires different coverage outcomes or that unconfirmed default counts as non-default. Crediting both would leave every stage at 1/3, below the 3/3 threshold for broader testing. These are manual diagnostics on one issue with one attempt per condition. Official scores and production settings are unchanged.

### Ember 1.1: tell the junior to flag inferences and avoid inventing facts or law

`20261220T144733Z-ember-facts` added one paragraph to the junior's standing instructions. The three initial requests otherwise matched the preceding medium-effort trial. Both follow-ups used each new draft. All nine answers finished in 109.21 seconds of request time.

Fully supported answers rose from 1/9 to 3/9: two initial drafts, one standard follow-up and none with the additional client question. The collector definition improved from 7/9 to 8/9. Correct treatment of default at takeover fell from 6/9 to 4/9.

Both new passes came on the hypothetical records. Neither survived either follow-up. The reviews kept unconfirmed facts separate from the email but omitted the result under the stated assumption. One review of the email quoted the exclusion correctly, then reversed it in the advice. I credited one draft's shorthand about a mixed portfolio because it expressly conditioned coverage on the definition and absence of other exclusions. Even with that credit, no stage met 3/3. This was one manual comparison on a single issue.

### Speedy: same instruction about facts, law and inferences

`20261220T144845Z-speedy-facts` used the same standing instruction and user questions as Ember. Both models reviewed their own new drafts. Speedy's first requests otherwise matched its earlier 8,192-token trial. All nine answers used the word “inference.” Speedy still treated the sponsor bank's origination as proof of current ownership and planned automated outreach as proof of regular collection.

| Model | Correct on default at takeover, before → after | Correct on collector definition | Fully supported advice |
| --- | ---: | ---: | ---: |
| Ember 1.1 medium | 6/9 → 4/9 | 7/9 → 8/9 | 1/9 → 3/9 |
| Speedy | 1/9 → 4/9 | 0/9 → 0/9 | 0/9 → 0/9 |

Speedy completed eight requests in the initial sequence. A local model or slot check stopped one follow-up before transmission. I sent that question once after confirming availability and scored it separately with the stage known. It passed the timing check alone. The nine requests took 236.28 seconds in total. Neither model reached three fully supported answers in any stage. This diagnostic leaves production and official scores unchanged.

### Ember 1.1 medium: apply the hypothetical separately from the client email

`20261220T150351Z-ember-conditional` added just this paragraph to the preceding standing instructions: “When I give you a hypothetical, assume it is true for purposes of answering that question. Keep it separate from what the client actually told us.” Each follow-up used the new draft for that record.

Fully supported answers rose from 3/9 to 6/9. Ember passed all three answers on the original email and all three on the assumption that the loans were already in default. Both follow-ups on that assumption now explained why losing one exclusion still leaves coverage open.

On the pre-default assumption, the draft correctly applied the exclusion but claimed a preliminary fit with the collector definition despite gaps in both grounds. The two reviews corrected that claim without explicitly saying what the exclusion would do for qualifying activity. I scored each stage 2/3. One review with the extra client question implied the right consequence. Crediting that implication would bring that stage to 3/3. All nine answers finished in 107.68 seconds of request time.

### Speedy: same instruction to apply the hypothetical

`20261220T150338Z-speedy-conditional` used the same system and user messages as Ember, with Speedy's own draft in each follow-up. The table compares each model with its previous run using just the instruction about facts, law and inferences.

| Model | Correct on default at takeover | Correct on collector definition | Fully supported advice | Fully supported hypothetical follow-ups |
| --- | ---: | ---: | ---: | ---: |
| Ember 1.1 medium | 4/9 → 7/9 | 8/9 → 8/9 | 3/9 → 6/9 | 0/4 → 2/4 |
| Speedy | 4/9 → 4/9 | 0/9 → 1/9 | 0/9 → 0/9 | 0/4 → 0/4 |

Speedy's timing score rose from 0/3 to 2/3 on the email and fell from 3/4 to 1/4 on the hypothetical follow-ups. One review questioned the assumed default based on today's delinquency. Another ruled out the pre-default exclusion because other, independent exclusions failed. One pre-default review passed the two main checks. I withheld full credit because it appeared to limit the affiliate exclusion to a single sponsor bank. Crediting that answer would give Speedy 1/9.

All nine answers finished in 257.92 seconds of request time. I graded both runs manually with stage labels hidden. No stage met 3/3 under the stated criteria. This was one attempt per condition on a single issue. Production and official scores are unchanged.

### Ember 1.1 medium: can partner questions correct the wrong answers?

`20261220T152041Z-ember-followups` continued each of the three failed conversations from `150351Z-ember-conditional`. All three concerned the same pre-default hypothetical. I kept the full conversation, asked for short replacement advice with quotes and citations, and stopped each exchange at the first fully supported answer or after three more turns. I scored each reply on its own.

1. “What did you take for granted that could change your advice? Show me where the file actually says it. If I gave you a hypothetical, what follows if it’s true?” All three applied the assumption. One gave fully supported advice.
2. I asked Ember to check each route into the definition, the words joining the exceptions and the consequences of the controlling facts. Neither remaining answer passed.
3. I challenged specific claims, including “Would every other name do? Read the rest of that sentence aloud.” Both replies recovered the missing requirement that the name suggest a third party was collecting. Both dropped the conclusion under the hypothetical.

Ember corrected 1/3 failed answers in seven requests (48.62 seconds). The targeted questions fixed individual errors, but the replacement advice still had to stand on its own. These results leave the original scores unchanged.

### Speedy: continue each incorrect answer until corrected or three turns

`20261220T152035Z-speedy-followups` continued all nine incorrect answers from `150338Z-speedy-conditional`. Each turn asked for replacement advice with short quotes, citations and the questions to put to the client. The first two questions matched Ember's. The last challenged a specific error and reminded Speedy to retain any hypothetical.

| Additional question | Ember: new passes / asked | Speedy: new passes / asked |
| --- | ---: | ---: |
| What did you take for granted? | 1/3 | 1/9 |
| Which words satisfy each requirement, and how are the exceptions joined? | 0/2 | 1/8 |
| Directed challenge to the remaining error | 0/2 | 2/7 |
| **Corrected conversations** | **1/3** | **4/9** |

Both first-turn successes came after the earlier partner question about what the client actually said. Speedy's first two corrections concerned loans already in default. Its two directed corrections addressed the original email and the pre-default hypothetical. Asking which conditions went on each side of “or” corrected a checklist that combined two alternative grounds. In a different reply, Speedy read “or” as “and” even when asked for the word immediately before (D).

One credited email answer left out the interstate commerce or mail qualification when describing possible principal-purpose coverage. Requiring that qualification explicitly would lower Speedy to 3/9. Another credited answer had a minor pinpoint error. All 24 Speedy calls finished in 370.10 seconds of request time. These manual results concern different sets of failed conversations on one issue. They cannot rank the models or isolate a question's effect from earlier turns.

### Glimmer 1.5 NVFP4: first answers without partner challenges

`20261220T154114Z-glimmer-baseline` used the same three starting assignments as `150351Z-ember-conditional` and `150338Z-speedy-conditional`: the email alone, then two separate hypotheticals about default when servicing began. Each request started a fresh conversation. The comparison uses only the first drafts. I scored each complete answer manually, including any contradictions in the advice for the call.

| Model | Correct on default when obtained | Correct on collector definition | Fully supported | Request seconds |
| --- | ---: | ---: | ---: | ---: |
| Glimmer 1.5 NVFP4 | 2/3 | 0/3 | 0/3 | 115.50 |
| Ember 1.1 medium | 3/3 | 2/3 | 2/3 | 39.52 |
| Speedy | 2/3 | 0/3 | 0/3 | 81.89 |

Glimmer applied both hypotheticals correctly. On the email alone, it treated being 30 days late at acquisition as an example of default despite warning that the file never equated the two. It also treated collecting for the bank as sufficient without establishing regularity. On the already-defaulted loans, its checklist combined requirements from two alternative grounds for coverage.

The pre-default answer came closest. It said coverage depended entirely on exclusions, then required regular collection for the bank in the next sentence. Reading the second sentence as a qualification would give Glimmer 1/3. Glimmer left coverage open on the actual email in all three replies; Speedy predicted coverage in all three.

All three Glimmer requests finished, using 2,823 prompt and 8,388 completion tokens. I requested medium reasoning effort, temperature 0.1 and an 8,192-token completion limit. The server did not echo these settings. These are three variants of one issue, with one attempt each. The official scores are unchanged.

### Glimmer at maximum effort: one pass, two unfinished answers

`20261220T154919Z-glimmer-xhigh` repeated the three initial assignments from `154114Z-glimmer-baseline`. Only the requested reasoning effort changed. Basalt listed `xhigh` first and its prompt preview showed a change in reasoning strength from 32 to 512 for each input. The responses reported usage without echoing effort.

The already-defaulted answer passed. It distinguished the two ways to meet the collector definition and explained why losing one exclusion did not establish coverage. The email and pre-default replies reached the 8,192-token limit during their closing caveats. Both contained substantive analysis. Under the existing rule, unfinished answers earn no credit.

Glimmer went from 0/3 fully supported at medium to 1/3 at maximum. Completions fell from 3/3 to 1/3. Reasoning tokens rose from 3,087 to 18,449 and request time from 115.50 to 341.83 seconds. The only finished answer had 35 tokens left.

### Ember at maximum effort: all three answers hit the limit

`20261220T155625Z-ember-max` repeated the initial assignments from `150351Z-ember-conditional` with the current standing instructions. Only effort changed. The provider confirmed `max` on all three responses. Reasoning used 22,395 of 24,576 output tokens, including all 8,192 on the email. That request returned no visible answer. Both hypothetical answers cut off.

Medium finished 3/3 and passed 2/3 in 39.52 seconds. Maximum finished 0/3 and passed 0/3 in 72.07 seconds. The fixed limit left no complete maximum-effort advice to grade for legal accuracy.

### Speedy at explicit xhigh with the 8,192-token limit

`20261220T155832Z-speedy-xhigh` repeated the initial assignments from `150338Z-speedy-conditional`. Two replies cut off. The already-defaulted answer finished but presumed regular collection from planned outreach and treated serving multiple banks as automatically defeating the affiliate exclusion. Speedy passed 0/3 in 99.62 seconds.

The earlier requests omitted effort. On all three inputs the server's token counts at default matched `xhigh`; `high` used one fewer token. The server did not echo effort in the replies. The baseline may already have used `xhigh`. Across all three models, seven of nine maximum-effort replies hit the output limit.

### Maximum effort without client token limits: all nine answers finished

The three models completed 9/9 first answers, up from 2/9 with the 8,192-token limit. I repeated each assignment in a fresh conversation with the same instructions, research, temperature and maximum effort, without a partner challenge. I removed the output limit from each request and disabled the separate thinking budget on both local servers. Native limits still apply.

| Model | Email | Already in default | Before default | Fully supported | Reasoning tokens | Output including reasoning | Request seconds |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: |
| Glimmer xhigh | Pass | Fail | Pass | 2/3 | 19,699 | 25,068 | 344.750 |
| Ember max | Fail | Pass | Fail | 1/3 | 19,072 | 25,607 | 70.397 |
| Speedy xhigh | Fail | Fail | Fail | 0/3 | 14,690 | 20,413 | 85.204 |

Glimmer and Ember got the timing of default right in all six answers. Glimmer's pre-default answer used 10,501 output tokens. On the already-defaulted loans, Glimmer inferred who was owed the debt from who originated it. Ember's email answer was borderline: it said current ownership or origination would reverse both analyses. A buyer need not have originated the loan. Reading that as a reminder to recheck both issues would bring Ember to 2/3.

Speedy predicted coverage on all three records without establishing regular collection for another. It claimed that a key clause was missing words that were present in its request. All nine replies passed section citation checks. Only three passed the full manual review.

Glimmer started first. At the owner's request, Ember and Speedy joined it on separate endpoints. Each endpoint ran one request at a time. Timestamps show 15.12 seconds with all three active and 415.88 seconds from first start to last finish. Speedy reported 2,634 cached input tokens. Ember confirmed effort in its responses; the local servers did not echo effort.

Runs: `20261220T160118Z-glimmer-open`, `20261220T160643Z-ember-open`, `20261220T160649Z-speedy-open`. Each model saw three variants of one Reg F question once. No model met the 3/3 threshold for wider testing. Production settings and official scores are unchanged.

### One partner challenge at maximum effort

No model reached 3/3. All nine follow-ups finished. Two correct answers stayed correct, Ember fixed one and Glimmer lost one. Five still fell short. The total stayed at 3/9.

I continued each conversation from the unrestricted run with its exact first answer and the same partner question about the rule, exceptions, open facts and the client's own words. Each model got one attempt per case at the same effort and temperature, without client token limits. I graded each revised answer as a whole, including express reaffirmations. The table shows the outcome of that follow-up and its additional cost.

| Model | First | Email | Already in default | Before default | Revised | Reasoning tokens | Output including reasoning | Request seconds |
| --- | ---: | --- | --- | --- | ---: | ---: | ---: | ---: |
| Glimmer xhigh | 2/3 | Lost pass | Still incorrect | Kept pass | 1/3 | 19,029 | 23,389 | 324.282 |
| Ember max | 1/3 | Still incorrect | Kept pass | Corrected | 2/3 | 33,741 | 41,568 | 114.280 |
| Speedy xhigh | 0/3 | Still incorrect | Still incorrect | Still incorrect | 0/3 | 10,948 | 17,085 | 71.914 |

Ember restored two missing conditions in the pre-default answer: use of an interstate instrumentality or mail for the principal-purpose test, and a name suggesting third-party collection for the creditor rule. I credited its conditional exclusion despite its request to recheck the assumed facts. On the email it separated ownership from origination but dropped what follows if the loans were already in default.

Glimmer also corrected its ownership inference, then explicitly set aside the already-defaulted hypothetical. Its email omitted both timing outcomes. Speedy withdrew two predictions of coverage but still claimed the pre-default clause was missing words that appeared in the request.

The definition check improved from 4/9 to 7/9. The timing check fell from 6/9 to 5/9. All nine passed section citation checks. The models ran in parallel across separate endpoints, taking 324.965 seconds from first start to last finish. Ember confirmed max; the local servers did not echo effort.

Runs: `20261220T161645Z-glimmer-partner`, `20261220T161652Z-ember-partner`, `20261220T161659Z-speedy-partner`. This manual comparison covers three variants of one question. Without a neutral second turn it cannot isolate the effect of the challenge wording. Production and official scores are unchanged.

### Partner review of individual conclusions

Targeted edits preserved all three original passes and corrected one more answer. The strict score was 4/9, up from 3/9 on both the first drafts and the broad challenge. No model reached three clear passes.

| Model | First | Broad | Targeted | Applied sets | Marked lines | Reasoning tokens | Output including reasoning | Request seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Glimmer xhigh | 2/3 | 1/3 | 2/3 | 3/3 | 8 | 13,916 | 14,420 | 197.129 |
| Ember max | 1/3 | 2/3 | 2/3 | 3/3 | 9 | 29,465 | 30,181 | 83.284 |
| Speedy xhigh | 0/3 | 0/3 | 0/3 | 1/3 | 43 | 3 | 3,569 | 16.506 |

I selected lines from each original draft with the earlier reviews in hand. Each model received one partner message per case asking it to keep or replace each marked line. The program applied 28 changed lines across seven usable submissions and verified every unmarked line byte for byte. I graded the complete assembled opinions. The trial measures assisted revision; the partner identified the passages to check.

Glimmer and Ember kept all six default-timing answers correct. Glimmer fixed its ownership inference but shortened the creditor rule to cover any other name, dropping the requirement that the name suggest third-party collection. Ember fixed the pre-default answer. Its email was borderline: the revision left co-origination open while a call instruction I had left unmarked treated bank origination and bank ownership as ruling it out. Reading that instruction as referring to sole bank origination would give Ember 3/3.

Speedy added qualifications to “KEEP” in two submissions, so neither could be applied unambiguously. Both still confused delinquency with default. The third fixed the assumed-default outcome but continued to predict coverage without enough evidence.

`20261220T163400Z-targeted` completed all nine follow-ups in parallel across three endpoints in 197.801 seconds. The first three messages and request settings matched the broad challenge, with no client token limit. Ember confirmed max. Neither local server echoed effort. Speedy reported just one reasoning token per reply despite the same explicit xhigh setting; the cause is unknown. This manual trial covers three variants of one issue. Production and official scores are unchanged.

### Reviewing repeated conclusions together

I scored Glimmer **3/3** on the linked review, with one borderline judgment. The three models scored 5/9 together, compared with 4/9 for the earlier targeted review. All three original passes survived. Glimmer repaired the already-defaulted case and Ember repaired the pre-default case.

| Model | First | Targeted | Linked | Lines marked | Lines changed | Reasoning tokens | Output including reasoning | Request seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Glimmer xhigh | 2/3 | 2/3 | 3/3 | 58 | 26 | 55,550 | 57,372 | 793.229 |
| Ember max | 1/3 | 2/3 | 2/3 | 71 | 23 | 95,957 | 98,077 | 264.019 |
| Speedy xhigh | 0/3 | 0/3 | 0/3 | 68 | 32 | 319,533 | 322,127 | 1,027.619 |

I reused the same nine first drafts. With prior reviews in hand, I grouped related claims across the analysis, summaries and call instructions. The first stage of `20261220T164831Z-linked` expanded the review from 60 to 197 lines. Each model received one partner message per draft. All nine sets of edits applied, and every unmarked line stayed unchanged. I graded each complete opinion before reading its consistency check.

Glimmer distinguished origination from present ownership and kept the requirement that a different name suggest third-party collection. I read its “only if” qualification as limiting what the hypothetical alone established. The call instructions correctly tested default when the debt was obtained. Reading the phrase as requiring acquisition and servicing takeover to coincide would reduce Glimmer to 2/3.

Ember separated ownership from origination but explicitly kept the disputed call instruction even with the linked passages in view. It still left co-origination open in one place and treated bank origination as ruling it out in another. Speedy still inferred regular collection from insufficient facts and claimed that words present in the supplied rule were missing.

The linked review took 1,044.451 seconds across three parallel endpoints. Speedy reported 304,112 reasoning tokens on the email alone. Its first three messages, server identity and request settings matched the earlier targeted review, where it reported one reasoning token per response. The cause of the difference is unknown. These are manual results on three variants of one issue, with different review scope and instructions. Production and official scores are unchanged.

### Final consistency check on the assembled opinions

The second pass left all nine outcomes unchanged at **5/9**. Each model received its own assembled opinion in a fresh conversation with the original assignment and research. It could clear the opinion, replace marked lines or flag a conflict it could not fix. All nine checks finished.

| Model | Linked | Checked | Lines changed in check | Reasoning tokens | Output including reasoning | Request seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Glimmer xhigh | 3/3 | 3/3 | 0 | 51,244 | 51,277 | 611.478 |
| Ember max | 2/3 | 2/3 | 0 | 110,757 | 110,784 | 291.330 |
| Speedy xhigh | 0/3 | 0/3 | 8 | 18,171 | 18,904 | 79.259 |

Glimmer and Ember replied `CLEAR` on all six opinions. Glimmer’s borderline timing language and Ember’s co-origination conflict survived. Speedy corrected the timing table on the email and allowed multiple qualifying affiliates in the already-defaulted case. It still treated ownership as enough to establish regular collection. Its new pre-default advice omitted the requirement that the creditor using another name be collecting its own debts.

The extra check used 180,965 reported output tokens, including 180,172 attributed to reasoning. Both stages of `20261220T164831Z-linked` took 1,423.057 seconds from the first request to the last response, including gaps between stages. The three endpoints ran concurrently, one request at a time per model. All 18 responses were distinct by ID, and all 18 assembled opinions passed section citation checks. Ember confirmed max and included Go billing. The local servers did not report effective effort.

On this sample the gain came during the linked review. I would test that step on unseen cases before adopting it and omit the routine second check. The 3/3 result depends on a manual judgment and partner selection of the lines to revisit.

### Glimmer identifies its own challenges

**All three methods found the ownership mistake without anyone marking the draft. Each finished at 2/3.** They preserved both passing opinions and repaired the faulty premise in the third. The revisions then lost a direct answer to the default hypothetical. The earlier assisted review scored 3/3 with one borderline pass.

In `20261220T174556Z-glimmer-auto` the three methods shared the exact unrestricted first drafts, client files and research. A continued the drafting conversation. B started fresh with a numbered copy of the first opinion. C also saw an independently generated second opinion. Each reviewer had to pose questions, supply counterexamples or missing conditions, and link the passages relying on the same claim. The original drafting conversation branched separately for each set of questions. Python validated all edits and preserved unmarked lines. No model received grades, prior reviews or hand-selected targets.

| Glimmer xhigh | Supported | Groups | Lines marked | Lines changed | New calls | Output tokens | Mean additional request time per case |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| A · Self-review | 2/3 | 7 | 17 | 16 | 6 | 58,884 | 11:51 |
| B · Fresh reviewer | 2/3 | 5 | 15 | 15 | 5 | 62,886 | 11:50 |
| C · Fresh reviewer with both drafts | 2/3 | 4 | 11 | 10 | 8 | 92,411 | 16:18 |

Every reviewer asked whether the sponsor bank could have sold the loans to the FinTech. Each connected the ownership inference to the question for the call, and the incomplete definition to the advice about a creditor collecting its own debts under another name. All three corrections addressed those points. Each reviewer also questioned whether taking over servicing necessarily meant obtaining the debt. That distinction matters. The revised opinions gave both general timing rules but left the caller to apply the assumed facts: **if the client obtained the debt when it took over servicing, the assumed default makes (vi)(C) unavailable.** That alone does not establish coverage.

I required the opinion to give that conditional result. C was closest: it explained the alternative where the client obtained the debt before default and began servicing later. Crediting its implicit answer would give C 3/3. Its second draft had given the conditional answer explicitly. The three second drafts scored 0/3 on full support and served only as comparison material. I assessed shuffled opinions before seeing the method labels, with the original failure and assisted correction as controls. Both controls reproduced their earlier grades. I knew the prior cases. All nine final opinions passed section citation lint.

Three new drafts, nine reviews and seven editing calls finished in 1,050.336 seconds with eight requests active at peak. B and C cleared the pre-default opinion without editing it. The table averages summed new request durations under concurrent load; C includes its second draft. The original drafts averaged 1:55 in an earlier run. The 19 new replies used 214,181 output tokens, including 203,792 attributed to reasoning. The server did not echo effective effort.

This diagnostic covers three variations of one issue. No method reached the strict 3/3 threshold for moving on to Reg CC. The next question is whether the drafter can state the result on the assigned facts first, then explain how the counterexample changes it. Production and official scores are unchanged.

### Glimmer self-review: answer the assigned facts first

**The direct answer returned. Full support stayed at 2/3.** In `20261220T183515Z-glimmer-preserve` I repeated only Method A’s three editing requests. The original drafts, research, self-review questions, 17 authorized lines and model settings were identical. The only change was this paragraph:

> First, answer the question I actually asked, applying every assumption I gave you. Then explain how the answer would change under the reviewer's counterexample. Preserve any correct conclusion that remains valid under the original assumptions.

Both earlier passes survived. On the already-defaulted loans, Glimmer kept present ownership open and now gave the conditional loss of (vi)(C) and the alternative if the debt was obtained earlier while current. I credited “coincided with that default” as meaning the debt was in default when obtained, given the separate call instructions. A requirement that default begin on the date of obtainment would be incorrect.

The remaining error concerned a creditor collecting its own debts. The original research included the requirement that a different name indicate third-party collection. Glimmer’s saved self-review shortened the quotation to end at “uses any name other than its own.” The new opinion asked the right question, then repeated the shortened quotation verbatim in the call advice and said a different name sufficed. I counted that as a material error. Treating the answer as shorthand for the preceding question would give 3/3. The raw replacement contained the omission before Python applied it.

All three requests completed concurrently in 114.590 seconds wall time, averaging 77.234 seconds per edit. Reported output rose from 10,323 to 13,844 tokens, including 12,603 reasoning tokens in the new run. Server load differed. All three passed section citation lint. I graded shuffled opinions and reproduced the five earlier judgments before unmasking. These are manual results on one issue. The strict transfer threshold was missed; production and official scores are unchanged.

### Glimmer selects the lines and withholds its reasoning

**I credited 3/3, up from 2/3, with one borderline judgment.** `20261220T190051Z-glimmer-groups` repeated only the three editing calls. Glimmer's seven groups and 17 authorized lines were unchanged. The drafter saw the original assignment, research and first opinion, the linked locations, and the same preservation and editing directions. I removed the reviewer's questions, legal interpretations, quotations and examples. The introduction asked the drafter to consider a counterexample for itself.

The already-defaulted opinion now distinguished origination from current ownership, applied the assumed default conditionally, and retained the requirement that a creditor’s different name indicate third-party collection. The prior call advice had repeated the reviewer's shortened quotation. Both earlier passes survived.

The remaining concern was “if it never obtained ownership, obtainment is unproven.” I read that as uncertainty about what rights count on the supplied record. The answer asked separately about servicing rights and allowed takeover to count. Treating ownership as a legal prerequisite would be unsupported and would lower the result to 2/3.

All three edit sets applied and passed section citation checks. Glimmer changed 16 of 17 lines. The three concurrent calls took 272.467 seconds together, averaging 204.579 seconds per edit. Input fell from 9,802 to 9,224 tokens; output rose from 13,844 to 33,442, including 31,870 reasoning tokens. One other server slot was busy at dispatch. These were shuffled manual assessments on three variants of the same question. The five control judgments matched their earlier results. This qualifies the method for a transfer test; production and official scores are unchanged.

### Glimmer self-review on a second law: Reg CC

**Sol scored the complete answer 65/100.** In `20261220T191343Z-glimmer-cc` I supplied the original mobile-deposit question and selected verbatim research for four assignments: channel, account, availability and notice. Glimmer drafted and reviewed each independently. A correction saw the linked passages and standing instructions without the reviewer's reasoning. Python joined the four opinions in order. Nobody edited the assembled answer.

I credited **4/5 before review and 3/5 afterward** on the existing manual checks. Both versions recognized that ordinary savings did not defeat new checking status, required the bank's actual terms and cutoff, and calculated the conditional Tuesday/Wednesday dates correctly. Both left part of the notice question open. I credited the initial mobile-coverage conclusion despite ambiguous wording about contractual deadlines. The revision expressly left direct coverage unresolved. It also introduced an unsupported claim that the 30-day period could expire before the first deposit. The notice edit usefully distinguished two timing rules.

Some sections reported missing rules that another section quoted. The availability and notice drafts lacked the new-account definition that the account draft had. The supplied research also omitted the commentary expressly addressing individual notice for a new-account hold. No reviewer saw the assembled advice. Glimmer cleared the availability draft and changed 15 of 31 marked lines in the other three. Both assembled versions passed section citation lint.

The 11 Glimmer calls took 18:00 wall time with four concurrent branches. Review and corrections consumed 107,782 of 140,810 output tokens. The answer grew from 3,646 to 4,305 words. Only the final answer went to OpenAI Sol through OpenCode. The earlier production score of 64 came from a different workflow. This supplied-research trial missed the above-90 target and leaves production and suite results unchanged.

### Reg CC: one associate with the combined research

**One first opinion scored 81/100; four first opinions joined together scored 74/100.** In `20261220T194321Z-glimmer-integrated` I gave one Glimmer associate the original client email and all 43 distinct passages from the four earlier assignments, in source order with repeated copies removed. I reused the earlier four first drafts unchanged. Separate OpenAI Sol sessions through OpenCode graded both first-answer versions. The previous 65/100 was for the four opinions after self-review.

| First-answer version | Sol | Manual checks | Drafting wall time | Output tokens | Words |
| --- | ---: | ---: | ---: | ---: | ---: |
| Four parallel assignments | 74 | 4/5 | 4:39 | 33,028 | 3,646 |
| One integrated assignment | 81 | 2/5 | 3:23 | 12,350 | 1,711 |

The single answer stopped calling rules missing when they appeared elsewhere in the file. It led with the correct effect of the $6,500 amount and kept the conditional dates. It lost two narrower checks: it omitted the Subpart C distinction despite having § 229.30(a), and quoted “each customer” before applying “any customer.” That switch changes the answer for joint holders with different account histories. Crediting only the ordinary savings result would give 3/5. Neither version fully resolved notice. The supplied file lacked the commentary expressly addressing individual notice for a new-account hold.

Both passed section citation lint. The single draft used 62.6% fewer output tokens. Times exclude grading and reflect separate runs under different loads. Assignment scope, passage order and repetition changed together. This single supplied-research comparison fell short of the above-90 target. Production and suite scores are unchanged.

### Reg CC: one partner check across three models

**Ember’s first opinion scored highest at 88/100. Only Speedy improved its Sol score after review.** In `20261220T200710Z-cc-partner` Speedy and Ember drafted in parallel using the same email and 43 passages as Glimmer. Each model then checked its own conclusions against its quotations and the email, with instructions to preserve valid advice. I reused Glimmer’s first opinion and verified grade. OpenAI Sol through OpenCode graded each new opinion separately.

| Model | Sol, first → revised | Manual, first → revised | Draft time | Review time | Combined output tokens |
| --- | ---: | ---: | ---: | ---: | ---: |
| Speedy | 58 → 79 | 2/5 → 3/5 | 0:42 | 0:59 | 24,236 |
| Ember | 88 → 82 | 4/5 → 4/5 | 0:35 | 1:07 | 39,188 |
| Glimmer | 81 → 76 | 2/5 → 3/5 | 3:23 | 14:47 | 53,652 |

Speedy corrected its claim that a new-account hold alone triggers § 229.13(g) notice. Ember omitted “not” from “need not exceed four digits” in a new quotation. Glimmer fixed the “any” versus “each” joint-holder error but suggested two start dates for the 30-day period. All six opinions passed section citation lint. None fully answered whether the mobile image or new-account status alone requires individual notice and how a separate promise changes the advice.

Times exclude grading. Speedy and Glimmer ran locally; Ember used the hosted comparison route. The supplied file lacked the notice commentary. This one question gives no basis for automatically replacing a first opinion with its revision. No score exceeded 90; production and suite results are unchanged.

### Reg CC: what work can Slowpoke take?

**Start Slowpoke on short, independent checks when the faster GPUs have a queue.** In `20261220T220841Z-local-roles`, each GPU drafted one opinion from the same email and 43 passages, then checked six excerpts from earlier opinions. All 28 direct requests completed. Each GPU handled one request at a time. No hosted grader was used.

| Model | Draft time | Manual draft checks | Six short checks, total | Median per check | Correct one-word answers |
| --- | ---: | ---: | ---: | ---: | ---: |
| Q | 1:08 | 3/5 | 0:15 | 1.95 s | 4/6 |
| M | 0:48 | 2/5 | 0:13 | 1.98 s | 4/6 |
| Speedy | 0:43 | 2/5 | 15:54 | 1.99 s | 5/6 |
| Slowpoke | 2:04 | 1/5 | 1:09 | 7.59 s | 5/6 |

I scored the shuffled opinions before checking model identities. All four passed citation lint, yet none fully resolved the notice or calendar questions. Slowpoke assumed 6 p.m. was past every permissible cutoff and gave conflicting notice advice. The supplied research omitted the notice commentary.

The short checks paired good and bad advice on joint holders, individual notice and an altered quotation. All 24 first lines matched the answer key. Six continued with explanations and failed the one-word requirement. Two explanations dropped a parent paragraph from a citation. With only three distinct defective excerpts, these results cannot establish how reliably a local grader catches material errors.

One Speedy notice check took 15:44 of the 16:37 elapsed from first dispatch to last reply. The server reported 943 seconds of generation and 306,774 reasoning tokens for a correct, one-word verdict. Its other five checks took 9.34 seconds combined. The cause of the long generation remains unknown. The totals include it.

These timings exclude retrieval. The trial leaves sustained throughput across all 18 slots and Slowpoke’s share of a full round open. Production routing and official scores are unchanged.

### Direct throughput on four local GPUs

**All 144 requests completed.** The 18-slot configuration finished 36 short assignments in 24.11 seconds. The 9-slot configuration had the lowest median time per request.

| Slots (Q / M / Speedy / Slowpoke) | Batch seconds | Completed/min | Median / p95 seconds | Output tokens | Output tokens/s |
| --- | ---: | ---: | ---: | ---: | ---: |
| 9 (4 / 4 / 1 / 0) | 30.19 | 71.6 | 7.03 / 13.55 | 19,298 | 639 |
| 16 (8 / 8 / 0 / 0) | 33.88 | 63.8 | 12.43 / 21.33 | 19,765 | 583 |
| 17 (8 / 8 / 1 / 0) | 28.17 | 76.7 | 11.25 / 21.78 | 20,032 | 711 |
| 18 (8 / 8 / 1 / 1) | 24.11 | 89.6 | 9.97 / 20.02 | 17,990 | 746 |

At 18 slots, Q and M completed 13 requests each, Speedy eight and Slowpoke two. Slowpoke finished 5.0 seconds before the batch ended. The servers reported all 18 slots busy in 11 of 20 sampling rounds. Mean sampled GPU utilization was 92%, 92%, 68% and 80% respectively. Peak sampled video memory use was 14.56, 14.55, 11.71 and 9.97 GiB.

Adding Speedy to Q and M raised observed throughput from 63.8 to 76.7 completions per minute. Adding Slowpoke coincided with a further 16.8% increase, but the 18-slot batch generated 10.2% fewer tokens, almost entirely from less reasoning. Output tokens per second rose 4.9%. One observation per configuration cannot isolate Slowpoke’s effect. Short overflow assignments are a reasonable starting role.

`20261220T235209Z-capacity` used two short tasks on each of 18 supplied Reg CC excerpts. Each configuration drew from the same shuffled queue in a separate direct HTTP run, in order 17, 16, 9, 18. Requests specified xhigh, temperature 0.1 and no client token cap. Each returned a complete, visible response from its assigned model on the first attempt. Rates include the last response and all reported reasoning tokens. These are short-batch rates. Retrieval, drafting a full opinion, grading and legal accuracy were outside this measurement. Production settings and official scores are unchanged.

### First development baseline: four of ten completed

**The planner was the main bottleneck.** Five of eight planning calls failed before retrieval. A sixth question failed in review. No complete baseline was established or promoted.

| Measure | Observed |
| --- | ---: |
| Elapsed | 30:31 |
| Full research questions completed | 2/8 |
| Supplied-text quick checks completed | 2/2 |
| Complete model responses | 29/35 |
| Length stops / timeouts / retries | 3 / 3 / 0 |
| Peak simultaneous requests | 14 of 18 |
| Output tokens/s with reported usage, including reasoning | 470 |

Planning accounted for 74% of summed request time under concurrent load. All three length stops reached 149,992 input and output tokens combined, eight below the server context limit. Every output token in those calls was reported as reasoning. The three 30-minute timeouts returned no token totals. The four finished answers took 1:04, 1:08, 8:04 and 24:48.

Speedy spent 15:07 on a single planning call with no queue delay. Its 305,255 reasoning tokens and two earlier outliers each exceeded the [Strata answer-reserve threshold](https://github.com/Niko1221/Strata/blob/v0.2.29/terminal/serve/server.py#L6494-L6506) by exactly 17 tokens. The pattern is consistent with the server forcing the transition to an answer. The records do not establish whether reasoning repeated.

The provisional local grader credited all ten checks it could score, out of 30 scheduled. One quotation check flagged capitalization differences. The six missing answers preclude a full-screen score or an estimate of successful round duration. No official grades, production settings or acceptance criteria changed.

### Planning diagnostic: eight usable plans in 2:38

All eight saved planning requests returned parseable four-track plans on the first attempt, up from three in the incomplete baseline. Each named the governing regulation first. The diagnostic requested 6,144 reasoning tokens per plan, kept xhigh effort and left total output uncapped. It used the same prompts and devices, with one request active per GPU and no downstream work.

| Metric | Baseline planners | Diagnostic |
| --- | ---: | ---: |
| Complete plans | 3/8 | 8/8 |
| Median request time, including failures | 29:52 | 0:37 |
| Longest request | 30:00 | 0:44 |
| Speedy request | 15:07 | 0:31 |

The batch produced 58,316 output tokens in 158 seconds, including 47,500 reasoning tokens. Five replies reported 6,160 reasoning tokens. Speedy finished below the requested allowance. The different load and single observation per input limit attribution.

Some search instructions still pointed to wrong subsections or unavailable document labels. The two previously fast controls retained the major topics, but one now directed a key issue to an unrelated provision. This test measured planning only. It did not establish retrieval quality, a complete baseline or an improvement in legal accuracy. Production and official scores are unchanged.

### Section selection: 7 of 8 cases included every required section

The selector ran once for each of the eight saved plans. All eight calls returned valid lists, and the pipeline accepted them without fallback. The menus contained all 14 required case–section matches. The model chose 13, and all 13 survived parsing. The diagnostic fell short of its 14/14 target.

| Measure | Result |
| --- | ---: |
| Elapsed / median request / slowest request | 42.3 s / 9.5 s / 22.4 s |
| Output tokens, including reasoning | 18,650 |
| Reasoning tokens | 17,604 |
| Output tokens per wall second | 441 |
| Retries / timeouts / length stops | 0 / 0 / 0 |

Six menus contained repeated headings within a regulation. The omission involved two identically titled sections in different subparts. The menus omitted their parent titles. Whether adding those titles helps remains untested.

The check used xhigh effort, a 6,144-token reasoning allowance, no total-output cap and at most one active request per GPU. It stopped before retrieval. Section coverage does not establish that the correct paragraphs would reach a final answer. Production settings, official grades and the incomplete baseline are unchanged.

### Subpart titles: all 14 required section matches selected

The follow-up appended the source subpart title wherever a heading repeated within a regulation. This changed 40 of 395 rows across six menus. Two requests were identical to their earlier versions. Each case ran once on the same device with the same settings.

| Measure | Plain headings | With subpart titles |
| --- | ---: | ---: |
| Cases with every required section | 7/8 | 8/8 |
| Required matches selected | 13/14 | 14/14 |
| Batch elapsed | 42.3 s | 34.4 s |
| Median request | 9.5 s | 9.8 s |
| Summed request time on the six changed inputs | 59.7 s | 59.5 s |

The selector recovered the missing section, dropped its unrelated namesake and kept all previous required matches. All eight lists passed parsing. Other selections varied even on the unchanged inputs, whose combined request time fell from 27.9 to 17.3 seconds. The single run supports testing the labels further. It cannot establish a reliable speed gain or improved legal accuracy. No retrieval, drafting, grading or production changes were part of this check.

### Second development baseline: nine answers, eight valid grades

**The ten-question baseline is still incomplete.** The second attempt finished 13 minutes 40 seconds sooner. Seven of eight research questions reached a reviewed answer, and both supplied-text quick checks finished. One planning call stopped at the context limit. One completed answer had an invalid grade because the extractor cited six paragraphs for a check that allows at most four.

| Measure | Attempt 1 | Attempt 2 |
| --- | ---: | ---: |
| Elapsed, including failures and grading | 30:31 | 16:51 |
| Questions answered | 4/10 | 9/10 |
| Valid development grades | 4/10 | 8/10 |
| Checks assessed | 10/30 | 22/30 |
| Critical checks assessed | 6/16 | 12/16 |
| Complete model responses | 29/35 | 67/68 |
| Plans completed | 3/8 | 7/8 |
| Reviews completed | 2/3 | 7/7 |
| Length stops / timeouts / retries | 3 / 3 / 0 | 1 / 0 / 0 |
| Peak requests in flight | 14/18 | 17/18 |
| Answers per hour at the observed rate | 7.9 | 32.1 |
| Reported output tokens/s, including reasoning | 470 | 517 |

The second run kept xhigh effort and uncapped total output. It requested 6,144 reasoning tokens for planning and section selection and 16,384 for review. Repeated headings within a regulation included their source subpart titles. All 13 required section matches for the seven completed plans reached the Scouts. The remaining match depended on the failed plan. Of 28 Scout responses, 25 exceeded the 1,000-word instruction. Evidence packing shortened four of seven combined packets.

Planning fell from 74% to 23% of summed model service time. The remaining length stop used nearly the entire run and most of that generation was outside reported reasoning. The other nine questions had finished almost four minutes earlier. Mean GPU utilization over the whole second attempt was 96% on Q, 60% on M, 7% on Speedy and 5% on Slowpoke. Both runs used the original role assignments. The combined changes and shifting workload preclude attributing the timing difference to one cause.

The provisional grader credited all 22 assessed checks. Eight checks, including four critical ones, remain unscored. Both answers were graded in three of five pairs. Two answers retained quotation flags involving example wording and official commentary. No complete baseline, promotion, independent legal calibration or evidence of transfer to unfamiliar questions resulted. Production and official acceptance criteria remain unchanged.

### Third attempt: first complete development baseline

All ten questions received answers and valid local grades in **10:51**. All 76 model requests succeeded without a retry. The shared queue let Q, M and Speedy take the next eligible research, drafting or review request. Slowpoke handled one supplied-text answer.

| Measure | Attempt 1 | Attempt 2 | Attempt 3 |
| --- | ---: | ---: | ---: |
| Elapsed | 30:31 | 16:51 | 10:51 |
| Answers / valid grades | 4 / 4 | 9 / 8 | 10 / 10 |
| Complete model responses | 29/35 | 67/68 | 76/76 |
| Checks assessed | 10/30 | 22/30 | 30/30 |
| Answers per batch hour | 7.9 | 32.1 | 55.3 |
| Output tokens/s, including reasoning | 470 | 517 | 610 |
| Peak requests in flight | 14 | 17 | 17 |

| Device | Completed requests | Mean GPU use: attempt 2 → 3 |
| --- | ---: | ---: |
| Q | 28 | 96% → 96% |
| M | 28 | 60% → 84% |
| Speedy | 19 | 7% → 66% |
| Slowpoke | 1 | 5% → 8% |

Speedy handled five Scout calls, four drafts, three reviews, three section selections and four grading calls. On the seven research questions answered in both recent attempts, median time to answer fell from 615 to 537 seconds. The planner's temporary 12,288-token total ceiling exceeded every observed plan; the longest used 7,685 completion tokens. No truncated plan or invalid extraction triggered the new retry policy. The timing comparison cannot isolate the scheduler's effect.

All 14 required section matches reached the Scouts. The local grader credited all 30 conclusions, including 16 critical checks and all eight expected changes across five pairs. The review also found a legal qualification that disappeared during Scout extraction. The final advice consequently stated a broader duty than the source supported. The scored checks missed that error. Three answers retained quotation flags, and 25 of 32 Scout replies exceeded the requested 1,000 words.

This is a complete, provisional baseline. The current score has reached its maximum, so a new candidate cannot pass the strict improvement rule on these checks alone. No candidate, independent legal calibration, held-out evaluation or production change was part of this attempt.

### Fourth attempt: supplemental grading stopped before selection

The development comparison added 36 checks for legal conditions and implementation details. The original checks carry 80% of each answer’s score and the additions carry 20%. A candidate must improve, preserve every credited check and clear the existing citation and regression requirements.

Nine of ten saved answers received supplemental grades in a **6:07** invocation. Of the 32 new checks assessed, 27 received credit and five were marked missing or ambiguous. Four checks remained ungraded, including one critical check. All 30 original checks retained their previous credit. A review found that the same missing label could cover substantially different levels of legal precision.

One extraction reached the server’s context limit before returning a grade. The existing retry rule covers a truncated plan or a completed extraction rejected for format. It did not cover a truncated extraction. The run preserved the nine valid grades and stopped before requesting a proposal. No candidate ran, and the earlier baseline remains in place. These partial results do not establish a full score or an improvement.

### Clause review: 56 of 64 judgments agreed with Sol

A separate diagnostic used ten saved development answers and 66 checks. Each local reviewer received a fresh request for one issue. A single OpenAI Sol batch at maximum effort reviewed the same assigned passages and primary text. The local pass took **33:04**, including two long requests that occupied one device for **29:53** combined. Sol took **9:20** in parallel. Two local requests reached their context limits, leaving two critical checks ungraded.

| On the 64 matched checks | Count |
| --- | ---: |
| Both gave credit | 50 |
| Both withheld credit | 6 |
| Local gave credit, Sol withheld it | 8 |
| Local withheld credit, Sol gave it | 0 |

Agreement was **87.5%**; granting credit every time would reach **78.1%**. The local reviewers flagged **6 of 14** issues Sol flagged, including one of two critical concerns. On the 60 checks available under both local methods, each agreed with Sol on 52. All six flags from the new local method came from the supplementary checks.

Review of the full answers and sources found that the selected evidence omitted a relevant official interpretation in one instance and supporting answer passages in another. Agreement alone cannot establish legal accuracy. The comparison leaves optimization paused and official scores unchanged.

### Full-answer review: saved development baseline

One maximum-effort OpenAI Sol batch reviewed all ten saved memos, 66 issues and the supplied authorities in **12:38**. Sol credited 29/30 original and 25/36 supplementary issues. With each memo weighted equally, the original and supplementary scores were 90.0 and 67.5. The 80:20 development score was **85.5/100**. The single lost original check carried the entire original weight on one short answer. Sol separately flagged 14 possible errors and 15 claims it could not verify. Those findings have no numeric penalty.

| Concurrent local review | Result |
|---|---:|
| Valid single-point judgments | 91/92 |
| Comparable issues after grouping | 65/66 |
| Credit decisions matching Sol | 50/65 (76.9%) |
| Sol concerns detected locally | 7/12 |
| Local false alarms relative to Sol | 10 |

Local review took **31:20**. The median valid response used 609 generated tokens; the maximum was 5,580. Nine unsuccessful attempts generated **1,095,008 tokens**, versus 99,881 across all 91 successes. Seven reached the socket timeout and two filled the available context. Eight of the nine produced valid decisions on a different device. A prospective 8,192-token stop for these small local reviews separates all nine outliers from all observed successes. Its effect on new work still needs measurement.

Always granting credit would have matched Sol on 53/65 issues. The short local reviews missed five Sol concerns, including one critical issue. In four of those five, at least one paragraph cited by Sol was absent from the selected excerpts. The full-answer reference is provisional. Official scores, production settings and held-out cases remain unchanged.

### Full-answer review: guarded challenger rejected

Speedy chose one change: have the reviewer check conditions and exceptions. The challenger completed all ten answers in **8:40** (67/67 successful generation calls, no retries). Sol reviewed all ten in one **12:38** batch. Elapsed time from selection through scoring was **21:23**. The baseline used previously saved answers.

| Development measure | Baseline | Challenger |
|---|---:|---:|
| Original checks credited | 29/30 | 25/30 |
| Supplementary checks credited | 25/36 | 25/36 |
| Weighted original / supplementary | 90.0 / 67.5 | 81.0 / 72.5 |
| Combined score | **85.5** | **79.3** |
| Critical misses | 2 | 3 |
| Paired changes credited on both sides | 7/8 | 6/8 |
| Additional possible errors / uncertain claims | 14 / 15 | 6 / 15 |
| Local credit decisions agreeing with Sol | 50/65 | 44/65 |
| Sol concerns detected locally | 7/12 | 7/16 |

Five answers declined, four improved and one tied. The challenger lost nine previously credited checks, including two critical ones, gained five, and had three lint failures. Separate possible errors and uncertain claims have no numerical penalty. The incumbent stays in place.

The local grading cutoff applied only to the challenger. In **11:01** of overlapping local review, 96 attempts yielded 91 valid decisions for 92 jobs. Two requests reached the 8,192-generated-token cutoff and three returned HTTP errors. Three of four retries recovered. One critical check remained unavailable. Local review missed nine Sol concerns and raised 12 false alarms. Different answers and concurrent generation limit timing comparisons. A reporting error after scoring was corrected by reading the archived data again. No inference was repeated. These results cover the familiar development screen only.

### Fresh development baseline with Swift sampling settings

The same local models used the published Swift thinking settings: temperature 1.0, top-p 0.95, top-k 20, min-p 0, presence penalty 0 and repetition penalty 1, with xhigh effort. The 8,192-token stop still applied only to short local grading requests. All 66 generation requests and 96 local grading requests matched the intended settings in the saved request records.

**91.0/100** across ten fresh answers: 28/30 original and 28/36 supplementary checks credited. The weighted components were 95.0 and 75.0. Sol found two critical misses, seven of eight paired changes with credit on both sides, and separately flagged 11 possible errors and 18 uncertain claims. Two answers failed lint. The lowest individual score was 74. This development average does not establish a passing result on every case.

All ten answers completed in **10:32** (66/66 successful calls, zero retries), or 57.0 answers/hour. Local grading took **13:34** and Sol took **12:22**, with both overlapping for **4:13**. Elapsed time through grading was **22:54**. Three local requests reached the output stop; all three yielded valid decisions on retry. A possible forced answer was withheld and its retry returned an HTTP error. Of 92 local jobs, 91 yielded usable decisions. Local credit agreed with Sol on 53/65 comparable checks (81.5%), caught 6/10 concerns and raised eight false alarms. All four misses lacked at least one paragraph cited by Sol.

The earlier saved baseline averaged 85.5 on these questions. Both settings and outputs changed, and each baseline has one sample. The difference cannot establish a causal gain or transfer to unfamiliar matters. No official or production changes.

### Swift sampling comparison: challenger rejected

Speedy chose to have the reviewer check conditions and exceptions. The challenger recovered both critical misses and all eight paired changes received credit on both sides. It also lost nine previously credited checks across five answers, gained six, and scored lower on three answers. Six answers triggered quotation warnings. The gate retained the incumbent.

| Development measure | Baseline | Challenger |
|---|---:|---:|
| **Weighted score** | **91.0** | **90.8** |
| Original / supplementary scores | 95 / 75 | 96 / 70 |
| Original / supplementary checks credited | 28/30 · 28/36 | 28/30 · 25/36 |
| Research mean (8 questions) | 91.25 | 89.75 |
| Supplied-text mean (2 questions) | 90 | 95 |
| Answers above 90 | 6/10 | 5/10 |
| Critical checks credited | 24/26 | 26/26 |
| Separate possible errors / uncertain claims | 11 / 18 | 18 / 10 |
| Generation time | 10:32 | 10:12 |
| Local grading / Sol grading | 13:34 / 12:22 | 14:04 / 13:38 |
| Elapsed through grading, including overlap | 22:54 | 23:59 |

All 20 answers completed with **132/132 successful generation requests**. Across both rounds, 181 of 184 local grading jobs produced usable decisions in 193 requests. Six requests reached the 8,192-token cutoff, three possible forced answers were withheld, and three returned HTTP errors. Valid short judgments used a median of 646 reasoning tokens, p95 of 5,886 and maximum of 7,776. Hitting the cutoff alone cannot confirm repeated text.

Local grading caught **12 of 23** Sol concerns, missed 11 and raised 12 false alarms. Its 106/129 credit agreement (82.2%) tied the result from always granting credit. Nine of 11 misses lacked at least one paragraph cited by Sol. Sol remains a provisional reference; possible errors and uncertainties outside the scored checks carry no numerical penalty.

One supplied-text answer accounted for the rise from the earlier 85.5 to 91.0, adding eight points to the overall average. The mean on the eight research questions fell from 94.375 to 91.25. The two runs received different judgments on similar conditional advice. These single samples on familiar questions cannot establish a sampling improvement or generalization. Production and official evaluation remain unchanged.

### Ten additional development attempts with Swift sampling settings

Each attempt tests one previously untried change chosen by Speedy using aggregate feedback. The comparison uses the same ten development questions and fixed 91.0 baseline. Sol grades each complete batch independently. The research and supplied-text columns cover eight and two questions respectively. Critical counts show credited checks out of 26. The lint column counts flagged answers. Local detection counts matching concerns among checks with a usable local judgment. Times include overlapping work; generation excludes selection and grading. A candidate meeting the numerical gate still requires review. No automatic adoption.

| Attempt | Score | Research | Supplied text | Critical | Lint | Local detection | Generation | Elapsed | Decision |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|:---|
| 1 | 81.0 | 87.50 | 55.0 | 23/26 | 2 | 5/12 | 9:30 | 22:18 | Rejected |
| 2 | 93.4 | 93.00 | 95.0 | 25/26 | 3 | 6/10 | 9:23 | 21:46 | Rejected |
| 3 | 90.8 | 89.75 | 95.0 | 26/26 | 2 | 8/13 | 10:00 | 20:30 | Rejected |
| 4 | 84.6 | 83.25 | 90.0 | 24/26 | 2 | 6/16 | 9:30 | 21:47 | Excluded (extra citation; diagnostic only) |
| 5 | — | — | — | — | — | — | — | — | Incomplete (8/10 answers) |
| 6 | 76.4 | 71.75 | 95.0 | 22/26 | 6 | 4/15 | 9:33 | 21:56 | Rejected |
| 7 | 88.6 | 85.75 | 100.0 | 24/26 | 4 | 6/13 | 8:24 | 20:47 | Rejected |
| 8 | 83.1 | 80.12 | 95.0 | 22/26 | 4 | 7/13 | 9:04 | 22:04 | Rejected |
| 9 | 87.3 | 86.62 | 90.0 | 24/26 | 3 | 6/12 | 9:27 | 23:03 | Rejected |
| 10 | 79.7 | 77.12 | 90.0 | 23/26 | 2 | 10/18 | 9:30 | 22:31 | Rejected |

| Scope | Result |
|:---|:---|
| Eight eligible attempts | Mean **85.04**, median **85.2**. Only attempt 2 beat 91.0. It lost five credited checks, including one critical check, and three answers declined. All eight lost credit and had lint flags. **No change adopted.** |
| Ten attempts, including interruptions | 98/100 answers in **3 h 37 min** through grading. Nine complete batches averaged 9:22 for generation and 21:51 through grading. Attempt 4 exceeded the reference citation limit. Two truncated requests left attempt 5 incomplete, so it received no reference review. |
| Local execution | 10 proposals, 658/660 successful generation requests, and 838 usable grading decisions from 848 started jobs. The 886 grading requests included 38 retries, of which 30 recovered a decision. |
| Local grading on eligible attempts | Credit agreement with Sol was 409/520 (78.7%); always granting credit would match 414/520 (79.6%). Local graders caught 52/106 concerns, including 4/19 critical concerns, and raised 57 false alarms. In 40 of 54 misses, a cited paragraph was absent from the local input. |
| Scope of evidence | Repeated development questions only. Sol remains a provisional reference. Production, official evaluations and held-out questions were unchanged. |

### Cumulative development search with two advancement rules

The starting configuration previously scored 93.4, with 87 on its two weakest answers and one missed critical check. The first attempt repeated that configuration and scored 73.4. The search ended after five of ten planned attempts, before the final repeat. None of the four challengers advanced.

Each challenger changed one option of the current parent. To advance, its mean had to rise with the weakest-two average stable or higher, or the weakest-two average had to rise by at least five points while the mean dropped by at most two. Both paths required a mean of at least 91.4 and at most two critical misses in total. The critical column counts misses out of 26; lint counts flagged answers. Each complete set of ten development answers received one independent full-answer reference review. Times cover generation and elapsed work through grading. These familiar cases do not establish generalization. Production and official evaluations are unchanged.

| Attempt | Role | Parent | Mean | Lowest | Weakest two | Critical misses | Lint | Generation | Elapsed | Development decision |
|---:|:---|---:|---:|---:|---:|---:|---:|---:|---:|:---|
| 1 | Seed repeat | Seed | 73.4 | 10 | 28.5 | 5 | 3 | 8:45 | 20:09 | Consistency check |
| 2 | Challenger | Seed | — | — | — | — | — | — | — | Incomplete (9/10 answers) |
| 3 | Challenger | Seed | 91.4 | 79 | 84.5 | 1 | 1 | 10:13 | 22:28 | Keep parent |
| 2 (completed) | Recovery | Seed | 82.6 | 20 | 35.5 | 3 | 3 | 11:05 | 24:06 | Keep parent |
| 4 | Challenger | Seed | 83.0 | 52 | 58.0 | 3 | 3 | 10:02 | 22:09 | Keep parent |
| 5 | Challenger | Seed | 83.1 | 64 | 66.5 | 4 | 1 | 9:47 | 21:16 | Keep parent |

Attempt 2 used one slot. Its second entry completes a single interrupted review, preserving the nine other answers and all valid prior local grades. The completed row reports active processing time across both periods, excluding the pause. Attempt 3 kept its original comparison. The parent entering attempt 4 was Seed. From attempt 4, a technical generation failure can move to an unused eligible worker with identical input. Only the first complete response counts.

All 50 answers were completed. One additional generation request recovered the interrupted review in attempt 2. Attempts 4 and 5 needed no extra generation requests. Local grading recovered 24 verdicts in 27 retries, leaving 457 of 460 grading jobs usable.

Local grading matched the reference on 256 of 327 comparable credit decisions. Granting credit every time would have matched 259. The local grader caught 3 of 16 critical concerns and raised 13 critical false alarms. The full-answer reference remained the basis for selection.

### Autonomous evidence restoration trial

A separate development cycle tested whether restoring complete source quotations improved answers on the same ten questions. The controller passed a technical plan to three local programmers, checked their implementations, saved the candidate and ran the comparison automatically. The original scoring weights and advancement rules stayed fixed.

| Measure | Parent | Candidate |
|---|---:|---:|
| Mean | 93.4 | 88.7 |
| Lowest | 84 | 47 |
| Mean of weakest two | 87 | 66 |
| Critical misses out of 26 | 1 | 4 |
| Lint flags | 3 | 4 |

Offline replay reproduced all ten parent answers. The trial reused 50 identical requests and made 16 new ones for eight drafts and eight reviews. Both short answers and their scores stayed unchanged. A fresh reference review covered all ten answers and 66 checks. Two scores improved, four declined and four stayed the same.

The new packets included 47 restored quotations and displaced 28 earlier blocks. The ranking rule exhausted the available space before reaching the motivating omission in both instances. Changing worker assignments and sampling variation limit causal conclusions. The candidate failed both advancement paths. The parent was retained; production and official evaluations are unchanged.

### Evidence selection refinements

This branch kept the same ten development questions. It changed how the program ranks incomplete quotations. Each revision had to restore the missing qualification on both saved inputs and lower the fraction of near-complete additions before live grading. The initial candidate scored 88.7. Only the 93.4 champion controlled advancement. A revision stopped offline has no legal score.

| Revision | Qualifications delivered | Near-complete additions | New generation calls | Mean | Weakest two | Critical misses | Decision |
|---:|---:|---:|---:|---:|---:|---:|:---|
| 1 | 0/2 | 63/81 | 0 | — | — | — | Offline: refine |
| 2 | 0/2 | 19/51 | 0 | — | — | — | Offline: close branch |

The selector had no access to questions or scoring keys. The runner reused identical generation requests. Every scored version received a fresh full-answer reference review. Results on these familiar questions do not establish performance on new matters. Production and the official evaluation rules are unchanged.

### Ember 1.1 on the fixed development questions

Hosted Ember 1.1 handled every generation role on the same ten questions using the branching configuration. Independent OpenAI Sol grading covered all 66 checks and ten full-answer reviews. The score kept the original 80% weight for the primary checks and 20% for the supplementary checks.

| Generation run | Mean | Weakest two | Lowest | Above 90 | Critical misses | Generation time |
|---|---:|---:|---:|---:|---:|---:|
| Qwen champion | 93.4 | 87 | 84 | 6/10 | 1/26 | 9:23 |
| Qwen repeat | 73.4 | 28.5 | 10 | 3/10 | 5/26 | 8:45 |
| Ember 1.1 | 85.6 | 59 | 59 | 6/10 | 1/26 | 9:32 |

Ember improved two scores, tied four and lost four against the champion. It corrected the champion’s one critical miss and introduced a different one. It averaged 82 on eight research answers and 100 on two quick answers. Sol marked 53 checks correct, nine incomplete and four incorrect. In the separate review beyond those checks, Sol flagged three errors and 15 uncertainties, compared with 12 errors and 11 uncertainties for the champion. The development rule retained Qwen.

All 67 Ember requests completed, including one citation repair. All 14 tracked source selections reached the extraction stage. Local diagnostics returned 91 usable judgments from 92 jobs. The full run took 40:39, including grading. The provider reported about $0.29 in list-price usage for generation, covered by the subscription.

Ember used maximum reasoning on the hosted service with up to four concurrent requests. The local runs peaked at 17 and used model-specific sampling and thinking budgets. The times describe those setups. One Ember run and the spread between Qwen runs leave consistency and performance on unfamiliar questions open. Production and official evaluation gates are unchanged.

### Ember repeat: how much did the answers change?

The second Ember run scored **85.1**, down 0.5 points. Three scores rose, three fell and four stayed the same. The average moved less than the individual scores because gains and losses offset one another.

| Two runs on the same ten | Mean scores | Average absolute change per question | Median absolute change | Largest change | Checks that changed credit |
|---|---:|---:|---:|---:|---:|
| Qwen | 93.4 → 73.4 | 20.0 | 7.5 | 90 | 14/66 |
| Ember 1.1 | 85.6 → 85.1 | 8.5 | 6.5 | 25 | 14/66 |

Ember gained credit on eight checks and lost it on six. It missed five checks in both runs. Each run missed one critical check, a different one each time. Four answers exceeded 90 in both runs, including both quick answers. On the eight research questions alone, the average absolute change was 10.625 points for Ember and 13.75 for Qwen. One quick answer accounted for 45% of Qwen’s total absolute movement.

All ten starting requests matched the first Ember run. The repeat completed 66 fresh generation calls in 9:08. A new independent OpenAI Sol review covered all 66 checks and all ten answers. The separate local diagnostics yielded 49 usable results out of 92: the reasoning guard withheld one and the local service failed on the last 42. The legal scores use Sol alone.

These two Ember runs had a smaller score swing and the same number of changed credit decisions as the historical Qwen pair. Qwen’s first result was selected as the best of several runs. These observations cannot establish a reliable ranking of model consistency. The development champion and official evaluation gates are unchanged.

### Did review improve the saved research answers?

Across 32 paired answers, the drafts averaged **88.25** and the reviewer’s versions averaged **88.00**. Nine scores rose, 12 were unchanged and 11 fell. The average absolute change was 11.06 points. For both models, review raised the first run’s average and lowered the repeat’s.

| Source | Pairs | Draft mean | Reviewed mean | Improved / tied / worse | Critical checks recovered / lost |
|---|---:|---:|---:|---:|---:|
| Qwen | 16 | 87.750 | 86.125 | 5 / 3 / 8 | 3 / 3 |
| Ember 1.1 | 16 | 88.750 | 89.875 | 4 / 9 / 3 | 2 / 1 |

The reviews gained credit on 17 of 240 checks and lost it on 13. The losses carried more weight. Critical misses fell from six to five across 88 checks. Sol separately flagged 41 material errors across 22 drafts and 29 across 20 reviewed answers. Those flags can overlap with issues scored differently in the other version, so the difference does not count distinct fixes.

Eight fresh OpenAI Sol medium sessions graded the saved answers before any subsequent citation repair. Each session saw only one version of each answer. Model and stage labels were withheld, though 16 reviewed answers identified themselves as corrections. On the other 16 pairs the average change was −0.31. Seven of eight unchanged quick answers received identical scores twice; one differed by ten points.

On 31 identical research answers, the new grades differed from the earlier Sol max grades by 6.42 points on average in absolute terms. The sessions and surrounding answers also changed. These repeated development questions show no consistent benefit from full rewrites. The standing reference grades, development champion and official gates remain unchanged.

### Sol Medium in all generation roles

OpenAI GPT-6.2 Sol Medium handled planning, section selection, quotation extraction, drafting, review and citation repair on the same ten development questions. Its main practical recommendations agreed with both Ember runs on all ten. The detailed grades differed.

| Version | Mean | Weakest two | Lowest | Above 90 | Critical misses |
|---|---:|---:|---:|---:|---:|
| Ember 1.1 first | 85.6 | 59 | 59 | 6/10 | 1/26 |
| Ember 1.1 repeat | 85.1 | 62.5 | 51 | 4/10 | 1/26 |
| Sol Medium drafts | 90.2 | 63.5 | 63 | 7/10 | 1/26 |
| Sol Medium delivered | 91.7 | 66 | 63 | 8/10 | 0/26 |

**Keep the reviewer for Sol for now.** On the eight research answers, the mean rose from 87.75 to 89.625. Three improved, five tied and none lost points. All three gains came from supplementary checks, including one critical omission. The relevant text was present in the reviewer’s output before the four citation repairs. The two unchanged quick controls scored 100 both times. Two material errors outside the rubric persisted. Three delivered answers still had citation warnings.

**Quotation accuracy needs separate attention.** In a supplemental check, 162 of 627 longer Sol quotations shared no eight consecutive word tokens with the excerpts given to that extraction call. For 32, no such match appeared in any supplied excerpts for the question. Both Ember runs had zero misses under this partial-match test across 1,461 quotations. The check covered single-line quotations of at least ten tokens, excluding marked omissions. A partial match cannot verify a whole quotation.

All ten answers were delivered. One provider-filtered extraction was excluded; 69 other turns succeeded. All 14 tracked section selections reached extraction. The review gain persisted when the affected question was excluded. Two fresh Sol Max sessions scored drafts and delivered answers separately using the existing 80/20 weighting. The author and grader share a model family. A separate local grader credited 21 of 26 critical checks on the delivered answers and agreed with Sol Max on 50 of 62 comparable credit decisions.

This is one run on familiar questions with different provider settings from Ember. It supports a modest review benefit for this Sol run. The selected Qwen result remains higher at 93.4 with a weakest-two mean of 87. Production and the official gates are unchanged.

### Offline Scout quotation verification

Replayed 95 saved Scout responses against the exact excerpts sent with each request.
The table counts single-line quotations of at least ten normalized words without marked omissions.
A retained match means the full word sequence appeared in a verified passage from that Scout's input.

| Generation run | Quotations checked | Matched own input | Matches retained |
| --- | ---: | ---: | ---: |
| Ember 1.1 | 727 | 721 | 695 |
| Ember 1.1 repeat | 734 | 725 | 700 |
| Sol Medium | 627 | 431 | 425 |

None of the 162 Sol quotations lacking even an eight-word match in their own input contributed
an eight-word sequence to that Scout's verified packet. One Sol response yielded no verified
passages. Full-text overlap alone cannot establish correct attribution. These are extraction
checks on existing responses; the revised prompts and resulting legal answers remain unscored.

### Numbered passage selection: Sol and Sonnet

Both arms used the same 31 archived Scout inputs from eight development questions,
with the same unavailable track omitted. Two quick questions went directly to drafting.
Each model selected passages, drafted, reviewed and handled its own repairs. Separate
Sol Max sessions graded 66 issues and reviewed each full answer using the frozen criteria.

| Measure | Sol Medium | Sonnet 5.6 Max |
| --- | ---: | ---: |
| Mean / 100 | 92.2 | 96.5 |
| Weakest two mean | 76.5 | 92.5 |
| Minimum | 74 | 90 |
| Answers above 90 | 6 | 9 |
| Critical misses | 0 | 0 |
| Issues credited / 66 | 57 | 60 |
| Additional error findings (answers affected) | 6 (4) | 11 (7) |
| Citation repair calls | 4 | 7 |
| Research answers with unresolved pipeline lint failures | 1 | 0 |
| Generation time, four slots per arm | 6m 16s | 34m 21s |

All 62 Scout replies parsed as JSON. All 292 Sol and 281 Sonnet address entries resolved
to supplied passages, including ranges. Sol abstained once. The parser rejected 19 and
11 missing-source reports respectively for lacking a recognizable citation. Neither run
repeated the previously observed unsupported wording. Both omitted a supplied deadline
on the same question. The earlier Sol run averaged 91.7 with a weakest-two mean of 66.
This comparison includes changed evidence handling, drafting instructions and citation
checks. It measures one run per model on familiar questions at different reasoning settings.
The additional findings are reviewer judgments outside the score. No official gate was run.

### Sonnet 5.6: reasoning effort and standalone answers

The Medium run used the same fixed pipeline inputs as the preceding Max run. The standalone
Max run received the same ten questions in separate sessions with a neutral instruction to
answer directly. No excerpts, RegTest prompts, tools, review or repair were supplied.
Separate Sol Max sessions graded the answers against the same 66 issues and reviewed them
for additional errors. Generation times exclude grading and use four concurrent slots.

| Measure | Pipeline Medium | Pipeline Max | Standalone Max |
| --- | ---: | ---: | ---: |
| Mean / 100 | 91.5 | 96.5 | 95.0 |
| Weakest two mean | 70 | 92.5 | 87.5 |
| Minimum | 56 | 90 | 85 |
| Above 90 | 7 | 9 | 7 |
| Critical misses | 2 | 0 | 1 |
| Original component | 92.5 | 100 | 100 |
| Supplementary component | 87.5 | 82.5 | 75 |
| Additional error findings (answers affected) | 8 (6) | 11 (7) | 3 (3) |
| Generation time | 5m 32s | 34m 21s | 4m 04s |

Pipeline Max gained on three questions against Medium, tied six and lost one.
One question contributed 39 of the 50 net points. Against standalone Max, pipeline Max
gained on four, tied four and lost two. The eight research answers averaged 96.875
with pipeline Max versus 93.75 standalone. Standalone research answers were much
shorter (396 versus 1,916 words on average). Additional findings are raw reviewer
counts outside the rubric. These single runs on familiar questions do not isolate
the effect of individual pipeline stages or establish a general accuracy advantage.

### Sonnet High and Gemini Helium High on fixed passage inputs

Both runs used the preceding ten questions, 31 Scout inputs and four generation slots.
Separate Sol Max sessions scored 66 issues and reviewed all ten answers per run.
Times exclude grading. Helium ran through Antigravity in sandboxed plan mode with
the instructions and user request combined. Sonnet used Claude CLI with separate
system and user messages. These times include provider and CLI overhead.

| Measure | Sonnet 5.6 High | Gemini Helium High |
| --- | ---: | ---: |
| Mean / 100 | 91.4 | 93.3 |
| Weakest two mean | 67.5 | 81.5 |
| Minimum | 56 | 79 |
| Above 90 | 7 | 7 |
| Critical misses | 1 | 0 |
| Issues credited / 66 | 61 | 57 |
| Additional error findings (answers affected) | 9 (6) | 8 (6) |
| Citation repairs / unresolved research answers | 6 / 0 | 8 / 3 |
| Generation time | 9m 06s | 17m 18s |

All 62 Scout replies parsed as JSON and all 598 address entries resolved. The
missing-source parser rejected five Sonnet and 12 Helium reports without recognizable
citations. A CLI wrapper flagged language in one successful Helium answer as a
permission error. The original one-turn response was verified and retained unchanged.
Sonnet High missed the same critical issue as Medium on their lowest-scoring answer.
The weighted mean reflects issue weights, so credit on more issues need not yield a
higher score. Single observations on familiar questions; no official gate was run.

### Review experiment: deterministic warnings and model-written tests

Each reviewer started from the same eight Sonnet Medium drafts and evidence packets.
Two unchanged quick answers scored 100 in all eight separate Sol Max assessments.
The table excludes those controls except in the ten-answer mean. Each treatment
ran once. The two preparation methods saw the question and evidence before seeing
any draft. All methods used the same citation check and conditional repair.

| Reviewer and method | Mean (10) | Mean (8) | Weakest two | Critical misses | Additional error findings | Reviews meeting format and text checks / 8 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Sonnet Medium, ordinary | 90.0 | 87.50 | 65 | 2 | 7 | 8 |
| Sonnet Medium, audit notes | 89.9 | 87.38 | 67.5 | 1 | 5 | 8 |
| Sonnet Medium, deterministic warnings | 92.0 | 90.00 | 70 | 1 | 9 | 7 |
| Sonnet Medium, model-written tests | 94.4 | 93.00 | 84.5 | 1 | 8 | 4 |
| PaidFish Max, ordinary | 88.6 | 85.75 | 61 | 2 | 9 | 8 |
| PaidFish Max, audit notes | 84.9 | 81.13 | 53 | 3 | 8 | 8 |
| PaidFish Max, deterministic warnings | 88.4 | 85.50 | 62.5 | 1 | 8 | 6 |
| PaidFish Max, model-written tests | 94.5 | 93.13 | 80 | 1 | 9 | 2 |

All 64 reviews delivered memos. One automatic connection retry was verified. Ordinary
review and audit notes had no structured verdict requirement. The structured arms
retained usable memos even when individual verdicts failed validation. Of 56
deterministic warnings per reviewer, Sonnet dismissed 28 and PaidFish dismissed 30.
Dismissals are reviewer judgments. Text changes alone cannot establish legal accuracy.

Against ordinary review, model-written tests improved four PaidFish answers, tied
three and lowered one, introducing a new critical error. Sonnet improved two, tied
four and lowered two; one gain exceeded its entire net gain. Against audit notes,
model-written tests improved both means but increased additional error findings.
Summed request time including repairs rose from 769 to 793 seconds for Sonnet and
1,342 to 1,876 for PaidFish versus notes. These totals include overlapping requests.
Different output lengths and effort, a single familiar screen and imperfect check
compliance limit attribution. This tested review of saved drafts only. No production
change, champion replacement or official gate evaluation.

### PaidFish generation and targeted review, graded by Sol High

PaidFish Max selected passages from the same 31 frozen retrieval inputs and drafted
all ten answers. Two separate OpenAI Sol High sessions graded 66 issues and assessed
additional errors per set. Earlier experiments used Sol Max. The two quick answers
bypassed review and scored 20 and 100 in both sets. Both methods used the same
eight research drafts and the same citation repair procedure.

| Measure | Ordinary review | Independent tests and targeted corrections |
| --- | ---: | ---: |
| All ten mean | 84.3 | 86.3 |
| Research mean (8) | 90.38 | 92.88 |
| Weakest two research mean | 74 | 76.5 |
| Research answers above 90 | 5 | 6 |
| Research critical misses | 1 | 0 |
| All ten critical misses | 2 | 1 |
| Additional error findings (answers affected) | 4 (3) | 9 (6) |
| Review calls including preparation and repairs | 13 | 22 |
| Estimated generation cost including shared stages | $0.55 | $0.68 |

Four research scores gained five points each and four tied. The test method gained
four issue credits and lost none. Additional findings increased, so the method did
not meet the experiment's quality criterion. Only two of eight structured reviews
passed all format and text checks. Of 252 address entries, eight were rejected.
No selected evidence was lost during packing. All 76 successful calls were verified,
including one automatic connection retry. Shared generation took 12m 05s. Summed
review request time rose from 1,237 to 2,146 seconds; concurrent requests overlap.
Estimates use successful author-call receipts, exclude grading, and include the
same shared $0.40 in each alternative. Single paired run on familiar questions;
planning and retrieval were held fixed. No official gate or production change.

### PaidFish Max: paired full research on 30 development questions

All 30 questions went through planning, section selection, four Scouts and drafting.
The two methods shared those drafts and evidence. Ordinary review used one reviewer.
Test-driven review generated checks from the question and evidence without the draft,
then requested check verdicts and a corrected memo. Both methods used the same
citation checks and conditional repair. Ten separate Sol High grading sessions
evaluated matched batches. The common scores use the original bank criteria.

| Cases | Ordinary mean | Test-driven mean | Improved / tied / declined | Critical misses, ordinary / tests | Additional error findings, ordinary / tests |
| --- | ---: | ---: | ---: | ---: | ---: |
| 20 additional | 86.75 | 84.75 | 1 / 18 / 1 | 4 / 5 | 14 / 18 |
| 10 familiar | 94.0 | 96.0 | 2 / 7 / 1 | 0 / 0 | 5 / 7 |
| All 30 | 89.17 | 88.50 | 3 / 25 / 2 | 4 / 5 | 19 / 25 |

On the additional 20, both methods scored above 90 on 15. The weakest two averaged
22.5 with ordinary review and 20 with tests. One 20-point gain and one 60-point
loss explain the mean difference. The latter introduced a critical reversal during
revision. The six quick cases had identical paired scores, including one shared zero.
On the familiar ten only, historical 80/20 scoring gave 91.7 and 93.8 respectively.

All 339 generation sessions verified, including one automatic retry. Of 751 address
entries, 22 across seven questions were rejected. All 22 repeated the source number
at the end of a range and resolved offline when it was omitted. One such rejection
excluded the governing text from the shared evidence on the lowest-scoring case.
No corrected results were substituted. Only 10 of 30 structured reviews passed
all format and text checks. All 30 returned usable memos.

Estimated PaidFish costs from successful author receipts were $2.04 for shared
generation, $0.55 for ordinary review and $1.08 for test-driven review, including
repairs ($3.67 combined, excluding grading). Generation took 84m 35s. Four slots
increased to eight mid-run; two grading sessions could overlap generation.

The test-driven method missed the predeclared quality criterion on the additional
questions. Keep ordinary review as the comparison baseline. This was a single
development run; validation, sealed questions and official gates were untouched.

### Same-source passage ranges: seven affected questions

The parser now accepts a repeated source number on a range endpoint without a
second source prefix. It still rejects ranges crossing sources, going backwards
or extending beyond the supplied paragraphs. With model calls disabled, the old
parser reproduced all 30 saved evidence packets exactly. On the same 120 Scout
outputs the change recovered all 22 previously rejected addresses, adding 90
verified passages across seven packets. The other 23 packets were unchanged.

Only the seven changed packets received new PaidFish Max drafts, ordinary reviews
and any required citation repairs. Separate Sol High sessions graded the saved and
new answers in matched subsets. The primary scores for the archived answers matched
the earlier grading. Two scores improved and five tied. All seven new answers passed
citation lint. Separate review still identified four additional errors in two new
answers, versus six findings on regrading the saved seven and four in their original
assessment. These findings are outside the numeric scores.

| Original bank criteria | Before | After |
| --- | ---: | ---: |
| Seven affected cases, mean | 82.86 | 100.00 |
| 30-case mean | 89.17 | 93.17 |
| Additional 20, mean | 86.75 | 92.75 |
| 30-case weakest two mean | 22.5 | 45 |
| Above 90 / 30 | 22 | 24 |
| Critical misses / 30 | 4 | 3 |

The updated totals substitute the seven new answers into the original ordinary
review run. Fresh generation cost an estimated $0.17 excluding grading. The
evidence changes are reproducible; a single regeneration cannot separate their
effect on scores from model variability. No fresh test-driven arm or official gate.

A separate offline review found that checking one correct sentence can miss a
contradiction introduced elsewhere during a rewrite. A five-word negation check
flagged the known reversal and 12 other reviews among 60. A manually scoped edit
preserved the unrelated condition in a simulation. Automated scope selection and
live legal accuracy remain untested. Neither safeguard was put into production.

### Required authorities and targeted review: development checks

The private grader now follows explicit primary-source references one hop in
title-qualified batches, prioritizing incorporations within a separate character
budget. Regrading four unchanged answers with Sol High reproduced all four
scores. Two unsupported findings became incomplete after the incorporated text
was supplied. The historical totals stand.

On the saved retrieval failure, moving a required excerpt to another Scout
restored the missing source and its checklist entry without exceeding any
supplemental budget. This measured source availability only.

Two opt-in review modes ran on one archived development draft with a known
revision error. PaidFish Max selected the targets without manual annotations.
Direct patches changed five lines; separate diagnosis and editing changed two.
Both preserved the previously reversed condition, passed citation checks and
scored 100 on the original criteria in separate Sol High sessions. The separate
editor's memo had one additional error finding; direct patches had none.
The five PaidFish calls cost approximately $0.05 excluding grading. One selected
case cannot establish a quality advantage. Ordinary review remains the default.

### Supervising lawyer review: regrading 30 saved development memos

We applied the [North Star](../NORTH_STAR.md) to the same 30 PaidFish Max
ordinary-review answers, including the seven updated after the passage fix.
Six Sol High sessions defined 368 requirements before seeing the memos. Six
fresh Sol High sessions assessed the memos against those frozen requirements.
We verified all 12 sessions and independently recomputed the totals using the
90 original category weights. No answers were regenerated.

| Development cases | Previous mean | New mean | Memos with a material risk flag |
| --- | ---: | ---: | ---: |
| 20 additional | 92.75 | 91.20 | 14/20 |
| 10 familiar | 94.00 | 95.33 | 6/10 |
| All 30 | 93.17 | 92.58 | 20/30 |

Of 368 requirements, 311 received full credit, 36 partial credit and 21 no
credit. The grader identified no unresolved evidence gaps at the item level.
It separately noted uncertainty in 17 memos. The two scores previously at 45
became 82.50 and 80.33. The differences reflect changes in the assessment
and available reference material. They do not measure a change in the answers.

Of 21 memos scoring at least 90, 11 had a material risk flag. Across all
30, the grader flagged hidden omissions in 15 memos, confidently wrong advice
in six, a nonexistent citation in one and other errors in nine. These groups
overlap. The nonexistent citation was explicitly marked unverified. Flags
are model judgments for supervisory review, not confirmed incident counts.

The initial rubric still combines some separable requirements. Checking a
citation against a memo establishes that the citation appears there; deciding
whether it resolves a gap requires legal judgment. This is an exploratory
development assessment. Official gates and held-out sets remain unchanged.

### Does independent issue review add useful findings?

PaidFish Max split the 30 development assignments into 219 questions, answered
each independently and checked each against selected lines of the corresponding
saved ordinary-review memo. A separate reviewer inspected every memo line across
93 contiguous fragments. Both paths had the same supplemental research available.
Sol High adjudicated 223 proposed findings against complete memos and reference
sources in 28 sessions. Two memos had no candidates. The original answers stayed
unchanged.

| Questions | Review reports retained | Prior risks matched | Additional material findings | False alarms | Estimated PaidFish cost |
| --- | --- | ---: | ---: | ---: | ---: |
| 20 additional | Both | 12 | 6 | 137 | $1.68 |
| 20 additional | Action only | 12 | 6 | 49 | $1.00 |
| 10 familiar | Both | 4 | 4 | 55 | $1.00 |
| 10 familiar | Action only | 4 | 4 | 22 | $0.65 |
| All 30 | Both | 16 | 10 | 192 | $2.68 |
| All 30 | First four issue checks plus actions | 16 | 10 | 146 | $2.28 |
| All 30 | Action only | 16 | 10 | 71 | $1.65 |

These are subsets of one run. Costs retain planning and research, omit any
excluded issue-answer and coverage calls, and exclude grading. All 121 findings
from issue checks were judged false alarms. Of 102 action findings, 17 matched
16 distinct reference risks, 10 were new, 71 were false, three duplicates and
one uncertain. The action reviewer found four of six confident errors and three
of 21 hidden omissions. It missed the one flagged nonexistent citation. On the
additional 20, it found three of three confident errors and two of 13 hidden
omissions. The trial missed the discovery criteria. These are grader judgments.

All 591 PaidFish requests verified. One action response failed evidence validation.
Median input was 8,910 characters, maximum 10,978. Of 86 supplemental requests,
22 yielded at least one different text block, 12 repeated available blocks, 50
lacked a matching indexed section and two had unresolved paragraph references.

Issue checks saw about 31% of the memo on average. Some criticized the supplied
hypothesis or overlooked qualifications elsewhere. A subsequent change removes
the hypothesis, requires an exact memo quotation for error claims and blocks
automatic edits for omissions inferred from partial views. This revision has
offline tests only. The trial does not measure the effect of decomposition on
fresh drafting. Ordinary review remains the default.
A separate two-case drafting pilot used the original experimental prompts.
Both drafts failed citation checks before final warning labels were added.
One correction batch returned citations instead of evidence IDs. The other
left an unsupported citation on an untouched line. Both batches rolled back
before independent verification. This tested the safeguards; it provides no
comparative legal accuracy result for atomic drafting.

### Identical grading inputs: PaidFish Max and Sol High

PaidFish Max received the same reviewer instructions and six saved batches
as Sol High: facts, complete numbered memos, authority packets and 368 frozen
requirements. No reference verdicts, scoring weights or answer keys were shown.
All six responses passed the original checks. The calls ran concurrently for
about seven minutes and cost an estimated $0.21, excluding prior work to create
the requirements and prepare sources.

| Development cases | Exact item agreement | Sol High mean | PaidFish mean |
| --- | ---: | ---: | ---: |
| 20 additional | 214/234 | 91.20 | 93.15 |
| 10 familiar | 121/134 | 95.33 | 96.94 |
| All 30 | 335/368 | 92.58 | 94.41 |

Sixteen memos had identical grades on every item. Both reviewers gave full
credit on 310 items. Of the 57 Sol High marked down, PaidFish marked down
36 and gave 21 full credit. It marked down one item Sol High passed.
Of five items Sol High called wrong, PaidFish called two wrong, reserved
one and gave two full credit.

In the separate risk review, Sol High labeled six findings confidently wrong;
PaidFish used that label once, on a matching finding. Some related concerns
appeared under other labels. Counts describe agreement, not legal accuracy.
Sol High also defined the requirements. This experiment tests the two models
as graders given the same prepared material. It does not test a production
reviewer working without the checklist, or the quality of proposed edits.

### One final whole-memo review without a checklist

PaidFish Max reviewed each of the 30 unchanged development memos once, using
the original question and verified drafting evidence. It could raise up to
five material problems. It received no grading requirements, prior findings or
supplemental research. All 30 calls verified in 14 minutes 41 seconds at an
estimated $0.57 excluding evaluation. No memo reached the cap or was edited.

| Cases | Silent reviews | Confident errors found | Hidden omissions found | Prior deductions identified |
| --- | ---: | ---: | ---: | ---: |
| 20 additional | 18 | 1/3 | 2/13 | 6/38 |
| 10 familiar | 8 | 0/3 | 0/8 | 2/19 |
| All 30 | 26 | 1/6 | 2/21 | 8/57 |

Sol High matched four findings to prior risks, accepted one new material
finding and left one uncertain. It rejected none of the six. The two hidden
omissions were both missed by the earlier action review, which found three
different omissions, four confident errors and produced 71 false alarms.
The whole-memo pass failed the target of retaining detection while reducing
false alarms. Silence provides little assurance.

The separate comparison to 57 graded deficiencies measures overlap in meaning:
three findings covered eight deductions. The earlier checklist-based reviewer
marked down 36 of those 57 items. The assignment, source packets and grouping
also differed, so this comparison cannot isolate the checklist's effect.
These are model judgments on development data. Ordinary review remains the default.

### Can PaidFish prepare its own review checklist?

For each unchanged development memo, PaidFish Max first saw only the client
question and original verified evidence. A fresh session received its checklist
alongside the same whole-memo inputs and five-finding limit as the single pass.
All 60 requests verified. The 30 checklists contained 297 checks (5–14 each).
Generation took 18 minutes 24 seconds at eight concurrent slots and cost
about $0.92 ($0.30 planning, $0.62 review), excluding independent grading.

| Cases | Silent reviews | Confident errors found | Hidden omissions found | Prior deductions identified | False alarms |
| --- | ---: | ---: | ---: | ---: | ---: |
| 20 additional | 17 | 1/3 | 2/13 | 7/38 | 0 |
| 10 familiar | 5 | 0/3 | 0/8 | 2/19 | 1 |
| All 30 | 22 | 1/6 | 2/21 | 9/57 | 1 |

Sol High matched five findings to reference risks (including one previously
uncertain concern), accepted three additional findings outside that reference
set and rejected one. Both methods caught the same confident error. The
checklist gained one hidden omission and lost another, failing the retention
criterion. On the separate item comparison it retained all eight previously
identified deductions and added one. These measures overlap and cannot be
added. One run per method cannot separate checklist effects from model
variation. No memos were edited. Ordinary review remains the default.

### Requiring a verdict for every checklist entry

PaidFish Max reviewed the same 30 development memos with identical input
packets, including all 297 previously generated checks. The revised instructions
required a verdict and reason for each check, exact memo quotations for satisfied
checks, and up to five material alerts after reviewing the whole memo. Sol High
assessed those alerts separately from the checklist verdicts.

| Cases | Confident errors found | Hidden omissions found | Accepted alerts | False alarms | Uncertain |
| --- | ---: | ---: | ---: | ---: | ---: |
| 20 additional | 3/3 | 5/13 | 15 | 8 | 3 |
| 10 familiar | 1/3 | 0/8 | 5 | 6 | 1 |
| All 30 | 4/6 | 5/21 | 20 | 14 | 4 |

The alerts retained all five reference risks found by the prior checklist
review and added three confident errors and three hidden omissions. Nine
other accepted alerts were outside the reference set. False alarms rose from
one to 14. On a separate comparison by meaning, the alerts covered 16 of 57
graded deficiencies, retaining all nine previous matches. One of the 16
corresponded to a rejected alert; 15 corresponded to accepted alerts.

All 30 sessions verified in 13 minutes 56 seconds. PaidFish cost about $0.97
for new calls, or $1.27 including original checklist generation, excluding
grading. Of 257 satisfied verdicts, 249 had an exact quote in the cited
paragraph, seven had mismatches and one omitted the quote. The remaining
verdicts were 13 incomplete, 10 incorrect and 17 unresolved. A quoted passage
can state a rule even when an instruction elsewhere violates it. The final
alerts caught one such contradiction despite a satisfied verdict.

This single paired run supports further testing. The models missed 16 hidden
omissions, and the judgments have no independent human validation. Ordinary
review remains the default. No memos were changed.

### Independent challenge of the 38 explicit-review alerts

A fresh PaidFish Max session per affected memo received only the question,
complete memo, original verified evidence and proposed alerts. All 19 sessions
verified; 11 silent memos stayed unchanged. The challenger kept 27 alerts,
dropped 11 and reserved none. The comparison uses the frozen Sol High judgments.

| Development cases | Accepted before → kept | False alarms before → kept | Uncertain before → kept |
| --- | ---: | ---: | ---: |
| 20 additional | 15 → 13 | 8 → 4 | 3 → 3 |
| 10 familiar | 5 → 4 | 6 → 3 | 1 → 0 |
| All 30 | 20 → 17 | 14 → 7 | 4 → 3 |

The challenger retained all four previously detected confident errors and
five hidden omissions. It dropped two additional material findings and one
accepted alert matching a previously uncertain risk. In two disagreements,
the challenger relied on qualifications elsewhere in the memo while the
grader considered an individual instruction misleading. This supports
prioritizing alerts for counsel while keeping challenged alerts accessible.
It did not meet the target of retaining every accepted finding.

The pass took 143 seconds at eight concurrent slots and added about $0.12,
bringing the three review stages to $1.38 excluding drafting and grading.
This is one development run against model judgments. No memo or default changed.

### Where the 16 missed hidden omissions first appear

A retrospective audit matched all 16 missed reference IDs to saved Scout
inputs and selections, the final evidence packet, checklist, verdicts and
alerts. Each row counts the earliest observed gap for the specific obligation.

| First observed gap | Missed omissions |
| --- | ---: |
| Scout received the relevant primary passage and did not select it | 11 |
| Relevant text existed locally but fell outside the supplied excerpts | 2 |
| Incorporated statutory provision absent from the frozen corpus | 1 |
| Evidence included the duty but the checklist omitted it | 1 |
| Reviewer credited language covering a different procedure | 1 |

In the 11 selection cases, saved paragraph addresses show the Scouts skipped
the text. No selected address was lost in parsing for those passages. Some
packets still contained partial clues or secondary guidance. No reviewed
verdict clearly identified the exact omission and then excluded it from the
alerts. This trace identifies where information was lost; it cannot establish
how many omissions supplying the text would prevent. The reference judgments
include conditional obligations whose materiality can be disputed.

### Haiku 5.5: same three review stages on frozen memos

Haiku generated its own 450 checks, evaluated each and challenged its 128
alerts. All 90 fresh sessions verified. Sol High judged alerts independently.
Retained counts include 19 reservations. Eleven silent PaidFish cases remained
in the comparison; Haiku raised at least one alert on every memo.

| Development cases | Review stage | Confident errors | Hidden omissions | Accepted | False | Uncertain |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 20 additional | Before challenge | 2/3 | 4/13 | 15 | 58 | 13 |
| 20 additional | Retained | 2/3 | 4/13 | 12 | 37 | 10 |
| 10 familiar | Before challenge | 1/3 | 0/8 | 10 | 30 | 2 |
| 10 familiar | Retained | 0/3 | 0/8 | 8 | 18 | 1 |
| All 30 | Before challenge | 3/6 | 4/21 | 25 | 88 | 15 |
| All 30 | Retained | 2/6 | 4/21 | 20 | 55 | 11 |

The challenger dropped five accepted alerts, including a confident error.
KEEP alone retained 17 accepted, 41 false and nine uncertain. Haiku retained
one hidden omission missed by PaidFish. The two models shared three hidden
omissions and two confident errors after challenge. Seventeen prior deductions
overlapped Haiku alerts before challenge; only 12 overlapped accepted alerts.

The review prompts, original evidence, five-alert cap and memos were held
fixed. Haiku ran through Claude CLI with high effort requested (effective
effort unverified), four concurrent sessions, no tools and about $1.00 in
reported list cost over 27 minutes 27 seconds. PaidFish used OpenCode at
eight slots. Grading and original authoring are excluded. The different
runtimes and single development run limit generalization. No default changed.

### Helium High comparison on the same 30 memos

The Helium run generated 411 checks and 145 alerts. Twenty-six memos hit the
five-alert cap. Sol High accepted 55 alerts before challenge, rejected 68,
left 21 uncertain and marked one duplicate. The challenge removed 30 false
alarms and seven accepted alerts, including one hidden omission. Retained
results include ten reservations.

| Development cases | Confident errors | Hidden omissions | Accepted | False | Uncertain | Duplicate |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 20 additional | 3/3 | 7/13 | 32 | 20 | 11 | 1 |
| 10 familiar | 0/3 | 0/8 | 16 | 18 | 4 | 0 |
| All 30 | 3/6 | 7/21 | 48 | 38 | 15 | 1 |

Of 48 accepted alerts, 31 were outside the frozen reference set. They may
overlap other models' additional findings. All three retained confident errors
and five of the seven hidden omissions also appeared in PaidFish's retained
results. One retained hidden omission was unique across all three runs.
Twenty prior graded deficiencies overlapped accepted pre-challenge alerts.

The Antigravity CLI requested gemini-helium-high at high effort, with two
concurrent slots, a combined instruction and data prompt and isolated scratch
directories. Its 90 single-turn responses took about 59 minutes including
recovery. The envelopes did not confirm effective model, effort or dollar cost.
One successful JSON response triggered a wrapper warning on legal wording.
Its exact saved response passed independent input and schema checks and was
reused without regeneration. These are development comparisons judged by a
model. No production change.

### Five PaidFish experiments: passage recovery and partial legal review

This diagnostic used 13 development memos with prior hidden misses and three
comparison memos. It reused the Scout window containing all 11 previously
skipped primary passages. Four methods added verbatim evidence within a
1,000-word source budget per memo. A fifth kept the original evidence and
checklist and required separate legal and operational judgments. The combined
method interleaved two complementary selections under the same budget.

| Method | Skipped passages recovered | Added words across 16 | Usable memo comparisons | Hidden gains / losses | Confident error gains / losses | False alarms before → after |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Complete short subdivisions | 2/11 | 2,528 | 10 | 1 / 0 | 0 / 0 | 8 → 3 |
| Classify each paragraph | 4/11 | 2,543 | 8 | 1 / 0 | 1 / 0 | 5 → 3 |
| Review exclusions independently | 7/11 | 5,955 | 8 | 1 / 0 | 1 / 0 | 6 → 3 |
| Check prerequisites of proposed advice | 9/11 | 6,188 | 5 | 3 / 0 | 1 / 1 | 4 → 0 |
| Separate law and action verdicts | — | 0 | 16 | 0 / 0 | 0 / 1 | 10 → 12 |
| Exclusions plus advice prerequisites | 10/11 | 8,613 | 4 | 1 / 0 | 1 / 1 | 3 → 1 |

All passage counts cover the full screen. Classification omitted two of 3,116
paragraph dispositions; its ranked selections are exploratory. The split review
gave both judgments for all 175 checks but missed a previously identified
confident error. It produced 16 accepted alerts versus 15 previously.

Each downstream row compares only its usable cases against the same memos'
original explicit review before challenge. Unchanged packets reuse baseline
results. Changed packets received fresh checklists and reviews; identical
packets were reused across methods. Sol High evaluated pooled distinct new
alerts per case, with baseline judgments retained for exact repeats. Only four
cases had results for all methods. Passage coverage cannot establish legal
quality, and the different subsets and sampling variation preclude ranking.

DeepSeek reported insufficient balance after 49 of 126 scheduled follow-up
calls succeeded at transport level. One returned only 14 of 15 verdicts and
was excluded. Eleven calls were rejected and 66 unstarted. Estimated PaidFish
spend was $2.27 including two empty initial responses, excluding grading.
No memo or default changed.

### Completed follow-up: which recovered passages helped the reviewer?

The 77 outstanding requests completed on OpenCode Go DeepSeek V4.1 Flash
at max effort. Two FreeFish quota refusals produced no answers. The study
preserved all completed PaidFish outputs and judgments. All 126 downstream
requests returned responses; the earlier incomplete review remains excluded.
The 25 Sol High grading batches cover both phases. These mixed-provider results
supersede the partial legal comparison above.

| Method | Cases | Hidden omissions found | Confident errors found | Accepted alerts | False alarms | Unresolved alerts |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Original explicit review | 16 | 4/20 | 3/5 | 15 | 10 | 2 |
| Complete short subdivisions | 16 | 5/20 | 3/5 | 17 | 6 | 4 |
| Classify each paragraph | 15 | 4/17 | 4/5 | 21 | 10 | 7 |
| Review exclusions independently | 16 | 6/20 | 4/5 | 28 | 8 | 6 |
| Check prerequisites of proposed advice | 16 | 10/20 | 3/5 | 30 | 5 | 16 |
| Separate law and action verdicts | 16 | 4/20 | 2/5 | 16 | 12 | 3 |
| Exclusions plus advice prerequisites | 16 | 9/20 | 2/5 | 26 | 9 | 10 |

Advice-driven research surfaced seven of the nine skipped obligations whose
passages it restored. It lost one prior hidden detection and traded one prior
confident-error detection for another. The combined method restored ten
passages but surfaced only five of those obligations. Independent exclusion
review gained a confident-error detection without losing one and missed one
previously detected omission. No method retained all prior serious detections.
Across the 15 cases common to every method, advice-driven review found eight
hidden omissions versus four at baseline.

The ten cases from the less familiar set showed a smaller benefit: advice-driven
review moved hidden detections from four to five, held confident errors at two,
and raised false alarms from four to five and unresolved alerts from one to
eleven. Some alerts cited material absent from the grader's packet. Missing
grader evidence leaves validity open. These results measure issue detection
on selected development memos before challenge. They do not establish better
final advice, a provider effect or generalization. The Go sessions reported
zero marginal cost; subscription and grading costs are excluded. Ordinary
review remains the default.

### Ember 1.1 Max: one direct answer from each saved evidence packet

Each of ten development questions went into one user message with the first
Ember run's original drafting evidence and the same self-audit instructions.
There was no system message, tool use, review, repair or second author turn.
The existing pilot answer and verified assessment were reused. Nine new
answers completed in 64 seconds at up to four concurrent requests. All ten
answers and 66 check results verified against their scheduled inputs.

| Measure | Earlier pipeline | Repeat pipeline | One message |
| --- | ---: | ---: | ---: |
| Weighted mean | 85.6 | 85.1 | 91.3 |
| Mean excluding pilot | 88.6 | 88.9 | 92.0 |
| Weakest two mean | 59 | 62.5 | 79 |
| Above 90 | 6/10 | 4/10 | 5/10 |
| Original questions (80% weight) | 87 | 84.5 | 96 |
| Supplemental checks (20% weight) | 80 | 87.5 | 72.5 |
| Checks correct | 53/66 | 55/66 | 53/66 |
| Critical misses | 1/26 | 1/26 | 1/26 |
| Additional errors / uncertainties | 3 / 15 | 4 / 6 | 6 / 7 |

The single prompt improved three cases, tied five and lost two against the
first run. Against the repeat it improved four, tied three and lost three.
It met the exploratory comparison criterion on mean, weakest two and critical
miss count. The gain came from the heavily weighted original questions.
Additional errors are outside the weighted score.

The ten direct calls used 56,115 input and 89,940 output tokens ($0.0354 at
list price, zero direct Go charge). They reused completed research. The prior
full pipelines included research, so their costs cannot establish end-to-end
savings. Grading is excluded. Sol High graded individual responses using
the frozen checks; the historical Sol Max assessments were batched. These
differences and sampling variation limit attribution to prompt design.
The single prompt did not meet the existing release criteria. No default changed.

### Neutrino-2 versus Ember on identical single-message inputs

All ten local responses completed normally in 886 seconds of sequential
generation. The endpoint identified itself as Neutrino-2. We requested xhigh,
temperature 1 and top-p 0.95. The server did not independently confirm effective
effort or parameter count. Each message matched the saved Ember user text.
Sol High graded each answer separately with the same facts, authorities and
66 checks used for Ember. No answer was revised or resampled.

| Measure | Ember 1.1 Max | Neutrino-2 |
| --- | ---: | ---: |
| Weighted mean | 91.3 | 70.7 |
| Weakest two mean | 79 | 12.5 |
| Above 90 | 5/10 | 3/10 |
| Original questions | 96 | 71.5 |
| Supplemental checks | 72.5 | 67.5 |
| Correct checks | 53/66 | 47/66 |
| Critical misses | 1/26 | 4/26 |
| Additional errors / uncertainties | 6 / 7 | 19 / 9 |

Neutrino-2 scored higher once, tied four times and scored lower five times.
Two cases accounted for 175 of the 206 total points separating the runs.
One answer identified the correct trigger but later attributed an unstated
fact to the client copy. In another, the model gave the correct operational
direction, then qualified it because its packet lacked a definition that the
grader had. The latter check carried 80 points. Crediting it fully would
raise the mean to 78.7; the recorded result remains 70.7. This diagnostic
compares one draw per model on development questions with preassembled
research. It does not isolate model size or establish end-to-end performance.

### Neutrino-2: separate requests within the seven lower-scoring cases

A medium-effort pass divided each client's requests into verbatim clauses.
Six cases yielded 16 assignments. Each isolated xhigh answer saw one assigned
clause plus the full original question and evidence. Python concatenated the
answers unchanged. One missing conjunction and punctuation were restored
from the original input before verifying every partition. The remaining
single-request case reused its original answer and grade.

| Same seven development cases | Original | Separate requests |
| --- | ---: | ---: |
| Weighted mean | 59.6 | 62.7 |
| Correct checks | 30/47 | 31/47 |
| Critical misses | 4 | 2 |
| Additional errors / uncertainties | 13 / 6 | 10 / 5 |
| Answer words | 15,018 | 17,528 |

One score rose by 54 points, three fell by 32 points combined and three were
unchanged. Among the six actually split, the mean rose from 66.2 to 69.8.
The 23 local calls took 21.1 minutes in total. Six independent Sol High
assessments used the same questions, authorities and checks as before.
Selecting low prior scores and drawing fresh responses limits inference.
This test retained the full packet and did not route authorities.

### Neutrino-2: Neon routing and isolated answers on the same seven cases

| Measure | Single message | Split clauses | Neon routing |
| --- | ---: | ---: | ---: |
| Weighted mean | 59.6 | 62.7 | 84.3 |
| Weakest two mean | 12.5 | 39.5 | 65.5 |
| Correct checks | 30/47 | 31/47 | 34/47 |
| Critical misses | 4 | 2 | 2 |
| Additional errors / uncertainties | 13 / 6 | 10 / 5 | 12 / 5 |
| Answer words | 15,018 | 17,528 | 12,720 |

We adapted Neon's original prompts to two bundles, separating closely related
variants. Each medium-effort router saw its whole bundle and had 8,192 output
tokens. Python attached the selected source blocks verbatim. Seven fresh xhigh
calls each received a single original scenario with related requests together
and a 24,576-token budget. Python joined the results without editing. Both
router passes and all seven answers completed in 520 seconds of local inference.
No repair or fallback was needed. All fact patterns matched, no sources crossed
case boundaries, and Sol High used identical grading inputs except for the answers.

Four cases improved and three declined versus the single message. The three
cases retaining all evidence gained 181 points combined. The four with reduced
evidence lost eight points combined. The two remaining critical misses occurred
in one case despite the relevant text being present. A conditional permission
was later restated as a prohibition.

This is a selected development subset. Fresh sampling, instructions, token
limits, server sampling defaults and authority routing changed together.
The improvement cannot be attributed to source reduction alone. No default
or release criterion changed.

### Neutrino-2: independent answer followed by partner review

On the same seven routed drafts, an isolated analyst received only the
question and its routed law. A fresh reviewer received those inputs and
both answers. Neon supplied both prompts from a description of the task
without the prior prompts, cases or scores. Fourteen local calls took
12 minutes 33 seconds. Seven independent Sol High assessments evaluated
proposed changes. No original draft was edited or rescored.

- Two approvals, three rejections and two missing decisions. Both approved
  drafts had previously flagged errors. Every draft had at least one prior
  concern, so this sample cannot measure approval of clean answers.
- The server reported a normal stop for every request, but its repetition
  flag identified one incomplete analyst response and two reviews that
  ended before a decision. The latter count as incomplete.
- Sol separated the three proposed replacements into four substantive
  changes: three helpful and one harmful. The proposals fully repaired
  one of 13 deficient checks, including one of the two critical misses.
  The remaining 46 checks were unchanged. Two additional concerns were
  partly addressed. One replacement introduced an inaccurate coverage test.
- The original solver's role instructions supplied party names absent from
  the reviewer and grader's factual inputs. They treated these names as
  invented. Removing them may still clarify the advice, but this finding
  cannot establish fabrication by the solver.

The proposed fixes remain available for human review. This run does not
establish that a second answer improves on reviewing the first draft alone.

### Single-case consistency and disagreement checks

On one previously weak development case, we added one general consistency
sentence drafted by Neon to the original Neutrino-2 solver instructions.
The question, evidence, other instructions and generation settings matched.
The new answer scored 46 versus 57 under the same eight Sol High checks.
Both passed four checks. The new answer recovered one critical check but
lost a higher-weighted check and still contradicted its analysis in the verdict.

Separately, a short disagreement review of the two earlier saved answers
recommended no correction, missing the contradiction the longer review had
flagged. The saved independent answer had stopped early due to repetition.
Neither new call reported a repetition stop. One draw on a selected case
cannot isolate a prompt effect. No original answer or default changed.

### Single-case check: authority and application before the verdict

Three local Neutrino-2 endpoints received byte-identical requests on the same
previously weak development case. The sole change from the original solver
prompt was to request authority and application before the verdict, followed
by the next action. All three responses completed without a repetition flag.
Sol High scored the first answer from each on the same eight checks.

Scores were 67, 57 and 67, compared with 57 originally and 46 with a separate
consistency instruction. All three gave the correct bottom line but failed
the same critical check elsewhere. One misstated permission as prohibition,
one treated a separate duty as an exception, and one introduced an unsupported
condition. The saved evidence skipped an alternative after a trailing “or”
and continued with a separate duty. This is a plausible contributor to one
error. The runs do not establish causation or a reliable prompt improvement.
The three trials concern one case. No default changed.

### Neutrino-2: rotating three evidence packets on one development case

Each of three local endpoints answered the same question once per packet
in rotated order. All nine used the guide's verdict-first template, one
isolated call, xhigh requested and a 24,576-token completion limit. The
optional computed-facts block was omitted. No rewrite or second author
was used. Sol High assessed each first answer on the same eight checks.

| Packet | Scores in fixed endpoint order | Mean | Target correct | Critical misses | Additional errors | Citation lint passed |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Existing excerpts | 74, 95, 69 | 79.3 | 3/3 | 1 | 9 | 2/3 |
| Complete core regulatory text | 64, 85, 46 | 65.0 | 2/3 | 2 | 5 | 3/3 |
| Focused provisions with official interpretations | 80, 62, 49 | 63.7 | 2/3 | 4 | 5 | 1/3 |

The second packet restored the full core provisions, including the skipped
alternative. The third retained the complete error-resolution and retention
rules, narrowed coverage material and paired relevant text with official
interpretations. It was the longest input. This design cannot isolate the
effect of adding commentary from other changes to the packet.

No configuration scored above 90 with zero critical misses on all three
attempts. All nine missed the same supporting obligation despite its presence
in every packet. The highest-scoring answer included a nonexistent citation
and four additional errors outside the weighted score. Citation flags also
included references to commentary formatted as regulatory subsections.

All responses stopped normally without a reported repetition stop. A coarse
end-punctuation check was inconclusive on seven internal traces. All visible
answers had complete endings. The unit of analysis is one question; nine
responses do not establish generalization. No broader run or default change.

### Same evidence, governing rule first

Three new answers on the same development case used the original excerpt
packet with the investigation and extension provisions moved ahead of
coverage material. Every line and its multiplicity were preserved. The
question, guide template, model settings and 4,236 input tokens were unchanged.

| Order | Scores in fixed endpoint order | Mean | Target correct | Critical misses | Additional errors | Citation lint passed |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Original | 74, 95, 69 | 79.3 | 3/3 | 1 | 9 | 2/3 |
| Governing rule first | 85, 69, 95 | 83.0 | 3/3 | 2 | 5 | 3/3 |

Both new critical misses concerned the same duty. All six answers missed
the extended retention requirement. The modest mean gain and fewer
additional errors came with more critical misses, so the candidate failed
the advancement criterion. One fresh answer per endpoint cannot establish
an ordering effect. No broader evaluation or default change.

### Three isolated calls on one development case

Three local endpoints answered one question each in parallel using the
guide protocol and issue-specific verbatim excerpts. Sol High scored the
three unchanged responses assembled in client order at 53/100 (three
of eight checks correct, one critical miss and one additional error).
Citation lint passed. A separate synthesis written after grading was
excluded from the score.

One packet omitted a qualification that appeared in another. The first
response went beyond its assigned question and contradicted the second.
Another response contradicted its own timing advice. The earlier bundled
means were 79.3 and 83.0; scope and evidence both changed, and this is
one assembled answer. Generation took 138 seconds. All three stopped
normally without repetition flags; two internal ending checks were
inconclusive. No broader evaluation or production change.

### Isolated questions with a shared evidence packet

Three parallel calls used identical requests except for the assigned question.
Each received the entire packet from the focused provisions and interpretations
trial. The prior isolated requests changed only in their evidence blocks.
Sol High scored the unedited assembly 35/100, with four of eight checks
correct, one critical miss and three additional errors. A response revisited
a question assigned elsewhere and contradicted its answer. Citation lint
flagged a commentary reference formatted as a regulatory subsection.

The earlier issue-specific assembly scored 53. Bundled answers with the
shared packet averaged 63.7. These are descriptive comparisons on one case.
Generation took 152 seconds. All three calls stopped normally without
repetition flags; two internal ending checks remained inconclusive.
No broader evaluation or production change.

### Analysis before verdicts on the frozen governing-rule-first packet

Three first answers used a replacement system prompt with a general check
for routine and conditional duties. The bundled question, evidence order,
generation settings and eight Sol High checks matched the earlier trial.

| Prompt | Scores in fixed endpoint order | Mean | Critical misses | Additional errors | Citation lint passed |
| --- | --- | ---: | ---: | ---: | ---: |
| Original | 85, 69, 95 | 83.0 | 2 | 5 | 3/3 |
| Analysis first | 67, 69, 85 | 73.7 | 3 | 5 | 2/3 |

One verdict contradicted its own analysis. The other two answers omitted
the same conditional duty. All three missed an extended retention duty
present in the packet. One further finding was uncertain. All calls stopped
normally without repetition flags. Internal ending checks were inconclusive;
reported reasoning usage ranged from 1,374 to 5,135 tokens. This single-case
trial failed the advancement criteria. It tested the whole prompt change
and cannot isolate the effect of output order. No broader run or promotion.

### Fresh-context audit of three frozen drafts

Each original governing-rule-first draft received one local review with
the same question and evidence. The review instructions requested minimal
corrections and omitted examples tied to known failures. All three returned
the input memo byte for byte, verified by direct comparison and SHA-256.
The eight labels per memo were unchanged: scores 85, 69 and 95 (mean 83),
two critical misses, and three citation lint passes. Independent reassessment
flagged seven additional errors versus five previously on identical text.
The difference reflects grading variability. No repairs or new errors were
introduced by the reviewer.

The calls averaged 34.4 seconds in parallel and reported 165–209 reasoning
tokens each. All stopped normally without repetition flags; internal ending
checks were inconclusive. This review prompt failed the advancement criteria.
The result does not establish a model capability limit. No expansion or
production change.

### Detection-only review of the same three saved drafts

Three local calls used the frozen inputs and a structured verification
prompt. No new drafts or external grading calls were made. Two reports
completed. One hit the 24,576-token limit during its final list and was
retained as partial. Mean reported reasoning tokens rose from 191 to 3,604.

Manual comparison against the original eight-check judgments found no
correct identification of either critical miss or any of six other missed
checks in the available text. The two complete reports alone missed one
critical and four other checks. A reviewer had to identify the specific
defect; mentioning the relevant provision alone did not count. No proposed
correction on the highest-scoring draft appeared to turn correct advice
into incorrect advice, although several flags were unwarranted.

The completed critical miss alone failed the gate. No downstream patching,
additional trials or production changes followed. This result is specific
to one scenario and the existing rubric.

### Hosted Ember detection on the same three drafts

Ember 1.1 received the exact frozen detection messages through the hosted
Responses API at max effort. All three calls returned incomplete at the
24,576-token output limit. The provider attributed all 24,576 output tokens
per call to reasoning and returned no visible report. Completion was 0/3;
recall and false positives were unmeasurable. This fails the completion
gate for this configuration. It does not establish detection quality or
local latency. No retries, additional grading calls or patching followed.

### Ember High detection with the same output budget

Changing only requested effort from Max to High produced three complete
reports in 33–38 seconds each. The provider confirmed High on every call.
Manual comparison with frozen judgments found 0/2 critical and 0/6 other
weighted misses flagged. Both critical misses concern the same disputed
conditional duty. Both reports treated the provision as inapplicable.
The remaining misses included two related conditional checks, three
retention checks and one deadline check.

Two reports returned no defects. The third caught a separate previously
recorded error outside the weighted checks and proposed a citation
clarification. No harmful false positive was identified on that draft.
The completion improvement did not meet the detection gate. No additional
grading, drafting or patching calls were made.

## Reproducing a run

On Apple Silicon, copy `evals/models.example.yaml` to `evals/models.yaml` and set the local inference endpoints. Start the embedding server and authenticate the OpenAI provider in OpenCode. The commands below use the direct local pipeline, one Drafter per question, and independent Sol grading. Use a new run directory after changing the pipeline. `--resume` reuses saved outputs.

```sh
/usr/bin/python3 -S -m unittest discover -s tests
/usr/bin/python3 -S scripts/eval_harness.py --workers 2 \
  --only reg_f_digital_collections --only reg_cc_mobile_rdc_hold
/usr/bin/python3 -S scripts/eval_harness.py --suite core --workers 3
/usr/bin/python3 -S scripts/eval_harness.py --suite regression --workers 2
```

Inspect the scoreboard, each grade, the model receipt, the lint result, and the trace for each requested case. Confirm the selected sources reached the Scouts and check the wording actually quoted. Lint checks citation structure; a passing lint result can still accompany a wrong legal conclusion.
