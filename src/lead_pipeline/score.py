"""Rule-based lead score. The rules live in scoring.yml, not here."""
from pathlib import Path

import yaml


def load_rules(path: str | Path) -> dict:
    return yaml.safe_load(Path(path).read_text())


def _has_keyword(text: str | None, keywords: list[str]) -> str | None:
    if not text:
        return None
    lowered = text.lower()
    return next((k for k in keywords if k.lower() in lowered), None)


def score_company(
    rules: dict,
    *,
    domain: str | None,
    country: str | None,
    employee_count: int | None,
    industry: str | None,
    description: str | None,
) -> tuple[int, list[str]]:
    """Returns the score and the reasons behind it, so sales can see why."""
    total, reasons = 0, []

    if employee_count is not None:
        for band in rules.get("employee_ranges", []):
            if band["min"] <= employee_count <= band["max"]:
                total += band["points"]
                reasons.append(f"{employee_count} employees (+{band['points']})")
                break

    country_points = rules.get("countries", {}).get(country) if country else None
    if country_points:
        total += country_points
        reasons.append(f"based in {country} (+{country_points})")

    for field, text, label in (
        ("industries", industry, "industry"),
        ("description_keywords", description, "description mentions"),
    ):
        rule = rules.get(field) or {}
        keyword = _has_keyword(text, rule.get("keywords", []))
        if keyword:
            total += rule["points"]
            reasons.append(f"{label} {keyword} (+{rule['points']})")

    if domain and rules.get("has_domain"):
        total += rules["has_domain"]
        reasons.append(f"has a website (+{rules['has_domain']})")

    return min(total, rules.get("max_score", 100)), reasons
