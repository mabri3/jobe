#!/usr/bin/env python3
"""Deterministic regulatory timeline, business-day, fee-cap, and Python calculator.

Zero external dependencies (Python standard library only). Designed to be called
both via the Prompt Test tool ``calculate_reg_timeline`` and from the CLI by
OpenCode / local agents to eliminate LLM mental-math and date-window errors.

Supported operations:
  - add_business_days: Federal Reserve banking-day arithmetic with cutoff rollover
  - count_business_days: Exact elapsed business days and calendar days
  - reg_e_liability: 12 CFR § 1005.6(b)(1)-(3) tiered liability calculator
  - reg_z_fee_cap: 12 CFR § 1026.52(a) 25% first-year credit card fee cap
  - eval_math: Safe AST-based arithmetic evaluator (no eval())
  - run_python: Locked-down sandboxed Python calculator for any custom formula
"""

from __future__ import annotations

import argparse
import ast
import datetime as dt
import json
import operator
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


# ---------------------------------------------------------------------------
# Federal Reserve Banking Holidays (5 U.S.C. § 6103(a) / 12 CFR § 229.2(g))
# ---------------------------------------------------------------------------

def _nth_weekday_of_month(year: int, month: int, weekday: int, n: int) -> dt.date:
    """Return the nth occurrence (1-indexed) of weekday (0=Mon..6=Sun) in month."""
    first = dt.date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    day = 1 + offset + (n - 1) * 7
    return dt.date(year, month, day)


def _last_weekday_of_month(year: int, month: int, weekday: int) -> dt.date:
    """Return the last occurrence of weekday (0=Mon..6=Sun) in month."""
    if month == 12:
        next_first = dt.date(year + 1, 1, 1)
    else:
        next_first = dt.date(year, month + 1, 1)
    last_day = next_first - dt.timedelta(days=1)
    offset = (last_day.weekday() - weekday) % 7
    return last_day - dt.timedelta(days=offset)


def federal_banking_holidays(year: int) -> Dict[dt.date, str]:
    """Return {date: name} of Federal Reserve banking holidays for ``year``.

    Under Federal Reserve policy and 12 CFR § 229.2(g) (Reg CC), when a fixed-date
    holiday falls on Sunday, the following Monday is a banking holiday. When it
    falls on Saturday, Federal Reserve offices remain open on Friday (Saturday is
    already a non-business day).
    """
    holidays: Dict[dt.date, str] = {}

    def _add_fixed(month: int, day: int, name: str) -> None:
        d = dt.date(year, month, day)
        holidays[d] = name
        if d.weekday() == 6:  # Sunday -> Monday observed
            holidays[d + dt.timedelta(days=1)] = f"{name} (Observed)"

    _add_fixed(1, 1, "New Year's Day")
    holidays[_nth_weekday_of_month(year, 1, 0, 3)] = "Martin Luther King Jr. Day"
    holidays[_nth_weekday_of_month(year, 2, 0, 3)] = "Washington's Birthday"
    holidays[_last_weekday_of_month(year, 5, 0)] = "Memorial Day"
    if year >= 2021:
        _add_fixed(6, 19, "Juneteenth National Independence Day")
    _add_fixed(7, 4, "Independence Day")
    holidays[_nth_weekday_of_month(year, 9, 0, 1)] = "Labor Day"
    holidays[_nth_weekday_of_month(year, 10, 0, 2)] = "Columbus Day"
    _add_fixed(11, 11, "Veterans Day")
    holidays[_nth_weekday_of_month(year, 11, 3, 4)] = "Thanksgiving Day"
    _add_fixed(12, 25, "Christmas Day")

    return holidays


def _parse_date(value: str, field_name: str = "date") -> dt.date:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a YYYY-MM-DD string")
    text = value.strip()
    try:
        return dt.date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(
            f"Invalid {field_name} '{value}': expected YYYY-MM-DD format"
        ) from exc


def _is_business_day(
    d: dt.date,
    holiday_cache: Dict[int, Dict[dt.date, str]],
    include_saturday: bool = False,
) -> Tuple[bool, Optional[str]]:
    """Return (is_business_day, skip_reason)."""
    wd = d.weekday()
    if wd == 6:
        return False, "Sunday"
    if wd == 5 and not include_saturday:
        return False, "Saturday"
    if d.year not in holiday_cache:
        holiday_cache[d.year] = federal_banking_holidays(d.year)
    if d in holiday_cache[d.year]:
        return False, holiday_cache[d.year][d]
    return True, None


# ---------------------------------------------------------------------------
# Operation 1: add_business_days
# ---------------------------------------------------------------------------

