"""Input loading and strict validation for telemetry CSV and rules JSON."""

from __future__ import annotations

import csv
import json
import math
import re
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from monitor.models import (
    ErrorBudgetBurnRule,
    P95VolatilityRule,
    PctSpikeRule,
    Rule,
    SlaBreachRule,
    TelemetryRecord,
)

REQUIRED_CSV_COLUMNS = ("date", "endpoint", "p95_ms", "error_rate")
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class ValidationError(ValueError):
    """Raised when telemetry CSV or rules JSON fails validation."""


def _ensure_readable_file(path: Path, label: str) -> None:
    if not path.exists():
        raise ValidationError(f"{label} file not found: {path}")
    if not path.is_file():
        raise ValidationError(f"{label} path is not a regular file: {path}")


def _parse_iso_date(raw: str, row_num: int) -> date:
    value = raw.strip()
    if not ISO_DATE_RE.fullmatch(value):
        raise ValidationError(
            f"Telemetry row {row_num}: invalid date '{raw}' (expected YYYY-MM-DD)."
        )
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValidationError(
            f"Telemetry row {row_num}: invalid calendar date '{value}'."
        ) from exc


def _parse_decimal(raw: str, field_name: str, row_num: int) -> Decimal:
    value = raw.strip()
    if not value:
        raise ValidationError(
            f"Telemetry row {row_num}: missing value for '{field_name}'."
        )
    if "_" in value:
        raise ValidationError(
            f"Telemetry row {row_num}: '{field_name}' must be a valid number, got '{raw}'."
        )
    try:
        parsed = Decimal(value)
    except InvalidOperation as exc:
        raise ValidationError(
            f"Telemetry row {row_num}: '{field_name}' must be a valid number, got '{raw}'."
        ) from exc
    if not parsed.is_finite():
        raise ValidationError(
            f"Telemetry row {row_num}: '{field_name}' must be finite, got '{raw}'."
        )
    return parsed


def load_telemetry(path: Path) -> dict[str, list[TelemetryRecord]]:
    """Load, validate, and sort daily telemetry records grouped by endpoint."""
    _ensure_readable_file(path, "Telemetry CSV")

    try:
        handle = path.open("r", encoding="utf-8-sig", newline="")
    except OSError as exc:
        raise ValidationError(f"Unable to open telemetry CSV '{path}': {exc}") from exc

    grouped: dict[str, list[TelemetryRecord]] = defaultdict(list)
    seen_keys: set[tuple[date, str]] = set()

    try:
        with handle:
            reader = csv.DictReader(handle)
            if not reader.fieldnames:
                raise ValidationError("Telemetry CSV is empty or missing a header row.")

            stripped_headers = [h.strip() if h is not None else "" for h in reader.fieldnames]
            if any(not h for h in stripped_headers):
                raise ValidationError("Telemetry CSV header contains an empty column name.")
            if len(stripped_headers) != len(set(stripped_headers)):
                raise ValidationError("Telemetry CSV header contains duplicate column names.")
            reader.fieldnames = stripped_headers

            missing_cols = [col for col in REQUIRED_CSV_COLUMNS if col not in stripped_headers]
            if missing_cols:
                raise ValidationError(
                    f"Telemetry CSV missing required column(s): {', '.join(missing_cols)}."
                )

            for row_num, row in enumerate(reader, start=2):
                if None in row:
                    raise ValidationError(
                        f"Telemetry row {row_num}: too many columns (expected {len(reader.fieldnames)})."
                    )
                if any(row[col] is None for col in REQUIRED_CSV_COLUMNS):
                    raise ValidationError(
                        f"Telemetry row {row_num}: too few columns (missing required field)."
                    )

                parsed_date = _parse_iso_date(row["date"], row_num)
                endpoint = row["endpoint"].strip()
                if not endpoint:
                    raise ValidationError(
                        f"Telemetry row {row_num}: 'endpoint' must not be empty."
                    )

                p95_ms = _parse_decimal(row["p95_ms"], "p95_ms", row_num)
                if p95_ms < 0:
                    raise ValidationError(
                        f"Telemetry row {row_num}: 'p95_ms' must be >= 0, got {p95_ms}."
                    )

                error_rate = _parse_decimal(row["error_rate"], "error_rate", row_num)
                if error_rate < 0 or error_rate > 1:
                    raise ValidationError(
                        f"Telemetry row {row_num}: 'error_rate' must be between 0 and 1, got {error_rate}."
                    )

                key = (parsed_date, endpoint)
                if key in seen_keys:
                    raise ValidationError(
                        f"Telemetry row {row_num}: duplicate record for endpoint "
                        f"'{endpoint}' on {parsed_date.isoformat()}."
                    )
                seen_keys.add(key)

                grouped[endpoint].append(
                    TelemetryRecord(
                        date=parsed_date,
                        endpoint=endpoint,
                        p95_ms=p95_ms,
                        error_rate=error_rate,
                    )
                )
    except UnicodeDecodeError as exc:
        raise ValidationError(f"Telemetry CSV '{path}' is not valid UTF-8: {exc}") from exc
    except csv.Error as exc:
        raise ValidationError(f"Malformed telemetry CSV '{path}': {exc}") from exc

    for records in grouped.values():
        records.sort(key=lambda rec: rec.date)

    return dict(grouped)


def _reject_json_constant(token: str) -> Any:
    raise ValidationError(f"Rules JSON contains invalid numeric constant '{token}'.")


