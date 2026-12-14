"""Unit tests for all four SLA rules, boundaries, gaps, cooldowns, and ordering."""

from __future__ import annotations

import random
import time
import unittest
from datetime import date, timedelta
from decimal import Decimal

from monitor.evaluator import evaluate_all
from monitor.formatter import format_alerts
from monitor.models import (
    ErrorBudgetBurnRule,
    P95VolatilityRule,
    PctSpikeRule,
    SlaBreachRule,
    TelemetryRecord,
)


def make_records(
    endpoint: str,
    entries: list[tuple[int, str | int | float, str | int | float]],
    start: date = date(2026, 9, 1),
) -> list[TelemetryRecord]:
    """Build sorted TelemetryRecord objects from (day_offset, p95_ms, error_rate)."""
    records = [
        TelemetryRecord(
            date=start + timedelta(days=offset),
            endpoint=endpoint,
            p95_ms=Decimal(str(p95)),
            error_rate=Decimal(str(err)),
        )
        for offset, p95, err in entries
    ]
    records.sort(key=lambda r: r.date)
    return records


class SlaBreachTests(unittest.TestCase):
    def test_consecutive_days_and_boundary_equality(self) -> None:
        rule = SlaBreachRule(
            id="1",
            endpoint="/v1/pay",
            max_ms=Decimal("300"),
            consecutive_days=2,
            cooldown_days=3,
            raw_max_ms="300",
        )
        # Day 0: 300 (== max_ms, NOT a breach), Day 1: 301, Day 2: 305 -> fires on Day 2
        # Day 3, 4: still > 300 -> already in breach, must NOT re-fire
        records = make_records(
            "/v1/pay",
            [
                (0, 300, 0.001),
                (1, 301, 0.001),
                (2, 305, 0.001),
                (3, 350, 0.001),
                (4, 400, 0.001),
            ],
        )
        alerts = evaluate_all({"/v1/pay": records}, [rule])
        self.assertEqual(
            format_alerts(alerts),
            ["2026-09-03 1 /v1/pay sla_breach > 300ms (2d)"],
        )

    def test_cooldown_blocks_until_elapsed_and_resets_after_recovery(self) -> None:
        rule = SlaBreachRule(
            id="1",
            endpoint="/v1/pay",
            max_ms=Decimal("300"),
            consecutive_days=2,
            cooldown_days=3,
            raw_max_ms="300",
        )
        # Fires on day 1 (2026-09-02).
        # Day 2 (09-03): recovers.
        # Days 3,4 (09-04, 09-05): breaches 2d, elapsed = 09-05 - 09-02 = 3 >= 3 -> fires!
        records = make_records(
            "/v1/pay",
            [
                (0, 310, 0),
                (1, 320, 0),
                (2, 200, 0),
                (3, 310, 0),
                (4, 320, 0),
            ],
        )
        alerts = evaluate_all({"/v1/pay": records}, [rule])
        self.assertEqual(
            [a.date for a in alerts],
            [date(2026, 9, 2), date(2026, 9, 5)],
        )

    def test_cooldown_suppresses_early_breach_without_late_midstreak_fire(self) -> None:
        rule = SlaBreachRule(
            id="1",
            endpoint="/v1/pay",
            max_ms=Decimal("300"),
            consecutive_days=2,
            cooldown_days=5,
            raw_max_ms="300",
        )
        # Fires on day 1 (09-02). Day 2 recovers.
        # Days 3, 4 (09-04, 09-05): streak=2, elapsed=3 < 5 -> suppressed.
        # Days 5, 6 (09-06, 09-07): elapsed reaches 5 on 09-07, but already in breach prior day.
        # Day 7 recovers; Days 8, 9 (09-09, 09-10): new breach, elapsed=8 >= 5 -> fires on 09-10!
        records = make_records(
            "/v1/pay",
            [
                (0, 310, 0),
                (1, 310, 0),
                (2, 200, 0),
                (3, 310, 0),
                (4, 310, 0),
                (5, 310, 0),
                (6, 310, 0),
                (7, 200, 0),
                (8, 310, 0),
                (9, 310, 0),
            ],
        )
        alerts = evaluate_all({"/v1/pay": records}, [rule])
        self.assertEqual(
            [a.date for a in alerts],
            [date(2026, 9, 2), date(2026, 9, 10)],
        )

    def test_missing_date_breaks_consecutive_days_streak(self) -> None:
        rule = SlaBreachRule(
            id="1",
            endpoint="/v1/pay",
            max_ms=Decimal("300"),
            consecutive_days=2,
            cooldown_days=0,
            raw_max_ms="300",
        )
        # Day 0 breaches, Day 1 MISSING, Day 2 breaches -> NOT consecutive! Day 3 breaches -> fires!
        records = make_records(
            "/v1/pay",
            [
                (0, 350, 0),
                (2, 350, 0),
                (3, 350, 0),
            ],
        )
        alerts = evaluate_all({"/v1/pay": records}, [rule])
        self.assertEqual([a.date for a in alerts], [date(2026, 9, 4)])

    def test_consecutive_days_one_and_zero_cooldown(self) -> None:
        rule = SlaBreachRule(
            id="1",
            endpoint="/v1/pay",
            max_ms=Decimal("100"),
            consecutive_days=1,
            cooldown_days=0,
            raw_max_ms="100",
        )
        records = make_records(
            "/v1/pay",
            [(0, 120, 0), (1, 130, 0), (2, 100, 0), (3, 101, 0)],
        )
        alerts = evaluate_all({"/v1/pay": records}, [rule])
        self.assertEqual(
            [a.date for a in alerts],
            [date(2026, 9, 1), date(2026, 9, 4)],
        )


