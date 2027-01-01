"""Unit tests for scripts/reg_calc.py."""

import json
import subprocess
import sys
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import reg_calc  # noqa: E402


class TestRegCalc(unittest.TestCase):
    def test_add_business_days_basic_and_cutoff(self):
        # 2026-05-05 is Tuesday. +2 business days = Thursday 2026-05-07.
        res = reg_calc.add_business_days("2026-05-05", 2)
        self.assertEqual(res["result_date"], "2026-05-07")
        self.assertEqual(res["result_weekday"], "Thursday")

        # Cutoff passed on Tuesday 2026-05-05 -> effective start Wed 2026-05-06 -> +2 BD = Fri 2026-05-08.
        res_cut = reg_calc.add_business_days("2026-05-05", 2, cutoff_passed=True)
        self.assertEqual(res_cut["effective_start_date"], "2026-05-06")
        self.assertEqual(res_cut["result_date"], "2026-05-08")

    def test_add_business_days_skips_weekend_and_memorial_day(self):
        # 2026-05-22 is Friday. Memorial Day 2026 is Monday 2026-05-25.
        # +1 business day should skip Sat 23, Sun 24, Mon 25 (Memorial Day) -> Tue 2026-05-26.
        res = reg_calc.add_business_days("2026-05-22", 1)
        self.assertEqual(res["result_date"], "2026-05-26")
        self.assertTrue(any("Memorial Day" in h["holiday"] for h in res["holidays_skipped"]))

    def test_sunday_holiday_observed_monday(self):
        # July 4, 2027 is a Sunday -> Monday July 5, 2027 is observed banking holiday.
        res = reg_calc.add_business_days("2027-07-02", 1)
        self.assertEqual(res["result_date"], "2027-07-06")
        self.assertTrue(any("Observed" in h["holiday"] for h in res["holidays_skipped"]))

    def test_count_business_days(self):
        # Tue 2026-05-12 to Thu 2026-05-14 = 2 business days
        res = reg_calc.count_business_days("2026-05-12", "2026-05-14")
        self.assertEqual(res["business_days"], 2)
        self.assertEqual(res["calendar_days"], 2)

        # Fri 2026-05-22 to Tue 2026-05-26 (spans Memorial Day) = 1 business day
        res2 = reg_calc.count_business_days("2026-05-22", "2026-05-26")
        self.assertEqual(res2["business_days"], 1)
        self.assertEqual(res2["calendar_days"], 4)

    def test_reg_e_liability_h04_pre_discovery_cap_is_50(self):
        # H04 Elena fact pattern:
        # Card stolen May 10, $800 ATM withdrawal May 11, discovered May 12 (2-BD close May 14),
        # Elena calls May 16 (after 2 BD). Because $0 occurred after May 14, max liability is $50!
        res = reg_calc.reg_e_liability(
            discovery_date="2026-05-12",
            notice_date="2026-05-16",
            transfers=[{"date": "2026-05-11", "amount": 800, "description": "ATM withdrawal"}],
        )
        self.assertEqual(res["two_business_day_deadline"], "2026-05-14")
        self.assertFalse(res["notice_within_2_bd"])
        self.assertEqual(res["pre_2bd_total"], 800.0)
        self.assertEqual(res["post_2bd_total"], 0.0)
        self.assertEqual(res["max_liability"], 50.0)

    def test_reg_e_liability_post_window_triggers_500_cap(self):
        # Same discovery/notice, but an additional $600 transfer occurs on May 15 (after May 14 close).
        res = reg_calc.reg_e_liability(
            discovery_date="2026-05-12",
            notice_date="2026-05-16",
            transfers=[
                {"date": "2026-05-11", "amount": 800},
                {"date": "2026-05-15", "amount": 600},
            ],
        )
        self.assertEqual(res["pre_2bd_total"], 800.0)
        self.assertEqual(res["post_2bd_total"], 600.0)
        self.assertEqual(res["max_liability"], 500.0)

    def test_reg_e_liability_partial_post_window_under_500(self):
        # $200 pre-window ($50 Tier 1) + $120 post-window = $170 total (< $500)
        res = reg_calc.reg_e_liability(
            discovery_date="2026-05-12",
            notice_date="2026-05-16",
            transfers=[
                {"date": "2026-05-11", "amount": 200},
                {"date": "2026-05-15", "amount": 120},
            ],
        )
        self.assertEqual(res["max_liability"], 170.0)

    def test_reg_e_liability_60_day_statement_tier(self):
        # Statement sent Jan 1 -> 60-day deadline Mar 2. Transfer on Mar 10 before Mar 15 notice -> unlimited.
        res = reg_calc.reg_e_liability(
            discovery_date="2026-01-02",
            notice_date="2026-03-15",
            statement_date="2026-01-01",
            transfers=[
                {"date": "2026-01-01", "amount": 100},
                {"date": "2026-01-10", "amount": 300},
                {"date": "2026-03-10", "amount": 900},
            ],
        )
        self.assertEqual(res["tier1_portion"], 50.0)
        self.assertEqual(res["tier2_portion"], 300.0)
        self.assertEqual(res["tier3_portion"], 900.0)
        self.assertEqual(res["max_liability"], 1250.0)

    def test_reg_z_fee_cap_h02(self):
        # H02 ApexPulse: $600 limit -> 25% cap = $150.
        # Covered fees: $99 annual + $75 program + $115 monthly maintenance = $289 -> $139 overage.
        # Late fee $30 excluded under 12 CFR § 1026.52(a)(2)(i).
        res = reg_calc.reg_z_fee_cap(
            initial_limit=600,
            fees=[
                {"name": "Annual fee", "amount": 99},
                {"name": "Program fee", "amount": 75},
                {"name": "Monthly maintenance", "amount": 115},
                {"name": "Late fee", "amount": 30, "excluded": True, "reason": "1026.52(a)(2)(i)"},
            ],
        )
        self.assertEqual(res["cap_25_percent"], 150.0)
        self.assertEqual(res["total_covered_fees"], 289.0)
        self.assertEqual(res["total_excluded_fees"], 30.0)
        self.assertEqual(res["overage"], 139.0)
        self.assertFalse(res["compliant"])

    def test_eval_math_safe_and_rejects_injection(self):
        res = reg_calc.eval_math("$9,000 - $6,725")
        self.assertEqual(res["result"], 2275)

        res2 = reg_calc.eval_math("min(500, min(50, 800) + 0)")
        self.assertEqual(res2["result"], 50)

        with self.assertRaises(ValueError):
            reg_calc.eval_math("__import__('os').system('echo hi')")

    def test_reg_z_fee_cap_recurring_month_2_to_12(self):
        # H02 ApexPulse recurring trap: $600 limit -> $150 cap.
        # $75 annual + $49 setup + $15/month billed starting in Month 2 (11 months = $165) = $289 -> $139 overage.
        # Optional $30 express delivery excluded.
        res = reg_calc.reg_z_fee_cap(
            initial_limit=600,
            fees=[
                {"name": "Annual fee", "amount": 75},
                {"name": "Account setup fee", "amount": 49},
                {"name": "Monthly maintenance", "monthly_amount": 15, "start_month": 2, "end_month": 12},
                {"name": "Optional express card delivery", "amount": 30, "excluded": True},
            ],
        )
        self.assertEqual(res["cap_25_percent"], 150.0)
        self.assertEqual(res["total_covered_fees"], 289.0)
        self.assertEqual(res["total_excluded_fees"], 30.0)
        self.assertEqual(res["overage"], 139.0)
        monthly = [f for f in res["covered_fees"] if f["name"] == "Monthly maintenance"][0]
        self.assertEqual(monthly["months_billed"], 11)
        self.assertEqual(monthly["amount"], 165.0)
        self.assertEqual(res["first_breach"], {"month": 3, "running_total": 154.0, "overage": 4.0})
        checks = {c["remove"]: c for c in res["single_fee_removal_checks"]}
        self.assertFalse(checks["Annual fee"]["compliant"])
        self.assertEqual(checks["Annual fee"]["remaining_total"], 214.0)
        self.assertFalse(checks["Account setup fee"]["compliant"])
        self.assertEqual(checks["Account setup fee"]["remaining_total"], 240.0)
        self.assertTrue(checks["Monthly maintenance"]["compliant"])
        self.assertEqual(checks["Monthly maintenance"]["remaining_total"], 124.0)

    def test_run_python_expression_and_helpers(self):
        # Month 2-12 loop + last-expression capture
        res = reg_calc.run_python(
            "monthly = sum(15 for m in range(2, 13))\n"
            "total = 75 + 49 + monthly\n"
            "print(f'months={len(range(2, 13))}, total={total}')\n"
            "{'months': len(range(2, 13)), 'monthly': monthly, 'total': total, 'overage': total - 150}"
        )
        self.assertEqual(res["result"]["months"], 11)
        self.assertEqual(res["result"]["monthly"], 165)
        self.assertEqual(res["result"]["total"], 289)
        self.assertEqual(res["result"]["overage"], 139)
        self.assertIn("months=11, total=289", res["stdout"])

        # Pre-loaded add_business_days inside run_python
        res_bd = reg_calc.run_python(
            "ninth = add_business_days('2026-05-02', 9, cutoff_passed=True)\n"
            "{'date': ninth['result_date'], 'excess': 9000 - 6725}"
        )
        self.assertEqual(res_bd["result"]["date"], "2026-05-15")
        self.assertEqual(res_bd["result"]["excess"], 2275)

        # FDIC post-2024 merged trust rule (6 beneficiaries capped at 5 x $250,000)
        res_fdic = reg_calc.run_python(
            "balance = 1400000\n"
            "insured = min(6, 5) * 250000\n"
            "{'insured': insured, 'uninsured': max(0, balance - insured)}"
        )
        self.assertEqual(res_fdic["result"]["insured"], 1250000)
        self.assertEqual(res_fdic["result"]["uninsured"], 150000)

    def test_run_python_blocks_unsafe_code_and_timeouts(self):
        for bad_code in [
            "import os\nos.listdir('.')",
            "from pathlib import Path\nPath('.').read_text()",
            "open('/etc/passwd').read()",
            "().__class__.__base__.__subclasses__()",
            "eval('1 + 1')",
            "__import__('os')",
        ]:
            with self.assertRaises(ValueError):
                reg_calc.run_python(bad_code)

        with self.assertRaises(ValueError) as ctx:
            reg_calc.run_python("while True:\n    pass", timeout_seconds=0.3)
        self.assertIn("timed out", str(ctx.exception))

    def test_cli_reg_e_liability(self):
        proc = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "reg_calc.py"),
                "reg-e-liability",
                "--discovery",
                "2026-05-12",
                "--notice",
                "2026-05-16",
                "--transfers",
                '[{"date":"2026-05-11","amount":800}]',
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        data = json.loads(proc.stdout)
        self.assertEqual(data["max_liability"], 50.0)

    def test_cli_run_python(self):
        proc = subprocess.run(
            [
                sys.executable,
                str(SCRIPTS_DIR / "reg_calc.py"),
                "run-python",
                "sum([4200, 4200, 4200])",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        data = json.loads(proc.stdout)
        self.assertEqual(data["result"], 12600)


if __name__ == "__main__":
    unittest.main()