def _require_non_empty_str(obj: dict[str, Any], key: str, idx: int) -> str:
    if key not in obj:
        raise ValidationError(f"Rule at index {idx}: missing required field '{key}'.")
    val = obj[key]
    if not isinstance(val, str) or not val.strip():
        raise ValidationError(
            f"Rule at index {idx}: '{key}' must be a non-empty string."
        )
    return val.strip()


def _require_int(obj: dict[str, Any], key: str, idx: int, minimum: int) -> int:
    if key not in obj:
        raise ValidationError(f"Rule at index {idx}: missing required field '{key}'.")
    val = obj[key]
    if isinstance(val, bool) or not isinstance(val, int):
        raise ValidationError(f"Rule at index {idx}: '{key}' must be an integer.")
    if val < minimum:
        raise ValidationError(
            f"Rule at index {idx}: '{key}' must be >= {minimum}, got {val}."
        )
    return val


def _format_number_str(val: int | float) -> str:
    if isinstance(val, int):
        return str(val)
    dec = Decimal(str(val)).normalize()
    if dec == 0:
        return "0"
    return format(dec, "f")


def _require_number(
    obj: dict[str, Any],
    key: str,
    idx: int,
    minimum: Decimal,
    maximum: Decimal | None = None,
) -> tuple[Decimal, str]:
    if key not in obj:
        raise ValidationError(f"Rule at index {idx}: missing required field '{key}'.")
    val = obj[key]
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValidationError(f"Rule at index {idx}: '{key}' must be a number.")
    if isinstance(val, float) and not math.isfinite(val):
        raise ValidationError(f"Rule at index {idx}: '{key}' must be finite.")
    dec = Decimal(str(val))
    if dec < minimum:
        raise ValidationError(
            f"Rule at index {idx}: '{key}' must be >= {minimum}, got {val}."
        )
    if maximum is not None and dec > maximum:
        raise ValidationError(
            f"Rule at index {idx}: '{key}' must be <= {maximum}, got {val}."
        )
    return dec, _format_number_str(val)


def load_rules(path: Path) -> list[Rule]:
    """Load and validate SLA degradation rules from a JSON file."""
    _ensure_readable_file(path, "Rules JSON")

    try:
        raw_text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValidationError(f"Rules JSON '{path}' is not valid UTF-8: {exc}") from exc
    except OSError as exc:
        raise ValidationError(f"Unable to read rules JSON '{path}': {exc}") from exc

    try:
        data = json.loads(raw_text, parse_constant=_reject_json_constant)
    except json.JSONDecodeError as exc:
        raise ValidationError(f"Invalid JSON in rules file '{path}': {exc}") from exc

    if not isinstance(data, list):
        raise ValidationError("Rules JSON must contain a top-level array of rule objects.")

    rules: list[Rule] = []
    seen_ids: set[str] = set()

    for idx, item in enumerate(data):
        if not isinstance(item, dict):
            raise ValidationError(f"Rule at index {idx}: must be a JSON object.")

        rule_id = _require_non_empty_str(item, "id", idx)
        if rule_id in seen_ids:
            raise ValidationError(f"Rule at index {idx}: duplicate rule id '{rule_id}'.")
        seen_ids.add(rule_id)

        endpoint = _require_non_empty_str(item, "endpoint", idx)
        rule_type = _require_non_empty_str(item, "type", idx)

        if rule_type == "sla_breach":
            max_ms, raw_max_ms = _require_number(item, "max_ms", idx, Decimal(0))
            consecutive_days = _require_int(item, "consecutive_days", idx, 1)
            cooldown_days = _require_int(item, "cooldown_days", idx, 0)
            rules.append(
                SlaBreachRule(
                    id=rule_id,
                    endpoint=endpoint,
                    max_ms=max_ms,
                    consecutive_days=consecutive_days,
                    cooldown_days=cooldown_days,
                    raw_max_ms=raw_max_ms,
                )
            )
        elif rule_type == "pct_spike":
            window_days = _require_int(item, "window_days", idx, 1)
            increase_pct, raw_increase_pct = _require_number(
                item, "increase_pct", idx, Decimal(0)
            )
            min_baseline_ms, _ = _require_number(
                item, "min_baseline_ms", idx, Decimal(0)
            )
            rules.append(
                PctSpikeRule(
                    id=rule_id,
                    endpoint=endpoint,
                    window_days=window_days,
                    increase_pct=increase_pct,
                    min_baseline_ms=min_baseline_ms,
                    raw_increase_pct=raw_increase_pct,
                )
            )
        elif rule_type == "error_budget_burn":
            window_days = _require_int(item, "window_days", idx, 1)
            max_avg_error_rate, raw_max_avg = _require_number(
                item, "max_avg_error_rate", idx, Decimal(0), Decimal(1)
            )
            rules.append(
                ErrorBudgetBurnRule(
                    id=rule_id,
                    endpoint=endpoint,
                    window_days=window_days,
                    max_avg_error_rate=max_avg_error_rate,
                    raw_max_avg_error_rate=raw_max_avg,
                )
            )
        elif rule_type == "p95_volatility":
            window_days = _require_int(item, "window_days", idx, 1)
            max_range_ms, raw_max_range = _require_number(
                item, "max_range_ms", idx, Decimal(0)
            )
            rules.append(
                P95VolatilityRule(
                    id=rule_id,
                    endpoint=endpoint,
                    window_days=window_days,
                    max_range_ms=max_range_ms,
                    raw_max_range_ms=raw_max_range,
                )
            )
        else:
            raise ValidationError(
                f"Rule at index {idx}: unsupported rule type '{rule_type}'."
            )

    return rules
