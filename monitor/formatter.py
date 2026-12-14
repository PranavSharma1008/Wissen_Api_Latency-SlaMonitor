"""Alert ordering and output formatting."""

from __future__ import annotations

from monitor.models import Alert


def sort_alerts(alerts: list[Alert]) -> list[Alert]:
    """Sort alerts chronologically by date, then by rule ID."""
    return sorted(alerts, key=lambda alert: (alert.date, alert.rule_id))


def format_alerts(alerts: list[Alert]) -> list[str]:
    """Format sorted alerts to match the exact CLI output specification."""
    return [
        f"{alert.date.isoformat()} {alert.rule_id} {alert.endpoint} {alert.message}"
        for alert in sort_alerts(alerts)
    ]
