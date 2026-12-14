"""Data models for API latency telemetry, SLA rules, and generated alerts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Union


@dataclass(frozen=True)
class TelemetryRecord:
    """One daily latency and error measurement for a single API endpoint."""

    date: date
    endpoint: str
    p95_ms: Decimal
    error_rate: Decimal


@dataclass(frozen=True)
class SlaBreachRule:
    """Triggers when p95_ms > max_ms for consecutive_days, respecting cooldown."""

    id: str
    endpoint: str
    max_ms: Decimal
    consecutive_days: int
    cooldown_days: int
    raw_max_ms: str


@dataclass(frozen=True)
class PctSpikeRule:
    """Triggers on the first day p95_ms spikes above its trailing baseline."""

    id: str
    endpoint: str
    window_days: int
    increase_pct: Decimal
    min_baseline_ms: Decimal
    raw_increase_pct: str


@dataclass(frozen=True)
class ErrorBudgetBurnRule:
    """Triggers when the trailing mean error_rate crosses above max_avg_error_rate."""

    id: str
    endpoint: str
    window_days: int
    max_avg_error_rate: Decimal
    raw_max_avg_error_rate: str


@dataclass(frozen=True)
class P95VolatilityRule:
    """Triggers when the trailing (max - min) p95_ms range exceeds max_range_ms."""

    id: str
    endpoint: str
    window_days: int
    max_range_ms: Decimal
    raw_max_range_ms: str


Rule = Union[
    SlaBreachRule,
    PctSpikeRule,
    ErrorBudgetBurnRule,
    P95VolatilityRule,
]


@dataclass(frozen=True)
class Alert:
    """A single rule firing on a specific date and endpoint."""

    date: date
    rule_id: str
    endpoint: str
    message: str