class PctSpikeTests(unittest.TestCase):
    def test_full_window_and_exact_percentage_and_baseline_boundaries(self) -> None:
        rule = PctSpikeRule(
            id="2",
            endpoint="/v1/orders",
            window_days=5,
            increase_pct=Decimal("14"),
            min_baseline_ms=Decimal("200"),
            raw_increase_pct="14",
        )
        # First 5 days mean = 200 (exact min_baseline_ms boundary!).
        # Day 5 (09-06): 228 is exactly +14% over 200 -> fires! (Tests float trap 1.14)
        # Day 6 (09-07): 227.99 against 205.6 baseline is < 14% -> resets.
        records = make_records(
            "/v1/orders",
            [
                (0, 200, 0),
                (1, 200, 0),
                (2, 200, 0),
                (3, 200, 0),
                (4, 200, 0),
                (5, 228, 0),
                (6, 220, 0),
            ],
        )
        alerts = evaluate_all({"/v1/orders": records}, [rule])
        self.assertEqual(
            format_alerts(alerts),
            ["2026-09-06 2 /v1/orders pct_spike >= 14% (5d)"],
        )

    def test_low_baseline_suppresses_spike_and_sustained_spike_fires_once(self) -> None:
        rule = PctSpikeRule(
            id="2",
            endpoint="/v1/orders",
            window_days=3,
            increase_pct=Decimal("25"),
            min_baseline_ms=Decimal("200"),
            raw_increase_pct="25",
        )
        # Days 0..2 mean = 100 (< 200): Day 3 = 500 does NOT fire.
        # Days 1..3 mean = (100+100+500)/3 = 233.333... >= 200:
        # Day 4 = 350 (+50% >= 25%) -> fires on Day 4!
        # Day 5 = 450 (baseline 316.666..., +42% >= 25%) -> sustained spike, does NOT re-fire.
        records = make_records(
            "/v1/orders",
            [
                (0, 100, 0),
                (1, 100, 0),
                (2, 100, 0),
                (3, 500, 0),
                (4, 350, 0),
                (5, 450, 0),
            ],
        )
        alerts = evaluate_all({"/v1/orders": records}, [rule])
        self.assertEqual([a.date for a in alerts], [date(2026, 9, 5)])

    def test_missing_date_invalidates_pct_spike_window(self) -> None:
        rule = PctSpikeRule(
            id="2",
            endpoint="/v1/orders",
            window_days=3,
            increase_pct=Decimal("25"),
            min_baseline_ms=Decimal("100"),
            raw_increase_pct="25",
        )
        # Day 2 missing: days 3, 4, 5 rebuild a full 3-day window for day 6.
        records = make_records(
            "/v1/orders",
            [
                (0, 200, 0),
                (1, 200, 0),
                (3, 400, 0),  # incomplete window due to gap on day 2
                (4, 200, 0),
                (5, 200, 0),
                (6, 200, 0),  # window [400, 200, 200] mean=266.6, 200 no spike
                (7, 200, 0),
                (8, 300, 0),  # window [200, 200, 200] mean=200, 300 >= 250 -> fires!
            ],
        )
        alerts = evaluate_all({"/v1/orders": records}, [rule])
        self.assertEqual([a.date for a in alerts], [date(2026, 9, 9)])

    def test_zero_baseline_does_not_crash_or_divide_by_zero(self) -> None:
        rule = PctSpikeRule(
            id="2",
            endpoint="/v1/orders",
            window_days=2,
            increase_pct=Decimal("10"),
            min_baseline_ms=Decimal("0"),
            raw_increase_pct="10",
        )
        records = make_records("/v1/orders", [(0, 0, 0), (1, 0, 0), (2, 100, 0)])
        self.assertEqual(evaluate_all({"/v1/orders": records}, [rule]), [])


