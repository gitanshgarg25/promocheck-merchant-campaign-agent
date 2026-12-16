"""Unit tests for deterministic Python campaign QA rules."""

from pathlib import Path

from app.rules import evaluate_campaign, load_policy

POLICY_PATH = Path(__file__).resolve().parent.parent / "data" / "policy.json"


def _base_campaign():
    return {
        "campaign_id": "CMP-TEST-1",
        "merchant_id": "M-101",
        "merchant_name": "Sunrise Bakery & Cafe",
        "merchant_email": "ops@sunrisebakery.example",
        "campaign_name": "Morning Pastry Promo",
        "discount_percent": "20",
        "start_date": "2026-05-01",
        "end_date": "2026-05-10",
        "campaign_products": "Butter Croissant;Cold Brew Coffee",
        "merchant_menu": "Butter Croissant;Cold Brew Coffee;Sourdough Loaf",
        "campaign_url": "https://sunrisebakery.example/promos/morning",
    }


def test_ready_campaign_passes_all_checks():
    policy = load_policy(POLICY_PATH)
    result = evaluate_campaign(_base_campaign(), policy)

    assert result.qa_status == "Ready"
    assert result.issue_count == 0
    assert all(c.passed for c in result.checks)


def test_missing_required_field_marks_needs_fix():
    policy = load_policy(POLICY_PATH)
    row = _base_campaign()
    row["campaign_name"] = ""

    result = evaluate_campaign(row, policy)

    assert result.qa_status == "Needs Fix"
    req_check = next(c for c in result.checks if c.rule_name == "required_fields")
    assert not req_check.passed
    assert "campaign_name" in req_check.message


def test_invalid_date_order_marks_needs_fix():
    policy = load_policy(POLICY_PATH)
    row = _base_campaign()
    row["start_date"] = "2026-05-20"
    row["end_date"] = "2026-05-10"

    result = evaluate_campaign(row, policy)

    assert result.qa_status == "Needs Fix"
    date_check = next(c for c in result.checks if c.rule_name == "valid_dates")
    assert not date_check.passed


def test_invalid_url_marks_needs_fix():
    policy = load_policy(POLICY_PATH)
    row = _base_campaign()
    row["campaign_url"] = "sunrisebakery.example/no-scheme"

    result = evaluate_campaign(row, policy)

    assert result.qa_status == "Needs Fix"
    url_check = next(c for c in result.checks if c.rule_name == "valid_campaign_url")
    assert not url_check.passed


def test_discount_above_merchant_policy_marks_needs_merchant_confirmation():
    policy = load_policy(POLICY_PATH)
    row = _base_campaign()
    # M-101 cap in policy.json is 25%
    row["discount_percent"] = "35"

    result = evaluate_campaign(row, policy)

    assert result.qa_status == "Needs Merchant Confirmation"
    discount_check = next(c for c in result.checks if c.rule_name == "discount_policy")
    assert not discount_check.passed
    assert discount_check.issue_type == "needs_merchant_confirmation"


def test_product_missing_from_menu_marks_needs_merchant_confirmation():
    policy = load_policy(POLICY_PATH)
    row = _base_campaign()
    row["campaign_products"] = "Butter Croissant;Matcha Croissant"

    result = evaluate_campaign(row, policy)

    assert result.qa_status == "Needs Merchant Confirmation"
    menu_check = next(c for c in result.checks if c.rule_name == "menu_products_match")
    assert not menu_check.passed
    assert "Matcha Croissant" in menu_check.message
