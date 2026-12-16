"""FastAPI application for PromoCheck: Merchant Campaign QA Agent."""

from contextlib import asynccontextmanager
from typing import List, Optional

from fastapi import FastAPI, File, HTTPException, Query, UploadFile

from app.agent import generate_campaign_draft
from app.config import get_settings
from app.csv_loader import CSVValidationError, import_csv_text
from app.db import (
    get_campaign_detail,
    init_db,
    list_campaigns,
    list_pending_campaigns_for_drafting,
    record_review_action,
    save_draft,
)
from app.schemas import (
    CampaignDetail,
    CampaignSummary,
    ImportResponse,
    ProcessPendingResponse,
    ReviewRequest,
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    init_db(settings.database_path)
    yield


app = FastAPI(
    title="PromoCheck: Merchant Campaign QA Agent",
    description=(
        "Deterministic campaign QA rules with a single LangGraph agent for plain-language "
        "explanations and human-reviewed clarification drafts."
    ),
    version="0.1.0",
    lifespan=lifespan,
)


@app.get("/health")
def health_check():
    """Return service health and LLM configuration status (without exposing secrets)."""
    settings = get_settings()
    init_db(settings.database_path)
    return {
        "status": "ok",
        "llm_configured": settings.llm_configured,
        "openai_model": settings.openai_model,
        "llm_setup_hint": (
            "LangGraph LLM agent is enabled."
            if settings.llm_configured
            else "OPENAI_API_KEY is not set. Add OPENAI_API_KEY to .env to enable live LLM drafts; "
            "deterministic QA rules and template drafts still work."
        ),
    }


@app.post("/demo/load", response_model=ImportResponse)
def load_demo_data():
    """Load the synthetic sample CSV into SQLite and run deterministic QA checks."""
    settings = get_settings()
    init_db(settings.database_path)
    if not settings.sample_csv_path.exists():
        raise HTTPException(
            status_code=500,
            detail=f"Sample CSV not found at {settings.sample_csv_path}",
        )
    csv_text = settings.sample_csv_path.read_text(encoding="utf-8")
    try:
        return import_csv_text(csv_text, settings.database_path, settings.policy_path)
    except (CSVValidationError, FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/campaigns/import", response_model=ImportResponse)
async def import_campaigns_csv(file: UploadFile = File(...)):
    """Upload a CSV of fictional merchants, menus, and campaigns and run deterministic QA checks."""
    settings = get_settings()
    init_db(settings.database_path)

    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(
            status_code=400,
            detail="Please upload a .csv file.",
        )

    raw_bytes = await file.read()
    try:
        csv_text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(
            status_code=400,
            detail="Could not decode CSV file as UTF-8 text.",
        ) from exc

    try:
        return import_csv_text(csv_text, settings.database_path, settings.policy_path)
    except (CSVValidationError, FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/campaigns", response_model=List[CampaignSummary])
def get_campaigns(
    qa_status: Optional[str] = Query(default=None),
    review_status: Optional[str] = Query(default=None),
):
    """List campaigns stored in SQLite, optionally filtered by QA or review status."""
    settings = get_settings()
    init_db(settings.database_path)
    return list_campaigns(
        settings.database_path, qa_status=qa_status, review_status=review_status
    )


@app.get("/campaigns/{campaign_id}", response_model=CampaignDetail)
def get_campaign(campaign_id: str):
    """Get full campaign details, deterministic checks, latest draft, and review history."""
    settings = get_settings()
    init_db(settings.database_path)
    detail = get_campaign_detail(settings.database_path, campaign_id)
    if not detail:
        raise HTTPException(status_code=404, detail=f"Campaign '{campaign_id}' not found.")
    return detail


@app.post("/campaigns/process-pending", response_model=ProcessPendingResponse)
def process_pending_campaigns(include_ready: bool = Query(default=False)):
    """Process pending campaigns without drafts using the LangGraph agent (or template fallback).

    Designed for both the Streamlit UI and the n8n automation workflow.
    Never modifies qa_status and never sends messages automatically.
    """
    settings = get_settings()
    init_db(settings.database_path)

    pending = list_pending_campaigns_for_drafting(settings.database_path)
    processed_ids: List[str] = []
    needs_review_ids: List[str] = []
    skipped_ready = 0

    for item in pending:
        if item.has_draft:
            if item.qa_status != "Ready":
                needs_review_ids.append(item.campaign_id)
            continue

        if item.qa_status == "Ready" and not include_ready:
            skipped_ready += 1
            continue

        detail = get_campaign_detail(settings.database_path, item.campaign_id)
        if not detail:
            continue

        result = generate_campaign_draft(detail, settings)
        save_draft(
            db_path=settings.database_path,
            campaign_id=detail.campaign_id,
            explanation=result.explanation,
            subject=result.subject,
            draft_message=result.draft_message,
            generated_by=result.generated_by,
            tools_used=result.tools_used,
        )
        processed_ids.append(detail.campaign_id)
        if detail.qa_status != "Ready":
            needs_review_ids.append(detail.campaign_id)

    notice = (
        "Drafts generated using LangGraph LLM agent. Human review is required before sending."
        if settings.llm_configured
        else "OPENAI_API_KEY not configured; drafts generated using template fallback. Human review is required before sending."
    )
    return ProcessPendingResponse(
        processed_count=len(processed_ids),
        skipped_ready_count=skipped_ready,
        llm_configured=settings.llm_configured,
        notice=notice,
        processed_campaign_ids=processed_ids,
        needs_review_campaign_ids=needs_review_ids,
    )


@app.post("/campaigns/{campaign_id}/draft", response_model=CampaignDetail)
def draft_single_campaign(campaign_id: str):
    """Generate or regenerate an explanation and clarification draft for one campaign."""
    settings = get_settings()
    init_db(settings.database_path)

    detail = get_campaign_detail(settings.database_path, campaign_id)
    if not detail:
        raise HTTPException(status_code=404, detail=f"Campaign '{campaign_id}' not found.")

    result = generate_campaign_draft(detail, settings)
    save_draft(
        db_path=settings.database_path,
        campaign_id=detail.campaign_id,
        explanation=result.explanation,
        subject=result.subject,
        draft_message=result.draft_message,
        generated_by=result.generated_by,
        tools_used=result.tools_used,
    )
    updated = get_campaign_detail(settings.database_path, campaign_id)
    assert updated is not None
    return updated


@app.post("/campaigns/{campaign_id}/review", response_model=CampaignDetail)
def review_campaign(campaign_id: str, payload: ReviewRequest):
    """Approve, edit, or reject a campaign's draft clarification message."""
    settings = get_settings()
    init_db(settings.database_path)

    detail = get_campaign_detail(settings.database_path, campaign_id)
    if not detail:
        raise HTTPException(status_code=404, detail=f"Campaign '{campaign_id}' not found.")

    reviewer = payload.reviewer_name.strip()
    if not reviewer:
        raise HTTPException(status_code=400, detail="reviewer_name cannot be blank.")

    if payload.action == "edit":
        if not payload.edited_message or not payload.edited_message.strip():
            raise HTTPException(
                status_code=400,
                detail="edited_message is required when action is 'edit'.",
            )
        final_message = payload.edited_message.strip()
    elif payload.action == "approve":
        if detail.latest_draft:
            final_message = detail.latest_draft.draft_message
        elif payload.edited_message and payload.edited_message.strip():
            final_message = payload.edited_message.strip()
        else:
            raise HTTPException(
                status_code=400,
                detail="Cannot approve because no draft exists yet. Generate a draft first.",
            )
    else:  # reject
        final_message = (
            payload.edited_message.strip()
            if payload.edited_message and payload.edited_message.strip()
            else (detail.latest_draft.draft_message if detail.latest_draft else "")
        )

    return record_review_action(
        db_path=settings.database_path,
        campaign_id=campaign_id,
        action=payload.action,
        reviewer_name=reviewer,
        comment=payload.comment,
        final_message=final_message,
    )