def add_business_days(
    start_date: str,
    days: int,
    cutoff_passed: bool = False,
    include_saturday: bool = False,
) -> Dict[str, Any]:
    """Add (or subtract) banking business days from ``start_date``.

    If ``cutoff_passed`` is True, the item/event is treated as received on the
    next business day before adding ``days`` (standard Reg CC / Reg E cutoff rule).
    """
    start = _parse_date(start_date, "start_date")
    if not isinstance(days, int) or isinstance(days, bool):
        raise ValueError("days must be an integer")

    holiday_cache: Dict[int, Dict[dt.date, str]] = {}
    holidays_skipped: List[Dict[str, str]] = []
    weekends_skipped: List[str] = []
    steps: List[str] = []

    current = start
    if cutoff_passed:
        current = current + dt.timedelta(days=1)
        while True:
            ok, reason = _is_business_day(current, holiday_cache, include_saturday)
            if ok:
                break
            if reason in ("Saturday", "Sunday"):
                weekends_skipped.append(f"{current.isoformat()} ({reason})")
            elif reason:
                holidays_skipped.append({"date": current.isoformat(), "holiday": reason})
            current += dt.timedelta(days=1)
        steps.append(
            f"Cutoff passed on {start.isoformat()} ({start.strftime('%A')}) -> "
            f"effective start rolled to {current.isoformat()} ({current.strftime('%A')})"
        )
    else:
        ok, reason = _is_business_day(current, holiday_cache, include_saturday)
        if not ok and days >= 0:
            # A deposit/receipt on a non-business day is received on the next business day
            orig = current
            while True:
                if reason in ("Saturday", "Sunday"):
                    weekends_skipped.append(f"{current.isoformat()} ({reason})")
                elif reason:
                    holidays_skipped.append({"date": current.isoformat(), "holiday": reason})
                current += dt.timedelta(days=1)
                ok, reason = _is_business_day(current, holiday_cache, include_saturday)
                if ok:
                    break
            steps.append(
                f"Start date {orig.isoformat()} is not a business day -> "
                f"effective banking day is {current.isoformat()} ({current.strftime('%A')})"
            )

    effective_start = current
    step_dir = 1 if days >= 0 else -1
    remaining = abs(days)

    while remaining > 0:
        current += dt.timedelta(days=step_dir)
        ok, reason = _is_business_day(current, holiday_cache, include_saturday)
        if ok:
            remaining -= 1
            steps.append(
                f"Business day {abs(days) - remaining}: {current.isoformat()} ({current.strftime('%A')})"
            )
        else:
            if reason in ("Saturday", "Sunday"):
                weekends_skipped.append(f"{current.isoformat()} ({reason})")
            elif reason:
                holidays_skipped.append({"date": current.isoformat(), "holiday": reason})

    return {
        "operation": "add_business_days",
        "input_date": start.isoformat(),
        "input_weekday": start.strftime("%A"),
        "cutoff_passed": bool(cutoff_passed),
        "include_saturday": bool(include_saturday),
        "effective_start_date": effective_start.isoformat(),
        "effective_start_weekday": effective_start.strftime("%A"),
        "days_added": days,
        "result_date": current.isoformat(),
        "result_weekday": current.strftime("%A"),
        "holidays_skipped": holidays_skipped,
        "weekends_skipped": weekends_skipped,
        "steps": steps,
    }


# ---------------------------------------------------------------------------
# Operation 2: count_business_days
# ---------------------------------------------------------------------------

def count_business_days(
    start_date: str,
    end_date: str,
    include_saturday: bool = False,
) -> Dict[str, Any]:
    """Count business days strictly after ``start_date`` up to and including ``end_date``."""
    start = _parse_date(start_date, "start_date")
    end = _parse_date(end_date, "end_date")

    calendar_days = (end - start).days
    if calendar_days == 0:
        return {
            "operation": "count_business_days",
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "calendar_days": 0,
            "business_days": 0,
            "holidays_skipped": [],
            "weekends_skipped": [],
        }

    sign = 1 if calendar_days > 0 else -1
    lo, hi = (start, end) if sign > 0 else (end, start)

    holiday_cache: Dict[int, Dict[dt.date, str]] = {}
    holidays_skipped: List[Dict[str, str]] = []
    weekends_skipped: List[str] = []
    bd_count = 0

    cursor = lo + dt.timedelta(days=1)
    while cursor <= hi:
        ok, reason = _is_business_day(cursor, holiday_cache, include_saturday)
        if ok:
            bd_count += 1
        else:
            if reason in ("Saturday", "Sunday"):
                weekends_skipped.append(f"{cursor.isoformat()} ({reason})")
            elif reason:
                holidays_skipped.append({"date": cursor.isoformat(), "holiday": reason})
        cursor += dt.timedelta(days=1)

    return {
        "operation": "count_business_days",
        "start_date": start.isoformat(),
        "start_weekday": start.strftime("%A"),
        "end_date": end.isoformat(),
        "end_weekday": end.strftime("%A"),
        "include_saturday": bool(include_saturday),
        "calendar_days": calendar_days,
        "business_days": bd_count * sign,
        "holidays_skipped": holidays_skipped,
        "weekends_skipped": weekends_skipped,
    }


