"""Independent rule evaluators for API latency and error telemetry."""

from __future__ import annotations

from collections import deque
from datetime import date
from decimal import Decimal

from monitor.models import (
    Alert,
    ErrorBudgetBurnRule,
    P95VolatilityRule,
    PctSpikeRule,
    Rule,
    SlaBreachRule,
    TelemetryRecord,
)


def evaluate_sla_breach(
    records: list[TelemetryRecord], rule: SlaBreachRule
) -> list[Alert]:
    """Evaluate consecutive-day p95 SLA breaches with cooldown tracking."""
    alerts: list[Alert] = []
    streak = 0
    prev_date: date | None = None
    last_fired_date: date | None = None
    message = f"sla_breach > {rule.raw_max_ms}ms ({rule.consecutive_days}d)"

    for record in records:
        if prev_date is not None and (record.date - prev_date).days != 1:
            streak = 0

        was_in_breach = streak >= rule.consecutive_days
        if record.p95_ms > rule.max_ms:
            streak += 1
        else:
            streak = 0

        is_in_breach = streak >= rule.consecutive_days
        if is_in_breach and not was_in_breach:
            cooldown_elapsed = (
                last_fired_date is None
                or (record.date - last_fired_date).days >= rule.cooldown_days
            )
            if cooldown_elapsed:
                alerts.append(
                    Alert(
                        date=record.date,
                        rule_id=rule.id,
                        endpoint=rule.endpoint,
                        message=message,
                    )
                )
                last_fired_date = record.date

        prev_date = record.date

    return alerts


def evaluate_pct_spike(
    records: list[TelemetryRecord], rule: PctSpikeRule
) -> list[Alert]:
    """Evaluate percentage spike against the trailing window (excluding today)."""
    alerts: list[Alert] = []
    window: deque[Decimal] = deque()
    window_sum = Decimal(0)
    prev_date: date | None = None
    was_in_alert = False

    w = rule.window_days
    min_baseline_sum = rule.min_baseline_ms * w
    spike_multiplier = Decimal(100) + rule.increase_pct
    message = f"pct_spike >= {rule.raw_increase_pct}% ({rule.window_days}d)"

    for record in records:
        if prev_date is not None and (record.date - prev_date).days != 1:
            window.clear()
            window_sum = Decimal(0)
            was_in_alert = False

        if len(window) == w:
            # Multiply through by w * 100 to avoid division rounding error.
            is_in_alert = (
                window_sum > 0
                and window_sum >= min_baseline_sum
                and (record.p95_ms * w * 100) >= (window_sum * spike_multiplier)
            )
            if is_in_alert and not was_in_alert:
                alerts.append(
                    Alert(
                        date=record.date,
                        rule_id=rule.id,
                        endpoint=rule.endpoint,
                        message=message,
                    )
                )
            was_in_alert = is_in_alert
        else:
            was_in_alert = False

        window.append(record.p95_ms)
        window_sum += record.p95_ms
        if len(window) > w:
            window_sum -= window.popleft()

        prev_date = record.date

    return alerts


def evaluate_error_budget_burn(
    records: list[TelemetryRecord], rule: ErrorBudgetBurnRule
) -> list[Alert]:
    """Evaluate when trailing mean error_rate (inclusive of today) crosses above limit."""
    alerts: list[Alert] = []
    window: deque[Decimal] = deque()
    window_sum = Decimal(0)
    prev_date: date | None = None
    was_in_alert = False

    w = rule.window_days
    max_sum = rule.max_avg_error_rate * w
    message = f"error_budget_burn > {rule.raw_max_avg_error_rate} ({rule.window_days}d)"

    for record in records:
        if prev_date is not None and (record.date - prev_date).days != 1:
            window.clear()
            window_sum = Decimal(0)
            was_in_alert = False

        window.append(record.error_rate)
        window_sum += record.error_rate
        if len(window) > w:
            window_sum -= window.popleft()

        if len(window) == w:
            is_in_alert = window_sum > max_sum
            if is_in_alert and not was_in_alert:
                alerts.append(
                    Alert(
                        date=record.date,
                        rule_id=rule.id,
                        endpoint=rule.endpoint,
                        message=message,
                    )
                )
            was_in_alert = is_in_alert
        else:
            was_in_alert = False

        prev_date = record.date

    return alerts


def evaluate_p95_volatility(
    records: list[TelemetryRecord], rule: P95VolatilityRule
) -> list[Alert]:
    """Evaluate trailing (max - min) p95_ms range (inclusive of today) in O(N) time."""
    alerts: list[Alert] = []
    max_dq: deque[tuple[int, Decimal]] = deque()
    min_dq: deque[tuple[int, Decimal]] = deque()
    prev_date: date | None = None
    contiguous_count = 0
    was_in_alert = False

    w = rule.window_days
    message = f"p95_volatility > {rule.raw_max_range_ms}ms ({rule.window_days}d)"

    for idx, record in enumerate(records):
        if prev_date is not None and (record.date - prev_date).days != 1:
            max_dq.clear()
            min_dq.clear()
            contiguous_count = 0
            was_in_alert = False

        contiguous_count += 1
        cutoff = idx - w

        while max_dq and max_dq[0][0] <= cutoff:
            max_dq.popleft()
        while max_dq and max_dq[-1][1] <= record.p95_ms:
            max_dq.pop()
        max_dq.append((idx, record.p95_ms))

        while min_dq and min_dq[0][0] <= cutoff:
            min_dq.popleft()
        while min_dq and min_dq[-1][1] >= record.p95_ms:
            min_dq.pop()
        min_dq.append((idx, record.p95_ms))

        if contiguous_count >= w:
            p95_range = max_dq[0][1] - min_dq[0][1]
            is_in_alert = p95_range > rule.max_range_ms
            if is_in_alert and not was_in_alert:
                alerts.append(
                    Alert(
                        date=record.date,
                        rule_id=rule.id,
                        endpoint=rule.endpoint,
                        message=message,
                    )
                )
            was_in_alert = is_in_alert
        else:
            was_in_alert = False

        prev_date = record.date

    return alerts


def evaluate_rule(rule: Rule, records: list[TelemetryRecord]) -> list[Alert]:
    """Dispatch a single rule to its independent evaluator."""
    if isinstance(rule, SlaBreachRule):
        return evaluate_sla_breach(records, rule)
    if isinstance(rule, PctSpikeRule):
        return evaluate_pct_spike(records, rule)
    if isinstance(rule, ErrorBudgetBurnRule):
        return evaluate_error_budget_burn(records, rule)
    if isinstance(rule, P95VolatilityRule):
        return evaluate_p95_volatility(records, rule)
    raise TypeError(f"Unsupported rule type: {type(rule).__name__}")


def evaluate_all(
    telemetry_by_endpoint: dict[str, list[TelemetryRecord]],
    rules: list[Rule],
) -> list[Alert]:
    """Evaluate all rules independently against their target endpoint records."""
    alerts: list[Alert] = []
    for rule in rules:
        records = telemetry_by_endpoint.get(rule.endpoint, [])
        alerts.extend(evaluate_rule(rule, records))
    return alerts
