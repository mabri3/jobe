# Corpus Knowledge Index

Indexed **176 Markdown files** into **9,445 searchable sections** (`corpus/.corpus_index.sqlite`, mode: Hybrid (BM25 + 100%-Coverage Dense Vectors)).

## Agent Retrieval Protocol (Do Not Bulk-Read Regulations)
1. Search first: `python3 scripts/search_corpus.py "<keywords or plain-English question>" --top 6`
   - Filter by source: `--bucket primary` (eCFR), `--bucket exam_manuals` (CFPB/FTC/FFIEC/TPRM), or `--bucket internal`.
   - Filter by doc/part: `--doc 1005` or `--doc ftc_dotcom`.
2. Read full primary CFR sections: `python3 scripts/search_corpus.py --read <chunk_id> --full-section`.

## Primary Regulations (`corpus/primary/`)
- `12_cfr_1002_reg_b_ecoa` — 10 file(s), 462 KB (`corpus/primary/12_cfr_1002_reg_b_ecoa`)
- `12_cfr_1005_reg_e_efta` — 7 file(s), 799 KB (`corpus/primary/12_cfr_1005_reg_e_efta`)
- `12_cfr_1006_reg_f_fdcpa` — 9 file(s), 213 KB (`corpus/primary/12_cfr_1006_reg_f_fdcpa`)
- `12_cfr_1016_reg_p_glba_privacy` — 6 file(s), 115 KB (`corpus/primary/12_cfr_1016_reg_p_glba_privacy`)
- `12_cfr_1022_reg_v_fcra` — 28 file(s), 243 KB (`corpus/primary/12_cfr_1022_reg_v_fcra`)
- `12_cfr_1026_reg_z_tila` — 26 file(s), 3,643 KB (`corpus/primary/12_cfr_1026_reg_z_tila`)
- `12_cfr_1030_reg_dd_tisa` — 6 file(s), 137 KB (`corpus/primary/12_cfr_1030_reg_dd_tisa`)
- `12_cfr_229_reg_cc_funds_avail` — 11 file(s), 625 KB (`corpus/primary/12_cfr_229_reg_cc_funds_avail`)
- `12_cfr_328_fdic_signage_advertising` — 3 file(s), 45 KB (`corpus/primary/12_cfr_328_fdic_signage_advertising`)
- `12_cfr_330_fdic_deposit_insurance` — 1 file(s), 55 KB (`corpus/primary/12_cfr_330_fdic_deposit_insurance/part_330.md`)
- `15_usc_esign` — 1 file(s), 11 KB (`corpus/primary/15_usc_esign/15_usc_7001.md`)
- `15_usc_fcra` — 4 file(s), 85 KB (`corpus/primary/15_usc_fcra`)
- `16_cfr_314_ftc_safeguards` — 1 file(s), 35 KB (`corpus/primary/16_cfr_314_ftc_safeguards/part_314.md`)
- `31_cfr_1010_bsa_general` — 11 file(s), 309 KB (`corpus/primary/31_cfr_1010_bsa_general`)
- `31_cfr_1020_bsa_banks_cip` — 7 file(s), 61 KB (`corpus/primary/31_cfr_1020_bsa_banks_cip`)
- `31_cfr_1022_bsa_msb` — 7 file(s), 36 KB (`corpus/primary/31_cfr_1022_bsa_msb`)

## Supervisory & Exam Manuals (`corpus/exam_manuals/`)
- `cfpb_supervision_exam_manual` — 31 file(s), 4,305 KB (`corpus/exam_manuals/cfpb_supervision_exam_manual`)
- `ffiec_bsa_ach` — 1 file(s), 22 KB (`corpus/exam_manuals/ffiec_bsa_ach.md`)
- `ffiec_bsa_cdd` — 1 file(s), 20 KB (`corpus/exam_manuals/ffiec_bsa_cdd.md`)
- `ffiec_bsa_cip` — 1 file(s), 28 KB (`corpus/exam_manuals/ffiec_bsa_cip.md`)
- `ffiec_bsa_ofac` — 1 file(s), 30 KB (`corpus/exam_manuals/ffiec_bsa_ofac.md`)
- `ftc_dark_patterns_report` — 1 file(s), 104 KB (`corpus/exam_manuals/ftc_dark_patterns_report.md`)
- `ftc_dotcom_disclosures` — 1 file(s), 83 KB (`corpus/exam_manuals/ftc_dotcom_disclosures.md`)
- `interagency_third_party_risk_mgmt` — 1 file(s), 69 KB (`corpus/exam_manuals/interagency_third_party_risk_mgmt.md`)