# ---------------------------------------------------------------------------
# Operation 3: reg_e_liability (12 CFR § 1005.6)
# ---------------------------------------------------------------------------

def reg_e_liability(
    discovery_date: str,
    notice_date: str,
    transfers: List[Dict[str, Any]],
    statement_date: Optional[str] = None,
) -> Dict[str, Any]:
    """Calculate exact consumer liability under 12 CFR § 1005.6(b)(1)-(3).

    Args:
        discovery_date: YYYY-MM-DD when consumer learned of loss or theft of access device.
        notice_date: YYYY-MM-DD when consumer notified the financial institution.
        transfers: List of {"date": "YYYY-MM-DD", "amount": float, "description": optional str}.
        statement_date: Optional YYYY-MM-DD when periodic statement showing an unauthorized
            transfer was transmitted (triggers the 60-day § 1005.6(b)(3) rule).
    """
    disc = _parse_date(discovery_date, "discovery_date")
    notice = _parse_date(notice_date, "notice_date")
    stmt = _parse_date(statement_date, "statement_date") if statement_date else None

    if not isinstance(transfers, list):
        raise ValueError("transfers must be a list of {date, amount} objects")

    # Close of 2 business days after learning of loss/theft (12 CFR § 1005.6(b)(1)-(2))
    two_bd_info = add_business_days(disc.isoformat(), 2)
    two_bd_deadline = dt.date.fromisoformat(two_bd_info["result_date"])
    notice_within_2_bd = notice <= two_bd_deadline

    sixty_day_deadline = (stmt + dt.timedelta(days=60)) if stmt else None
    notice_after_60_days = bool(sixty_day_deadline and notice > sixty_day_deadline)

    pre_2bd_transfers: List[Dict[str, Any]] = []
    post_2bd_transfers: List[Dict[str, Any]] = []
    post_60d_transfers: List[Dict[str, Any]] = []
    post_notice_transfers: List[Dict[str, Any]] = []

    for idx, item in enumerate(transfers):
        if not isinstance(item, dict):
            raise ValueError(f"transfers[{idx}] must be an object with 'date' and 'amount'")
        t_date = _parse_date(str(item.get("date", "")), f"transfers[{idx}].date")
        try:
            amt = round(float(item["amount"]), 2)
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"transfers[{idx}].amount must be a number") from exc
        if amt < 0:
            raise ValueError(f"transfers[{idx}].amount must be non-negative")

        entry = {
            "date": t_date.isoformat(),
            "amount": amt,
            "description": str(item.get("description", "")).strip(),
        }

        if t_date > notice:
            entry["bucket"] = "post_notice"
            entry["reason"] = f"After notice date ({notice.isoformat()}) -> $0 consumer liability"
            post_notice_transfers.append(entry)
        elif sixty_day_deadline and t_date > sixty_day_deadline:
            entry["bucket"] = "post_60d_statement"
            entry["reason"] = (
                f"After 60-day statement deadline ({sixty_day_deadline.isoformat()}) "
                f"and before notice -> unlimited under § 1005.6(b)(3)"
            )
            post_60d_transfers.append(entry)
        elif t_date <= two_bd_deadline:
            entry["bucket"] = "pre_2bd_window"
            rel = "before discovery" if t_date < disc else "on/within 2 business days of discovery"
            entry["reason"] = (
                f"Occurred {t_date.isoformat()} ({rel}; deadline {two_bd_deadline.isoformat()}) "
                f"-> subject only to $50 Tier 1 cap"
            )
            pre_2bd_transfers.append(entry)
        else:
            entry["bucket"] = "post_2bd_window"
            entry["reason"] = (
                f"Occurred {t_date.isoformat()} (after 2-BD close {two_bd_deadline.isoformat()} "
                f"and before notice {notice.isoformat()}) -> eligible for Tier 2 ($500 cap)"
            )
            post_2bd_transfers.append(entry)

    pre_2bd_total = round(sum(t["amount"] for t in pre_2bd_transfers), 2)
    post_2bd_total = round(sum(t["amount"] for t in post_2bd_transfers), 2)
    post_60d_total = round(sum(t["amount"] for t in post_60d_transfers), 2)
    total_pre_notice = round(pre_2bd_total + post_2bd_total + post_60d_total, 2)

    # Compute exact statutory caps
    tier1_liability = round(min(50.0, pre_2bd_total), 2)

    if notice_within_2_bd:
        tier1_and_2_liability = round(min(50.0, pre_2bd_total + post_2bd_total), 2)
        applicable_tier = "Tier 1 ($50 cap) — 12 CFR § 1005.6(b)(1)"
    else:
        # 12 CFR § 1005.6(b)(2): lesser of $500 OR the sum of:
        # (i) lesser of $50 or unauthorized transfers within the 2-BD period, PLUS
        # (ii) unauthorized transfers AFTER the close of 2 business days and before notice
        #      (that FI establishes would not have occurred but for failure to notify).
        tier1_and_2_liability = round(min(500.0, tier1_liability + post_2bd_total), 2)
        if post_2bd_total == 0.0:
            applicable_tier = (
                "Tier 2 notice timing triggered (§ 1005.6(b)(2)), BUT $0 occurred after "
                "the 2-business-day deadline -> effective cap is $50 (or actual pre-window amount)"
            )
        else:
            applicable_tier = "Tier 2 ($500 cap) — 12 CFR § 1005.6(b)(2)"

    tier3_liability = post_60d_total if notice_after_60_days else 0.0
    max_liability = round(tier1_and_2_liability + tier3_liability, 2)

    if tier3_liability > 0:
        applicable_tier += " + Tier 3 (unlimited post-60-day transfers) — 12 CFR § 1005.6(b)(3)"

    audit_trail = [
        f"Discovery date: {disc.isoformat()} ({disc.strftime('%A')})",
        f"Close of 2 business days after discovery: {two_bd_deadline.isoformat()} ({two_bd_deadline.strftime('%A')})",
        f"Notice date: {notice.isoformat()} ({notice.strftime('%A')}) -> "
        f"{'WITHIN' if notice_within_2_bd else 'AFTER'} 2-business-day window",
        f"Pre-window / within-2-BD transfers (<= {two_bd_deadline.isoformat()}): ${pre_2bd_total:,.2f} -> Tier 1 portion = min($50, ${pre_2bd_total:,.2f}) = ${tier1_liability:,.2f}",
        f"Post-2-BD transfers (> {two_bd_deadline.isoformat()} and <= {notice.isoformat()}): ${post_2bd_total:,.2f}",
        f"Tier 1+2 formula: min($500, ${tier1_liability:,.2f} + ${post_2bd_total:,.2f}) = ${tier1_and_2_liability:,.2f}",
    ]
    if sixty_day_deadline:
        audit_trail.append(
            f"60-day statement deadline: {sixty_day_deadline.isoformat()} -> "
            f"Post-60-day transfers = ${post_60d_total:,.2f} (Tier 3 liability = ${tier3_liability:,.2f})"
        )
    audit_trail.append(f"FINAL MAXIMUM CONSUMER LIABILITY: ${max_liability:,.2f}")

    return {
        "operation": "reg_e_liability",
        "citation": "12 CFR § 1005.6(b)",
        "discovery_date": disc.isoformat(),
        "two_business_day_deadline": two_bd_deadline.isoformat(),
        "notice_date": notice.isoformat(),
        "notice_within_2_bd": notice_within_2_bd,
        "statement_date": stmt.isoformat() if stmt else None,
        "sixty_day_deadline": sixty_day_deadline.isoformat() if sixty_day_deadline else None,
        "pre_2bd_transfers": pre_2bd_transfers,
        "post_2bd_transfers": post_2bd_transfers,
        "post_60d_transfers": post_60d_transfers,
        "post_notice_transfers": post_notice_transfers,
        "pre_2bd_total": pre_2bd_total,
        "post_2bd_total": post_2bd_total,
        "post_60d_total": post_60d_total,
        "total_pre_notice_transfers": total_pre_notice,
        "tier1_portion": tier1_liability,
        "tier2_portion": post_2bd_total if not notice_within_2_bd else 0.0,
        "tier3_portion": tier3_liability,
        "max_liability": max_liability,
        "applicable_tier": applicable_tier,
        "audit_trail": audit_trail,
    }