class ErrorBudgetBurnTests(unittest.TestCase):
    def test_crossing_above_boundary_and_rearming(self) -> None:
        rule = ErrorBudgetBurnRule(
            id="3",
            endpoint="/v1/pay",
            window_days=3,
            max_avg_error_rate=Decimal("0.015"),
            raw_max_avg_error_rate="0.015",
        )
        # Days 0..2: [0.010, 0.015, 0.020] -> mean = 0.015 (exact equality, NO fire!)
        # Days 1..3: [0.015, 0.020, 0.011] -> sum = 0.046 > 0.045 -> FIRES on Day 3!
        # Days 2..4: [0.020, 0.011, 0.020] -> sum = 0.051 > 0.045 -> stays above, NO fire!
        # Days 3..5: [0.011, 0.020, 0.010] -> sum = 0.041 <= 0.045 -> recovers!
        # Days 4..6: [0.020, 0.010, 0.010] -> sum = 0.040 <= 0.045
        # Days 5..7: [0.010, 0.010, 0.030] -> sum = 0.050 > 0.045 -> crosses above again -> FIRES on Day 7!
        records = make_records(
            "/v1/pay",
            [
                (0, 100, "0.010"),
                (1, 100, "0.015"),
                (2, 100, "0.020"),
                (3, 100, "0.011"),
                (4, 100, "0.020"),
                (5, 100, "0.010"),
                (6, 100, "0.010"),
                (7, 100, "0.030"),
            ],
        )
        alerts = evaluate_all({"/v1/pay": records}, [rule])
        self.assertEqual(
            format_alerts(alerts),
            [
                "2026-09-04 3 /v1/pay error_budget_burn > 0.015 (3d)",
                "2026-09-08 3 /v1/pay error_budget_burn > 0.015 (3d)",
            ],
        )

    def test_missing_date_resets_error_budget_window(self) -> None:
        rule = ErrorBudgetBurnRule(
            id="3",
            endpoint="/v1/pay",
            window_days=3,
            max_avg_error_rate=Decimal("0.015"),
            raw_max_avg_error_rate="0.015",
        )
        records = make_records(
            "/v1/pay",
            [
                (0, 100, "0.050"),
                (1, 100, "0.050"),
                # day 2 missing
                (3, 100, "0.050"),
                (4, 100, "0.050"),
                (5, 100, "0.050"),
            ],
        )
        alerts = evaluate_all({"/v1/pay": records}, [rule])
        self.assertEqual([a.date for a in alerts], [date(2026, 9, 6)])


class P95VolatilityTests(unittest.TestCase):
    def test_range_boundary_and_first_day_and_recovery(self) -> None:
        rule = P95VolatilityRule(
            id="4",
            endpoint="/v1/orders",
            window_days=4,
            max_range_ms=Decimal("120"),
            raw_max_range_ms="120",
        )
        # 0..3: [200, 250, 300, 320] -> range = 120 (exact equality, NO fire)
        # 1..4: [250, 300, 320, 190] -> range = 130 > 120 -> FIRES on Day 4!
        # 2..5: [300, 320, 190, 210] -> range = 130 > 120 -> still > 120, NO fire
        # 3..6: [320, 190, 210, 220] -> range = 130 > 120 -> still > 120, NO fire
        # 4..7: [190, 210, 220, 230] -> range = 40 <= 120 -> calm!
        # 5..8: [210, 220, 230, 350] -> range = 140 > 120 -> FIRES on Day 8!
        records = make_records(
            "/v1/orders",
            [
                (0, 200, 0),
                (1, 250, 0),
                (2, 300, 0),
                (3, 320, 0),
                (4, 190, 0),
                (5, 210, 0),
                (6, 220, 0),
                (7, 230, 0),
                (8, 350, 0),
            ],
        )
        alerts = evaluate_all({"/v1/orders": records}, [rule])
        self.assertEqual(
            format_alerts(alerts),
            [
                "2026-09-05 4 /v1/orders p95_volatility > 120ms (4d)",
                "2026-09-09 4 /v1/orders p95_volatility > 120ms (4d)",
            ],
        )

    def test_missing_date_resets_volatility_window(self) -> None:
        rule = P95VolatilityRule(
            id="4",
            endpoint="/v1/orders",
            window_days=3,
            max_range_ms=Decimal("50"),
            raw_max_range_ms="50",
        )
        records = make_records(
            "/v1/orders",
            [
                (0, 100, 0),
                (1, 200, 0),
                # day 2 missing -> window resets
                (3, 100, 0),
                (4, 110, 0),
                (5, 170, 0),
            ],
        )
        alerts = evaluate_all({"/v1/orders": records}, [rule])
        self.assertEqual([a.date for a in alerts], [date(2026, 9, 6)])


