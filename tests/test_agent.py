"""Tests for the single LangGraph tool-using agent and its tools."""

import json
from pathlib import Path

from langchain_core.messages import AIMessage

from app.agent import build_langgraph_agent, create_agent_tools
from app.csv_loader import import_csv_text
from app.db import init_db

SAMPLE_CSV_PATH = Path(__file__).resolve().parent.parent / "data" / "sample_campaigns.csv"
POLICY_PATH = Path(__file__).resolve().parent.parent / "data" / "policy.json"


class _FakeToolCallingLLM:
    """Deterministic stub simulating sequential tool calls in LangGraph."""

    def __init__(self):
        self.step = 0

    def invoke(self, _messages):
        self.step += 1
        if self.step == 1:
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "get_campaign_details",
                        "args": {"campaign_id": "CMP-2003"},
                        "id": "call_1",
                        "type": "tool_call",
                    }
                ],
            )
        if self.step == 2:
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "get_merchant_policy",
                        "args": {"merchant_id": "M-103"},
                        "id": "call_2",
                        "type": "tool_call",
                    }
                ],
            )
        if self.step == 3:
            return AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "create_clarification_draft",
                        "args": {
                            "explanation": "Requested 35% discount exceeds Noodle Harbor's 20% cap.",
                            "subject": "Clarification needed for Midnight Ramen Special",
                            "draft_message": "Hi Noodle Harbor team, please confirm adjusting discount to 20%.",
                        },
                        "id": "call_3",
                        "type": "tool_call",
                    }
                ],
            )
        return AIMessage(content="Draft prepared for human review.")


def test_langgraph_agent_executes_all_three_tools(tmp_path):
    db_path = tmp_path / "agent_test.db"
    init_db(db_path)
    import_csv_text(SAMPLE_CSV_PATH.read_text(encoding="utf-8"), db_path, POLICY_PATH)

    tools = create_agent_tools(db_path, POLICY_PATH)
    assert [t.name for t in tools] == [
        "get_campaign_details",
        "get_merchant_policy",
        "create_clarification_draft",
    ]

    graph = build_langgraph_agent(_FakeToolCallingLLM(), tools)
    result = graph.invoke({"messages": [("user", "Draft review for CMP-2003")]})

    tool_messages = [m for m in result["messages"] if m.type == "tool"]
    assert len(tool_messages) == 3

    campaign_payload = json.loads(tool_messages[0].content)
    assert campaign_payload["qa_status"] == "Needs Merchant Confirmation"

    policy_payload = json.loads(tool_messages[1].content)
    assert policy_payload["max_discount_percent"] == 20

    draft_payload = json.loads(tool_messages[2].content)
    assert draft_payload["status"] == "draft_prepared_for_human_review"