# ---------------------------------------------------------------------------
# Operation 4: reg_z_fee_cap (12 CFR § 1026.52(a))
# ---------------------------------------------------------------------------

def reg_z_fee_cap(
    initial_limit: float,
    fees: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Calculate the 25% first-year credit card fee cap under 12 CFR § 1026.52(a).

    Args:
        initial_limit: Initial credit limit in dollars.
        fees: List of fee dicts. Each item takes ``name`` and either:
            - ``amount`` (total Year-1 dollar amount), OR
            - ``monthly_amount`` + optional ``start_month`` (default 1) and ``end_month``
              (default 12), computing ``(end_month - start_month + 1) * monthly_amount``.
          Optional fields: ``excluded`` (bool, default False), ``reason`` (str).
    """
    try:
        limit = round(float(initial_limit), 2)
    except (TypeError, ValueError) as exc:
        raise ValueError("initial_limit must be a number") from exc
    if limit < 0:
        raise ValueError("initial_limit must be non-negative")
    if not isinstance(fees, list):
        raise ValueError("fees must be a list of fee objects")

    cap_25_percent = round(limit * 0.25, 2)
    covered_fees: List[Dict[str, Any]] = []
    excluded_fees: List[Dict[str, Any]] = []
    monthly_adds: Dict[int, float] = {m: 0.0 for m in range(1, 13)}

    for idx, f in enumerate(fees):
        if not isinstance(f, dict):
            raise ValueError(f"fees[{idx}] must be an object")
        name = str(f.get("name", f"Fee {idx + 1}")).strip()
        months_billed: Optional[int] = None
        monthly_amt: Optional[float] = None
        start_m = 1
        end_m = 1
        if "monthly_amount" in f and f["monthly_amount"] is not None:
            try:
                monthly_amt = round(float(f["monthly_amount"]), 2)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"fees[{idx}].monthly_amount must be a number") from exc
            start_m = int(f.get("start_month", 1))
            end_m = int(f.get("end_month", 12))
            if start_m < 1 or end_m < start_m or end_m > 12:
                raise ValueError(
                    f"fees[{idx}] invalid month range: start_month={start_m}, end_month={end_m} "
                    "(must satisfy 1 <= start <= end <= 12)"
                )
            months_billed = end_m - start_m + 1
            amt = round(monthly_amt * months_billed, 2)
        else:
            try:
                amt = round(float(f["amount"]), 2)
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(f"fees[{idx}] requires 'amount' or 'monthly_amount'") from exc
            bill_m = int(f.get("billing_month", 1))
            if bill_m < 1 or bill_m > 12:
                raise ValueError(f"fees[{idx}].billing_month must be between 1 and 12")
            start_m = bill_m
            end_m = bill_m
        excluded = bool(f.get("excluded", False))
        entry: Dict[str, Any] = {
            "name": name,
            "amount": amt,
            "excluded": excluded,
            "reason": str(f.get("reason", "")).strip(),
        }
        if months_billed is not None and monthly_amt is not None:
            entry["monthly_amount"] = monthly_amt
            entry["start_month"] = start_m
            entry["end_month"] = end_m
            entry["months_billed"] = months_billed
        if excluded:
            excluded_fees.append(entry)
        else:
            covered_fees.append(entry)
            if months_billed is not None and monthly_amt is not None:
                for m in range(start_m, end_m + 1):
                    monthly_adds[m] = round(monthly_adds[m] + monthly_amt, 2)
            else:
                monthly_adds[start_m] = round(monthly_adds[start_m] + amt, 2)

    total_covered = round(sum(f["amount"] for f in covered_fees), 2)
    total_excluded = round(sum(f["amount"] for f in excluded_fees), 2)
    overage = round(max(0.0, total_covered - cap_25_percent), 2)
    compliant = total_covered <= cap_25_percent

    monthly_schedule: List[Dict[str, Any]] = []
    first_breach: Optional[Dict[str, Any]] = None
    running = 0.0
    for m in range(1, 13):
        if monthly_adds[m] > 0:
            running = round(running + monthly_adds[m], 2)
            m_over = round(max(0.0, running - cap_25_percent), 2)
            row = {
                "month": m,
                "added": monthly_adds[m],
                "running_total": running,
                "overage": m_over,
                "breached": running > cap_25_percent,
            }
            monthly_schedule.append(row)
            if first_breach is None and running > cap_25_percent:
                first_breach = {
                    "month": m,
                    "running_total": running,
                    "overage": m_over,
                }

    single_fee_removal_checks: List[Dict[str, Any]] = []
    if not compliant:
        for f in covered_fees:
            rem = round(total_covered - f["amount"], 2)
            rem_over = round(max(0.0, rem - cap_25_percent), 2)
            single_fee_removal_checks.append({
                "remove": f["name"],
                "fee_amount": f["amount"],
                "remaining_total": rem,
                "overage": rem_over,
                "compliant": rem <= cap_25_percent,
            })

    summary = (
        f"25% cap on ${limit:,.2f} = ${cap_25_percent:,.2f}. "
        f"Covered fees = ${total_covered:,.2f} -> "
        f"{'COMPLIANT' if compliant else f'EXCEEDS CAP by ${overage:,.2f}'}."
    )
    if first_breach is not None:
        summary += (
            f" First breach: Month {first_breach['month']} "
            f"(running total ${first_breach['running_total']:,.2f}, "
            f"${first_breach['overage']:,.2f} over cap)."
        )

    return {
        "operation": "reg_z_fee_cap",
        "citation": "12 CFR § 1026.52(a)",
        "initial_credit_limit": limit,
        "cap_25_percent": cap_25_percent,
        "covered_fees": covered_fees,
        "excluded_fees": excluded_fees,
        "total_covered_fees": total_covered,
        "total_excluded_fees": total_excluded,
        "overage": overage,
        "compliant": compliant,
        "first_breach": first_breach,
        "monthly_schedule": monthly_schedule,
        "single_fee_removal_checks": single_fee_removal_checks,
        "summary": summary,
    }


# ---------------------------------------------------------------------------
# Operation 5: eval_math (Safe AST arithmetic)
# ---------------------------------------------------------------------------

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

_SAFE_FUNCS = {
    "round": round,
    "min": min,
    "max": max,
    "abs": abs,
}


def _eval_ast(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_ast(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return float(node.value)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval_ast(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left = _eval_ast(node.left)
        right = _eval_ast(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 100:
            raise ValueError("Exponent too large (max 100)")
        return _BIN_OPS[type(node.op)](left, right)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _SAFE_FUNCS:
        if node.keywords:
            raise ValueError("Keyword arguments are not supported in eval_math")
        args = [_eval_ast(a) for a in node.args]
        func = _SAFE_FUNCS[node.func.id]
        if node.func.id == "round" and len(args) == 2:
            return float(round(args[0], int(args[1])))
        return float(func(*args))
    raise ValueError(f"Unsupported syntax in expression: {type(node).__name__}")


def eval_math(expression: str) -> Dict[str, Any]:
    """Safely evaluate a basic arithmetic expression using Python's AST."""
    if not isinstance(expression, str) or not expression.strip():
        raise ValueError("expression must be a non-empty string")
    cleaned = re.sub(r"(?<=\d),(?=\d{3}\b)", "", expression.strip().replace("$", ""))
    if len(cleaned) > 300:
        raise ValueError("expression is too long (max 300 chars)")
    try:
        tree = ast.parse(cleaned, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"Invalid arithmetic expression '{expression}': {exc.msg}") from exc
    result = _eval_ast(tree)
    # Clean integer-like float formatting
    if result.is_integer():
        display: Any = int(result)
    else:
        display = round(result, 6)
    return {
        "operation": "eval_math",
        "expression": expression.strip(),
        "result": display,
        "formatted": f"{display:,.2f}" if isinstance(display, float) else f"{display:,}",
    }


# ---------------------------------------------------------------------------
# Operation 6: run_python (Locked-down sandboxed Python calculator)
# ---------------------------------------------------------------------------

_FORBIDDEN_AST_NODES = (
    ast.ClassDef,
    ast.Global,
    ast.Nonlocal,
    ast.AsyncFunctionDef,
    ast.Await,
    ast.Yield,
    ast.YieldFrom,
    ast.Delete,
    ast.With,
    ast.AsyncWith,
)

_SAFE_IMPORT_MODULES = frozenset({"datetime", "decimal", "math"})
_SAFE_IMPORT_NAMES = frozenset({
    "date",
    "timedelta",
    "Decimal",
    "ROUND_HALF_UP",
    "ROUND_HALF_EVEN",
    "ROUND_DOWN",
    "ROUND_UP",
    "ceil",
    "floor",
    "sqrt",
    "trunc",
})

_BANNED_NAMES = frozenset({
    "eval",
    "exec",
    "compile",
    "open",
    "__import__",
    "getattr",
    "setattr",
    "delattr",
    "globals",
    "locals",
    "vars",
    "dir",
    "type",
    "object",
    "super",
    "input",
    "breakpoint",
    "memoryview",
    "bytearray",
    "help",
    "exit",
    "quit",
})

_SANDBOX_RUNNER = r'''
import ast, contextlib, datetime, decimal, io, json, math, sys

scripts_dir = sys.argv[1]
sys.path.insert(0, scripts_dir)
import reg_calc
sys.path.remove(scripts_dir)

_ALLOWED_MODULES = {
    "datetime": datetime,
    "decimal": decimal,
    "math": math,
}

def _safe_import(name, globals=None, locals=None, fromlist=(), level=0):
    if level == 0 and name in _ALLOWED_MODULES:
        return _ALLOWED_MODULES[name]
    raise ImportError(f"Import of '{name}' is not allowed in run_python")

safe_builtins = {
    "__import__": _safe_import,
    "abs": abs,
    "all": all,
    "any": any,
    "bool": bool,
    "dict": dict,
    "divmod": divmod,
    "enumerate": enumerate,
    "float": float,
    "format": format,
    "int": int,
    "len": len,
    "list": list,
    "max": max,
    "min": min,
    "pow": pow,
    "print": print,
    "range": range,
    "reversed": reversed,
    "round": round,
    "set": set,
    "sorted": sorted,
    "str": str,
    "sum": sum,
    "tuple": tuple,
    "zip": zip,
}

env = {
    "__builtins__": safe_builtins,
    "date": datetime.date,
    "timedelta": datetime.timedelta,
    "Decimal": decimal.Decimal,
    "ROUND_HALF_UP": decimal.ROUND_HALF_UP,
    "ceil": math.ceil,
    "floor": math.floor,
    "sqrt": math.sqrt,
    "add_business_days": reg_calc.add_business_days,
    "count_business_days": reg_calc.count_business_days,
    "federal_banking_holidays": reg_calc.federal_banking_holidays,
    "reg_e_liability": reg_calc.reg_e_liability,
    "reg_z_fee_cap": reg_calc.reg_z_fee_cap,
}

def _json_safe(val):
    if val is None or isinstance(val, (bool, int, float, str)):
        return val
    if isinstance(val, decimal.Decimal):
        return float(val)
    if isinstance(val, (datetime.date, datetime.datetime)):
        return val.isoformat()
    if isinstance(val, (list, tuple, set)):
        return [_json_safe(x) for x in val]
    if isinstance(val, dict):
        return {str(k): _json_safe(v) for k, v in val.items()}
    return repr(val)

code = sys.stdin.read()
tree = ast.parse(code, mode="exec")
last_expr = None
if tree.body and isinstance(tree.body[-1], ast.Expr):
    last_expr = ast.Expression(body=tree.body.pop().value)
    ast.fix_missing_locations(last_expr)

buf = io.StringIO()
result_val = None
with contextlib.redirect_stdout(buf):
    if tree.body:
        exec(compile(tree, "<calc>", "exec"), env, env)
    if last_expr is not None:
        result_val = eval(compile(last_expr, "<calc>", "eval"), env, env)

out = {
    "stdout": buf.getvalue()[:4000],
    "result": _json_safe(result_val),
}
print(json.dumps(out, ensure_ascii=False))
'''


def _validate_python_ast(code: str) -> None:
    if not isinstance(code, str) or not code.strip():
        raise ValueError("code must be a non-empty string")
    if len(code) > 6000:
        raise ValueError("code exceeds 6,000-character limit")
    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError as exc:
        raise ValueError(f"Invalid Python syntax: {exc.msg} (line {exc.lineno})") from exc

    for node in ast.walk(tree):
        if isinstance(node, _FORBIDDEN_AST_NODES):
            raise ValueError(f"Disallowed syntax in run_python: {type(node).__name__}")
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name not in _SAFE_IMPORT_MODULES:
                    raise ValueError(f"Disallowed import in run_python: '{alias.name}'")
                if alias.asname and alias.asname.startswith("_"):
                    raise ValueError(f"Disallowed alias in run_python: '{alias.asname}'")
        if isinstance(node, ast.ImportFrom):
            if node.level != 0 or node.module not in _SAFE_IMPORT_MODULES:
                raise ValueError(f"Disallowed import in run_python: 'from {node.module}'")
            for alias in node.names:
                if alias.name not in _SAFE_IMPORT_NAMES:
                    raise ValueError(f"Disallowed import symbol in run_python: '{alias.name}'")
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            raise ValueError(f"Disallowed private/dunder attribute access: '.{node.attr}'")
        if isinstance(node, ast.Name):
            if (node.id != "_" and node.id.startswith("_")) or node.id in _BANNED_NAMES:
                raise ValueError(f"Disallowed identifier in run_python: '{node.id}'")


def run_python(code: str, timeout_seconds: float = 2.0) -> Dict[str, Any]:
    """Execute a locked-down Python calculation snippet in an isolated subprocess.

    No ``import`` statements are needed or allowed. Pre-loaded helpers:
      - ``date``, ``timedelta``, ``Decimal``, ``ceil``, ``floor``, ``sqrt``
      - ``add_business_days``, ``count_business_days``, ``federal_banking_holidays``
      - ``reg_e_liability``, ``reg_z_fee_cap``
      - Standard math/collection builtins (``sum``, ``min``, ``max``, ``round``, ``range``, ``print``, etc.)
    """
    _validate_python_ast(code)
    scripts_dir = str(Path(__file__).resolve().parent)
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-c", _SANDBOX_RUNNER, scripts_dir],
            input=code,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValueError(f"run_python timed out after {timeout_seconds}s") from exc

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout or "execution failed").strip()
        raise ValueError(f"run_python execution error: {err[:500]}")

    try:
        parsed = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise ValueError(f"run_python returned malformed output: {proc.stdout[:300]}") from exc

    return {
        "operation": "run_python",
        "result": parsed.get("result"),
        "stdout": parsed.get("stdout", ""),
    }


