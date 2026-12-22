from __future__ import annotations

from datetime import date
from typing import Optional

from code.io.catalog import Catalog
from code.models import AdLimit, Scope


def visible_limits(catalog: Catalog, scope_id: str, as_of: date) -> list[AdLimit]:
    limits = [
        limit
        for limit in catalog.limits_for(scope_id)
        if limit.reported_on is not None
        and limit.reported_on <= as_of
        and (limit.effective_on is None or limit.effective_on <= as_of)
    ]
    limits.sort(key=lambda item: (item.effective_on or date.min, item.reported_on or date.min, item.limit_id))
    return limits


def effective_limit(limits: list[AdLimit], ad_id: str) -> Optional[AdLimit]:
    matching = [limit for limit in limits if limit.ad_id == ad_id]
    return matching[-1] if matching else None


def resolve_cap(scope: Scope, catalog: Catalog, ad_id: str, as_of: date) -> dict:
    limits = visible_limits(catalog, scope.scope_id, as_of)
    limit = effective_limit(limits, ad_id)
    sources: list[str] = []
    cap: Optional[float] = None

    if scope.max_spend_usd is not None:
        cap = float(scope.max_spend_usd)
        sources.append(f"{scope.scope_id}:max_spend_usd={cap:g}")

    if limit is not None:
        limit_cap = float(limit.max_spend_usd or 0.0)
        if limit.remaining_capacity == 0:
            limit_cap = 0.0
        if cap is None or limit_cap < cap:
            cap = limit_cap
        sources.append(f"{limit.limit_id}:max_spend_usd={limit_cap:g}")

    blocked = cap is not None and cap <= 0
    return {
        "cap_usd": cap,
        "cap_sources": sources,
        "limit": limit,
        "blocked": blocked,
        "visible_limit_ids": [item.limit_id for item in limits],
    }
