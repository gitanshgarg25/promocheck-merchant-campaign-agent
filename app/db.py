"""SQLite persistence for campaigns, drafts, and human review history."""

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.rules import QAEvaluation, split_semicolon_list
from app.schemas import (
    CampaignDetail,
    CampaignSummary,
    DraftRecord,
    ReviewAction,
    ReviewHistoryItem,
    ReviewStatus,
    RuleCheckResult,
)


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp string."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def get_connection(db_path: Path) -> sqlite3.Connection:
    """Open a SQLite connection with row access by column name."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: Path) -> None:
    """Create database tables if they do not exist."""
    with get_connection(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS campaigns (
                campaign_id TEXT PRIMARY KEY,
                merchant_id TEXT NOT NULL,
                merchant_name TEXT NOT NULL,
                merchant_email TEXT NOT NULL,
                campaign_name TEXT NOT NULL,
                discount_percent TEXT NOT NULL,
                start_date TEXT NOT NULL,
                end_date TEXT NOT NULL,
                campaign_products_json TEXT NOT NULL,
                merchant_menu_json TEXT NOT NULL,
                campaign_url TEXT NOT NULL,
                qa_status TEXT NOT NULL,
                check_results_json TEXT NOT NULL,
                review_status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS drafts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                campaign_id TEXT NOT NULL,
                explanation TEXT NOT NULL,
                subject TEXT NOT NULL,
                draft_message TEXT NOT NULL,
                generated_by TEXT NOT NULL,
                tools_used_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (campaign_id) REFERENCES campaigns(campaign_id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS review_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                campaign_id TEXT NOT NULL,
                action TEXT NOT NULL,
                reviewer_name TEXT NOT NULL,
                comment TEXT NOT NULL,
                final_message TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (campaign_id) REFERENCES campaigns(campaign_id) ON DELETE CASCADE
            );
            """
        )