class MultiRuleAndOrderingTests(unittest.TestCase):
    def test_rules_evaluate_independently_and_sort_by_date_then_rule_id(self) -> None:
        rules = [
            SlaBreachRule("b", "/v1/pay", Decimal("200"), 1, 10, "200"),
            SlaBreachRule("a", "/v1/pay", Decimal("200"), 1, 0, "200"),
            SlaBreachRule("c", "/v1/missing", Decimal("100"), 1, 0, "100"),
        ]
        records = make_records(
            "/v1/pay",
            [(0, 250, 0), (1, 150, 0), (2, 250, 0)],
        )
        alerts = evaluate_all({"/v1/pay": records}, rules)
        self.assertEqual(
            format_alerts(alerts),
            [
                "2026-09-01 a /v1/pay sla_breach > 200ms (1d)",
                "2026-09-01 b /v1/pay sla_breach > 200ms (1d)",
                "2026-09-03 a /v1/pay sla_breach > 200ms (1d)",
            ],
        )

    def test_all_four_rules_same_endpoint_same_day_and_leap_year(self) -> None:
        # 2024 is a leap year: Feb 28 -> Feb 29 -> Mar 01 are consecutive calendar days.
        start = date(2024, 2, 27)
        records = make_records(
            "/v1/pay",
            [
                (0, 200, "0.010"),  # Feb 27
                (1, 200, "0.010"),  # Feb 28
                (2, 310, "0.020"),  # Feb 29 (sla day 1)
                (3, 320, "0.030"),  # Mar 01 (sla day 2 -> fires!)
            ],
            start=start,
        )
        rules = [
            SlaBreachRule("4", "/v1/pay", Decimal("300"), 2, 3, "300"),
            PctSpikeRule("2", "/v1/pay", 3, Decimal("25"), Decimal("200"), "25"),
            ErrorBudgetBurnRule("1", "/v1/pay", 4, Decimal("0.015"), "0.015"),
            P95VolatilityRule("3", "/v1/pay", 4, Decimal("110"), "110"),
        ]
        alerts = evaluate_all({"/v1/pay": records}, rules)
        self.assertEqual(
            format_alerts(alerts),
            [
                "2024-03-01 1 /v1/pay error_budget_burn > 0.015 (4d)",
                "2024-03-01 2 /v1/pay pct_spike >= 25% (3d)",
                "2024-03-01 3 /v1/pay p95_volatility > 110ms (4d)",
                "2024-03-01 4 /v1/pay sla_breach > 300ms (2d)",
            ],
        )


