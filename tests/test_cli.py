"""End-to-end CLI tests running alerts.py as a subprocess."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ALERTS_SCRIPT = PROJECT_ROOT / "alerts.py"
EXAMPLES_DIR = PROJECT_ROOT / "examples"


class CliEndToEndTests(unittest.TestCase):
    def _run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(ALERTS_SCRIPT), *args],
            cwd=str(PROJECT_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )

    def test_pdf_example_output_exact_match(self) -> None:
        result = self._run_cli(
            str(EXAMPLES_DIR / "telemetry.csv"),
            str(EXAMPLES_DIR / "rules.json"),
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(
            result.stdout.splitlines(),
            [
                "2026-09-03 1 /v1/payments sla_breach > 300ms (2d)",
                "2026-09-06 2 /v1/orders pct_spike >= 25% (5d)",
                "2026-09-07 3 /v1/payments error_budget_burn > 0.015 (7d)",
                "2026-09-09 4 /v1/orders p95_volatility > 120ms (4d)",
            ],
        )

    def test_unordered_csv_produces_identical_output(self) -> None:
        original_lines = (EXAMPLES_DIR / "telemetry.csv").read_text(encoding="utf-8").splitlines()
        header, rows = original_lines[0], original_lines[1:]
        reversed_csv = "\n".join([header, *reversed(rows)]) + "\n"

        with tempfile.TemporaryDirectory() as tmpdir:
            shuffled_path = Path(tmpdir) / "shuffled.csv"
            shuffled_path.write_text(reversed_csv, encoding="utf-8")

            result = self._run_cli(str(shuffled_path), str(EXAMPLES_DIR / "rules.json"))
            self.assertEqual(result.returncode, 0, msg=result.stderr)
            self.assertEqual(
                result.stdout.splitlines(),
                [
                    "2026-09-03 1 /v1/payments sla_breach > 300ms (2d)",
                    "2026-09-06 2 /v1/orders pct_spike >= 25% (5d)",
                    "2026-09-07 3 /v1/payments error_budget_burn > 0.015 (7d)",
                    "2026-09-09 4 /v1/orders p95_volatility > 120ms (4d)",
                ],
            )

    def test_no_alerts_prints_nothing_and_exits_zero(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            csv_path = tmp / "clean.csv"
            rules_path = tmp / "rules.json"
            csv_path.write_text(
                "date,endpoint,p95_ms,error_rate\n"
                "2026-09-01,/v1/payments,100,0.001\n"
                "2026-09-02,/v1/payments,110,0.001\n",
                encoding="utf-8",
            )
            rules_path.write_text(
                '[{"id": "1", "endpoint": "/v1/payments", "type": "sla_breach", '
                '"max_ms": 300, "consecutive_days": 2, "cooldown_days": 3}]',
                encoding="utf-8",
            )

            result = self._run_cli(str(csv_path), str(rules_path))
            self.assertEqual(result.returncode, 0)
            self.assertEqual(result.stdout, "")
            self.assertEqual(result.stderr, "")

    def test_invalid_inputs_exit_nonzero_with_clear_stderr(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            bad_csv = tmp / "bad.csv"
            bad_csv.write_text("date,endpoint,p95_ms\n2026-09-01,/a,100\n", encoding="utf-8")

            res_bad_csv = self._run_cli(str(bad_csv), str(EXAMPLES_DIR / "rules.json"))
            self.assertEqual(res_bad_csv.returncode, 1)
            self.assertEqual(res_bad_csv.stdout, "")
            self.assertIn("Error:", res_bad_csv.stderr)
            self.assertIn("error_rate", res_bad_csv.stderr)

            bad_json = tmp / "bad.json"
            bad_json.write_text("{invalid", encoding="utf-8")
            res_bad_json = self._run_cli(str(EXAMPLES_DIR / "telemetry.csv"), str(bad_json))
            self.assertEqual(res_bad_json.returncode, 1)
            self.assertEqual(res_bad_json.stdout, "")
            self.assertIn("Error:", res_bad_json.stderr)

            res_missing = self._run_cli(str(tmp / "missing.csv"), str(EXAMPLES_DIR / "rules.json"))
            self.assertEqual(res_missing.returncode, 1)
            self.assertIn("not found", res_missing.stderr)

    def test_missing_cli_arguments_returns_usage_error(self) -> None:
        result = self._run_cli()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("usage:", result.stderr.lower())


if __name__ == "__main__":
    unittest.main()
