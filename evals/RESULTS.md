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