def upsert_campaign(db_path: Path, row: Dict[str, str], evaluation: QAEvaluation) -> None:
    """Insert or update a campaign record with its deterministic QA results."""
    now = utc_now_iso()
    campaign_id = row["campaign_id"].strip()
    products_json = json.dumps(split_semicolon_list(row.get("campaign_products", "")))
    menu_json = json.dumps(split_semicolon_list(row.get("merchant_menu", "")))
    checks_json = json.dumps([c.model_dump() for c in evaluation.checks])

    # Ready campaigns do not require merchant clarification drafting, while
    # campaigns with issues start in 'pending' review status.
    initial_review_status: ReviewStatus = "pending"

    with get_connection(db_path) as conn:
        existing = conn.execute(
            "SELECT campaign_id FROM campaigns WHERE campaign_id = ?",
            (campaign_id,),
        ).fetchone()

        if existing:
            conn.execute(
                """
                UPDATE campaigns
                SET merchant_id = ?,
                    merchant_name = ?,
                    merchant_email = ?,
                    campaign_name = ?,
                    discount_percent = ?,
                    start_date = ?,
                    end_date = ?,
                    campaign_products_json = ?,
                    merchant_menu_json = ?,
                    campaign_url = ?,
                    qa_status = ?,
                    check_results_json = ?,
                    review_status = ?,
                    updated_at = ?
                WHERE campaign_id = ?
                """,
                (
                    row.get("merchant_id", "").strip(),
                    row.get("merchant_name", "").strip(),
                    row.get("merchant_email", "").strip(),
                    row.get("campaign_name", "").strip(),
                    str(row.get("discount_percent", "")).strip(),
                    row.get("start_date", "").strip(),
                    row.get("end_date", "").strip(),
                    products_json,
                    menu_json,
                    row.get("campaign_url", "").strip(),
                    evaluation.qa_status,
                    checks_json,
                    initial_review_status,
                    now,
                    campaign_id,
                ),
            )
        else:
            conn.execute(
                """
                INSERT INTO campaigns (
                    campaign_id, merchant_id, merchant_name, merchant_email,
                    campaign_name, discount_percent, start_date, end_date,
                    campaign_products_json, merchant_menu_json, campaign_url,
                    qa_status, check_results_json, review_status,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    campaign_id,
                    row.get("merchant_id", "").strip(),
                    row.get("merchant_name", "").strip(),
                    row.get("merchant_email", "").strip(),
                    row.get("campaign_name", "").strip(),
                    str(row.get("discount_percent", "")).strip(),
                    row.get("start_date", "").strip(),
                    row.get("end_date", "").strip(),
                    products_json,
                    menu_json,
                    row.get("campaign_url", "").strip(),
                    evaluation.qa_status,
                    checks_json,
                    initial_review_status,
                    now,
                    now,
                ),
            )


def _row_to_summary(row: sqlite3.Row, has_draft: bool) -> CampaignSummary:
    checks = [RuleCheckResult(**c) for c in json.loads(row["check_results_json"])]
    return CampaignSummary(
        campaign_id=row["campaign_id"],
        merchant_id=row["merchant_id"],
        merchant_name=row["merchant_name"],
        merchant_email=row["merchant_email"],
        campaign_name=row["campaign_name"],
        discount_percent=row["discount_percent"],
        start_date=row["start_date"],
        end_date=row["end_date"],
        campaign_url=row["campaign_url"],
        qa_status=row["qa_status"],
        review_status=row["review_status"],
        issue_count=sum(1 for c in checks if not c.passed),
        has_draft=has_draft,
        updated_at=row["updated_at"],
    )


def list_campaigns(
    db_path: Path,
    qa_status: Optional[str] = None,
    review_status: Optional[str] = None,
) -> List[CampaignSummary]:
    """List stored campaigns with optional filtering."""
    clauses = []
    params: List[Any] = []
    if qa_status:
        clauses.append("c.qa_status = ?")
        params.append(qa_status)
    if review_status:
        clauses.append("c.review_status = ?")
        params.append(review_status)

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    query = f"""
        SELECT c.*,
               EXISTS(SELECT 1 FROM drafts d WHERE d.campaign_id = c.campaign_id) AS has_draft
        FROM campaigns c
        {where_sql}
        ORDER BY c.updated_at DESC, c.campaign_id ASC
    """
    with get_connection(db_path) as conn:
        rows = conn.execute(query, params).fetchall()
    return [_row_to_summary(r, bool(r["has_draft"])) for r in rows]


def get_campaign_detail(db_path: Path, campaign_id: str) -> Optional[CampaignDetail]:
    """Return full details, checks, latest draft, and review history for a campaign."""
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM campaigns WHERE campaign_id = ?",
            (campaign_id,),
        ).fetchone()
        if not row:
            return None

        draft_row = conn.execute(
            """
            SELECT * FROM drafts
            WHERE campaign_id = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (campaign_id,),
        ).fetchone()

        history_rows = conn.execute(
            """
            SELECT * FROM review_history
            WHERE campaign_id = ?
            ORDER BY id DESC
            """,
            (campaign_id,),
        ).fetchall()

    checks = [RuleCheckResult(**c) for c in json.loads(row["check_results_json"])]
    latest_draft = (
        DraftRecord(
            id=draft_row["id"],
            campaign_id=draft_row["campaign_id"],
            explanation=draft_row["explanation"],
            subject=draft_row["subject"],
            draft_message=draft_row["draft_message"],
            generated_by=draft_row["generated_by"],
            tools_used=json.loads(draft_row["tools_used_json"]),
            created_at=draft_row["created_at"],
        )
        if draft_row
        else None
    )
    history = [
        ReviewHistoryItem(
            id=h["id"],
            campaign_id=h["campaign_id"],
            action=h["action"],
            reviewer_name=h["reviewer_name"],
            comment=h["comment"],
            final_message=h["final_message"],
            created_at=h["created_at"],
        )
        for h in history_rows
    ]

    return CampaignDetail(
        campaign_id=row["campaign_id"],
        merchant_id=row["merchant_id"],
        merchant_name=row["merchant_name"],
        merchant_email=row["merchant_email"],
        campaign_name=row["campaign_name"],
        discount_percent=row["discount_percent"],
        start_date=row["start_date"],
        end_date=row["end_date"],
        campaign_url=row["campaign_url"],
        qa_status=row["qa_status"],
        review_status=row["review_status"],
        issue_count=sum(1 for c in checks if not c.passed),
        has_draft=latest_draft is not None,
        updated_at=row["updated_at"],
        campaign_products=json.loads(row["campaign_products_json"]),
        merchant_menu=json.loads(row["merchant_menu_json"]),
        check_results=checks,
        latest_draft=latest_draft,
        review_history=history,
    )


