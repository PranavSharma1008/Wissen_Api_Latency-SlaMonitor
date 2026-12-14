"""CLI entrypoint for API Latency SLA Monitor."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from monitor.evaluator import evaluate_all
from monitor.formatter import format_alerts
from monitor.loader import ValidationError, load_rules, load_telemetry


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="alerts.py",
        description="Evaluate daily API telemetry against SLA degradation rules.",
    )
    parser.add_argument("telemetry_csv", help="Path to the telemetry CSV file.")
    parser.add_argument("rules_json", help="Path to the SLA rules JSON file.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        telemetry = load_telemetry(Path(args.telemetry_csv))
        rules = load_rules(Path(args.rules_json))
    except ValidationError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    alerts = evaluate_all(telemetry, rules)
    for line in format_alerts(alerts):
        print(line)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