# ---------------------------------------------------------------------------
# Unified Dispatcher (used by prompt_test_tools.py and CLI)
# ---------------------------------------------------------------------------

def dispatch_calculation(args: Dict[str, Any]) -> Dict[str, Any]:
    """Dispatch a regulatory calculation request by ``operation``."""
    op = str(args.get("operation", "")).strip().lower()
    if op == "add_business_days":
        return add_business_days(
            start_date=str(args.get("start_date", "")),
            days=int(args["days"]),
            cutoff_passed=bool(args.get("cutoff_passed", False)),
            include_saturday=bool(args.get("include_saturday", False)),
        )
    if op == "count_business_days":
        return count_business_days(
            start_date=str(args.get("start_date", "")),
            end_date=str(args.get("end_date", "")),
            include_saturday=bool(args.get("include_saturday", False)),
        )
    if op == "reg_e_liability":
        return reg_e_liability(
            discovery_date=str(args.get("discovery_date", "")),
            notice_date=str(args.get("notice_date", "")),
            transfers=args.get("transfers", []),
            statement_date=args.get("statement_date") or None,
        )
    if op == "reg_z_fee_cap":
        return reg_z_fee_cap(
            initial_limit=float(args["initial_limit"]),
            fees=args.get("fees", []),
        )
    if op == "eval_math":
        return eval_math(expression=str(args.get("expression", "")))
    if op == "run_python":
        return run_python(code=str(args.get("code", "")))
    raise ValueError(
        f"Unknown operation '{op}'. Supported: "
        "add_business_days, count_business_days, reg_e_liability, reg_z_fee_cap, eval_math, run_python"
    )


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------

