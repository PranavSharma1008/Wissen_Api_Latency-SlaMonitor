# API Latency SLA Monitor

Command-line tool that reads daily per-endpoint API telemetry (`date`, `endpoint`, `p95_ms`, `error_rate`) from a CSV file, evaluates SLA degradation rules from a JSON config, and prints fired alerts ordered by date and rule ID.

## Requirements & Architecture

- **Python**: 3.10+ using the standard library only (zero external packages to install).
- **Structure**:
  - `alerts.py` — CLI entrypoint (`argparse`), exit codes (`0` success, `1` validation error), and `stderr` error reporting.
  - `monitor/models.py` — Immutable dataclasses for telemetry records, all four rule types, and alerts.
  - `monitor/loader.py` — Strict CSV/JSON parsing, schema/range checks, duplicate detection, and chronological sorting per endpoint (`O(R log R)`).
  - `monitor/evaluator.py` — Independent `O(N)` per-rule evaluators (`sla_breach`, `pct_spike`, `error_budget_burn`, `p95_volatility`) using `Decimal` arithmetic and monotonic deques.
  - `monitor/formatter.py` — Output sorting `(date, rule_id)` and formatting.

## Usage

Run from the project root (use `python3` if `python` is not symlinked on macOS/Linux):

```bash
python alerts.py telemetry.csv rules.json
```

Sample run matching the assessment brief:

```bash
python alerts.py examples/telemetry.csv examples/rules.json
```

Run the automated test suite (35 tests covering validation, boundaries, gaps, cooldowns, differential oracle checks, and CLI):

```bash
python -m unittest discover -s tests -v
```

## Assumptions & Limitations

- **Calendar-day continuity**: Missing calendar dates break `sla_breach` `consecutive_days` streaks and make rolling windows incomplete until `window_days` contiguous calendar days are present.
- **Windowed rule re-arming**: `pct_spike`, `error_budget_burn`, and `p95_volatility` fire on the rising edge (when a full window transitions from normal/undefined to triggered), suppressing repeated daily alerts during the same incident and re-arming once the window returns to normal.
- **Cooldown vs. ongoing breach**: In `sla_breach`, cooldown checks `(today - last_fired).days >= cooldown_days`. If a breach starts during cooldown, it does not fire mid-streak once cooldown later expires because the endpoint was already in breach the prior day.
- **Strict input contracts**: Duplicate `(date, endpoint)` CSV rows and duplicate rule `id` values raise validation errors instead of silently overwriting earlier entries. Same-day alerts sort by `rule_id` as a string. A `pct_spike` baseline mean of `0` does not fire.

## AI Assistance Summary

- **How it was used**: Used an AI coding assistant from two prompts: (1) locate and verify the assessment brief PDF, and (2) break down the four rule definitions, design modular validation/evaluation/formatting layers, write unit and subprocess CLI tests, and generate a sample dataset.
- **Issues caught and corrected**:
  1. `date.fromisoformat()` in Python 3.11+ accepts compact `YYYYMMDD` dates without hyphens; added a strict `^\d{4}-\d{2}-\d{2}$` regex check before parsing.
  2. Python treats `bool` as `int` (`isinstance(True, int)` is `True`) and `json.loads()` accepts `NaN`/`Infinity` by default; added explicit boolean guards and `parse_constant` rejection in `loader.py`.
  3. Binary floats introduce rounding errors on exact thresholds (e.g., `100 * 1.14` or `1/7` means); switched calculations to `Decimal` and multiplied window comparisons through by `window_days * 100` to avoid division drift.
  4. Header whitespace normalization in `loader.py` initially only checked duplicates without updating `DictReader.fieldnames`; updated `fieldnames` directly and rejected empty header names.
