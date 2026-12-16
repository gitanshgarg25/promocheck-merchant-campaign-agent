"""CSV parsing, input validation, and import helper."""

import csv
import io
from pathlib import Path
from typing import Dict, List

from app.db import list_campaigns, upsert_campaign
from app.rules import evaluate_campaign, load_policy
from app.schemas import ImportResponse

EXPECTED_CSV_COLUMNS = [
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
]


class CSVValidationError(ValueError):
    """Raised when an uploaded CSV fails structural validation."""


def parse_campaigns_csv(csv_text: str) -> List[Dict[str, str]]:
    """Validate CSV headers and parse campaign rows."""
    cleaned = csv_text.lstrip("\ufeff").strip()
    if not cleaned:
        raise CSVValidationError("The uploaded CSV file is empty.")

    reader = csv.DictReader(io.StringIO(cleaned))
    if not reader.fieldnames:
        raise CSVValidationError("CSV file is missing a header row.")

    headers = [h.strip() for h in reader.fieldnames if h is not None]
    missing_cols = [col for col in EXPECTED_CSV_COLUMNS if col not in headers]
    if missing_cols:
        raise CSVValidationError(
            "CSV is missing required column(s): "
            f"{', '.join(missing_cols)}. "
            f"Expected columns: {', '.join(EXPECTED_CSV_COLUMNS)}."
        )

    rows: List[Dict[str, str]] = []
    seen_ids = set()
    for line_num, raw_row in enumerate(reader, start=2):
        normalized = {
            (k.strip() if k else ""): (v.strip() if v is not None else "")
            for k, v in raw_row.items()
        }
        # Skip completely blank lines
        if not any(normalized.values()):
            continue

        campaign_id = normalized.get("campaign_id", "")
        if not campaign_id:
            raise CSVValidationError(
                f"Row {line_num} is missing 'campaign_id'. Every row needs a unique campaign_id."
            )
        if campaign_id in seen_ids:
            raise CSVValidationError(
                f"Duplicate campaign_id '{campaign_id}' found on row {line_num}."
            )
        seen_ids.add(campaign_id)
        rows.append(normalized)

    if not rows:
        raise CSVValidationError("CSV contains headers but zero campaign rows.")

    return rows


def import_csv_text(csv_text: str, db_path: Path, policy_path: Path) -> ImportResponse:
    """Parse CSV rows, run deterministic QA rules, and store results in SQLite."""
    rows = parse_campaigns_csv(csv_text)
    policy = load_policy(policy_path)

    status_counts = {"Ready": 0, "Needs Fix": 0, "Needs Merchant Confirmation": 0}
    imported_ids = []
    for row in rows:
        evaluation = evaluate_campaign(row, policy)
        upsert_campaign(db_path, row, evaluation)
        status_counts[evaluation.qa_status] += 1
        imported_ids.append(row["campaign_id"])

    all_campaigns = list_campaigns(db_path)
    imported_campaigns = [c for c in all_campaigns if c.campaign_id in set(imported_ids)]
    return ImportResponse(
        imported_count=len(imported_ids),
        status_counts=status_counts,
        campaigns=imported_campaigns,
    )