def save_draft(
    db_path: Path,
    campaign_id: str,
    explanation: str,
    subject: str,
    draft_message: str,
    generated_by: str,
    tools_used: List[str],
) -> DraftRecord:
    """Persist a generated explanation and clarification draft for human review."""
    now = utc_now_iso()
    with get_connection(db_path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO drafts (
                campaign_id, explanation, subject, draft_message,
                generated_by, tools_used_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                campaign_id,
                explanation,
                subject,
                draft_message,
                generated_by,
                json.dumps(tools_used),
                now,
            ),
        )
        draft_id = cursor.lastrowid
        conn.execute(
            "UPDATE campaigns SET updated_at = ? WHERE campaign_id = ?",
            (now, campaign_id),
        )

    return DraftRecord(
        id=int(draft_id),
        campaign_id=campaign_id,
        explanation=explanation,
        subject=subject,
        draft_message=draft_message,
        generated_by=generated_by,
        tools_used=tools_used,
        created_at=now,
    )


def record_review_action(
    db_path: Path,
    campaign_id: str,
    action: ReviewAction,
    reviewer_name: str,
    comment: str,
    final_message: str,
) -> CampaignDetail:
    """Record a human approve/edit/reject decision and update campaign review_status."""
    status_map: Dict[ReviewAction, ReviewStatus] = {
        "approve": "approved",
        "edit": "edited",
        "reject": "rejected",
    }
    new_status = status_map[action]
    now = utc_now_iso()

    with get_connection(db_path) as conn:
        existing = conn.execute(
            "SELECT campaign_id FROM campaigns WHERE campaign_id = ?",
            (campaign_id,),
        ).fetchone()
        if not existing:
            raise ValueError(f"Campaign '{campaign_id}' was not found.")

        conn.execute(
            """
            INSERT INTO review_history (
                campaign_id, action, reviewer_name, comment, final_message, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (campaign_id, action, reviewer_name.strip(), comment.strip(), final_message, now),
        )

        # When a reviewer edits the message, store the edited text as the newest draft too
        # so the latest_draft reflects the approved/edited message.
        if action == "edit":
            latest = conn.execute(
                "SELECT explanation, subject FROM drafts WHERE campaign_id = ? ORDER BY id DESC LIMIT 1",
                (campaign_id,),
            ).fetchone()
            explanation = latest["explanation"] if latest else "Edited manually by reviewer."
            subject = latest["subject"] if latest else f"Campaign QA Update: {campaign_id}"
            conn.execute(
                """
                INSERT INTO drafts (
                    campaign_id, explanation, subject, draft_message,
                    generated_by, tools_used_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    campaign_id,
                    explanation,
                    subject,
                    final_message,
                    f"human-edit ({reviewer_name.strip()})",
                    json.dumps([]),
                    now,
                ),
            )

        conn.execute(
            """
            UPDATE campaigns
            SET review_status = ?, updated_at = ?
            WHERE campaign_id = ?
            """,
            (new_status, now, campaign_id),
        )

    detail = get_campaign_detail(db_path, campaign_id)
    assert detail is not None
    return detail


def list_pending_campaigns_for_drafting(db_path: Path) -> List[CampaignSummary]:
    """Return campaigns awaiting review that do not yet have a generated draft."""
    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT c.*,
                   EXISTS(SELECT 1 FROM drafts d WHERE d.campaign_id = c.campaign_id) AS has_draft
            FROM campaigns c
            WHERE c.review_status = 'pending'
            ORDER BY c.campaign_id ASC
            """
        ).fetchall()
    return [_row_to_summary(r, bool(r["has_draft"])) for r in rows]
