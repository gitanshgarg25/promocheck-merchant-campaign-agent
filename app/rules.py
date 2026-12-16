"""Deterministic Python QA rules for merchant promotional campaigns.

Python rules are the sole authority for deciding whether a campaign is labeled
`Ready`, `Needs Fix`, or `Needs Merchant Confirmation`. The LLM agent never
determines or alters `qa_status`.
"""

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from app.schemas import QAStatus, RuleCheckResult


@dataclass(frozen=True)
class QAEvaluation:
    """Deterministic QA evaluation output for one campaign row."""

    qa_status: QAStatus
    checks: List[RuleCheckResult]

    @property
    def issue_count(self) -> int:
        return sum(1 for check in self.checks if not check.passed)


def load_policy(policy_path: Path) -> Dict[str, Any]:
    """Load the campaign QA policy JSON file."""
    if not policy_path.exists():
        raise FileNotFoundError(f"Policy file not found at {policy_path}")
    with policy_path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if "global_policy" not in data:
        raise ValueError("Policy file is missing required 'global_policy' key.")
    return data


def get_merchant_policy_summary(merchant_id: str, policy: Dict[str, Any]) -> Dict[str, Any]:
    """Return effective policy limits for a merchant, combining global and override rules."""
    global_policy = policy.get("global_policy", {})
    overrides = policy.get("merchant_overrides", {})
    merchant_override = overrides.get(merchant_id, {})

    return {
        "merchant_id": merchant_id,
        "tier": merchant_override.get("tier", "default"),
        "max_discount_percent": merchant_override.get(
            "max_discount_percent", global_policy.get("max_discount_percent", 30)
        ),
        "min_discount_percent": global_policy.get("min_discount_percent", 1),
        "max_campaign_duration_days": global_policy.get("max_campaign_duration_days", 90),
        "allowed_url_schemes": global_policy.get("allowed_url_schemes", ["http", "https"]),
        "notes": merchant_override.get(
            "notes", "Standard global campaign discount and menu matching policy applies."
        ),
    }


def split_semicolon_list(raw_value: Optional[str]) -> List[str]:
    """Split semicolon-delimited product or menu strings into clean non-empty items."""
    if not raw_value:
        return []
    return [item.strip() for item in raw_value.split(";") if item.strip()]


def _check_required_fields(row: Dict[str, str], required_fields: List[str]) -> RuleCheckResult:
    missing = [field for field in required_fields if not str(row.get(field, "")).strip()]
    if missing:
        return RuleCheckResult(
            rule_name="required_fields",
            passed=False,
            issue_type="needs_fix",
            message=f"Missing required field(s): {', '.join(missing)}.",
        )
    return RuleCheckResult(
        rule_name="required_fields",
        passed=True,
        message="All required campaign fields are present.",
    )


def _check_dates(
    start_raw: str, end_raw: str, max_duration_days: int
) -> RuleCheckResult:
    start_str = start_raw.strip()
    end_str = end_raw.strip()
    if not start_str or not end_str:
        return RuleCheckResult(
            rule_name="valid_dates",
            passed=False,
            issue_type="needs_fix",
            message="Start date and end date are both required in YYYY-MM-DD format.",
        )

    try:
        start_dt = date.fromisoformat(start_str)
        end_dt = date.fromisoformat(end_str)
    except ValueError:
        return RuleCheckResult(
            rule_name="valid_dates",
            passed=False,
            issue_type="needs_fix",
            message=(
                f"Invalid date format (start='{start_str}', end='{end_str}'). "
                "Expected ISO YYYY-MM-DD."
            ),
        )

    if end_dt < start_dt:
        return RuleCheckResult(
            rule_name="valid_dates",
            passed=False,
            issue_type="needs_fix",
            message=f"End date ({end_str}) cannot be earlier than start date ({start_str}).",
        )

    duration_days = (end_dt - start_dt).days + 1
    if duration_days > max_duration_days:
        return RuleCheckResult(
            rule_name="valid_dates",
            passed=False,
            issue_type="needs_merchant_confirmation",
            message=(
                f"Campaign duration ({duration_days} days) exceeds policy limit "
                f"of {max_duration_days} days."
            ),
        )

    return RuleCheckResult(
        rule_name="valid_dates",
        passed=True,
        message=f"Campaign dates are valid ({start_str} to {end_str}, {duration_days} days).",
    )