class AdversarialDifferentialAndScaleTests(unittest.TestCase):
    def test_repeating_decimal_precision_boundaries(self) -> None:
        # 7-day mean: 0.105 / 7 == 0.015 exact -> must NOT fire.
        rule = ErrorBudgetBurnRule("3", "/v1/pay", 7, Decimal("0.015"), "0.015")
        exact_records = make_records(
            "/v1/pay",
            [(i, 100, "0.015") for i in range(7)],
        )
        self.assertEqual(evaluate_all({"/v1/pay": exact_records}, [rule]), [])

        above_records = make_records(
            "/v1/pay",
            [(i, 100, "0.015") for i in range(6)] + [(6, 100, "0.015000001")],
        )
        alerts = evaluate_all({"/v1/pay": above_records}, [rule])
        self.assertEqual([a.date for a in alerts], [date(2026, 9, 7)])

    def test_windowed_rules_match_naive_calendar_oracle_with_random_gaps(self) -> None:
        rng = random.Random(42)
        start = date(2026, 1, 1)
        for trial in range(15):
            by_date: dict[date, TelemetryRecord] = {}
            for offset in range(60):
                if rng.random() < 0.15:
                    continue  # inject missing dates
                d = start + timedelta(days=offset)
                by_date[d] = TelemetryRecord(
                    date=d,
                    endpoint="/v1/test",
                    p95_ms=Decimal(rng.choice([100, 200, 220, 280, 350, 420])),
                    error_rate=Decimal(rng.choice(["0.005", "0.015", "0.025", "0.040"])),
                )
            records = [by_date[d] for d in sorted(by_date)]
            w = rng.choice([1, 3, 5, 7])

            pct_rule = PctSpikeRule("p", "/v1/test", w, Decimal("25"), Decimal("200"), "25")
            burn_rule = ErrorBudgetBurnRule("b", "/v1/test", w, Decimal("0.015"), "0.015")
            vol_rule = P95VolatilityRule("v", "/v1/test", w, Decimal("120"), "120")

            # Naive calendar-date oracle for each rule
            expected_pct, expected_burn, expected_vol = [], [], []
            prev_pct = prev_burn = prev_vol = False
            for offset in range(60):
                d = start + timedelta(days=offset)
                if d not in by_date:
                    prev_pct = prev_burn = prev_vol = False
                    continue

                prior_dates = [d - timedelta(days=k) for k in range(1, w + 1)]
                if all(pd in by_date for pd in prior_dates):
                    mean_p95 = sum(by_date[pd].p95_ms for pd in prior_dates) / Decimal(w)
                    cur_pct = (
                        mean_p95 > 0
                        and mean_p95 >= pct_rule.min_baseline_ms
                        and by_date[d].p95_ms >= mean_p95 * Decimal("1.25")
                    )
                    if cur_pct and not prev_pct:
                        expected_pct.append(d)
                    prev_pct = cur_pct
                else:
                    prev_pct = False

                incl_dates = [d - timedelta(days=k) for k in range(w)]
                if all(id_ in by_date for id_ in incl_dates):
                    cur_burn = (
                        sum(by_date[id_].error_rate for id_ in incl_dates) / Decimal(w)
                        > burn_rule.max_avg_error_rate
                    )
                    if cur_burn and not prev_burn:
                        expected_burn.append(d)
                    prev_burn = cur_burn

                    vals = [by_date[id_].p95_ms for id_ in incl_dates]
                    cur_vol = (max(vals) - min(vals)) > vol_rule.max_range_ms
                    if cur_vol and not prev_vol:
                        expected_vol.append(d)
                    prev_vol = cur_vol
                else:
                    prev_burn = prev_vol = False

            actual_pct = [a.date for a in evaluate_all({"/v1/test": records}, [pct_rule])]
            actual_burn = [a.date for a in evaluate_all({"/v1/test": records}, [burn_rule])]
            actual_vol = [a.date for a in evaluate_all({"/v1/test": records}, [vol_rule])]

            self.assertEqual(actual_pct, expected_pct, msg=f"pct_spike trial {trial} w={w}")
            self.assertEqual(actual_burn, expected_burn, msg=f"burn trial {trial} w={w}")
            self.assertEqual(actual_vol, expected_vol, msg=f"volatility trial {trial} w={w}")

    def test_large_window_linear_time_performance(self) -> None:
        # 20,000 days with window_days=365 would be ~7.3M ops if O(N*W); should finish well under 1s.
        records = make_records(
            "/v1/scale",
            [(i, 200 + (i % 150), "0.010") for i in range(20000)],
        )
        rules = [
            SlaBreachRule("1", "/v1/scale", Decimal("300"), 5, 10, "300"),
            PctSpikeRule("2", "/v1/scale", 365, Decimal("25"), Decimal("200"), "25"),
            ErrorBudgetBurnRule("3", "/v1/scale", 365, Decimal("0.015"), "0.015"),
            P95VolatilityRule("4", "/v1/scale", 365, Decimal("120"), "120"),
        ]
        t0 = time.monotonic()
        alerts = evaluate_all({"/v1/scale": records}, rules)
        elapsed = time.monotonic() - t0
        self.assertGreater(len(alerts), 0)
        self.assertLess(elapsed, 1.5)


if __name__ == "__main__":
    unittest.main()
