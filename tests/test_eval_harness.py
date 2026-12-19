"""Offline checks for grader identity and the saved-run boundary."""

import io
import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts import eval_harness as harness


class SelectionTest(unittest.TestCase):
    def test_explicit_batch_keeps_order_or_rejects_bad_ids_before_starting(self):
        cases = [("first", "core", "a"), ("second", "regression", "b")]
        with (
            TemporaryDirectory() as tmp,
            patch.object(harness, "RUNS", Path(tmp)),
            patch.object(harness, "questions", return_value=cases),
            patch.object(harness, "run", return_value=0) as run,
        ):
            for args, expected in [
                ([], cases[:1]),
                (["--only", "second"], cases[1:]),
                (["--only", "second", "--only", "first"], cases[::-1]),
            ]:
                with patch.object(sys, "argv", ["harness", *args]):
                    self.assertEqual(harness.main(), 0)
                run.assert_called_once()
                self.assertEqual(run.call_args.args[1], expected)
                run.reset_mock()
            for bad in ("first", "missing"):
                argv = ["harness", "--only", "first", "--only", bad]
                with (
                    patch.object(sys, "argv", argv),
                    patch.object(sys, "stderr", io.StringIO()),
                    self.assertRaises(SystemExit) as error,
                ):
                    harness.main()
                self.assertEqual(error.exception.code, 2)
                run.assert_not_called()


class SolGradeTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.log = self.folder / "sample.sol.jsonl"
        self.record = {
            "info": {"id": "ses_test"},
            "messages": [
                {
                    "type": "assistant",
                    "id": msg,
                    "finish": finish,
                    "model": {
                        "providerID": "openai",
                        "id": "gpt-6.2-sol",
                        "variant": "medium",
                    },
                }
                for msg, finish in [("first", "tool-calls"), ("last", "stop")]
            ],
        }
        self.events = [
            {
                "type": "text",
                "sessionID": "ses_test",
                "part": {"messageID": msg, "text": text},
            }
            for msg, text in [
                ("first", "Checking sources"),
                ("last", "Grade: A (95/100)\nSummary: Accurate."),
            ]
        ]

    def test_only_final_verified_grade_is_scored(self):
        answer = harness.verified_sol_answer(self.events, self.record, self.log)
        row = harness.Result("sample", "regression")
        harness.parse_grade(answer, row)
        self.assertEqual((row.score, row.summary), (95, "Accurate."))
        receipt = json.loads(self.log.with_suffix(".json").read_text())
        self.assertEqual(receipt["messageID"], "last")
        self.assertEqual(receipt["model"], self.record["messages"][-1]["model"])

    def test_wrong_second_turn_cannot_pass(self):
        for field, value in (
            ("providerID", "opencode-go"),
            ("id", "other"),
            ("variant", "low"),
        ):
            with self.subTest(field=field):
                record = json.loads(json.dumps(self.record))
                record["messages"][-1]["model"][field] = value
                with self.assertRaises(ValueError):
                    harness.verified_sol_answer(self.events, record, self.log)
        self.assertFalse(self.log.with_suffix(".json").exists())

    def test_unrelated_or_incomplete_turn_cannot_pass(self):
        self.events[-1]["sessionID"] = "ses_wrong"
        with self.assertRaises(ValueError):
            harness.verified_sol_answer(self.events, self.record, self.log)
        self.events[-1]["sessionID"] = "ses_test"
        self.record["messages"][-1]["finish"] = "length"
        with self.assertRaises(ValueError):
            harness.verified_sol_answer(self.events, self.record, self.log)

    def test_resume_protects_previous_grades(self):
        existing = self.folder / "sample_grade.md"
        existing.write_text("Grade: A (95/100)")
        with self.assertRaises(ValueError):
            harness.check_grader(self.folder, "sol")
        harness.check_grader(self.folder, "neon")
        with self.assertRaises(ValueError):
            harness.check_grader(self.folder, "sol")
        self.assertEqual(existing.read_text(), "Grade: A (95/100)")
