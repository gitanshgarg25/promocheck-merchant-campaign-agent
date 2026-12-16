"""Single LangGraph tool-using agent for explaining QA findings and drafting messages.

Design guardrails:
- One agent only (no multi-agent orchestration, no RAG).
- Python rules decide `qa_status`; this agent never changes pass/fail status.
- This agent never sends messages automatically; every draft requires human review.
- When `OPENAI_API_KEY` is missing, a deterministic template fallback keeps the
  workflow usable and explains how to configure the LLM API key.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, List, Optional, TypedDict

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode, tools_condition

from app.config import Settings
from app.db import get_campaign_detail
from app.rules import get_merchant_policy_summary, load_policy
from app.schemas import CampaignDetail


class AgentState(TypedDict):
    """LangGraph conversation state."""

    messages: Annotated[List[BaseMessage], add_messages]


@dataclass(frozen=True)
class DraftGenerationResult:
    """Output produced by either the LangGraph LLM agent or deterministic fallback."""

    explanation: str
    subject: str
    draft_message: str
    generated_by: str
    tools_used: List[str]
    llm_error: Optional[str] = None


def create_agent_tools(db_path: Path, policy_path: Path):
    """Create the small set of tools available to the PromoCheck LangGraph agent."""

    @tool
    def get_campaign_details(campaign_id: str) -> str:
        """Retrieve campaign fields, merchant menu, and deterministic Python QA checks."""
        detail = get_campaign_detail(db_path, campaign_id.strip())
        if not detail:
            return json.dumps({"error": f"Campaign '{campaign_id}' not found."})
        return json.dumps(
            {
                "campaign_id": detail.campaign_id,
                "merchant_id": detail.merchant_id,
                "merchant_name": detail.merchant_name,
                "merchant_email": detail.merchant_email,
                "campaign_name": detail.campaign_name or "(missing)",
                "discount_percent": detail.discount_percent,
                "start_date": detail.start_date,
                "end_date": detail.end_date,
                "campaign_products": detail.campaign_products,
                "merchant_menu": detail.merchant_menu,
                "campaign_url": detail.campaign_url,
                "qa_status": detail.qa_status,
                "check_results": [c.model_dump() for c in detail.check_results],
            },
            indent=2,
        )

    @tool
    def get_merchant_policy(merchant_id: str) -> str:
        """Retrieve global and merchant-specific promotional policy limits."""
        policy = load_policy(policy_path)
        summary = get_merchant_policy_summary(merchant_id.strip(), policy)
        return json.dumps(summary, indent=2)

    @tool
    def create_clarification_draft(
        explanation: str, subject: str, draft_message: str
    ) -> str:
        """Prepare the plain-language QA explanation and draft clarification message for human review.

        This tool never sends a message and never alters campaign qa_status.
        """
        return json.dumps(
            {
                "status": "draft_prepared_for_human_review",
                "explanation": explanation.strip(),
                "subject": subject.strip(),
                "draft_message": draft_message.strip(),
            }
        )

    return [get_campaign_details, get_merchant_policy, create_clarification_draft]


def build_langgraph_agent(llm_with_tools, tools: list):
    """Build a single-agent LangGraph StateGraph with tool calling."""

    def agent_node(state: AgentState):
        response = llm_with_tools.invoke(state["messages"])
        return {"messages": [response]}

    graph = StateGraph(AgentState)
    graph.add_node("agent", agent_node)
    graph.add_node("tools", ToolNode(tools))
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", tools_condition)
    graph.add_edge("tools", "agent")
    return graph.compile()


def _build_fallback_draft(detail: CampaignDetail, note: str = "") -> DraftGenerationResult:
    """Create a deterministic plain-language explanation and template draft when LLM is unavailable."""
    failed_checks = [c for c in detail.check_results if not c.passed]

    if not failed_checks:
        explanation = (
            f"All deterministic QA checks passed for campaign {detail.campaign_id}. "
            "No merchant clarification is required."
        )
        subject = f"Campaign Ready: {detail.campaign_name or detail.campaign_id}"
        draft_message = (
            f"Hi {detail.merchant_name} team,\n\n"
            f"Your promotional campaign '{detail.campaign_name or detail.campaign_id}' "
            f"passed all QA checks and is ready to proceed.\n\n"
            "Best regards,\nMerchant Operations Team"
        )
    else:
        bullet_lines = "\n".join(f"- {c.message}" for c in failed_checks)
        explanation = (
            f"Deterministic Python rules labeled this campaign as '{detail.qa_status}' "
            f"based on {len(failed_checks)} finding(s):\n{bullet_lines}"
        )
        if note:
            explanation = f"{explanation}\n\nNote: {note}"

        campaign_label = detail.campaign_name or detail.campaign_id
        subject = f"[{detail.qa_status}] Action needed for {campaign_label} ({detail.campaign_id})"
        draft_message = (
            f"Hi {detail.merchant_name} team,\n\n"
            f"We reviewed your upcoming campaign '{campaign_label}' "
            f"({detail.campaign_id}) scheduled for {detail.start_date or 'TBD'} to {detail.end_date or 'TBD'}.\n\n"
            "Before we can finalize this campaign, could you please review and confirm the item(s) below?\n"
            f"{bullet_lines}\n\n"
            "Please reply with updated details or written confirmation so our team can proceed.\n\n"
            "Best regards,\nMerchant Operations Team"
        )

    return DraftGenerationResult(
        explanation=explanation,
        subject=subject,
        draft_message=draft_message,
        generated_by="template-fallback (OPENAI_API_KEY not configured)",
        tools_used=[],
        llm_error=note or None,
    )


def generate_campaign_draft(
    detail: CampaignDetail, settings: Settings
) -> DraftGenerationResult:
    """Run the LangGraph agent (or deterministic fallback if LLM key is missing)."""
    if not settings.llm_configured:
        return _build_fallback_draft(
            detail,
            note=(
                "OPENAI_API_KEY is not configured. Set OPENAI_API_KEY in .env "
                "to enable live LangGraph LLM explanations and message drafting."
            ),
        )

    tools = create_agent_tools(settings.database_path, settings.policy_path)
    llm = ChatOpenAI(
        model=settings.openai_model,
        api_key=settings.openai_api_key,
        temperature=0.2,
    ).bind_tools(tools)
    graph = build_langgraph_agent(llm, tools)

    system_prompt = (
        "You are PromoCheck, a merchant campaign QA assistant. "
        "Your job is ONLY to explain deterministic QA findings in plain language and "
        "draft a polite clarification message for a human ops reviewer. "
        "Never decide or change the campaign's qa_status, and never claim a message was sent. "
        "Always follow these steps:\n"
        "1. Call get_campaign_details with the campaign_id.\n"
        "2. Call get_merchant_policy with the merchant_id.\n"
        "3. Call create_clarification_draft with a concise plain-language explanation, "
        "a clear email subject, and a polite clarification message addressed to the merchant team.\n"
        "Then provide a brief confirmation."
    )
    user_prompt = (
        f"Review campaign_id='{detail.campaign_id}' for merchant_id='{detail.merchant_id}'. "
        f"Its deterministic qa_status is '{detail.qa_status}'."
    )

    try:
        result_state = graph.invoke(
            {
                "messages": [
                    SystemMessage(content=system_prompt),
                    HumanMessage(content=user_prompt),
                ]
            },
            config={"recursion_limit": 12},
        )
    except Exception as exc:
        fallback = _build_fallback_draft(
            detail,
            note=f"Live LLM call failed ({type(exc).__name__}: {exc}). Used template fallback.",
        )
        return DraftGenerationResult(
            explanation=fallback.explanation,
            subject=fallback.subject,
            draft_message=fallback.draft_message,
            generated_by="template-fallback (LLM error)",
            tools_used=[],
            llm_error=str(exc),
        )

    tools_used: List[str] = []
    draft_payload = None
    final_text = ""

    for msg in result_state.get("messages", []):
        if isinstance(msg, AIMessage):
            for tc in getattr(msg, "tool_calls", []) or []:
                name = tc.get("name", "")
                if name and name not in tools_used:
                    tools_used.append(name)
                if name == "create_clarification_draft":
                    draft_payload = tc.get("args", {})
            if isinstance(msg.content, str) and msg.content.strip():
                final_text = msg.content.strip()
        elif isinstance(msg, ToolMessage) and msg.name == "create_clarification_draft":
            try:
                parsed = json.loads(str(msg.content))
                if isinstance(parsed, dict) and "draft_message" in parsed:
                    draft_payload = parsed
            except json.JSONDecodeError:
                pass

    if draft_payload and draft_payload.get("draft_message"):
        return DraftGenerationResult(
            explanation=str(draft_payload.get("explanation") or final_text),
            subject=str(
                draft_payload.get("subject")
                or f"[{detail.qa_status}] Campaign Review: {detail.campaign_id}"
            ),
            draft_message=str(draft_payload.get("draft_message")),
            generated_by=f"langgraph ({settings.openai_model})",
            tools_used=tools_used,
        )

    # Graceful fallback if model answered directly without calling create_clarification_draft
    fallback = _build_fallback_draft(detail)
    return DraftGenerationResult(
        explanation=final_text or fallback.explanation,
        subject=fallback.subject,
        draft_message=fallback.draft_message,
        generated_by=f"langgraph ({settings.openai_model})",
        tools_used=tools_used,
    )
