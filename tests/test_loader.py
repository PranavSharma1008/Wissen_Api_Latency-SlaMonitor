"""Tests for CSV telemetry and JSON rules loading and validation."""

from __future__ import annotations

import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

from monitor.loader import ValidationError, load_rules, load_telemetry
from monitor.models import (
    ErrorBudgetBurnRule,
    P95VolatilityRule,
    PctSpikeRule,
    SlaBreachRule,
)


class LoaderTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmpdir.name)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _write(self, name: str, content: str) -> Path:
        path = self.tmp / name
        path.write_text(content, encoding="utf-8")
        return path

    def test_load_telemetry_sorts_unordered_dates_by_endpoint(self) -> None:
        csv_path = self._write(
            "telemetry.csv",
            "\ufeffdate,endpoint,p95_ms,error_rate\n"
            "2026-09-03,/v1/payments,325,0.008\n"
            "2026-09-01,/v1/orders,240.5,0\n"
            "2026-09-01,/v1/payments,180,0.004\n"
            "2026-09-02,/v1/payments,310,0.006\n",
        )
        data = load_telemetry(csv_path)
        self.assertEqual(set(data.keys()), {"/v1/payments", "/v1/orders"})
        self.assertEqual(
            [r.date for r in data["/v1/payments"]],
            [date(2026, 9, 1), date(2026, 9, 2), date(2026, 9, 3)],
        )
        self.assertEqual(data["/v1/orders"][0].p95_ms, Decimal("240.5"))
        self.assertEqual(data["/v1/orders"][0].error_rate, Decimal("0"))

    def test_load_telemetry_header_only_is_valid_empty(self) -> None:
        csv_path = self._write("empty_rows.csv", "date,endpoint,p95_ms,error_rate\n")
        self.assertEqual(load_telemetry(csv_path), {})

    def test_load_telemetry_rejects_missing_file_and_directory(self) -> None:
        with self.assertRaisesRegex(ValidationError, "not found"):
            load_telemetry(self.tmp / "does_not_exist.csv")
        with self.assertRaisesRegex(ValidationError, "not a regular file"):
            load_telemetry(self.tmp)

    def test_load_telemetry_rejects_empty_file_and_bad_headers(self) -> None:
        empty = self._write("empty.csv", "")
        with self.assertRaisesRegex(ValidationError, "empty or missing a header"):
            load_telemetry(empty)

        missing_col = self._write("missing_col.csv", "date,endpoint,p95_ms\n")
        with self.assertRaisesRegex(ValidationError, "missing required column"):
            load_telemetry(missing_col)

        dup_col = self._write(
            "dup_col.csv", "date,endpoint,p95_ms,p95_ms,error_rate\n"
        )
        with self.assertRaisesRegex(ValidationError, "duplicate column"):
            load_telemetry(dup_col)

        empty_col = self._write(
            "empty_col.csv", "date,endpoint,p95_ms,error_rate,\n"
        )
        with self.assertRaisesRegex(ValidationError, "empty column name"):
            load_telemetry(empty_col)

    def test_load_telemetry_rejects_malformed_row_widths(self) -> None:
        short_row = self._write(
            "short.csv",
            "date,endpoint,p95_ms,error_rate\n2026-09-01,/v1/a,100\n",
        )
        with self.assertRaisesRegex(ValidationError, "too few columns"):
            load_telemetry(short_row)

        long_row = self._write(
            "long.csv",
            "date,endpoint,p95_ms,error_rate\n2026-09-01,/v1/a,100,0.01,extra\n",
        )
        with self.assertRaisesRegex(ValidationError, "too many columns"):
            load_telemetry(long_row)

    def test_load_telemetry_rejects_invalid_dates(self) -> None:
        for bad_date in ("20260901", "09/01/2026", "2026-02-30", ""):
            path = self._write(
                "bad_date.csv",
                f"date,endpoint,p95_ms,error_rate\n{bad_date},/v1/a,100,0.01\n",
            )
            with self.assertRaises(ValidationError):
                load_telemetry(path)

    def test_load_telemetry_rejects_invalid_numbers_and_ranges(self) -> None:
        cases = [
            ("2026-09-01,,100,0.01", "endpoint"),
            ("2026-09-01,/v1/a,-1,0.01", "p95_ms"),
            ("2026-09-01,/v1/a,NaN,0.01", "p95_ms"),
            ("2026-09-01,/v1/a,Infinity,0.01", "p95_ms"),
            ("2026-09-01,/v1/a,abc,0.01", "p95_ms"),
            ("2026-09-01,/v1/a,100,-0.01", "error_rate"),
            ("2026-09-01,/v1/a,100,1.01", "error_rate"),
            ("2026-09-01,/v1/a,100,NaN", "error_rate"),
        ]
        for idx, (row, expected_msg) in enumerate(cases):
            path = self._write(
                f"bad_{idx}.csv",
                f"date,endpoint,p95_ms,error_rate\n{row}\n",
            )
            with self.assertRaisesRegex(ValidationError, expected_msg):
                load_telemetry(path)

    def test_load_telemetry_rejects_duplicate_date_endpoint(self) -> None:
        path = self._write(
            "dup.csv",
            "date,endpoint,p95_ms,error_rate\n"
            "2026-09-02,/v1/a,100,0.01\n"
            "2026-09-01,/v1/a,110,0.01\n"
            "2026-09-02,/v1/a,200,0.02\n",
        )
        with self.assertRaisesRegex(ValidationError, "duplicate record"):
            load_telemetry(path)

    def test_load_rules_valid_all_types_and_empty_list(self) -> None:
        empty_path = self._write("empty_rules.json", "[]")
        self.assertEqual(load_rules(empty_path), [])

        rules_path = self._write(
            "rules.json",
            "[\n"
            '  {"id": "1", "endpoint": "/v1/p", "type": "sla_breach", '
            '"max_ms": 300, "consecutive_days": 2, "cooldown_days": 3},\n'
            '  {"id": "2", "endpoint": "/v1/o", "type": "pct_spike", '
            '"window_days": 5, "increase_pct": 25.5, "min_baseline_ms": 200},\n'
            '  {"id": "3", "endpoint": "/v1/p", "type": "error_budget_burn", '
            '"window_days": 7, "max_avg_error_rate": 0.015},\n'
            '  {"id": "4", "endpoint": "/v1/o", "type": "p95_volatility", '
            '"window_days": 4, "max_range_ms": 120.0}\n'
            "]\n",
        )
        rules = load_rules(rules_path)
        self.assertEqual(len(rules), 4)
        self.assertIsInstance(rules[0], SlaBreachRule)
        self.assertIsInstance(rules[1], PctSpikeRule)
        self.assertIsInstance(rules[2], ErrorBudgetBurnRule)
        self.assertIsInstance(rules[3], P95VolatilityRule)
        self.assertEqual(rules[1].raw_increase_pct, "25.5")
        self.assertEqual(rules[3].raw_max_range_ms, "120")

    def test_load_rules_rejects_malformed_json_and_invalid_schemas(self) -> None:
        bad_json = self._write("bad.json", "{not json")
        with self.assertRaisesRegex(ValidationError, "Invalid JSON"):
            load_rules(bad_json)

        nan_json = self._write(
            "nan.json",
            '[{"id": "1", "endpoint": "/v1/a", "type": "sla_breach", '
            '"max_ms": NaN, "consecutive_days": 1, "cooldown_days": 0}]',
        )
        with self.assertRaisesRegex(ValidationError, "invalid numeric constant"):
            load_rules(nan_json)

        not_array = self._write("obj.json", '{"id": "1"}')
        with self.assertRaisesRegex(ValidationError, "top-level array"):
            load_rules(not_array)

        dup_id = self._write(
            "dup_id.json",
            "["
            '{"id": "1", "endpoint": "/a", "type": "sla_breach", "max_ms": 100, "consecutive_days": 1, "cooldown_days": 0},'
            '{"id": "1", "endpoint": "/b", "type": "sla_breach", "max_ms": 100, "consecutive_days": 1, "cooldown_days": 0}'
            "]",
        )
        with self.assertRaisesRegex(ValidationError, "duplicate rule id"):
            load_rules(dup_id)

        unknown_type = self._write(
            "unknown.json",
            '[{"id": "1", "endpoint": "/a", "type": "latency_magic"}]',
        )
        with self.assertRaisesRegex(ValidationError, "unsupported rule type"):
            load_rules(unknown_type)

    def test_load_rules_rejects_booleans_and_out_of_range_params(self) -> None:
        invalid_payloads = [
            '[{"id": 1, "endpoint": "/a", "type": "sla_breach", "max_ms": 100, "consecutive_days": 1, "cooldown_days": 0}]',
            '[{"id": "1", "endpoint": "/a", "type": "sla_breach", "max_ms": true, "consecutive_days": 1, "cooldown_days": 0}]',
            '[{"id": "1", "endpoint": "/a", "type": "sla_breach", "max_ms": 100, "consecutive_days": true, "cooldown_days": 0}]',
            '[{"id": "1", "endpoint": "/a", "type": "sla_breach", "max_ms": 100, "consecutive_days": 0, "cooldown_days": 0}]',
            '[{"id": "1", "endpoint": "/a", "type": "sla_breach", "max_ms": 100, "consecutive_days": 1, "cooldown_days": -1}]',
            '[{"id": "1", "endpoint": "/a", "type": "pct_spike", "window_days": 2.5, "increase_pct": 10, "min_baseline_ms": 50}]',
            '[{"id": "1", "endpoint": "/a", "type": "error_budget_burn", "window_days": 3, "max_avg_error_rate": 1.2}]',
            '[{"id": "1", "endpoint": "/a", "type": "p95_volatility", "window_days": 0, "max_range_ms": 10}]',
            '[{"id": "1", "endpoint": "/a", "type": "p95_volatility", "window_days": 3, "max_range_ms": -5}]',
        ]
        for idx, payload in enumerate(invalid_payloads):
            path = self._write(f"invalid_rule_{idx}.json", payload)
            with self.assertRaises(ValidationError, msg=f"Should reject payload {idx}"):
                load_rules(path)

    def test_load_telemetry_crlf_extra_columns_and_rejects_underscores(self) -> None:
        crlf_path = self.tmp / "crlf.csv"
        crlf_path.write_bytes(
            b"date, endpoint ,p95_ms,error_rate,region\r\n"
            b"2026-09-01,/v1/a,100,0.01,ap-south\r\n"
        )
        data = load_telemetry(crlf_path)
        self.assertEqual(len(data["/v1/a"]), 1)

        underscore_csv = self._write(
            "underscore.csv",
            "date,endpoint,p95_ms,error_rate\n2026-09-01,/v1/a,1_000,0.01\n",
        )
        with self.assertRaisesRegex(ValidationError, "p95_ms"):
            load_telemetry(underscore_csv)


if __name__ == "__main__":
    unittest.main()