def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Deterministic regulatory timeline, business-day, fee-cap, and Python calculator."
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_add = sub.add_parser("add-business-days", help="Add business days to a date")
    p_add.add_argument("--start", required=True, help="Start date (YYYY-MM-DD)")
    p_add.add_argument("--days", required=True, type=int, help="Number of business days")
    p_add.add_argument("--cutoff-passed", action="store_true", help="Roll start to next business day first")
    p_add.add_argument("--include-saturday", action="store_true", help="Treat Saturday as a business day")

    p_cnt = sub.add_parser("count-business-days", help="Count business days between two dates")
    p_cnt.add_argument("--start", required=True, help="Start date (YYYY-MM-DD)")
    p_cnt.add_argument("--end", required=True, help="End date (YYYY-MM-DD)")
    p_cnt.add_argument("--include-saturday", action="store_true", help="Treat Saturday as a business day")

    p_rege = sub.add_parser("reg-e-liability", help="Calculate 12 CFR § 1005.6 consumer liability")
    p_rege.add_argument("--discovery", required=True, help="Discovery date (YYYY-MM-DD)")
    p_rege.add_argument("--notice", required=True, help="Notice date (YYYY-MM-DD)")
    p_rege.add_argument("--transfers", required=True, help='JSON list of {"date":"YYYY-MM-DD","amount":100}')
    p_rege.add_argument("--statement", default=None, help="Optional periodic statement date (YYYY-MM-DD)")

    p_regz = sub.add_parser("reg-z-fee-cap", help="Calculate 12 CFR § 1026.52(a) 25% fee cap")
    p_regz.add_argument("--limit", required=True, type=float, help="Initial credit limit")
    p_regz.add_argument("--fees", required=True, help='JSON list of {"name":"...","amount":100,"excluded":false}')

    p_math = sub.add_parser("eval-math", help="Evaluate a safe arithmetic expression")
    p_math.add_argument("expression", help="Arithmetic expression, e.g. '9000 - 6725'")

    p_py = sub.add_parser("run-python", help="Run a sandboxed Python calculation snippet")
    p_py.add_argument("code", help="Python code (no imports needed; date/Decimal/add_business_days pre-loaded)")

    p_json = sub.add_parser("json", help="Execute a raw JSON dispatch payload")
    p_json.add_argument("payload", help="JSON object with 'operation' and parameters")

    ns = parser.parse_args(argv)
    try:
        if ns.cmd == "add-business-days":
            res = add_business_days(ns.start, ns.days, ns.cutoff_passed, ns.include_saturday)
        elif ns.cmd == "count-business-days":
            res = count_business_days(ns.start, ns.end, ns.include_saturday)
        elif ns.cmd == "reg-e-liability":
            res = reg_e_liability(ns.discovery, ns.notice, json.loads(ns.transfers), ns.statement)
        elif ns.cmd == "reg-z-fee-cap":
            res = reg_z_fee_cap(ns.limit, json.loads(ns.fees))
        elif ns.cmd == "eval-math":
            res = eval_math(ns.expression)
        elif ns.cmd == "run-python":
            res = run_python(ns.code)
        elif ns.cmd == "json":
            res = dispatch_calculation(json.loads(ns.payload))
        else:
            raise ValueError(f"Unknown command: {ns.cmd}")
    except Exception as exc:
        print(json.dumps({"error": str(exc)}, indent=2), file=sys.stderr)
        return 1

    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
