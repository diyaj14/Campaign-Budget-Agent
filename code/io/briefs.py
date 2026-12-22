from __future__ import annotations

import re
from pathlib import Path

from code.models import Brief

_CAMPAIGN = re.compile(r"Campaign ID\*{0,2}\s*`?([A-Za-z0-9_-]+)")
_BUDGET = re.compile(r"Total budget\**\s*USD\s*([0-9][0-9,.]*)", re.IGNORECASE)
_ALLOWANCE = re.compile(r"Testing allowance\**\s*Up to USD\s*([0-9][0-9,.]*)", re.IGNORECASE)
_HEADING = re.compile(r"^#\s+(.+)$", re.MULTILINE)
_SECTION = re.compile(r"^##\s+(.+)$", re.MULTILINE)


def _money(text: str | None) -> float | None:
    if not text:
        return None
    return float(text.replace(",", ""))


def parse_brief(path: Path) -> Brief | None:
    text = path.read_text(encoding="utf-8")
    campaign_match = _CAMPAIGN.search(text)
    if not campaign_match:
        return None
    campaign_id = campaign_match.group(1)
    heading = _HEADING.search(text)
    title = heading.group(1).strip() if heading else path.stem
    brand, _, rest = title.partition("·")
    about = ""
    about_match = re.search(
        r"##\s+What the campaign is about\s*\n+(.+?)(?:\n##|\Z)", text, re.DOTALL
    )
    if about_match:
        about = " ".join(about_match.group(1).split())
    budget_match = _BUDGET.search(text)
    allowance_match = _ALLOWANCE.search(text)
    deadline = re.search(r"Decision deadline\**\s*(.+)", text)
    return Brief(
        campaign_id=campaign_id,
        brand=brand.strip() if rest else path.stem,
        title=title.strip(),
        about=about,
        total_budget_usd=_money(budget_match.group(1)) if budget_match else None,
        testing_allowance_usd=_money(allowance_match.group(1)) if allowance_match else None,
        decision_deadline_note=deadline.group(1).strip() if deadline else "",
        source_path=f"dataset/campaign_briefs/{path.name}",
    )


def load_briefs(root: Path) -> dict[str, Brief]:
    brief_dir = Path(root) / "dataset" / "campaign_briefs"
    briefs: dict[str, Brief] = {}
    if not brief_dir.exists():
        return briefs
    for path in sorted(brief_dir.glob("*.md")):
        brief = parse_brief(path)
        if brief is not None:
            briefs[brief.campaign_id] = brief
    return briefs
