"""Pydantic models for API requests and responses."""

from typing import List, Literal, Optional

from pydantic import BaseModel, Field

QAStatus = Literal["Ready", "Needs Fix", "Needs Merchant Confirmation"]
ReviewStatus = Literal["pending", "approved", "edited", "rejected"]
ReviewAction = Literal["approve", "edit", "reject"]


class RuleCheckResult(BaseModel):
    """Result of a single deterministic QA check."""

    rule_name: str
    passed: bool
    issue_type: Optional[Literal["needs_fix", "needs_merchant_confirmation"]] = None
    message: str


class DraftRecord(BaseModel):
    """Stored explanation and clarification message draft awaiting human review."""

    id: int
    campaign_id: str
    explanation: str
    subject: str
    draft_message: str
    generated_by: str
    tools_used: List[str] = Field(default_factory=list)
    created_at: str


class ReviewHistoryItem(BaseModel):
    """Audit entry for a human review action."""

    id: int
    campaign_id: str
    action: ReviewAction
    reviewer_name: str
    comment: str
    final_message: str
    created_at: str


class CampaignSummary(BaseModel):
    """Compact campaign representation for queue listings."""

    campaign_id: str
    merchant_id: str
    merchant_name: str
    merchant_email: str
    campaign_name: str
    discount_percent: str
    start_date: str
    end_date: str
    campaign_url: str
    qa_status: QAStatus
    review_status: ReviewStatus
    issue_count: int
    has_draft: bool
    updated_at: str


class CampaignDetail(CampaignSummary):
    """Full campaign record including rule checks, latest draft, and review history."""

    campaign_products: List[str]
    merchant_menu: List[str]
    check_results: List[RuleCheckResult]
    latest_draft: Optional[DraftRecord] = None
    review_history: List[ReviewHistoryItem] = Field(default_factory=list)


class ReviewRequest(BaseModel):
    """Human review decision for a campaign's draft message."""

    action: ReviewAction
    reviewer_name: str = Field(..., min_length=1, max_length=100)
    edited_message: Optional[str] = None
    comment: str = Field(default="", max_length=500)


class ImportResponse(BaseModel):
    """Response returned after importing CSV or demo data."""

    imported_count: int
    status_counts: dict
    campaigns: List[CampaignSummary]


class ProcessPendingResponse(BaseModel):
    """Response returned when processing pending campaigns (e.g. from UI or n8n)."""

    processed_count: int
    skipped_ready_count: int
    llm_configured: bool
    notice: str
    processed_campaign_ids: List[str]
    needs_review_campaign_ids: List[str]
