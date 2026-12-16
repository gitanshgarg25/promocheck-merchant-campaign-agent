"""Simple Streamlit UI for uploading campaigns, inspecting QA checks, and reviewing drafts."""

import os
from typing import Any, Dict, Optional

import requests
import streamlit as st

API_BASE_URL = os.getenv("API_BASE_URL", "http://localhost:8000").rstrip("/")

st.set_page_config(
    page_title="PromoCheck: Merchant Campaign QA Agent",
    layout="wide",
)


def api_request(method: str, path: str, **kwargs) -> Optional[Dict[str, Any]]:
    """Send an HTTP request to FastAPI and display clear errors in the UI."""
    url = f"{API_BASE_URL}{path}"
    try:
        resp = requests.request(method, url, timeout=30, **kwargs)
    except requests.RequestException as exc:
        st.error(
            f"Cannot connect to FastAPI backend at `{API_BASE_URL}` ({exc}). "
            "Start it with: `uvicorn app.main:app --reload`"
        )
        return None

    if resp.status_code >= 400:
        try:
            detail = resp.json().get("detail", resp.text)
        except ValueError:
            detail = resp.text
        st.error(f"API error ({resp.status_code}): {detail}")
        return None

    return resp.json()


def main() -> None:
    st.title("PromoCheck: Merchant Campaign QA Agent")
    st.caption(
        "Deterministic Python rules classify campaigns; a single LangGraph agent explains findings "
        "and drafts clarification messages for human review."
    )

    health = api_request("GET", "/health")
    if health is None:
        st.stop()

    if health.get("llm_configured"):
        st.success(
            f"LLM Agent Enabled: Using LangGraph with `{health.get('openai_model')}` "
            "(explanations and drafts only — Python rules still control pass/fail)."
        )
    else:
        st.info(
            "Demo / Fallback Mode: `OPENAI_API_KEY` is not configured. "
            "Deterministic Python QA checks, template clarification drafts, and the review workflow "
            "all work normally. To enable live LangGraph LLM drafting, add `OPENAI_API_KEY=...` "
            "to your `.env` file and restart the FastAPI server."
        )

    with st.sidebar:
        st.header("1. Import & Process")
        if st.button("Load Demo Sample Data", width="stretch"):
            result = api_request("POST", "/demo/load")
            if result:
                st.success(f"Loaded {result['imported_count']} synthetic sample campaigns.")
                st.rerun()

        st.divider()
        uploaded_file = st.file_uploader("Upload Campaign CSV", type=["csv"])
        if st.button(
            "Import CSV & Run QA Rules",
            disabled=uploaded_file is None,
            width="stretch",
        ):
            if uploaded_file is not None:
                files = {"file": (uploaded_file.name, uploaded_file.getvalue(), "text/csv")}
                result = api_request("POST", "/campaigns/import", files=files)
                if result:
                    st.success(f"Imported {result['imported_count']} campaign(s).")
                    st.rerun()

        st.divider()
        st.header("2. Draft Explanations")
        if st.button("Process Pending Campaigns", width="stretch"):
            result = api_request("POST", "/campaigns/process-pending")
            if result:
                st.success(
                    f"Processed {result['processed_count']} pending campaign(s); "
                    f"skipped {result['skipped_ready_count']} Ready campaign(s)."
                )
                st.rerun()

    campaigns = api_request("GET", "/campaigns") or []

    if not campaigns:
        st.warning(
            "No campaigns in SQLite yet. Click **Load Demo Sample Data** in the sidebar "
            "or upload a CSV to start."
        )
        return

    # Summary metrics
    ready_count = sum(1 for c in campaigns if c["qa_status"] == "Ready")
    fix_count = sum(1 for c in campaigns if c["qa_status"] == "Needs Fix")
    confirm_count = sum(
        1 for c in campaigns if c["qa_status"] == "Needs Merchant Confirmation"
    )
    reviewed_count = sum(1 for c in campaigns if c["review_status"] != "pending")

    col1, col2, col3, col4, col5 = st.columns(5)
    col1.metric("Total Campaigns", len(campaigns))
    col2.metric("Ready", ready_count)
    col3.metric("Needs Fix", fix_count)
    col4.metric("Needs Confirmation", confirm_count)
    col5.metric("Human Reviewed", reviewed_count)

    st.subheader("Campaign QA Queue")
    f_col1, f_col2 = st.columns(2)
    qa_filter = f_col1.selectbox(
        "Filter by QA Status",
        ["All", "Ready", "Needs Fix", "Needs Merchant Confirmation"],
    )
    review_filter = f_col2.selectbox(
        "Filter by Review Status",
        ["All", "pending", "approved", "edited", "rejected"],
    )

    filtered = [
        c
        for c in campaigns
        if (qa_filter == "All" or c["qa_status"] == qa_filter)
        and (review_filter == "All" or c["review_status"] == review_filter)
    ]

    if not filtered:
        st.info("No campaigns match the selected filters.")
        return

    st.dataframe(
        [
            {
                "Campaign ID": c["campaign_id"],
                "Merchant": c["merchant_name"],
                "Campaign Name": c["campaign_name"] or "(missing)",
                "Discount %": c["discount_percent"],
                "Dates": f"{c['start_date']} to {c['end_date']}",
                "QA Status": c["qa_status"],
                "Review Status": c["review_status"],
                "Issues": c["issue_count"],
                "Has Draft": "Yes" if c["has_draft"] else "No",
            }
            for c in filtered
        ],
        width="stretch",
        hide_index=True,
    )

    st.divider()
    st.subheader("3. Inspect & Review Selected Campaign")

    options = [
        f"{c['campaign_id']} — {c['merchant_name']} ({c['qa_status']} / {c['review_status']})"
        for c in filtered
    ]
    selected_label = st.selectbox("Select Campaign", options)
    selected_id = selected_label.split(" — ")[0]

    detail = api_request("GET", f"/campaigns/{selected_id}")
    if not detail:
        return

    left, right = st.columns([1, 1])

    with left:
        st.markdown("#### Campaign & Menu Details")
        st.write(f"**Campaign ID:** `{detail['campaign_id']}`")
        st.write(
            f"**Merchant:** {detail['merchant_name']} (`{detail['merchant_id']}`) — {detail['merchant_email']}"
        )
        st.write(f"**Campaign Name:** {detail['campaign_name'] or '*(missing)*'}")
        st.write(f"**Discount:** {detail['discount_percent']}%")
        st.write(f"**Dates:** {detail['start_date']} to {detail['end_date']}")
        st.write(f"**URL:** `{detail['campaign_url'] or '(missing)'}`")
        st.write(
            "**Campaign Products:** "
            + (", ".join(detail["campaign_products"]) if detail["campaign_products"] else "*(none)*")
        )
        st.write(
            "**Merchant Menu:** "
            + (", ".join(detail["merchant_menu"]) if detail["merchant_menu"] else "*(none)*")
        )

        st.markdown("#### Deterministic Python QA Checks")
        st.write(f"**QA Status (Python-decided):** `{detail['qa_status']}`")
        for check in detail["check_results"]:
            icon = "PASS" if check["passed"] else "FAIL"
            if check["passed"]:
                st.success(f"[{icon}] `{check['rule_name']}`: {check['message']}")
            else:
                st.error(f"[{icon}] `{check['rule_name']}`: {check['message']}")

    with right:
        st.markdown("#### Agent Explanation & Clarification Draft")
        if st.button("Generate / Refresh Draft", key=f"draft_{selected_id}"):
            updated = api_request("POST", f"/campaigns/{selected_id}/draft")
            if updated:
                st.success("Draft generated and saved to SQLite.")
                st.rerun()

        latest_draft = detail.get("latest_draft")
        if latest_draft:
            st.caption(
                f"Generated by: `{latest_draft['generated_by']}` | "
                f"Tools used: {', '.join(latest_draft['tools_used']) or 'none'} | "
                f"At: {latest_draft['created_at']}"
            )
            st.markdown("**Plain-Language Explanation**")
            st.info(latest_draft["explanation"])
            st.write(f"**Suggested Subject:** {latest_draft['subject']}")
            default_message = latest_draft["draft_message"]
        else:
            st.info(
                "No draft generated yet. Click **Process Pending Campaigns** in the sidebar "
                "or **Generate / Refresh Draft** above."
            )
            default_message = ""

        st.markdown("#### Human Review (Required Before Any Outreach)")
        st.caption(
            "PromoCheck never sends emails automatically. Approve, edit, or reject this draft to log your decision."
        )

        reviewer_name = st.text_input(
            "Reviewer Name",
            value="Ops Reviewer",
            key=f"reviewer_{selected_id}",
        )
        edited_message = st.text_area(
            "Clarification Message Draft",
            value=default_message,
            height=220,
            key=f"msg_{selected_id}",
        )
        comment = st.text_input(
            "Review Note (optional)",
            value="",
            key=f"comment_{selected_id}",
        )

        b1, b2, b3 = st.columns(3)
        if b1.button(
            "Approve Draft",
            disabled=latest_draft is None,
            width="stretch",
            key=f"approve_{selected_id}",
        ):
            res = api_request(
                "POST",
                f"/campaigns/{selected_id}/review",
                json={
                    "action": "approve",
                    "reviewer_name": reviewer_name,
                    "comment": comment,
                },
            )
            if res:
                st.success("Draft approved and logged to review history.")
                st.rerun()

        if b2.button(
            "Save Edit & Approve",
            disabled=not edited_message.strip(),
            width="stretch",
            key=f"edit_{selected_id}",
        ):
            res = api_request(
                "POST",
                f"/campaigns/{selected_id}/review",
                json={
                    "action": "edit",
                    "reviewer_name": reviewer_name,
                    "edited_message": edited_message,
                    "comment": comment,
                },
            )
            if res:
                st.success("Edited draft saved and logged to review history.")
                st.rerun()

        if b3.button(
            "Reject Draft",
            width="stretch",
            key=f"reject_{selected_id}",
        ):
            res = api_request(
                "POST",
                f"/campaigns/{selected_id}/review",
                json={
                    "action": "reject",
                    "reviewer_name": reviewer_name,
                    "edited_message": edited_message,
                    "comment": comment,
                },
            )
            if res:
                st.warning("Draft marked as rejected in review history.")
                st.rerun()

        st.markdown("#### Review History")
        history = detail.get("review_history", [])
        if not history:
            st.caption("No human review actions recorded yet.")
        else:
            for item in history:
                with st.expander(
                    f"{item['action'].upper()} by {item['reviewer_name']} at {item['created_at']}"
                ):
                    if item["comment"]:
                        st.write(f"**Comment:** {item['comment']}")
                    if item["final_message"]:
                        st.code(item["final_message"], language="text")


if __name__ == "__main__":
    main()
