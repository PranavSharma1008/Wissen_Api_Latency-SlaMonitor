# API Latency SLA Monitor

Command-line tool that reads daily per-endpoint API telemetry (`date`, `endpoint`, `p95_ms`, `error_rate`) from a CSV file, evaluates SLA degradation rules from a JSON config, and prints fired alerts ordered by date and rule ID.

## 1. Requirements & Dependencies

- **Python**: 3.10 or higher.
- **External dependencies**: **None** (uses only the Python standard library: `argparse`, `collections`, `csv`, `datetime`, `decimal`, `json`, `math`, `pathlib`, `re`, `unittest`). No `pip install` or virtual environment is required.

## 2. Installation & Execution

Clone the repository (or extract the submission archive) and run from the project root (use `python3` if `python` is not symlinked on macOS/Linux):

```bash
git clone https://github.com/PranavSharma1008/Wissen_Api_Latency-SlaMonitor.git
cd Wissen_Api_Latency-SlaMonitor
python alerts.py telemetry.csv rules.json
```

Run the included sample matching the assessment brief:

```bash
python alerts.py examples/telemetry.csv examples/rules.json
```

## 3. Architecture (HLD, LLD & Project Structure)

### High-Level Design (Data-Flow Pipeline)

![High-Level Data-Flow Pipeline](docs/hld-pipeline.png)

### Low-Level Design & Project Structure

![Low-Level Module and Project Structure](docs/lld-structure.png)

- `alerts.py` — CLI entrypoint (`argparse`), exit codes (`0` success, `1` validation error), and `stderr` reporting.
- `monitor/models.py` — Frozen dataclasses (`TelemetryRecord`, `SlaBreachRule`, `PctSpikeRule`, `ErrorBudgetBurnRule`, `P95VolatilityRule`, `Alert`).
- `monitor/loader.py` — Strict CSV/JSON validation, duplicate detection, and chronological sorting per endpoint (`O(R log R)`).
- `monitor/evaluator.py` — Independent `O(N)` per-rule evaluators (`Decimal` arithmetic and monotonic deques).
- `monitor/formatter.py` — Alert sorting by `(date, rule_id)` and exact line formatting.
- `tests/` — Automated `unittest` suite (`test_loader.py`, `test_rules.py`, `test_cli.py`).
- `examples/` — Sample `telemetry.csv` and `rules.json` matching the brief.

## 4. Running Automated Tests

```bash
python -m unittest discover -s tests -v
```

Covers 35 tests across CSV/JSON validation, threshold boundaries, calendar gaps, cooldown periods, randomized differential-oracle verification, scale performance, and subprocess CLI execution.

## 5. Assumptions & Limitations

- **Calendar-day continuity**: Missing calendar dates break `sla_breach` `consecutive_days` streaks and make rolling windows incomplete until `window_days` contiguous calendar days exist.
- **Windowed rule re-arming**: `pct_spike`, `error_budget_burn`, and `p95_volatility` fire on the rising edge (normal/undefined → triggered), suppressing repeated daily alerts during the same incident and re-arming once normal.
- **Cooldown vs. ongoing breach**: In `sla_breach`, cooldown checks `(today - last_fired).days >= cooldown_days`. A breach starting during cooldown will not fire mid-streak once cooldown later expires because the endpoint was already in breach the prior day.
- **Strict input contracts**: Duplicate `(date, endpoint)` rows and duplicate rule `id` values raise `ValidationError`. Same-day alerts sort lexicographically by `rule_id` string. A `pct_spike` baseline mean of `0` does not fire.

## 6. AI Assistance Summary

- **How it was used**: Used an AI assistant to review the assessment brief, design separate loader/evaluator/formatter modules, generate unit/differential/CLI tests, and create the HLD/LLD diagrams.
- **Issues caught and corrected**:
  1. `date.fromisoformat()` in Python 3.11+ accepts compact `YYYYMMDD` dates without hyphens; added a strict `^\d{4}-\d{2}-\d{2}$` regex check before parsing.
  2. Python treats `bool` as `int`, `json.loads()` accepts `NaN`/`Infinity`, and `Decimal("1_000")` accepts underscores; added explicit guards in `loader.py`.
  3. Binary floats drift on exact boundaries (e.g., `100 * 1.14`, `1/7`); switched to `Decimal` and multiplied window comparisons by `window_days * 100`.
  4. Header whitespace normalization initially checked duplicates without updating `DictReader.fieldnames`; updated `fieldnames` directly and rejected empty header names.