def _check_discount(
    discount_raw: str, min_discount: float, max_discount: float
) -> RuleCheckResult:
    raw = str(discount_raw or "").strip()
    if not raw:
        return RuleCheckResult(
            rule_name="discount_policy",
            passed=False,
            issue_type="needs_fix",
            message="Discount percentage is missing.",
        )

    try:
        discount = float(raw)
    except ValueError:
        return RuleCheckResult(
            rule_name="discount_policy",
            passed=False,
            issue_type="needs_fix",
            message=f"Discount '{raw}' is not a valid number.",
        )

    if discount < min_discount or discount > 100:
        return RuleCheckResult(
            rule_name="discount_policy",
            passed=False,
            issue_type="needs_fix",
            message=(
                f"Discount {discount:g}% is out of valid bounds "
                f"({min_discount:g}% to 100%)."
            ),
        )

    if discount > max_discount:
        return RuleCheckResult(
            rule_name="discount_policy",
            passed=False,
            issue_type="needs_merchant_confirmation",
            message=(
                f"Requested discount {discount:g}% exceeds the merchant policy limit "
                f"of {max_discount:g}%."
            ),
        )

    return RuleCheckResult(
        rule_name="discount_policy",
        passed=True,
        message=f"Discount {discount:g}% is within the policy limit ({max_discount:g}%).",
    )


def _check_products_in_menu(
    campaign_products_raw: str, merchant_menu_raw: str
) -> RuleCheckResult:
    products = split_semicolon_list(campaign_products_raw)
    menu_items = split_semicolon_list(merchant_menu_raw)

    if not products or not menu_items:
        return RuleCheckResult(
            rule_name="menu_products_match",
            passed=False,
            issue_type="needs_fix",
            message="Both campaign products and merchant menu items must be provided.",
        )

    normalized_menu = {item.casefold() for item in menu_items}
    missing_products = [p for p in products if p.casefold() not in normalized_menu]

    if missing_products:
        return RuleCheckResult(
            rule_name="menu_products_match",
            passed=False,
            issue_type="needs_merchant_confirmation",
            message=(
                "Campaign product(s) not found in merchant menu: "
                f"{', '.join(missing_products)}."
            ),
        )

    return RuleCheckResult(
        rule_name="menu_products_match",
        passed=True,
        message=f"All {len(products)} campaign product(s) exist in the merchant menu.",
    )


def _check_campaign_url(url_raw: str, allowed_schemes: List[str]) -> RuleCheckResult:
    url = str(url_raw or "").strip()
    if not url:
        return RuleCheckResult(
            rule_name="valid_campaign_url",
            passed=False,
            issue_type="needs_fix",
            message="Campaign URL is missing.",
        )

    if any(ch.isspace() for ch in url):
        return RuleCheckResult(
            rule_name="valid_campaign_url",
            passed=False,
            issue_type="needs_fix",
            message=f"Campaign URL '{url}' contains whitespace.",
        )

    parsed = urlparse(url)
    hostname = parsed.hostname or ""
    has_valid_host = bool(hostname) and ("." in hostname or hostname == "localhost")

    if parsed.scheme.lower() not in [s.lower() for s in allowed_schemes] or not has_valid_host:
        return RuleCheckResult(
            rule_name="valid_campaign_url",
            passed=False,
            issue_type="needs_fix",
            message=(
                f"Campaign URL '{url}' is invalid. Expected http(s):// with a valid hostname."
            ),
        )

    return RuleCheckResult(
        rule_name="valid_campaign_url",
        passed=True,
        message=f"Campaign URL '{url}' has a valid format.",
    )


def evaluate_campaign(row: Dict[str, str], policy: Dict[str, Any]) -> QAEvaluation:
    """Run all deterministic QA checks on a single campaign row."""
    global_policy = policy.get("global_policy", {})
    required_fields = global_policy.get(
        "required_fields",
        [
            "campaign_id",
            "merchant_id",
            "merchant_name",
            "merchant_email",
            "campaign_name",
            "discount_percent",
            "start_date",
            "end_date",
            "campaign_products",
            "merchant_menu",
            "campaign_url",
        ],
    )
    merchant_policy = get_merchant_policy_summary(
        str(row.get("merchant_id", "")).strip(), policy
    )

    checks = [
        _check_required_fields(row, required_fields),
        _check_dates(
            str(row.get("start_date", "")),
            str(row.get("end_date", "")),
            int(merchant_policy["max_campaign_duration_days"]),
        ),
        _check_discount(
            str(row.get("discount_percent", "")),
            float(merchant_policy["min_discount_percent"]),
            float(merchant_policy["max_discount_percent"]),
        ),
        _check_products_in_menu(
            str(row.get("campaign_products", "")),
            str(row.get("merchant_menu", "")),
        ),
        _check_campaign_url(
            str(row.get("campaign_url", "")),
            list(merchant_policy["allowed_url_schemes"]),
        ),
    ]

    if any(not c.passed and c.issue_type == "needs_fix" for c in checks):
        qa_status: QAStatus = "Needs Fix"
    elif any(not c.passed and c.issue_type == "needs_merchant_confirmation" for c in checks):
        qa_status = "Needs Merchant Confirmation"
    else:
        qa_status = "Ready"

    return QAEvaluation(qa_status=qa_status, checks=checks)
