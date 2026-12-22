from __future__ import annotations

from typing import Optional

OBJECTIVE_UNITS = {
    "cost_per_outcome": "USD",
    "net_value": "USD",
    "max_confirmed_outcomes": "count",
}


def unit_for(objective: str) -> str:
    return OBJECTIVE_UNITS.get(objective, "USD")


def compare(operator: str, value: Optional[float], limit: Optional[float]) -> Optional[bool]:
    if value is None or limit is None:
        return None
    op = (operator or "").strip()
    if op == "<=":
        return value <= limit
    if op == ">=":
        return value >= limit
    if op == "<":
        return value < limit
    if op == ">":
        return value > limit
    if op == "==":
        return value == limit
    return None


def primary_value(
    objective: str,
    spend: Optional[float],
    outcomes: Optional[int],
    unit_value: Optional[float] = None,
    incentive_cost: Optional[float] = None,
) -> Optional[float]:
    spend = float(spend or 0.0)
    if outcomes is None:
        return None
    if objective == "cost_per_outcome":
        if outcomes <= 0:
            return None
        return spend / outcomes
    if objective == "net_value":
        if unit_value is None:
            return None
        contribution = float(unit_value) - float(incentive_cost or 0.0)
        return outcomes * contribution - spend
    if objective == "max_confirmed_outcomes":
        return float(outcomes)
    return None


def efficiency_key(objective: str, primary: Optional[float], spend: Optional[float], outcomes: Optional[int]):
    """Sort key where the best candidate comes first."""
    if primary is None:
        return (1, 0.0)
    if objective == "cost_per_outcome":
        return (0, primary)
    if objective == "net_value":
        spend = float(spend or 0.0)
        ratio = primary / spend if spend > 0 else 0.0
        return (0, -ratio)
    if objective == "max_confirmed_outcomes":
        spend = float(spend or 0.0)
        ratio = (outcomes or 0) / spend if spend > 0 else 0.0
        return (0, -ratio)
    return (0, -primary)
